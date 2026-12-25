/* The blocks of the v4 #board mockup (docs/rfc/web-console-v4.md R5) over the snapshot: the facts
   of the page head, the tracker banner, the filters of the bar island, five columns with counters
   of the visible cards and the cards, or the same cards as a list. While a card is dragged the
   columns show the server's allowed (ds-bd-drop-ok) and refused (ds-bd-drop-no) targets; a refused
   drop gets its reason. Ticket text is untrusted: React text only. */
import { useState } from "react";
// The Harness mascot (docs/rfc/docs-site.md §5.2), shipped as a local file.
import mascot from "../assets/mascot.svg";
import { RefreshButton, Switch } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { NoData } from "../steps/ActivityViews";
import { href } from "../navigation";
import { BOARD_COLUMNS } from "../ws/taskBoard";
import type { BoardCard, BoardColumn, BoardStale, TaskBoard } from "../ws/taskBoard";
import {
  ageText,
  blockerBadges,
  columnLabels,
  firstLine,
  implementationKind,
  implementationLabel,
  priorityLabel,
  trackerReason,
  visible,
} from "./format";
import type { BoardFilters } from "./format";
import { dropClass, moveOf, refusalCaption } from "./statusChange";

/** The quiet facts beside the title: open tickets, open blockers, tickets in an active batch and
    the age of the snapshot. What a count forbids is its tooltip. */
export function BoardFacts({ board }: { board: TaskBoard }) {
  const { t } = useI18n();
  const { kpis } = board;
  return (
    <div className="ds-bd-facts" id="board-kpis">
      <span title={t("из {total} задач", { total: kpis.total })}>
        {t("Открыто")} <b>{kpis.open}</b>
      </span>
      <span title={t("нельзя перенести")}>
        {kpis.with_open_blockers > 0 && <i className="ds-bd-dot ds-bd-dot-err" aria-hidden="true" />}
        {t("Блокеров")} <b>{kpis.with_open_blockers}</b>
      </span>
      <span title={t("нельзя взять в другой batch")}>
        {t("В batch")} <b>{board.ledger === "ok" ? kpis.active_batch : <NoData why={t("Ledger недоступен")} />}</b>
      </span>
      <span className="ds-bd-age">
        {t("Снимок")} <b id="board-age">{ageText(t, board.age_seconds)}</b> {board.stale ? t("трекер недоступен") : t("назад")}
      </span>
    </div>
  );
}

export function BoardBanner({ stale, age }: { stale: BoardStale; age: number | null }) {
  const { t } = useI18n();
  return (
    <div className="ds-alert ds-alert-err ds-bd-banner" id="board-banner" role="alert" data-reason={stale.reason}>
      <Icon name="warning" className="ds-bd-ic" />
      <span>
        <b>{t("Трекер недоступен.")}</b> {trackerReason(t, stale.reason)}
        {stale.message ? `: ${stale.message}` : ""}.{" "}
        {age === null ? t("Снимка доски ещё нет.") : t("Показан снимок {age} назад.", { age: ageText(t, age) })}
      </span>
    </div>
  );
}

const PRIORITIES: readonly [value: string, label: string][] = [
  ["priority::p0", "P0"],
  ["priority::p1", "P1"],
  ["priority::p2", "P2"],
];

const filtered = (filters: BoardFilters) => filters.query !== "" || filters.priority !== "all" || filters.free;

/** The filters of the bar island: the search, the priority segments, the «Без блокеров» switch,
    the count of the shown cards and a reset while a filter is on. */
