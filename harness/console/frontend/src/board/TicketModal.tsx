/* The ticket drawer of the v4 #board mockup (docs/rfc/web-console-v4.md R5): a modal dialog docked
   to the right edge with the ticket id and spec, the title, the priority, story points, command and
   dispatch; one bar with the branch (and the PR), the status select (the same moves and refusals as
   drag and drop) and the «Промпт агента» button that copies the prompt from any tab; the tabs
   «Контекст и Acceptance» and «Промпт»; the tracker link at the foot. Escape, the close button and a
   click on the backdrop close it. Ticket text is untrusted: React text only, links only for http(s). */
import { useEffect, useId, useRef, useState } from "react";
import type { MouseEvent } from "react";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { NoData } from "../steps/ActivityViews";
import { TabList, tabId } from "../views/Tabs";
import { BOARD_COLUMNS } from "../ws/taskBoard";
import type { BoardCard, BoardColumn, TaskBoard } from "../ws/taskBoard";
import { DispatchTag, PriorityBadge } from "./BoardViews";
import { columnLabels, safeUrl } from "./format";
import { StatusNoticeLine } from "./StatusConfirm";
import { refusalCaption } from "./statusChange";
import type { StatusNotice } from "./useStatusChange";

type Tab = "context" | "prompt";

const LIGHT_DISMISS_NATIVE = typeof HTMLDialogElement !== "undefined" && "closedBy" in HTMLDialogElement.prototype;

/** Whether a click on the dialog element itself landed outside its box, on the backdrop. */
function onBackdrop(event: MouseEvent<HTMLDialogElement>): boolean {
  if (event.target !== event.currentTarget) return false;
  const box = event.currentTarget.getBoundingClientRect();
  return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
}

const blockerTone = (state: string) => (state === "open" ? "ds-bd-dot-err" : state === "closed" ? "ds-bd-dot-ok" : "ds-bd-dot-idle");

