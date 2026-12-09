/* The right island of «Отчёты ролей» (v4 R8): the selected stage's report (reports.report) as the
   mockup lays it out — the meta strip, three folding cards (the launch, the report text, the changed
   files), the checks, the conclusion — and the ticket's QA lane with its log tail. A stage without a
   report shows its heartbeat and the pending report. The body is untrusted role output: it is only
   ever rendered as React text. */
import { useState } from "react";
import type { ReactNode } from "react";
import { Panel } from "../ds";
import { Icon } from "../icons";
import type { IconName } from "../icons";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { useCopy } from "../project/bits";
import { useScreen } from "../screens/useScreen";
import type { ScreenError } from "../screens/useScreen";
import { parseBrief, parseReport } from "../ws/ledger";
import type { DispatchBrief, ReportBody, ReportHead, ReportsSnapshot, StageHead } from "../ws/ledger";
import { REPORT_SECTION_TITLES, dateTimeText, dispatchLabel, reportSectionLines, reportSections, statusWords } from "./format";
import type { ReportLine, StatusKind, Translate } from "./format";
import { Dot, Pill, reportState } from "./ReportViews";
import { ROW_TONE, clockTime, qaLane, roleLabel, rowState, rowWords, shortBatch } from "./view";
import type { DotTone } from "./view";

type Card = "prompt" | "report" | "files";

const KIND_DOT: Readonly<Record<StatusKind, DotTone>> = {
  accepted: "ok",
  running: "live",
  paused: "idle",
  not_started: "idle",
  error: "err",
  warning: "warn",
};

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);

/** A folding card of the detail: its icon, title and one-line preview; the body below when open. */
function FoldCard({
  id,
  icon,
  title,
  badge,
  preview,
  open,
  onToggle,
  copy,
  children,
}: {
  id: string;
  icon: IconName;
  title: string;
  badge?: ReactNode;
  preview: string;
  open: boolean;
  onToggle: () => void;
  copy?: string;
  children: ReactNode;
}) {
  const { t } = useI18n();
  const [copied, onCopy] = useCopy();
  return (
    <section className="ds-rp-card" id={id} data-open={open}>
      <div className="ds-rp-card-head">
        <button type="button" className="ds-rp-card-toggle" aria-expanded={open} aria-controls={`${id}-body`} onClick={onToggle}>
          <Icon name={icon} className="ds-ic-sm" />
          <span className="ds-rp-label">{title}</span>
          {badge}
          {!open && <span className="ds-rp-preview">{preview}</span>}
        </button>
        <span className="ds-rp-card-actions">
          {copy !== undefined && (
            <button type="button" className="ds-btn ds-btn-sm ds-btn-ghost" onClick={() => void onCopy(copy)}>
              {copied && copied === copy ? t("✓ Скопировано") : t("Копировать")}
            </button>
          )}
          <button type="button" className="ds-btn ds-btn-sm ds-btn-ghost" aria-expanded={open} aria-controls={`${id}-body`} onClick={onToggle}>
            {open ? t("Свернуть") : t("Показать")}
          </button>
        </span>
      </div>
      {open && (
        <div className="ds-rp-card-body" id={`${id}-body`}>
          {children}
        </div>
      )}
    </section>
  );
}

/** The launch facts the snapshot holds for a dispatch: the card's preview before its brief is read. */
function launchLines(ledger: ReportsSnapshot, stage: StageHead, t: Translate): string[] {
  const batch = ledger.batches.find((item) => item.batch_id === stage.batch_id);
  return [
    t("Роль: {role} · batch {batch} · тикет {ticket}", { role: roleLabel(stage.role), batch: shortBatch(stage.batch_id), ticket: stage.ticket || "—" }),
    t("Ветка: {branch} · старт {start}", { branch: batch?.branch || "—", start: dateTimeText(stage.started_at) ?? "—" }),
  ];
}

/** The dispatch brief (reports.brief) as the card's text: the snapshot lines, then the purpose,
    the objective, the scope and the constraints; an empty scope or list is left out. */
