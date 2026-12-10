/* Small pieces of the v4 Project screen (#/open-project): the status dot with its spoken word and
   a copyable command box. The browser only shows and copies a command; it sends nothing. */
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";

export type DotTone = "ok" | "warn" | "err" | "idle";

/** The spoken word of a dot: the colour is never the only signal. */
const DOT_WORD: Readonly<Record<DotTone, string>> = { ok: "пройдено", warn: "внимание", err: "ошибка", idle: "не проверено" };

/** A 7px status dot with its word for screen readers. */
export function Dot({ tone, label }: { tone: DotTone; label?: string }) {
  const { t } = useI18n();
  return (
    <>
      <span className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} data-tone={tone} aria-hidden="true" />
      <span className="ds-sr">{label ?? t(DOT_WORD[tone])}</span>
    </>
  );
}

/** Copies through the clipboard API; resolves false where it is missing or refused (plain HTTP on
    another host, a denied permission), so the caller can offer a manual copy. The copied mark
    clears after 1.5 s, as in the mockup. */
export function useCopy(): [string, (text: string) => Promise<boolean>] {
  const [copied, setCopied] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  const copy = async (text: string) => {
    setCopied("");
    try {
      if (!navigator.clipboard) return false;
      await navigator.clipboard.writeText(text);
      setCopied(text);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(""), 1500);
      return true;
    } catch {
      return false;
    }
  };
  return [copied, copy];
}

/** The mockup «cmd-box»: the command in mono with its copy button. Without a clipboard the command
    is selected, so Ctrl+C copies it, and a note says so. */
export function CopyBox({ command, id, copyId, primary = false, copied, onCopy }: {
  command: string;
  id: string;
  copyId: string;
  primary?: boolean;
  copied: string;
  onCopy: (text: string) => Promise<boolean>;
}) {
  const { t } = useI18n();
  const [manual, setManual] = useState(false);
  const copy = async () => {
    setManual(false);
    if (await onCopy(command)) return;
    setManual(true);
    const code = document.getElementById(id);
    const selection = window.getSelection();
    if (!code || !selection) return;
    const range = document.createRange();
    range.selectNodeContents(code);
    selection.removeAllRanges();
    selection.addRange(range);
  };
  return (
    <>
      <div className="ds-op-cmd">
        <code id={id}>{command}</code>
        <button className={primary ? "ds-btn ds-btn-sm ds-btn-primary" : "ds-btn ds-btn-sm"} type="button" id={copyId} onClick={() => void copy()}>
          {copied === command ? t("Скопировано ✓") : t("Копировать")}
        </button>
      </div>
      {manual && (
        <p className="ds-op-hint" role="status">
          {t("Скопируйте текст вручную")}
        </p>
      )}
    </>
  );
}
