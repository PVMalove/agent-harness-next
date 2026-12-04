/* "Step sources": Claude Code logs carry structure, Codex logs are a plain tail without it. */
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { STRUCTURE_LABELS } from "../ws/steps";

const SOURCES = [
  {
    name: "Claude Code",
    kind: "structured",
    label: STRUCTURE_LABELS.available,
    detail: "Шаги, роли и инструменты приходят структурированными.",
  },
  {
    name: "Codex",
    kind: "plain",
    label: STRUCTURE_LABELS.unavailable,
    detail: "Только хвост обычного лога: его строки не выдаются за шаги, рассуждения модели не показываются.",
  },
] as const;

/** The step sources as two compact chips in the page header (#1388): the name and whether its
    steps carry structure; the detail is the chip's tooltip. */
export function StepSources() {
  const { t } = useI18n();
  return (
    <div className="work-sources" role="group" aria-label={t("Источники шагов")}>
      {SOURCES.map((source) => (
        <span
          key={source.kind}
          className={`work-source ${source.kind}`}
          data-source={source.kind}
          title={`${source.name}: ${t(source.detail)}`}
        >
          <Icon name={source.kind === "plain" ? "terminal" : "activity"} />
          <b>{source.name}</b>
          <em className="work-source-state">{t(source.label)}</em>
        </span>
      ))}
    </div>
  );
}
