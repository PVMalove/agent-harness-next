/* «Решения и recovery» of the v4 Orchestration mockup. Left: the human decision queue (the shared
   DecisionPanel: its server jobs, fields and confirmations stay as they are), the gate figures of
   the snapshot and the decision command catalog of the server (job.catalog, section `decisions`).
   Right: the recovery of a batch (recovery.view, as the TUI Recovery screen builds it): the batch
   choice, the kernel blocker, the runtime hold and the batch lifecycle rows, the plan checks, and
   the kernel actions. An action that changes something runs only through the CommandPanel of the
   job section `recovery`, which opens the confirmation first (`confirmAll`); cancelling it starts
   nothing. A batch the recovery gate does not open shows the gate's reason only. */
import { useEffect, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { DecisionPanel } from "../decisions/DecisionPanel";
import { Loading, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { ABORT_REASON, FIX_APPLY_REASON, RECOVERY_COMMANDS, resumeText } from "../routes/Recovery";
import { useScreen } from "../screens/useScreen";
import { useConsole } from "../useConsole";
import type { CommandDescriptor, LocalJob } from "../ws/jobs";
import type { BugfixBatch, OrchestrationSnapshot } from "../ws/ledger";
import { parseRecoveryView } from "../ws/views";
import type { ViewAction, ViewRow } from "../ws/views";
import { seconds } from "./format";
import { bugfixOf, countsOf, numberOf } from "./model";
import type { DotTone } from "./model";
import { BUGFIX_STAGE_LABELS } from "./progress";
import { Dot, Island, KvGrid, Pill, ScrollList } from "./ui";

const RED_TEST_BASE_LABELS: Readonly<Record<string, string>> = {
  red: "красный",
  green: "зелёный",
  "not-runnable": "не запускается",
  unavailable: "недоступен",
};
// `failed` is the QA run that selected the red test, not the test itself: the ledger keeps no
// result per test.
const RED_TEST_CANDIDATE_LABELS: Readonly<Record<string, string>> = {
  green: "зелёный",
  failed: "QA на candidate, включавший red_test, не прошёл",
  pending: "QA ещё не отчитался",
  "not-selected": "QA не выбирал red_test",
};
const RELEASE_GATE_LABELS: Readonly<Record<string, string>> = {
  "not-applicable": "не применяется: цель не release/*",
  waiting: "ждёт стадии release gate",
  "awaiting-pair": "ждёт записи пары",
  "pair-recorded": "пара записана",
};

/** The bugfix facts of the chosen batch: its stage, target, red test and the release gate pair. */
function BugfixFacts({ bugfix }: { bugfix: BugfixBatch }) {
  const { t } = useI18n();
  const word = (labels: Readonly<Record<string, string>>, value: string) => t(labels[value] ?? value);
  const { base, candidate, test_id: testId } = bugfix.red_test;
  const recorded = bugfix.pair.recorded;
  return (
    <div className="ds-orch-block" id="orch-bugfix" data-batch={bugfix.batch_id}>
      <span className="ds-orch-label">
        {bugfix.hotfix ? "hotfix" : "bugfix"} · {word(BUGFIX_STAGE_LABELS, bugfix.stage)}
      </span>
      <KvGrid
        cols={4}
        items={[
          [t("Цель bugfix"), bugfix.target],
          [t("Стадия"), word(BUGFIX_STAGE_LABELS, bugfix.stage)],
          ["QA scope", bugfix.qa_scope],
          ["Release gate", word(RELEASE_GATE_LABELS, bugfix.release_gate)],
          ["red_test", testId ?? "—"],
          [t("red_test на base"), base ? `${word(RED_TEST_BASE_LABELS, base.result)} · ${base.commit.slice(0, 8)}` : "—"],
          [t("red_test на candidate"), candidate ? `${word(RED_TEST_CANDIDATE_LABELS, candidate.result)}${candidate.commit ? ` · ${candidate.commit.slice(0, 8)}` : ""}` : "—"],
          [t("Выбор пары"), `${t("нужен")} ${bugfix.pair.required} · ${recorded ? `${t("записан")} ${recorded.selection}` : t("пара не записана")}`],
        ]}
      />
    </div>
  );
}

const FIX_APPLY: ViewAction = {
  key: "fix-apply",
  label: "Записать нормализацию",
  enabled: true,
  reason: "",
  effect: "delete",
  needs_confirmation: true,
};
const ROW_TONE: Readonly<Record<string, DotTone>> = { ok: "ok", info: "idle", warn: "warn", blocked: "err", failed: "err" };
const utcSeconds = () => new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00");
/** How many batches the recovery choice shows: every unfinished one, then the newest closed ones. */
const CHOICES = 4;

/** The commands of the decision catalog: the server's `job.catalog` reply for `decisions`. */
function useDecisionCommands(): CommandDescriptor[] | null {
  const { client } = useConsole();
  const [commands, setCommands] = useState<CommandDescriptor[] | null>(null);
  useEffect(
    () =>
      client.subscribeJobs((event) => {
        if (event.type === "commands" && event.section === "decisions") setCommands(event.commands);
      }),
    [client],
  );
  return commands;
}

/** The value of the first recovery row of a group (by its start) and label; null when absent. */
const rowValue = (rows: readonly ViewRow[], group: string, label: string): ViewRow | null =>
  rows.find((row) => row.group.startsWith(group) && row.label === label) ?? null;

export function GatesTab({ data, batch, onBatch }: { data: OrchestrationSnapshot; batch: string; onBatch: (batch: string) => void }) {
  const { t, language, state: stateText } = useI18n();
  const commands = useDecisionCommands();
  const gates = data.analytics.gates;
  const latency50 = countsOf(gates.latency_p50_by_gate);
  const latency95 = countsOf(gates.latency_p95_by_gate);
  const prs = countsOf(gates.pr_states);
  const verdicts = Object.entries(countsOf(gates.decisions_by_verdict));
  const pending = numberOf(gates.awaiting);

  const history = data.history.batches;
  const open = history.filter((item) => !item.terminal);
  const closed = history.filter((item) => item.terminal);
  const choices = [...open, ...closed.slice(0, Math.max(0, CHOICES - open.length))];
  if (batch && !choices.some((item) => item.batch_id === batch)) {
    const extra = history.find((item) => item.batch_id === batch);
    if (extra) choices.push(extra);
  }

  const [approver, setApprover] = useState("");
  const [note, setNote] = useState("");
  const [request, setRequest] = useState<RunRequest | null>(null);
  const [fixed, setFixed] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const screen = useScreen({ type: "recovery.view", params: { batch, skip: [] } }, parseRecoveryView);
  const recovery = screen.data;
  const entry = recovery?.entry && recovery.entry.batch_id === batch ? recovery.entry : null;
  const view = entry?.enabled ? recovery?.view ?? null : null;
  const rows = view?.rows ?? [];
  const actions = view ? [...view.actions.filter((action) => action.key !== "skip"), ...(fixed === batch ? [FIX_APPLY] : [])] : [];
  const checks = rows.filter((row) => row.group === "Проверки");
  const cell = (group: string, label: string) => {
    const row = rowValue(rows, group, label);
    return row ? t(row.value) : "—";
  };

  const run = (command: string, values: Record<string, string>, reason?: string) =>
    setRequest({ command_id: command, values: { batch, json: "1", ...values }, nonce: Date.now(), reason });
  const onAction = (action: ViewAction) => {
    if (!action.enabled) {
      setStatus(`✖ ${t(action.reason)}`);
      return;
    }
    setStatus("");
    if (action.key === "status") screen.refresh(true);
    else if (action.key === "reload") run(RECOVERY_COMMANDS.reload!, {});
    else if (action.key === "fix") run(RECOVERY_COMMANDS.fix!, {});
    else if (action.key === "fix-apply") run(RECOVERY_COMMANDS["fix-apply"]!, {}, t(FIX_APPLY_REASON));
    else if (action.key === "abort") run(RECOVERY_COMMANDS.abort!, {}, t(ABORT_REASON));
    else if (action.key === "resume" && recovery?.resume_plan) {
      const plan = recovery.resume_plan;
      const approval: Record<string, string> = plan.approval_required ? { approved_by: approver.trim(), note: note.trim(), approved_at: utcSeconds() } : {};
      run(RECOVERY_COMMANDS.resume!, approval, resumeText(plan, t));
    }
  };
  const onJobDone = (job: LocalJob) => {
    if (job.command_id === RECOVERY_COMMANDS.fix && job.phase === "completed" && job.returncode === 0) setFixed(batch);
    if (job.command_id === RECOVERY_COMMANDS["fix-apply"]) setFixed(null);
    screen.refresh(true);
  };
  const choose = (next: string) => {
    onBatch(next);
    setStatus("");
    setRequest(null);
  };
  const entryTone: DotTone = entry ? (ROW_TONE[entry.state] ?? "idle") : "idle";
  const bugfix = bugfixOf(data, batch);

  return (
    <div className="ds-orch-even">
      <Island
        title={t("Очередь решений человека")}
        meta={pending === null ? undefined : <Pill tone={pending ? "warn" : "ok"}>{t("{count} ожидают", { count: pending })}</Pill>}
        id="orch-gates"
      >
        <ScrollList label={t("Ожидающие решения")} className="ds-orch-grow ds-orch-decisions">
          <div className="ds-legacy-island">
            <DecisionPanel />
          </div>
        </ScrollList>
        <KvGrid
          cols={3}
          items={[
            [t("QA gate p50/p95"), latency50.qa === undefined ? "—" : `${seconds(latency50.qa, language)} / ${seconds(latency95.qa ?? null, language)}`],
            [t("PR найдено"), t("{count} из {total}", { count: prs.found ?? 0, total: Object.values(prs).reduce((total, value) => total + value, 0) })],
            [t("Вердикты"), verdicts.map(([verdict, count]) => `${verdict} · ${count}`).join(", ") || "—"],
          ]}
        />
        <div className="ds-orch-block ds-orch-rule">
          <span className="ds-orch-label">{t("Команды координатора (каталог decisions)")}</span>
          {commands === null ? (
            <Loading label={t("Загрузка каталога команд…")} />
          ) : commands.length === 0 ? (
            <p className="ds-orch-note">{t("Команд решений в каталоге нет")}</p>
          ) : (
            <ScrollList label={t("Команды координатора")} className="ds-orch-commands">
              <table className="ds-orch-table ds-orch-table-compact ds-orch-table-fixed" id="orch-decision-commands">
                <colgroup>
                  <col className="ds-orch-col-command" />
                  <col />
                  <col />
                  <col className="ds-orch-col-tag" />
                </colgroup>
                <tbody>
                  {commands.map((command) => (
                    <tr key={command.command_id} data-command={command.command_id}>
                      <td className="ds-orch-mono ds-orch-strong ds-orch-nowrap">{command.command_id}</td>
                      <td className="ds-muted ds-orch-clip" title={t(command.title)}>{t(command.title)}</td>
                      <td className="ds-orch-mono ds-orch-faint ds-orch-small ds-orch-clip">
                        {(command.fields ?? []).filter((field) => field.required).map((field) => field.flag).join(" · ") || command.inputs.map((name) => `--${name}`).join(" · ")}
                      </td>
                      <td className="ds-orch-end">
                        <span className="ds-orch-pill ds-orch-pill-sm">{t(command.reversibility_label)}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollList>
          )}
        </div>
      </Island>

      <Island title={t("Восстановление batch (Recovery)")} meta={<Pill tone="warn">{t("подтверждение обязательно")}</Pill>} id="recovery-view">
        <div className="ds-orch-choices" role="group" aria-label={t("Batch для восстановления")}>
          {choices.map((item) => (
            <button key={item.batch_id} type="button" className="ds-orch-choice" data-batch={item.batch_id} aria-pressed={item.batch_id === batch} onClick={() => choose(item.batch_id)}>
              <Dot tone={item.batch_id === batch && entry ? entryTone : item.state === "active" ? "ok" : item.state === "abandoned" || item.state === "failed" ? "err" : "idle"} />
              <span className="ds-orch-mono">{item.ticket || item.batch_id}</span>
              <span className="ds-orch-faint">{stateText(item.state)}</span>
            </button>
          ))}
        </div>
        {bugfix && <BugfixFacts bugfix={bugfix} />}
        {!recovery && <ScreenState screen={screen} noun="Состояние восстановления не получено" />}
        {recovery?.history_unavailable && <p className="ds-alert ds-alert-err">{t(recovery.history_unavailable)}</p>}
        {entry && !entry.enabled && (
          <div className="ds-orch-box" id="recovery-entry">
            <b>{batch}:</b> {t(entry.mark)} · {t(entry.reason)}
          </div>
        )}
        {view && (
          <>
            {view.blockers.length > 0 ? (
              <div className="ds-orch-blocker">
                ✖ {t("Блокер ядра")}: <code>{t(view.blockers[0]!)}</code>
              </div>
            ) : (
              <div className="ds-orch-box" id="recovery-entry">
                <b>{batch}:</b> {t(entry!.reason)}
              </div>
            )}
            <KvGrid
              cols={4}
              items={[
                [t("Удержание"), cell("Удержание runtime", "Причина")],
                [t("Граница"), cell("Причина и граница", "Последняя подтверждённая граница")],
                [t("Продолжить"), cell("Причина и граница", "Можно продолжить")],
                [t("Снять resume"), cell("Удержание runtime", "Можно снять через resume")],
              ]}
            />
            <KvGrid
              cols={4}
              items={[
                [t("Цикл batch"), cell("Жизненный цикл batch", "Состояние")],
                [t("След. шаг"), cell("Жизненный цикл batch", "Следующее действие")],
                [t("Остановлен"), cell("Жизненный цикл batch", "Остановлен")],
                [t("Намерение"), cell("Последнее действие recovery", "Намерение")],
              ]}
            />
            <div className="ds-orch-block">
              <span className="ds-orch-label">{t("Проверки плана восстановления ({count} passed)", { count: checks.filter((row) => row.state === "ok").length })}</span>
              <div className="ds-orch-checks" id="recovery-checks">
                {checks.map((row) => (
                  <span className="ds-orch-check" key={row.label} data-state={row.state ?? ""}>
                    <Dot tone={ROW_TONE[row.state ?? ""] ?? "idle"} />
                    {row.label}
                  </span>
                ))}
              </div>
            </div>
            <div className="ds-orch-inputs">
              <input className="ds-input" aria-label={t("Кто подтверждает (approved-by)")} placeholder={t("approved-by (кто подтверждает)")} value={approver} onChange={(event) => setApprover(event.target.value)} />
              <input className="ds-input" aria-label={t("Заметка (note)")} placeholder={t("Заметка к recovery (note)")} value={note} onChange={(event) => setNote(event.target.value)} />
            </div>
            <div className="ds-orch-actions ds-orch-push-down" id="recovery-actions">
              {actions.map((action) => (
                <span key={action.key} data-action={action.key}>
                  <button
                    type="button"
                    className={`ds-btn ds-btn-sm${action.key === "resume" ? " ds-btn-primary" : ""}`}
                    aria-disabled={!action.enabled}
                    title={action.reason ? t(action.reason) : undefined}
                    onClick={() => onAction(action)}
                  >
                    {action.key === "status" ? "↻ " : ""}
                    {t(action.label)}
                  </button>
                </span>
              ))}
            </div>
            {status && (
              <p className="ds-orch-refusal" role="status" id="recovery-status">
                {status}
              </p>
            )}
            <div className="ds-legacy-island ds-orch-jobs">
              <CommandPanel section="recovery" confirmAll listed={false} request={request} onJobDone={onJobDone} />
            </div>
          </>
        )}
        {entry && !entry.enabled && (
          <p className="ds-orch-faint ds-orch-small ds-orch-push-down">
            {t("Для {batch} вмешательство recovery не требуется. Безопасный просмотр:", { batch })}{" "}
            <a className="ds-orch-link" href={`${href("agent-activity")}?batch=${encodeURIComponent(batch)}`}>
              {t("Ход работы")} →
            </a>
          </p>
        )}
      </Island>
    </div>
  );
}