export function BoardToolbar({
  board,
  filters,
  onChange,
}: {
  board: TaskBoard;
  filters: BoardFilters;
  onChange: (next: BoardFilters) => void;
}) {
  const { t } = useI18n();
  const shown = board.tickets.filter((card) => visible(card, filters)).length;
  return (
    <>
      <label className="ds-bd-search">
        <Icon name="search" className="ds-bd-ic" />
        <input
          id="board-search"
          type="search"
          value={filters.query}
          placeholder={t("Найти задачу…")}
          aria-label={t("Поиск задач")}
          onChange={(event) => onChange({ ...filters, query: event.target.value })}
        />
      </label>
      <span className="ds-filter ds-bd-prio" role="group" aria-label={t("Приоритет")} id="board-priority">
        {[["all", t("Все")] as const, ...PRIORITIES].map(([value, label]) => (
          <button
            key={value}
            type="button"
            data-priority={value}
            aria-pressed={filters.priority === value}
            onClick={() => onChange({ ...filters, priority: value })}
          >
            {label}
          </button>
        ))}
      </span>
      <label className="ds-bd-switch">
        <Switch id="board-free" label={t("Без блокеров")} checked={filters.free} onChange={(free) => onChange({ ...filters, free })} />
        <span aria-hidden="true">{t("Без блокеров")}</span>
      </label>
      <span className="ds-chip ds-bd-shown" id="board-count">
        {t("{shown} из {total}", { shown, total: board.tickets.length })}
      </span>
      {filtered(filters) && (
        <button className="ds-btn ds-btn-sm ds-btn-ghost" type="button" id="board-reset" onClick={() => onChange({ query: "", priority: "all", free: false })}>
          {t("Сбросить")}
        </button>
      )}
    </>
  );
}

/** The priority badge of a card or the drawer: a red dot marks P0. */
export function PriorityBadge({ card }: { card: BoardCard }) {
  const prio = priorityLabel(card);
  if (!prio) return null;
  return (
    <span className="ds-bd-badge ds-bd-prio-badge" data-priority={prio}>
      {prio === "P0" && <i className="ds-bd-dot ds-bd-dot-err" aria-hidden="true" />}
      {prio}
    </span>
  );
}

/** The dispatch of a card's open batch: its role, with a green dot while it works. */
export function DispatchTag({ card }: { card: BoardCard }) {
  const { t } = useI18n();
  if (!card.dispatch) return null;
  return (
    <span
      className="ds-bd-tag ds-bd-dispatch"
      title={t("batch {batch} · {state}", { batch: card.batch ?? "—", state: card.dispatch_state ?? t("нет данных") })}
    >
      <i className={`ds-bd-dot ${card.dispatch_state === "working" ? "ds-bd-dot-ok" : "ds-bd-dot-idle"}`} aria-hidden="true" />
      {card.dispatch}
    </span>
  );
}

function Card({
  card,
  onOpen,
  onDrag,
}: {
  card: BoardCard;
  onOpen?: (card: BoardCard) => void;
  onDrag?: (card: BoardCard | null) => void;
}) {
  const { t } = useI18n();
  const what = firstLine(card.what);
  const draggable = onDrag !== undefined;
  const kind = implementationKind(card);
  const badges = blockerBadges(card);
  const [dragging, setDragging] = useState(false);
  return (
    <article
      className="ds-bd-card"
      data-dragging={dragging ? "" : undefined}
      tabIndex={0}
      draggable={draggable}
      data-board-ticket={card.id}
      aria-label={`${card.id} ${card.title}`}
      onDragStart={(event) => {
        if (!draggable) return;
        event.dataTransfer?.setData("text/plain", card.id);
        if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
        setDragging(true);
        onDrag?.(card);
      }}
      onDragEnd={() => {
        setDragging(false);
        onDrag?.(null);
      }}
      onClick={() => onOpen?.(card)}
      onKeyDown={(event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        onOpen?.(card);
      }}
    >
      <div className="ds-bd-card-top">
        <span className="ds-bd-id">{card.id}</span>
        <span className="ds-bd-badges">
          <PriorityBadge card={card} />
          {card.sp !== null && (
            <span className="ds-bd-badge" title={t("Story points")}>
              {card.sp} SP
            </span>
          )}
        </span>
      </div>
      <h3 className="ds-bd-card-title">{card.title}</h3>
      <p className="ds-bd-what">{what || t("нет данных")}</p>
      <div className="ds-bd-tags">
        <span className="ds-bd-tag" data-kind={kind} title={`${card.command} · ${implementationLabel(t, kind)}`}>
          {kind}
        </span>
        <DispatchTag card={card} />
        {card.assignee && (
          <span className="ds-bd-tag ds-bd-assignee" data-assignee={card.assignee}>
            @{card.assignee}
          </span>
        )}
        {!card.closed && card.open_blockers > 0 && (
          <span className="ds-bd-tag ds-bd-blocked" title={t("блокеров: {count}", { count: card.open_blockers })}>
            <i className="ds-bd-dot ds-bd-dot-err" aria-hidden="true" />
            {t("блокер {ids}", { ids: [...badges.ids, ...(badges.more > 0 ? [`+${badges.more}`] : [])].join(", ") })}
          </span>
        )}
      </div>
      <div className="ds-bd-card-foot">
        <span>{t("{count} крит.", { count: card.criteria.length })}</span>
        <span className="ds-bd-open" aria-hidden="true">
          {t("Открыть →")}
        </span>
      </div>
    </article>
  );
}

