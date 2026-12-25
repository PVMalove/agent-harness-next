/* Diagnostics, design v4 R2 (docs/rfc/web-console-v4.md §3), with the unified pill tabs.
   «Функции»: the Harness feature registry of features.snapshot (FeaturesView), master-detail.
   «Проверки»: the `harness health --json` report of the diagnostics.snapshot screen snapshot: a
   summary strip, the check list and the check detail; counts come from the report's summary, never
   recounted. «Исправить» runs the section's fix command as a server job through the command panel;
   a finished fix job's report (its stdout, with the fixes it applied) replaces the shown one, as in
   the TUI. The diagnostics command panel is mounted only in the Checks tab. */
import { useCallback, useEffect, useMemo, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { CheckDetail } from "../diagnostics/CheckDetail";
import { CheckList, visibleChecks } from "../diagnostics/CheckList";
import type { CheckFilter } from "../diagnostics/CheckList";
import { downloadJson, exportName, exportPayload } from "../diagnostics/exportReport";
import { FeaturesView } from "../diagnostics/FeaturesView";
import { togglePlan } from "../diagnostics/togglePlan";
import { Loading, PageHeader, PipeTabs, RefreshButton } from "../ds";
import { checkTitle, groupLabel, useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import type { LocalJob } from "../ws/jobs";
import { parseFeatures } from "../ws/features";
import type { Feature } from "../ws/features";
import { canFixCheck, checkTotal, parseHealthReport } from "../ws/screens";
import type { HealthReport } from "../ws/screens";
import { snapshotClock } from "../update/format";
import { TabPanel } from "../views/Tabs";

/** The catalog commands that run the internal fixers and print the new report. */
export const FIX_COMMANDS: Readonly<Record<string, boolean>> = {
  "diagnostics-fix": false,
  "diagnostics-online-fix": true,
  "diagnostics-fix-check": false,
  "diagnostics-online-fix-check": true,
};

const cliLine = (online: boolean) => (online ? "harness health . --online" : "harness health .");

/** Exit codes of `configuration_cli.py`: a stale file and any other refusal. */
const STALE_EXIT = 3;
const REFUSED_EXIT = 2;

/** The refusal a finished configuration write printed to stderr, or null when it succeeded. The
    text is the server's, shown as is. */
export function writeRefusal(job: LocalJob): { stale: boolean; text: string } | null {
  if (job.returncode !== STALE_EXIT && job.returncode !== REFUSED_EXIT) return null;
  const text = job.output
    .filter((fragment) => fragment.channel === "stderr")
    .map((fragment) => fragment.text)
    .join("")
    .trim();
  return { stale: job.returncode === STALE_EXIT, text: text || job.error || "" };
}

/** The report a finished fix job printed, or null when it has none. */
export function fixReport(job: LocalJob): HealthReport | null {
  if (job.phase !== "completed" || job.returncode === null) return null;
  const stdout = job.output
    .filter((fragment) => fragment.channel === "stdout")
    .map((fragment) => fragment.text)
    .join("");
  try {
    return parseHealthReport(JSON.parse(stdout));
  } catch {
    return null;
  }
}

type Tab = "features" | "checks";

export function Diagnostics() {
  const { t, section, language, plural } = useI18n();
  const [tab, setTab] = useState<Tab>("features");
  const [online, setOnline] = useState(false);
  const screen = useScreen({ type: "diagnostics.snapshot", online }, parseHealthReport);
  const features = useScreen({ type: "features.snapshot" }, parseFeatures);
  const [fixed, setFixed] = useState<HealthReport | null>(null);
  const [fixRan, setFixRan] = useState(false);
  const [fixError, setFixError] = useState<string | null>(null);
  const [request, setRequest] = useState<RunRequest | null>(null);
  const [toggle, setToggle] = useState<RunRequest | null>(null);
  const [refusal, setRefusal] = useState<{ stale: boolean; text: string } | null>(null);
  const [filter, setFilter] = useState<CheckFilter>("all");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);

  const report = fixed ?? screen.data;
  useEffect(() => {
    if (screen.data) setCheckedAt(new Date());
  }, [screen.data]);

  const group = useCallback((id: string) => groupLabel(language, id), [language]);
  const title = useCallback((id: string) => checkTitle(language, id), [language]);
  const visible = useMemo(
    () => (report ? visibleChecks(report, filter, query, group, title) : []),
    [report, filter, query, group, title],
  );
  const current = visible.find((check) => check.id === selected) ?? visible[0] ?? null;
  const shownOnline = report ? report.online : online;
  const clock = checkedAt ? new Intl.DateTimeFormat(language, { timeStyle: "medium" }).format(checkedAt) : "—";

  const refresh = () => {
    setFixed(null);
    setFixRan(false);
    setFixError(null);
    screen.refresh(true);
    features.refresh(true);
  };
  const switchMode = (next: boolean) => {
    setFixed(null);
    setFixRan(false);
    setFixError(null);
    setOnline(next);
  };
  const fixAll = () => {
    setFixError(null);
    setRequest({ command_id: shownOnline ? "diagnostics-online-fix" : "diagnostics-fix", values: {}, nonce: Date.now() });
  };
  const fixCheck = (checkId: string) => {
    setFixError(null);
    setRequest({
      command_id: shownOnline ? "diagnostics-online-fix-check" : "diagnostics-fix-check",
      values: { check_id: checkId },
      nonce: Date.now(),
    });
  };
  const onJobDone = (job: LocalJob) => {
    if (!Object.hasOwn(FIX_COMMANDS, job.command_id)) return;
    const next = fixReport(job);
    if (next) {
      setFixed(next);
      setFixRan(true);
      setCheckedAt(new Date());
      return;
    }
    setFixError(job.error || t("Отчёт не построен"));
    setFixed(null);
    setFixRan(false);
    screen.refresh(true);
  };
  // A switch goes only through the confirmed configuration write: the configuration command panel
  // opens its confirmation with the plan; cancelling it sends nothing.
  const onToggle = (feature: Feature, enabled: boolean) => {
    if (!features.data) return;
    const plan = togglePlan(features.data, feature, enabled, t);
    if (plan === null) return;
    setRefusal(null);
    setToggle({
      command_id: "configuration-apply",
      values: { request: plan.request },
      reason: plan.reason,
      context: plan.context,
      nonce: Date.now(),
    });
  };
  const onWriteDone = (job: LocalJob) => {
    if (job.command_id !== "configuration-apply") return;
    setRefusal(writeRefusal(job));
    features.refresh(true);
  };
  const exportReport = () => {
    if (report) downloadJson(exportName(new Date()), exportPayload(report, filter, query, visible));
  };

  const summary = report?.summary;
  const total = summary ? checkTotal(summary) : 0;
  const groups = report ? new Set(report.checks.map((check) => check.group)).size : 0;
  const counters: [keyof NonNullable<typeof summary>, string, string][] = [
    ["ok", t("пройдено"), "ds-dot ds-dot-ok"],
    ["warn", t("внимание"), "ds-dot ds-dot-warn"],
    ["fail", t("ошибки"), "ds-dot ds-dot-err"],
    ["skipped", t("пропущено"), "ds-dot"],
  ];
  const share = (count: number) => (total > 0 ? `${(count / total) * 100}%` : "0%");
  const snapshot = features.data;
  const switchable = snapshot ? snapshot.features.filter((item) => item.toggle !== null).length : 0;
  const hasAutoFixable = report ? report.checks.some(canFixCheck) : false;
  const fixErrors = report?.fix_errors ?? [];

  return (
    <div className="ds-page ds-fit" data-section="Diagnostics">
      <PageHeader
        title={section("Diagnostics")}
        subtitle={
          <>
            {t("Функции Harness и отчёт")} <code>harness health</code> · {t("ручные команды не выполняются автоматически")}
          </>
        }
        actions={
          <>
            <button id="diag-export" className="ds-btn" type="button" disabled={!report} onClick={exportReport}>
              {t("Экспорт JSON")}
            </button>
            <RefreshButton id="diag-refresh" className="ds-btn ds-btn-primary" loading={screen.loading || features.loading} onClick={refresh}>
              {" "}{t("Проверить")}
            </RefreshButton>
          </>
        }
      />

      <div className="ds-tabs-bar">
        <PipeTabs
          id="diagnostics"
          label={section("Diagnostics")}
          value={tab}
          onChange={(id) => setTab(id as Tab)}
          tabs={[
            { id: "features", label: t("Функции"), count: snapshot ? snapshot.features.length : "—" },
            { id: "checks", label: t("Проверки"), count: summary ? total : "—" },
          ]}
        />
        {tab === "features" ? (
          <span className="ds-tabs-meta" id="features-note">
            {t("Выключенная функция не считается ошибкой")}
            {snapshot && <> · {t("{count} из {total} переключаются из консоли", { count: switchable, total: snapshot.features.length })}</>}
          </span>
        ) : (
          <span className="ds-diag-mode">
            <code id="diag-cli">{cliLine(shownOnline)}</code>
            <span className="ds-filter" role="group" aria-label={t("Режим проверки")}>
              <button type="button" aria-pressed={!online} onClick={() => switchMode(false)}>
                {t("Офлайн")}
              </button>
              <button type="button" aria-pressed={online} onClick={() => switchMode(true)}>
                {t("Онлайн")}
              </button>
            </span>
          </span>
        )}
      </div>

      {/* Both panels stay mounted: a job started on one tab still reports back after a tab change. */}
      <TabPanel id="diagnostics" tab="features" value={tab} className="ds-tabpanel" keepMounted>
        {features.error && !snapshot && (
          <p className="ds-alert ds-alert-err" role="alert" data-code={features.error.code}>
            {t("Функции недоступны")}: {features.error.message || features.error.code}
          </p>
        )}
        {snapshot ? (
          <FeaturesView
            snapshot={snapshot}
            onToggle={onToggle}
            alert={
              refusal && (
                <p className="ds-alert ds-alert-err" role="alert" id="feature-write-error" data-stale={refusal.stale}>
                  {refusal.stale ? t("Конфликт версии конфигурации") : t("Запись конфигурации отклонена")}: {refusal.text}
                </p>
              )
            }
            commands={
              <div className="ds-legacy-island ds-diag-jobs">
                <CommandPanel section="configuration" confirmAll listed={false} request={toggle} onJobDone={onWriteDone} />
              </div>
            }
          />
        ) : (
          !features.error && <Loading label={t("Функции загружаются…")} />
        )}
      </TabPanel>

      <TabPanel id="diagnostics" tab="checks" value={tab} className="ds-tabpanel" keepMounted>
        {screen.error && !report && (
          <p className="ds-alert ds-alert-err" role="alert" data-code={screen.error.code}>
            {t("Отчёт не построен")}: {screen.error.message || screen.error.code}
          </p>
        )}
        {fixError && (
          <p className="ds-alert ds-alert-err" role="alert">
            {t("Исправление не удалось")}: {fixError}
          </p>
        )}
        <section className="ds-diag-strip" id="diag-summary" aria-label={t("Сводка здоровья")}>
          <div className="ds-diag-strip-top">
            <span className="ds-diag-strip-counts">
              {counters.map(([key, label, dot]) => (
                <span key={key}>
                  <i className={dot} aria-hidden="true" /> <b id={`diag-${key}`}>{summary ? summary[key] : "—"}</b> {label}
                </span>
              ))}
            </span>
            <span className="ds-diag-strip-facts" id="diag-checked">
              {summary
                ? t("проверено {checked} из {total}", { checked: total - summary.skipped, total })
                : screen.loading
                  ? t("Отчёт строится…")
                  : t("Недоступно в текущем снимке")}
              {report && (
                <>
                  {" · "}
                  {plural(groups, ["группа", "группы", "групп"], ["group", "groups"])}
                </>
              )}
              {" · "}
              <span id="diag-mode">{shownOnline ? t("онлайн") : t("офлайн")}</span>
              {screen.data && !fixed && (
                <>
                  {" · "}
                  <span id="diag-cache" title={`${screen.cached ? t("Кэш") : t("Новый снимок")} · ${screen.ageSeconds ?? 0} s`}>
                    {snapshotClock(screen.ageSeconds, language)}
                  </span>
                </>
              )}
              {" "}
              <button
                id="diag-fix-all"
                className="ds-btn ds-btn-sm"
                type="button"
                disabled={!hasAutoFixable}
                title={hasAutoFixable ? t("Применяются только внутренние фиксы") : t("Нет автоисправимых проблемных проверок")}
                onClick={fixAll}
              >
                {t("Исправить все")}
              </button>
            </span>
          </div>
          <div className="ds-diag-bar" aria-hidden="true">
            {summary && (
              <>
                <span className="ds-diag-bar-ok" style={{ width: share(summary.ok) }} />
                <span className="ds-diag-bar-warn" style={{ width: share(summary.warn) }} />
                <span className="ds-diag-bar-err" style={{ width: share(summary.fail) }} />
                <span className="ds-diag-bar-skip" style={{ width: share(summary.skipped) }} />
              </>
            )}
          </div>
        </section>

        {report && (
          <div className="ds-diag-split">
            <CheckList
              report={report}
              filter={filter}
              query={query}
              visible={visible}
              selected={current?.id ?? null}
              onFilter={setFilter}
              onQuery={setQuery}
              onSelect={setSelected}
            />
            <CheckDetail check={current} cli={cliLine(report.online)} online={report.online} clock={clock} onFix={fixCheck}>
              {report.fixes_applied.length > 0 && (
                <div className="ds-diag-box" id="diag-fixes">
                  <div className="ds-diag-box-head">
                    <span>{t("Применённые фиксы:")}</span>
                    <span className="ds-chip">{report.fixes_applied.length}</span>
                  </div>
                  <ul className="ds-diag-fixes">
                    {report.fixes_applied.map((text, index) => (
                      <li key={index}>{text}</li>
                    ))}
                  </ul>
                </div>
              )}
              {fixErrors.length > 0 && (
                <div className="ds-alert ds-alert-err" role="alert" id="diag-fix-errors">
                  <b>{t("Ошибки при применении фиксов:")}</b>
                  <ul className="ds-diag-fixes">
                    {fixErrors.map((text, index) => (
                      <li key={index}>{text}</li>
                    ))}
                  </ul>
                </div>
              )}
              {fixRan && report.fixes_applied.length === 0 && fixErrors.length === 0 && (
                <p className="ds-diag-box ds-diag-callout" id="diag-fix-none" role="status">
                  {t("Автофикс завершился без изменений")}
                </p>
              )}
              <div className="ds-legacy-island ds-diag-jobs">
                <CommandPanel section="diagnostics" listed={false} request={request} onJobDone={onJobDone} />
              </div>
            </CheckDetail>
          </div>
        )}
      </TabPanel>
    </div>
  );
}
