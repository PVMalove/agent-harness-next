/* Small pieces of the FMEA screen: a status pill whose word carries the state, catalog text with
   its backtick code, and a copy button. The browser only copies a command; it runs nothing. */
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { codeParts } from "./model";
import type { Tone } from "./model";

export function Pill({ tone, strong = false, children, id }: { tone: Tone; strong?: boolean; children: ReactNode; id?: string }) {
  return (
    <span className={strong ? "ds-fm-pill ds-fm-pill-strong" : "ds-fm-pill"} data-tone={tone} id={id}>
      <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />
      {children}
    </span>
  );
}

/** A catalog field: the parts between backticks are code. */
export function Rich({ text }: { text: string }) {
  return (
    <>
      {codeParts(text).map((part, index) =>
        index % 2 === 1 ? (
          <code className="ds-fm-code" key={index}>
            {part}
          </code>
        ) : (
          part
        ),
      )}
    </>
  );
}

/** Copies `text`; where the clipboard is missing or refused it selects `target` so Ctrl+C copies
    it, and says so. The copied mark clears after 1.5 s. */
export function CopyButton({ text, label, id, target, ghost = false }: { text: string; label: string; id?: string; target?: string; ghost?: boolean }) {
  const { t } = useI18n();
  const [state, setState] = useState<"idle" | "copied" | "manual">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  const settle = (next: "copied" | "manual") => {
    setState(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 1500);
  };
  const manual = () => {
    settle("manual");
    const node = target ? document.getElementById(target) : null;
    const selection = window.getSelection();
    if (!node || !selection) return;
    const range = document.createRange();
    range.selectNodeContents(node);
    selection.removeAllRanges();
    selection.addRange(range);
  };
  const copy = () => {
    if (!navigator.clipboard) return manual();
    navigator.clipboard.writeText(text).then(() => settle("copied"), manual);
  };
  return (
    <button type="button" id={id} className={ghost ? "ds-btn ds-btn-sm ds-btn-ghost" : "ds-btn ds-btn-sm"} onClick={copy} data-copy={text}>
      {state === "copied" ? t("Скопировано ✓") : state === "manual" ? t("Нажмите Ctrl+C") : label}
    </button>
  );
}
