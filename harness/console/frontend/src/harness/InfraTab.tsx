/* «Инфраструктура» of the Harness page (v4 R10): the runtime store with the runtime probe and the
   audit count, the Claude Code, Codex and tracker adapters with the adapter files of the lock, and
   the container engine inventory. Every fact is a field of harness.overview; the container rows
   of the cleanup plans come from harness.maintenance. */
import type { ReactNode } from "react";
import { Loading, Panel } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import type { HarnessOverview, MaintenanceView } from "../ws/screens";
import { Pill, UsageTiles } from "./OverviewTab";
import type { Tone } from "./model";

const INTEGRATION_ICONS: Readonly<Record<string, string>> = {
  "Claude Code": "terminal",
  Codex: "command",
  Gemini: "terminal",
  Antigravity: "runtime",
  GitHub: "github-mark",
  GitLab: "gitlab-mark",
  Local: "folder",
};
const STATUS_TONES: Readonly<Record<string, Tone>> = { current: "ok", outdated: "warn", missing: "err", unknown: "idle" };
const CONTAINER_KINDS = /container|network|volume|image/;

function Kv({ label, children, faint = false, title }: { label: string; children: ReactNode; faint?: boolean; title?: string }) {
  return (
    <div className="ds-hx-kv-cell">
      <dt>{label}</dt>
      <dd className={faint ? "ds-hx-faint" : undefined} title={title}>{children}</dd>
    </div>
  );
}

function RuntimePanel({ overview }: { overview: HarnessOverview | null }) {
  const { t } = useI18n();
  const store = overview?.store ?? null;
  const runtime = overview?.runtime ?? null;
  const cutover = store?.cutover_at ?? (store?.authority === "file-ledger" ? t("не выполнен") : null);
  const revision = runtime === null
    ? <Kv label="Runtime revision" faint>{t("не сообщается")}</Kv>
    : runtime.state === "online"
      ? <Kv label="Runtime revision">{runtime.revision ?? "—"} · {t("работает")}</Kv>
      : <Kv label="Runtime revision" faint title={runtime.reason ? t(runtime.reason) : undefined}>{t("не отвечает")}</Kv>;
  return (
    <Panel
      id="harness-runtime"
      className="ds-hx-panel"
      fill
      scroll="text"
      title={t("Runtime store и Audit chain")}
      meta={store ? <Pill tone="ok">{store.authority}</Pill> : <Pill tone="idle">{t("нет данных")}</Pill>}
    >
      {!overview ? <Loading label={t("Состояние харнесса загружается…")} /> : (
        <>
          <dl className="ds-hx-kv">
            <Kv label="Authority">{store?.authority ?? t("нет данных")}</Kv>
            <Kv label="Ledger format">{store?.schema != null ? `v${store.schema}` : t("нет данных")}</Kv>
            <Kv label="DB schema" faint={store?.db_schema == null}>{store?.db_schema != null ? `v${store.db_schema}` : t("нет данных")}</Kv>
            <Kv label="Generation">{store?.generation ?? t("нет данных")}</Kv>
            <Kv label="Audit records">{store?.audit_records ?? t("нет данных")}</Kv>
            <Kv label="Cutover" faint={cutover === null}>{cutover ?? t("нет данных")}</Kv>
            {revision}
          </dl>
          {runtime?.state === "offline" && runtime.reason && <p className="ds-hx-faint" id="harness-runtime-reason">{t(runtime.reason)}</p>}
          <div className="ds-hx-section">
            <span className="ds-hx-label">{t("Покрытие хранилища (usage)")}</span>
            <UsageTiles overview={overview} />
          </div>
          <p className="ds-hx-foot">
            <b>{t("Audit chain ({count} записей):", { count: store?.audit_records ?? "—" })}</b>{" "}
            {t("консоль читает только число записей; переключение authority на SQLite выполняется отдельной процедурой cutover.")}
          </p>
        </>
      )}
    </Panel>
  );
}

function AdaptersPanel({ overview }: { overview: HarnessOverview | null }) {
  const { t, state } = useI18n();
  const integrations = overview?.integrations ?? null;
  const files = overview?.adapters ?? null;
  return (
    <Panel
      id="harness-adapters"
      className="ds-hx-panel"
      fill
      scroll="list"
      title={t("Адаптеры и интеграции")}
      meta={integrations ? <span className="ds-hx-mono">{integrations.map((item) => item.name).join(" · ")}</span> : undefined}
    >
      {integrations === null ? <p className="ds-hx-faint">{t("Адаптеры не собраны в этом снимке")}</p> : (
        <ul className="ds-hx-rows">
          {integrations.map((item) => {
            const tone = STATUS_TONES[item.status] ?? "idle";
            const problem = files?.find((file) => file.path === item.detail)?.problem ?? null;
            return (
              <li className={`ds-hx-adapter${tone === "ok" ? "" : ` ds-hx-adapter-${tone}`}`} key={item.name} data-adapter={item.name}>
                <span className="ds-hx-adapter-icon"><Icon name={INTEGRATION_ICONS[item.name] ?? "settings"} className="ds-ic-sm" /></span>
                <span className="ds-hx-item-main">
                  <span className="ds-hx-adapter-head">
                    <b>{item.name}</b>
                    <span className="ds-hx-faint">{item.kind === "runtime" ? t("runtime-адаптер") : t("адаптер трекера")}</span>
                    <span className={`ds-hx-cli ds-hx-cli-${item.cli === null ? "idle" : item.cli ? "ok" : "warn"}`}>
                      {item.cli === null ? t("CLI не проверялся") : item.cli ? t("CLI в PATH") : t("CLI не найден")}
                    </span>
                  </span>
                  <small className="ds-hx-mono">{item.detail || (item.kind === "runtime" ? t("Файлов адаптера нет") : t("локальная работа"))}</small>
                  {problem && <small className="ds-hx-problem">{problem}</small>}
                </span>
                <Pill tone={tone}>{state(item.status)}</Pill>
              </li>
            );
          })}
        </ul>
      )}
      <div className="ds-hx-section ds-hx-bottom">
        <span className="ds-hx-label">{t("Файлы адаптеров (harness.lock · adapters[])")}</span>
        {files === null ? <p className="ds-hx-faint">{t("Lock не перечисляет файлы адаптеров")}</p>
          : files.length === 0 ? <p className="ds-hx-faint">{t("Файлов адаптеров нет")}</p>
          : (
            <ul className="ds-hx-rows">
              {files.map((file) => {
                const tone = STATUS_TONES[file.status] ?? "idle";
                return (
                  <li className="ds-hx-item ds-hx-item-sm" key={file.path} data-adapter-file={file.path}>
                    <i className={`ds-dot ds-dot-${tone}`} aria-hidden="true" />
                    <span className="ds-hx-item-main"><b className="ds-hx-mono">{file.path}</b></span>
                    <span className="ds-hx-mono ds-hx-faint">{file.problem ?? (file.status === "current" ? t("без изменений") : "—")}</span>
                    <Pill tone={tone}>{state(file.status)}</Pill>
                  </li>
                );
              })}
            </ul>
          )}
      </div>
    </Panel>
  );
}