function briefLines(brief: DispatchBrief, lines: readonly string[], t: Translate): string[] {
  const items = (title: string, values: readonly string[]) => (values.length ? [title, ...values.map((value) => `  • ${value}`)] : []);
  return [
    ...lines,
    t("Цель: {purpose} · доступ {access}", { purpose: brief.purpose || "—", access: brief.access || "—" }),
    ...items(t("Задача (definition of done):"), brief.objective),
    ...(brief.write_paths.length ? [t("Область записи: {paths}", { paths: brief.write_paths.join(", ") })] : []),
    ...(brief.allowed_paths.length ? [t("Разрешённые пути: {paths}", { paths: brief.allowed_paths.join(", ") })] : []),
    ...(brief.review_scope.length ? [t("Область ревью: {paths}", { paths: brief.review_scope.join(", ") })] : []),
    ...items(t("Ограничения:"), brief.prohibited_changes),
    ...items(t("Проверки:"), brief.verification_commands),
    ...(brief.required_gates.length ? [t("Гейты: {gates}", { gates: brief.required_gates.join(", ") })] : []),
  ];
}

type LaunchProps = { ledger: ReportsSnapshot; stage: StageHead; open: boolean; onToggle: () => void };

/** The card itself: the snapshot lines as its preview, and the brief, its state or the reason it
    was not read as its body. */
function LaunchFold({ ledger, stage, open, onToggle, brief, error }: LaunchProps & { brief: DispatchBrief | null; error: ScreenError | null }) {
  const { t } = useI18n();
  const lines = launchLines(ledger, stage, t);
  const full = brief ? briefLines(brief, lines, t) : lines;
  return (
    <FoldCard
      id="report-prompt"
      icon="terminal"
      title={t("Стартовый промпт · {role}", { role: roleLabel(stage.role) })}
      badge={<span className="ds-rp-pill ds-rp-tag">{t("WS-расширение")}</span>}
      preview={lines[0]!}
      open={open}
      onToggle={onToggle}
      copy={full.join("\n")}
    >
      <pre className="ds-rp-pre ds-rp-mono">{full.join("\n")}</pre>
      {error ? (
        <p className="ds-rp-faint" role="alert" data-code={error.code}>
          {t("Бриф не получен")}: {error.message || error.code}
        </p>
      ) : (
        !brief && <p className="ds-rp-faint">{t("Загрузка брифа…")}</p>
      )}
    </FoldCard>
  );
}

/** The card once opened: reads the brief of its dispatch, kept while the card folds again. */
function BriefLaunchCard(props: LaunchProps) {
  const screen = useScreen({ type: "reports.brief", params: { dispatch_id: props.stage.dispatch_id } }, parseBrief);
  return <LaunchFold {...props} brief={screen.data} error={screen.error} />;
}

/** «Стартовый промпт»: the brief is read only when the card is first opened, so a stage the
    operator only passes over costs no request. */
function LaunchCard(props: LaunchProps) {
  const [asked, setAsked] = useState(props.open);
  const onToggle = () => {
    setAsked(true);
    props.onToggle();
  };
  return asked ? <BriefLaunchCard {...props} onToggle={onToggle} /> : <LaunchFold {...props} onToggle={onToggle} brief={null} error={null} />;
}

/** One check, review axis, risk or blocker line: the dot, the line and the status words. */
function CheckRow({ line }: { line: ReportLine }) {
  const { language } = useI18n();
  const [status, body] = line;
  const [name, ...rest] = body.split(" — ");
  const tone = status ? KIND_DOT[status.kind] : "idle";
  return (
    <div className="ds-rp-check">
      <Dot tone={tone} />
      <span className="ds-rp-check-main">
        <b>{name}</b>
        {rest.length > 0 && <small>{rest.join(" — ")}</small>}
      </span>
      {status && <Pill tone={tone}>{statusWords(status, language)}</Pill>}
    </div>
  );
}

