/* The four summary cards of the Harness page (v4 R10): the installed package, the runtime store,
   skills and managed files, cleanup and worktrees. Facts of harness.overview and
   harness.maintenance; a fact not yet read shows a dash. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import type { HarnessOverview, MaintenanceView } from "../ws/screens";
import { storeVersionLabel } from "../ws/types";
import { formatSize } from "./format";

function Card({ label, corner, value, sub, id }: { label: string; corner: ReactNode; value: ReactNode; sub: ReactNode; id?: string }) {
  return (
    <div className="ds-hx-kpi" id={id}>
      <div className="ds-hx-kpi-top"><span>{label}</span>{corner}</div>
      <div className="ds-hx-kpi-row">
        <b className="ds-hx-kpi-value">{value}</b>
        <span className="ds-hx-kpi-sub" title={typeof sub === "string" ? sub : undefined}>{sub}</span>
      </div>
    </div>
  );
}

const dot = (tone: string, label: string) => <i className={`ds-dot ds-dot-${tone}`} role="img" aria-label={label} />;

export function Kpis({ overview, maintenance, unavailable }: { overview: HarnessOverview | null; maintenance: MaintenanceView | null; unavailable: string }) {
  const { t, state: word } = useI18n();
  const state = overview?.state ?? null;
  const store = overview?.store ?? null;
  const runtime = overview?.runtime ?? null;
  const storeTone = !store ? "idle" : runtime?.state === "offline" ? "warn" : "ok";
  const storeWord = !store ? t("нет данных") : runtime?.state === "offline" ? t("runtime не отвечает") : t("работает");
  const drift = overview ? overview.drift !== "clean" : false;
  const soft = maintenance?.soft ?? null;
  const extra = maintenance ? Math.max(0, maintenance.hard.total.bytes - maintenance.soft.total.bytes) : null;
  return (
    <section className="ds-hx-kpis" id="harness-kpis" aria-label={t("Сводка Harness")}>
      <Card
        id="harness-kpi-package"
        label={t("Установлен пакет")}
        corner={<span className="ds-hx-mono ds-hx-faint">{overview ? t("доступно {version}", { version: overview.package_version }) : ""}</span>}
        value={<span id="harness-installed">{state ? (state.installed ? state.installed_version : t("не установлен")) : "—"}</span>}
        sub={overview ? `drift ${overview.drift_files ?? "—"} · ${word(overview.drift === "clean" ? "clean" : overview.drift)}` : unavailable}
      />
      <Card
        id="harness-kpi-store"
        label="Runtime store"
        corner={overview ? dot(storeTone, storeWord) : null}
        value={storeVersionLabel(store) ?? "—"}
        sub={store
          ? [store.authority, store.db_schema != null && store.schema != null ? `ledger v${store.schema}` : null, store.audit_records ?? "—"].filter((item) => item !== null).join(" · ")
          : overview ? t("Хранилище состояния не найдено") : unavailable}
      />
      <Card
        id="harness-kpi-skills"
        label={t("Скиллы и файлы")}
        corner={overview ? dot(drift ? "warn" : "ok", drift ? t("есть дрейф") : t("дрейфа нет")) : null}
        value={state ? state.skills : "—"}
        sub={state ? t("{count} управляемых файлов", { count: state.managed_files }) : unavailable}
      />
      <Card
        id="harness-kpi-cleanup"
        label={t("Очистка и worktree")}
        corner={<span className="ds-hx-mono ds-hx-faint">soft / hard</span>}
        value={soft ? formatSize(soft.total.bytes) : "—"}
        sub={maintenance && extra !== null ? `hard +${formatSize(extra)} · ${maintenance.worktrees.length} wt` : t("Статистика считается…")}
      />
    </section>
  );
}
