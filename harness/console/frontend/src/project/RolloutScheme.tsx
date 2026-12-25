/* «Схема внедрения» of the v4 Project screen: five nodes project → harness → capability → runtime
   → checks. The project and the capability come from open_project.snapshot; the harness, runtime
   and checks come from the Home snapshot of the same server, and say «нет данных» without it. */
import type { ReactNode } from "react";
import { Panel } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { healthTotal, storeSchemaSummary } from "../ws/types";
import type { HomeSnapshot } from "../ws/types";
import type { OpenProjectFacts } from "../ws/projectScreens";
import { Dot } from "./bits";
import type { DotTone } from "./bits";
import { ACTION_WORDS, CAPABILITY_TEXT, projectName } from "./format";

export const TRACKER_NAME: Readonly<Record<string, string>> = { github: "GitHub", gitlab: "GitLab" };

interface FlowNode {
  key: string;
  label: string;
  value: string;
  sub: ReactNode;
  tone: DotTone;
  focus?: boolean;
}

export function RolloutScheme({ facts, home, chosen, blocked }: { facts: OpenProjectFacts; home: HomeSnapshot | null; chosen: string; blocked: number }) {
  const { t, plural } = useI18n();
  const target = facts.target;
  const install = home?.harness ?? null;
  const store = home?.store ?? null;
  const health = home?.health ?? null;
  const total = health ? healthTotal(health) : 0;
  const tracker = home?.project?.tracker ?? "";
  const action = target ? t(ACTION_WORDS[target.action]) : "—";
  const nodes: FlowNode[] = [
    {
      key: "project",
      label: t("Проект"),
      value: projectName(facts.repo),
      sub: target ? `${t("Git найден")} · ${TRACKER_NAME[tracker] ?? (tracker || t("трекер не определён"))}` : t(facts.error.split("\n")[0] || "нет данных"),
      tone: target ? "ok" : "err",
    },
    {
      key: "harness",
      label: "Harness",
      value: install ? (install.installed ? install.installed_version : t("не установлен")) : t("нет данных"),
      sub: install?.installed ? `${plural(install.managed_files, ["файл", "файла", "файлов"], ["file", "files"])} · ${action}` : action,
      tone: install ? (install.installed ? "ok" : "warn") : "idle",
    },
    {
      key: "capability",
      label: "Capability",
      value: chosen,
      sub: blocked ? t("заблокировано: {n}", { n: blocked }) : t(CAPABILITY_TEXT[chosen]?.[1] ?? "готово к установке"),
      tone: blocked ? "err" : "ok",
      focus: true,
    },
    store && store.authority !== "none"
      ? {
          key: "runtime",
          label: "Runtime",
          value: storeSchemaSummary(store) ?? "—",
          sub: `${store.generation ?? t("нет данных")} · audit ${store.audit_records ?? t("нет данных")}`,
          tone: "idle",
        }
      : { key: "runtime", label: "Runtime", value: t("нет данных"), sub: t(store ? "в проекте нет состояния оркестрации" : "снимок Главной ещё не получен"), tone: "idle" },
    {
      key: "checks",
      label: t("Проверки"),
      value: health && total ? `${health.ok} / ${total}` : t("нет данных"),
      sub: (
        <>
          {health && total ? `${t("{n} ош", { n: health.fail })} · ${t("{n} вним", { n: health.warn })} → ` : `${t("после установки")} → `}
          <a href={href("diagnostics")}>{t("Диагностика")}</a>
        </>
      ),
      tone: health && total ? (health.fail || health.warn ? "warn" : "ok") : "idle",
    },
  ];
  return (
    <Panel title={t("Схема внедрения")} id="open-project-flow" className="ds-op-scheme" meta={<span className="ds-mono">{t("проект → harness → capability → runtime → проверки")}</span>}>
      <ol className="ds-op-flow">
        {nodes.map((node, index) => (
          <li className="ds-op-node" data-node={node.key} data-focus={node.focus ? "" : undefined} key={node.key}>
            <span className="ds-op-node-top">
              <span>
                {String(index + 1).padStart(2, "0")} · {node.label}
              </span>
              <Dot tone={node.tone} />
            </span>
            <b className="ds-op-node-value" title={node.value}>{node.value}</b>
            <small className="ds-op-node-sub">{node.sub}</small>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