export function TicketModal({
  card,
  board,
  onClose,
  onMove,
  notice = null,
  running = false,
}: {
  card: BoardCard;
  board: TaskBoard;
  onClose: () => void;
  onMove?: (card: BoardCard, to: BoardColumn) => void;
  notice?: StatusNotice | null;
  running?: boolean;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const manual = useRef<HTMLPreElement>(null);
  const titleId = useId();
  const [tab, setTab] = useState<Tab>("context");
  const [copied, setCopied] = useState(false);
  const [fallback, setFallback] = useState<string | null>(null);

  useEffect(() => {
    const dialog = ref.current;
    // The drawer is unmounted, not closed: the page element that opened it gets the focus back.
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (dialog && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
    return () => {
      if (opener && opener.isConnected) opener.focus();
    };
  }, []);

  useEffect(() => {
    const pre = manual.current;
    if (!pre || fallback === null) return;
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(pre);
    selection?.removeAllRanges();
    selection?.addRange(range);
  }, [fallback]);

  const issue = safeUrl(card.url);
  const pr = card.pr ? safeUrl(card.pr.url) : null;
  const branch = card.branch ?? board.spec.branch;
  const labels = columnLabels(t);
  const open = card.blockers.filter((blocker) => blocker.state === "open").length;

  const copy = () => {
    const text = card.prompt;
    setCopied(false);
    setFallback(null);
    const failed = () => setFallback(text);
    try {
      void navigator.clipboard.writeText(text).then(() => setCopied(true), failed);
    } catch {
      failed();
    }
  };

  const tabs: [Tab, string][] = [
    ["context", t("Контекст и Acceptance ({count})", { count: card.criteria.length })],
    ["prompt", t("Промпт")],
  ];

  return (
    <dialog
      ref={ref}
      className="ds-bd-drawer"
      id="board-ticket"
      aria-labelledby={titleId}
      {...({ closedby: "any" } as object)}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (!LIGHT_DISMISS_NATIVE && onBackdrop(event)) onClose();
      }}
    >
      <div className="ds-bd-drawer-head">
        <div className="ds-bd-drawer-titles">
          <span className="ds-bd-eyebrow">
            {card.id} · {board.spec.title || t("нет данных")}
          </span>
          <h2 className="ds-bd-drawer-title" id={titleId}>
            {card.title}
          </h2>
          <div className="ds-bd-tags" id="board-ticket-tags">
            <PriorityBadge card={card} />
            {card.sp !== null && (
              <span className="ds-bd-badge" id="board-sp">
                {card.sp} SP
              </span>
            )}
            <span className="ds-bd-tag">{card.command}</span>
            <DispatchTag card={card} />
            {card.assignee && (
              <span className="ds-bd-tag ds-bd-assignee" id="board-assignee">
                @{card.assignee}
              </span>
            )}
          </div>
        </div>
        <button className="ds-btn ds-btn-sm ds-btn-ghost ds-bd-close" type="button" aria-label={t("Закрыть")} onClick={onClose}>
          <Icon name="x" className="ds-bd-ic" />
        </button>
      </div>

      <div className="ds-bd-meta">
        <span className="ds-bd-meta-refs">
          <code className="ds-bd-branch" id="board-branch">
            {branch ?? t("нет данных")}
          </code>
          {card.pr &&
            (pr ? (
              <a href={pr} target="_blank" rel="noopener noreferrer" id="board-pr">
                PR {card.pr.ref}
              </a>
            ) : (
              <span id="board-pr">PR {card.pr.ref}</span>
            ))}
        </span>
        <span className="ds-bd-meta-actions">
          {onMove && (
            <select
              id="board-status"
              className="ds-select ds-bd-select"
              aria-label={t("Сменить статус")}
              value={card.column}
              disabled={running}
              onChange={(event) => onMove(card, event.target.value as BoardColumn)}
            >
              {BOARD_COLUMNS.map((id) => {
                const move = card.moves.find((item) => item.to === id);
                const refused = move !== undefined && !move.allowed && move.reason !== "same";
                return (
                  <option
                    key={id}
                    value={id}
                    data-allowed={move?.allowed ? "true" : "false"}
                    title={refused ? refusalCaption(t, move.reason, move) : undefined}
                  >
                    {labels[id].name}
                    {refused ? " ✕" : ""}
                  </option>
                );
              })}
            </select>
          )}
          <button className="ds-btn ds-btn-sm ds-btn-primary" type="button" id="board-copy" onClick={copy}>
            <Icon name="terminal" className="ds-bd-ic" /> {copied ? t("Скопировано ✓") : t("Промпт агента")}
          </button>
        </span>
      </div>
      <StatusNoticeLine notice={notice} running={running} id="board-modal-notice" />
      {(copied || fallback !== null) && (
        <p className="ds-bd-notice" role="status" id="board-copy-status">
          {copied ? t("Промпт скопирован") : t("Скопируйте текст вручную")}
        </p>
      )}
      {fallback !== null && (
        <pre className="ds-bd-prompt" ref={manual} id="board-copy-text">
          {fallback}
        </pre>
      )}

      <TabList
        id="board-modal"
        label={t("Карточка тикета")}
        className="ds-pipe ds-bd-drawer-tabs"
        tabClass={(selected) => (selected ? "ds-pipe-tab ds-on" : "ds-pipe-tab")}
        tabs={tabs}
        value={tab}
        sharedPanel="board-modal-panel"
        attrs={(id) => ({ "data-board-tab": id })}
        onChange={(id) => {
          setTab(id as Tab);
          setCopied(false);
          setFallback(null);
        }}
      />
      <div className="ds-bd-drawer-body" role="tabpanel" id="board-modal-panel" aria-labelledby={tabId("board-modal", tab)}>
        {tab === "context" ? (
          <>
            <section className="ds-bd-sec">
              <h3 className="ds-bd-sec-title">{t("Описание")}</h3>
              <p className="ds-bd-what-full">{card.what || t("нет данных")}</p>
            </section>
            {card.blockers.length > 0 && (
              <section className="ds-bd-sec" id="board-blockers" data-open={open > 0 ? "" : undefined}>
                <h3 className="ds-bd-sec-title">
                  <span>{open > 0 ? t("Открытые блокеры") : t("Блокеры")}</span>
                  <span>{open > 0 ? open : card.blockers.length}</span>
                </h3>
                {card.blockers.map((blocker) => (
                  <div className="ds-bd-blocker" key={blocker.id} data-state={blocker.state}>
                    <i className={`ds-bd-dot ${blockerTone(blocker.state)}`} aria-hidden="true" />
                    <b>{blocker.id}</b>
                    <span>— {blocker.why}</span>
                    <span className="ds-bd-blocker-state">{blocker.state === "unknown" ? t("нет данных") : blocker.state}</span>
                  </div>
                ))}
              </section>
            )}
            <section className="ds-bd-sec">
              <h3 className="ds-bd-sec-title">
                <span>{t("Критерии приёмки")}</span>
                <span>{card.criteria.length}</span>
              </h3>
              {card.criteria.length ? (
                <ul className="ds-bd-criteria">
                  {card.criteria.map((criterion, index) => (
                    <li key={index}>
                      <i className="ds-bd-dot ds-bd-dot-idle" aria-hidden="true" />
                      <span>{criterion}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="ds-bd-faint">{t("Критерии не указаны.")}</p>
              )}
            </section>
            <section className="ds-bd-sec">
              <h3 className="ds-bd-sec-title">
                <span>Discovery Context</span>
                <span>{card.files.length}</span>
              </h3>
              {card.files.length ? (
                card.files.map((file) => (
                  <div className="ds-bd-file" key={file.path}>
                    <code>{file.path}</code>
                    <span>{file.why}</span>
                  </div>
                ))
              ) : (
                <p className="ds-bd-faint">{t("Файлы не указаны.")}</p>
              )}
            </section>
          </>
        ) : (
          <pre className="ds-bd-prompt" id="board-prompt">
            {card.prompt}
          </pre>
        )}
      </div>

      <div className="ds-bd-drawer-foot">
        <span>{t("Смена статуса выполняется с подтверждением")}</span>
        {issue ? (
          <a href={issue} target="_blank" rel="noopener noreferrer" id="board-issue">
            {t("Открыть в трекере")} <Icon name="external" className="ds-bd-ic" />
          </a>
        ) : (
          <NoData why={t("У задачи нет ссылки в трекере")} />
        )}
      </div>
    </dialog>
  );
}
