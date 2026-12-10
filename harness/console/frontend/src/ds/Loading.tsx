/* The one loading indicator of the console: the mini mascot hops beside its caption, so "still
   loading" never reads as "no data". The mascot is decoration (aria-hidden); the caption is the
   status text. Reduced motion stops the hop. */
import mascot from "../assets/mascot.svg";
import { useI18n } from "../i18n";

export interface LoadingProps {
  /** What is loading, already translated by the caller; defaults to «Загрузка…». */
  label?: string;
  /** Inline in a line of text (a meta or a tile) instead of a centred block. */
  inline?: boolean;
  id?: string;
  className?: string;
}

export function Loading({ label, inline = false, id, className }: LoadingProps) {
  const { t } = useI18n();
  const Root = inline ? "span" : "div";
  return (
    <Root
      id={id}
      className={`ds-loading${inline ? " ds-loading-inline" : ""}${className ? ` ${className}` : ""}`}
      role="status"
      aria-live="polite"
      aria-busy="true"
      data-loading=""
    >
      <img className="ds-loading-mascot" src={mascot} alt="" aria-hidden="true" width={inline ? 14 : 22} height={inline ? 19 : 30} />
      <span className="ds-loading-text">{label ?? t("Загрузка…")}</span>
    </Root>
  );
}