function ColumnHead({ id, count }: { id: BoardColumn; count: string | number }) {
  const { t } = useI18n();
  const labels = columnLabels(t);
  return (
    <header className="ds-bd-col-head">
      <div className="ds-bd-col-title">
        <b className="ds-bd-col-name">{labels[id].name}</b>
        <small className="ds-bd-col-hint">{labels[id].hint}</small>
      </div>
      <span className="ds-chip ds-bd-count">{count}</span>
    </header>
  );
}

export function BoardColumns({
  board,
  filters,
  onOpen,
  onMove,
}: {
  board: TaskBoard;
  filters: BoardFilters;
  onOpen?: (card: BoardCard) => void;
  onMove?: (card: BoardCard, to: BoardColumn) => void;
}) {
  const { t } = useI18n();
  const labels = columnLabels(t);
  const shown = board.tickets.filter((card) => visible(card, filters));
  const [dragged, setDragged] = useState<BoardCard | null>(null);
  return (
    <>
      {/* Where the columns scroll sideways (narrow screens), an index of them with their counters
          brings one into view; the page itself never scrolls sideways. */}
      <div className="ds-bd-jump" role="navigation" aria-label={t("Колонки доски")}>
        {BOARD_COLUMNS.map((id) => (
          <button
            key={id}
            type="button"
            onClick={() =>
              document.querySelector<HTMLElement>(`[data-board-col="${id}"]`)?.scrollIntoView({ block: "nearest", inline: "start" })
            }
          >
            {labels[id].name}
            <span className="ds-bd-jump-n">{shown.filter((card) => card.column === id).length}</span>
          </button>
        ))}
      </div>
      <div className="ds-bd-cols" id="board-columns">
        {BOARD_COLUMNS.map((id) => {
          const items = shown.filter((card) => card.column === id);
          const target = dragged ? dropClass(dragged, id) : "";
          const move = dragged && target === "ds-bd-drop-no" ? moveOf(dragged, id) : undefined;
          return (
            <section
              className={target ? `ds-bd-col ${target}` : "ds-bd-col"}
              data-board-col={id}
              data-reason={move ? refusalCaption(t, move.reason, move) : undefined}
              key={id}
              onDragOver={(event) => {
                if (dragged) event.preventDefault();
              }}
              onDrop={(event) => {
                event.preventDefault();
                const card = dragged;
                setDragged(null);
                if (card) onMove?.(card, id);
              }}
            >
              <ColumnHead id={id} count={items.length} />
              <div className="ds-bd-cards" data-scroll="">
                {items.length ? (
                  items.map((card) => <Card key={card.id} card={card} onOpen={onOpen} onDrag={onMove ? setDragged : undefined} />)
                ) : (
                  <div className="ds-bd-empty">{t("пусто")}</div>
                )}
              </div>
            </section>
          );
        })}
      </div>
    </>
  );
}