function ContainersPanel({ overview, maintenance, onPlan }: { overview: HarnessOverview | null; maintenance: MaintenanceView | null; onPlan: () => void }) {
  const { t } = useI18n();
  const engine = overview?.containers ?? null;
  const planned = maintenance
    ? new Set([...maintenance.soft.plan.remove, ...maintenance.hard.plan.remove].filter((item) => CONTAINER_KINDS.test(item.kind)).map((item) => item.path)).size
    : null;
  const flag = (value: boolean | null, on: string, off: string) => (value === null ? null : value ? on : off);
  const cgroup = engine ? [engine.cgroup_version, engine.cgroup_driver].filter(Boolean).join(" · ") || null : null;
  const line = engine
    ? [engine.engine, engine.version, flag(engine.rootless, "rootless", "rootful"), cgroup && `cgroup ${cgroup}`].filter(Boolean).join(" · ")
    : t("Инвентарь движка контейнеров не собран");
  const problems = engine ? [engine.info_problem, engine.images_problem, engine.volumes_problem].filter((item): item is string => Boolean(item)) : [];
  const failed = t("ошибка");
  const unknown = engine?.info_problem ? t("нет данных") : t("не сообщается");
  return (
    <Panel
      id="harness-containers"
      className="ds-hx-panel ds-hx-containers"
      title={<>{t("Движок контейнеров")}{engine && (engine.info_problem === null
        ? <Pill tone="ok">{t("daemon отвечает")}</Pill>
        : <Pill tone="err">{t("daemon не отвечает")}</Pill>)}<span className="ds-hx-mono ds-hx-faint" id="harness-engine-line">{line}</span></>}
      label={t("Движок контейнеров")}
      meta={<span className="ds-hx-mono" id="harness-container-plan">{planned === null ? <Loading inline label={t("План обслуживания загружается…")} /> : t("очистка контейнеров: {count} в плане soft/hard", { count: planned })}</span>}
    >
      {engine && (
        <dl className="ds-hx-kv ds-hx-kv-4" id="harness-engine">
          <Kv label={t("Движок")}>{[engine.engine, engine.version].filter(Boolean).join(" ")}</Kv>
          <Kv label={t("Безопасность")} faint={engine.rootless === null && engine.selinux === null} title={engine.info_problem ?? undefined}>
            {[flag(engine.rootless, "rootless", "rootful"), flag(engine.selinux, t("SELinux вкл."), t("SELinux выкл."))].filter(Boolean).join(" · ") || unknown}
          </Kv>
          <Kv label="cgroup" faint={cgroup === null} title={engine.info_problem ?? undefined}>{cgroup ?? unknown}</Kv>
          <Kv label={t("Образы / тома")}>
            <span data-fact="images-volumes">
              <span title={engine.images_problem ?? undefined}>{engine.images === null ? failed : t("{count} обр.", { count: engine.images })}</span>
              {" / "}
              <span title={engine.volumes_problem ?? undefined}>{engine.volumes === null ? `${failed} volumes` : t("{count} томов", { count: engine.volumes })}</span>
            </span>
          </Kv>
        </dl>
      )}
      <div className={problems.length > 0 ? "ds-hx-alert ds-hx-alert-warn" : "ds-hx-alert"} id="harness-engine-note">
        <div>
          {problems.length > 0 && <><b>{t("Ограничение инвентаря:")}</b> {problems.map((problem) => <code key={problem}>{problem}</code>)}<span className="ds-hx-muted"> · </span></>}
          <span className="ds-hx-muted">{t("Список тегов, running-контейнеров и диска не собирается в")} <code>harness.overview</code>.</span>
        </div>
        <button type="button" className="ds-btn ds-btn-sm" onClick={onPlan}>{t("План очистки")} →</button>
      </div>
    </Panel>
  );
}

export function InfraTab({ overview, maintenance, onPlan }: { overview: HarnessOverview | null; maintenance: MaintenanceView | null; onPlan: () => void }) {
  return (
    <>
      <div className="ds-hx-split">
        <RuntimePanel overview={overview} />
        <AdaptersPanel overview={overview} />
      </div>
      <ContainersPanel overview={overview} maintenance={maintenance} onPlan={onPlan} />
    </>
  );
}