/** «1 ок · 1 сбой · 1 не запускалась», or «3 / 3 пройдено» when every check passed. */
function checksSummary(lines: readonly ReportLine[], t: (text: string, values?: Record<string, string | number>) => string): string {
  const kinds = lines.map(([status]) => status?.kind);
  const pass = kinds.filter((kind) => kind === "accepted").length;
  const fail = kinds.filter((kind) => kind === "error").length;
  const warn = kinds.filter((kind) => kind === "warning").length;
  const skip = kinds.filter((kind) => kind === "not_started").length;
  if (!fail && !warn && !skip) return t("{passed} / {total} пройдено", { passed: pass, total: lines.length });
  return [
    pass ? t("{count} ок", { count: pass }) : "",
    warn ? t("{count} внимание", { count: warn }) : "",
    fail ? t("{count} сбой", { count: fail }) : "",
    skip ? t("{count} не запускалась", { count: skip }) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The detail of a stage with a report: the body read with reports.report. */
function Reported({
  ledger,
  stage,
  head,
  card,
  onCard,
}: {
  ledger: ReportsSnapshot;
  stage: StageHead;
  head: ReportHead;
  card: Card | null;
  onCard: (card: Card) => void;
}) {
  const { t, language } = useI18n();
  const screen = useScreen({ type: "reports.report", params: { dispatch_id: head.dispatch_id } }, parseReport);
  const body: ReportBody | null = screen.data;
  const files = body ? strings(body.changed_files) : [];
  const sections = body ? new Map(reportSectionLines(body, t)) : new Map<string, ReportLine[]>();
  const checks = (sections.get("Checks") ?? []).filter(([status]) => status !== null);
  const review = sections.get("Review");
  const reportText = body
    ? reportSections(body, t)
        .filter(([, value]) => value)
        .map(([title, value]) => `${t(REPORT_SECTION_TITLES[title] ?? title)}\n${value}`)
        .join("\n\n")
    : "";
  const output = body ? text(body.output) : "";
  const next = body ? text(body.next_coordinator_action) : "";
  return (
    <>
      <div className="ds-rp-meta" id="report-meta">
        <span>
          dispatch: <b title={stage.dispatch_id}>{dispatchLabel(stage.dispatch_id)}</b>
        </span>
        <span>
          batch: <b>{shortBatch(stage.batch_id)}</b>
        </span>
        <span>
          SHA: <b>{body ? text(body.commit_sha).slice(0, 12) || "—" : "…"}</b>
        </span>
        <span>
          {t("время")}: <b>{clockTime(head.reported_at || stage.at)}</b>
        </span>
        <span>
          {t("файлов")}: <b>{body ? files.length : "…"}</b>
        </span>
      </div>
      <div className="ds-rp-scroll ds-rp-detail" data-scroll="text" role="region" tabIndex={0} aria-label={t("Детали отчёта")}>
        <LaunchCard ledger={ledger} stage={stage} open={card === "prompt"} onToggle={() => onCard("prompt")} />
        {screen.error ? (
          <p className="ds-alert ds-alert-err" role="alert" data-code={screen.error.code}>
            {t("Отчёт не построен")}: {screen.error.message || screen.error.code}
          </p>
        ) : !body ? (
          <p className="ds-rp-empty">{t("Обновление…")}</p>
        ) : (
          <>
            <FoldCard
              id="report-text"
              icon="reports"
              title={t("Текст отчёта · {role}", { role: roleLabel(stage.role) })}
              preview={output.split("\n")[0] || "—"}
              open={card === "report"}
              onToggle={() => onCard("report")}
              copy={reportText}
            >
              <div className="ds-rp-pre">{reportText}</div>
            </FoldCard>
            <FoldCard
              id="report-files"
              icon="folder"
              title={t("Изменённые файлы ({count})", { count: files.length })}
              preview={files.map((file) => file.split("/").pop()).join(", ") || "—"}
              open={card === "files"}
              onToggle={() => onCard("files")}
            >
              {files.length ? (
                <ul className="ds-rp-files">
                  {files.map((file) => (
                    <li key={file}>{file}</li>
                  ))}
                </ul>
              ) : (
                <p className="ds-rp-faint">{t("Файлы не записаны")}</p>
              )}
            </FoldCard>
            <section className="ds-rp-block" aria-labelledby="report-checks-title">
              <div className="ds-rp-section-head">
                <h3 className="ds-rp-label" id="report-checks-title">
                  {t(REPORT_SECTION_TITLES.Checks)}
                </h3>
                <span className="ds-rp-mono ds-rp-faint">{checks.length ? checksSummary(checks, t) : t("проверки не запускались")}</span>
              </div>
              <div className="ds-rp-checks" id="report-checks">
                {checks.map((line, index) => (
                  <CheckRow key={index} line={line} />
                ))}
              </div>
            </section>
            {review && (
              <section className="ds-rp-block" data-section="Review" aria-labelledby="report-review-title">
                <h3 className="ds-rp-label" id="report-review-title">
                  {t(REPORT_SECTION_TITLES.Review)}
                </h3>
                <div className="ds-rp-checks">
                  {review.map((line, index) => (
                    <CheckRow key={index} line={line} />
                  ))}
                </div>
              </section>
            )}
            <div className="ds-rp-conclusion" data-state={reportState(head)} id="report-conclusion">
              <div className="ds-rp-conclusion-top">
                <span>
                  <b>{t("Следующий шаг:")}</b> <code id="report-next">{next || t("не записан")}</code>
                </span>
                <span className="ds-rp-mono ds-rp-faint">next_coordinator_action</span>
              </div>
              <div className="ds-rp-conclusion-lines">
                {(["Risks", "Blockers"] as const).map((title) => {
                  const [status, detail] = (sections.get(title) ?? [[null, ""]])[0]!;
                  return (
                    <span key={title} data-section={title}>
                      {t(REPORT_SECTION_TITLES[title]!)}: <b>{status ? statusWords(status, language) : "—"}</b>
                      {detail ? ` — ${detail}` : ""}
                    </span>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>
    </>
  );
}

/** The detail of a stage without a report: its heartbeat and the pending report. */
function Pending({
  ledger,
  stage,
  card,
  onCard,
  onTimeline,
}: {
  ledger: ReportsSnapshot;
  stage: StageHead;
  card: Card | null;
  onCard: (card: Card) => void;
  onTimeline: (batchId: string) => void;
}) {
  const { t } = useI18n();
  const working = stage.state === "working";
  return (
    <>
      <div className="ds-rp-meta" id="report-meta">
        <span>
          dispatch: <b title={stage.dispatch_id}>{dispatchLabel(stage.dispatch_id)}</b>
        </span>
        <span>
          batch: <b>{shortBatch(stage.batch_id)}</b>
        </span>
        <span>
          heartbeat: <b>{stage.heartbeat_at ? `${clockTime(stage.heartbeat_at)}${working ? ` · ${t("активен")}` : ""}` : "—"}</b>
        </span>
      </div>
      <div className="ds-rp-scroll ds-rp-detail" data-scroll="text" role="region" tabIndex={0} aria-label={t("Детали отчёта")}>
        <LaunchCard ledger={ledger} stage={stage} open={card === "prompt"} onToggle={() => onCard("prompt")} />
        <FoldCard
          id="report-text"
          icon="reports"
          title={t("Текст отчёта · {role}", { role: roleLabel(stage.role) })}
          badge={working ? <Pill tone="live">{t("в работе")}</Pill> : undefined}
          preview={t("ожидает report submit")}
          open={card === "report"}
          onToggle={() => onCard("report")}
        >
          <p className="ds-rp-pre ds-rp-muted" id="report-pending">
            {t("Итоговый текст отчёта появится после завершения dispatch {dispatch} и вызова report submit.", { dispatch: dispatchLabel(stage.dispatch_id) })}
          </p>
        </FoldCard>
        <p className="ds-rp-empty" id="report-none">
          {t("нет отчёта")}
        </p>
        <div className="ds-rp-actions">
          <a className="ds-btn ds-btn-sm" href={href("agent-activity")}>
            {t("Открыть ход работы →")}
          </a>
          <button type="button" className="ds-btn ds-btn-sm" onClick={() => onTimeline(stage.batch_id)}>
            {t("Хронология {ticket}", { ticket: stage.ticket || shortBatch(stage.batch_id) })}
          </button>
        </div>
      </div>
    </>
  );
}

/** The ticket's QA lane: attempts and gate runs as steps, then the newest run's log tail, shown
    while no card is open or on demand. */
function QaLaneBox({ ledger, ticket, cardOpen }: { ledger: ReportsSnapshot; ticket: string; cardOpen: boolean }) {
  const { t, plural } = useI18n();
  const [showLog, setShowLog] = useState(false);
  const [copied, onCopy] = useCopy();
  const { steps, run } = qaLane(ledger, ticket);
  const tail = run?.tail.join("\n") ?? "";
  return (
    <section className="ds-rp-section ds-rp-lane" id="qa-lane" aria-labelledby="qa-lane-title">
      <div className="ds-rp-section-head">
        <h3 className="ds-rp-label" id="qa-lane-title">
          {`QA lane · ${ticket || "—"} `}
          {steps.length ? `(${plural(steps.length, ["попытка", "попытки", "попыток"], ["attempt", "attempts"])}${run ? ` · ${run.artifact}` : ""})` : t("(попыток нет)")}
        </h3>
        {run && (
          <button type="button" id="qa-log-toggle" className="ds-btn ds-btn-sm ds-btn-ghost" aria-expanded={!cardOpen || showLog} onClick={() => setShowLog(!showLog)}>
            {showLog ? t("Свернуть лог") : t("Хвост лога ({count} стр.)", { count: run.total_lines })}
          </button>
        )}
      </div>
      {steps.length ? (
        <>
          <ol className="ds-rp-steps">
            {steps.map((step, index) => (
              <li key={index} className="ds-rp-step" data-failed={step.failed}>
                <span className="ds-rp-step-top">
                  <span>
                    <span className="ds-rp-mono ds-rp-faint">{String(index + 1).padStart(2, "0")}</span> <b>{step.title}</b>
                  </span>
                  <Pill tone={step.failed ? "err" : "ok"}>{step.failed ? t("Сбой") : t("Пройдено")}</Pill>
                </span>
                <small title={step.detail}>{step.detail || "—"}</small>
              </li>
            ))}
          </ol>
          {run && tail && (!cardOpen || showLog) && (
            <div className="ds-rp-tail" id="qa-log-tail">
              <pre role="region" tabIndex={0} data-scroll="text" aria-label={t("Хвост лога QA")}>
                {tail}
              </pre>
              <button type="button" className="ds-btn ds-btn-sm" onClick={() => void onCopy(tail)}>
                {copied === tail ? t("✓ Скопировано") : t("Копировать")}
              </button>
            </div>
          )}
        </>
      ) : (
        <p className="ds-rp-faint">{t("Для {ticket} запусков QA-lane в ledger ещё нет.", { ticket: ticket || "—" })}</p>
      )}
    </section>
  );
}

export function ReportDetail({
  ledger,
  stage,
  report,
  onPublish,
  onTimeline,
}: {
  ledger: ReportsSnapshot;
  stage: StageHead | null;
  report: ReportHead | undefined;
  onPublish: (batchId: string) => void;
  onTimeline: (batchId: string) => void;
}) {
  const { t } = useI18n();
  const [card, setCard] = useState<Card | null>(null);
  const toggle = (next: Card) => setCard(card === next ? null : next);
  if (!stage)
    return (
      <Panel title={t("Отчёт")} id="report-detail" className="ds-rp-island">
        <p className="ds-rp-empty">{ledger.stages.length ? t("Выберите отчёт слева.") : t("Отчётов ещё нет")}</p>
      </Panel>
    );
  const state = rowState(stage, report);
  return (
    <Panel
      title={
        <>
          {t("Отчёт {role} · {ticket}", { role: roleLabel(stage.role), ticket: stage.ticket || "?" })}
          <Pill tone={ROW_TONE[state]} strong id="report-state">
            {rowWords(stage, report, t)}
          </Pill>
        </>
      }
      label={t("Детали отчёта")}
      id="report-detail"
      className="ds-rp-island"
      actions={
        <button type="button" id="report-to-publish" className="ds-btn ds-btn-sm" onClick={() => onPublish(stage.batch_id)}>
          {t("К публикации {ticket} →", { ticket: stage.ticket || shortBatch(stage.batch_id) })}
        </button>
      }
    >
      {report ? (
        <Reported ledger={ledger} stage={stage} head={report} card={card} onCard={toggle} />
      ) : (
        <Pending ledger={ledger} stage={stage} card={card} onCard={toggle} onTimeline={onTimeline} />
      )}
      <QaLaneBox ledger={ledger} ticket={stage.ticket} cardOpen={card !== null} />
    </Panel>
  );
}