/** The same cards as one table: status, priority and story points, type and role, blockers. */
export function BoardList({
  board,
  filters,
  onOpen,
}: {
  board: TaskBoard;
  filters: BoardFilters;
  onOpen: (card: BoardCard) => void;
}) {
  const { t } = useI18n();
  const labels = columnLabels(t);
  const shown = board.tickets.filter((card) => visible(card, filters));
  return (
    <section className="ds-panel ds-bd-list" id="board-list" aria-label={t("Список задач")}>
      <div className="ds-panel-body" data-scroll="">
        {/* On a phone the panel body grows with the page; the table then scrolls sideways in its own wrapper. */}
        <div className="ds-table-wrap">
          <table className="ds-table ds-bd-table">
            <thead>
              <tr>
                <th scope="col">ID</th>
                <th scope="col">{t("Задача")}</th>
                <th scope="col">{t("Статус")}</th>
                <th scope="col">{t("Приоритет / SP")}</th>
                <th scope="col">{t("Тип / Роль")}</th>
                <th scope="col">{t("Блокеры")}</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((card) => {
                const kind = implementationKind(card);
                const prio = priorityLabel(card);
                const badges = blockerBadges(card);
                return (
                  <tr key={card.id} data-board-row={card.id} onClick={() => onOpen(card)}>
                    <td className="ds-bd-id">
                      <button
                        type="button"
                        className="ds-bd-row-open"
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpen(card);
                        }}
                      >
                        {card.id}
                      </button>
                    </td>
                    <td className="ds-table-wrapcell">
                      <b>{card.title}</b>
                      <div className="ds-bd-row-what">{firstLine(card.what) || t("нет данных")}</div>
                    </td>
                    <td>
                      <span className="ds-chip">{labels[card.column].name}</span>
                    </td>
                    <td className="ds-bd-mono">
                      {prio === "P0" && <i className="ds-bd-dot ds-bd-dot-err" aria-hidden="true" />} {prio || "—"} ·{" "}
                      {card.sp === null ? "—" : `${card.sp} SP`}
                    </td>
                    <td>
                      <span className="ds-bd-tag" data-kind={kind} title={card.command}>
                        {kind}
                      </span>{" "}
                      <DispatchTag card={card} />
                    </td>
                    <td>
                      {!card.closed && card.open_blockers > 0 ? (
                        <span className="ds-bd-tag ds-bd-blocked">
                          <i className="ds-bd-dot ds-bd-dot-err" aria-hidden="true" />
                          {[...badges.ids, ...(badges.more > 0 ? [`+${badges.more}`] : [])].join(", ")}
                        </span>
                      ) : (
                        <span className="ds-bd-faint">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {shown.length === 0 && <p className="ds-empty">{t("Нет задач под фильтром")}</p>}
      </div>
    </section>
  );
}

/** The five columns without cards: the board's frame drawn at once, before its snapshot. */
export function BoardFrame() {
  return (
    <div className="ds-bd-cols" id="board-columns" data-board-frame="">
      {BOARD_COLUMNS.map((id) => (
        <section className="ds-bd-col" data-board-col={id} key={id}>
          <ColumnHead id={id} count="—" />
          <div className="ds-bd-cards" />
        </section>
      ))}
    </div>
  );
}

export type BoardStateKind = "nospecs" | "empty" | "nosnapshot";

export function BoardStatePanel({ kind, onRefresh, loading = false }: { kind: BoardStateKind; onRefresh: () => void; loading?: boolean }) {
  const { t, section } = useI18n();
  const [title, text] =
    kind === "nospecs"
      ? [t("Спек пока нет"), t("Спека появляется после /to-spec и /to-tickets. Доска покажет её после обновления.")]
      : kind === "nosnapshot"
        ? [t("Снимка доски ещё нет"), t("Доска появится, когда трекер снова ответит.")]
        : [t("На доске нет задач"), t("В выбранной спеке пока нет тикетов. Разбейте спеку через /to-tickets.")];
  return (
    <section className="ds-panel ds-bd-state" data-board-state={kind}>
      <span className="ds-bd-state-icon" aria-hidden="true">
        <Icon name="board" className="ds-bd-ic" />
      </span>
      <h2 className="ds-bd-state-title">{title}</h2>
      <p className="ds-bd-state-text">{text}</p>
      <div className="ds-head-actions">
        <RefreshButton className="ds-btn ds-btn-primary" iconClassName="ds-bd-ic" loading={loading} onClick={onRefresh}>
          {" "}{t("Обновить")}
        </RefreshButton>
        <a className="ds-btn" href={href("help")}>
          <Icon name="help" className="ds-bd-ic" /> {section("Help")}
        </a>
      </div>
    </section>
  );
}

/** Over the board while its snapshot is read (the first read, a refresh or a status change): the
    frame stays readable under it, it never takes the focus, and reduced motion stops the hop.
    There is no card and no floor shadow: the mascot hops over a soft scrim. */
export function BoardUpdating() {
  const { t } = useI18n();
  return (
    <div className="ds-bd-updating" id="board-updating" role="status" aria-live="polite">
      <span className="ds-bd-updating-body">
        <span className="ds-bd-mascot-stage" aria-hidden="true">
          <img className="ds-bd-mascot" src={mascot} alt="" width={32} height={43} />
        </span>
        {t("Идёт обновление…")}
      </span>
    </div>
  );
}

/** The spec number typed into the spec row, without its `#`; null for anything else. */
export const specNumber = (text: string): number | null => {
  const match = /^#?\s*(\d+)$/.exec(text.trim());
  return match ? Number(match[1]) : null;
};
