/* Task Board, design v4 R5 (docs/rfc/web-console-v4.md §3): the #913 snapshot laid out as the
   mockup's board. One board per spec; the columns, the card order, the prompt and the allowed moves
   are the server's. Under the title with its facts, one bar island holds the spec select, the spec
   number, the search, the priorities and «Без блокеров»; the head switches «Доска / Список». A card
   moves by drag and drop or by the status select of its drawer, after a confirmation, through the
   server's mutating job. The page never scrolls: only the columns (or the list) scroll inside. The
   frame of the five columns is drawn at once; the mascot jumps over it while a snapshot loads. */
import { useState } from "react";
import { useSearchParams } from "react-router";
import type { FormEvent, ReactNode } from "react";
import { RefreshButton } from "../ds";
import {
  BoardBanner,
  BoardColumns,
  BoardFacts,
  BoardFrame,
  BoardList,
  BoardStatePanel,
  BoardToolbar,
  BoardUpdating,
  specNumber,
} from "../board/BoardViews";
import { NO_FILTERS } from "../board/format";
import { StatusConfirm, StatusNoticeLine } from "../board/StatusConfirm";
import { TicketModal } from "../board/TicketModal";
import type { BoardFilters } from "../board/format";
import { useStatusChange } from "../board/useStatusChange";
import { useBoard, useBoardSpecs } from "../board/useTaskBoard";
import { useI18n } from "../i18n";
import type { Screen } from "../screens/useScreen";
import type { BoardSpecs, TaskBoard as Board } from "../ws/taskBoard";

type View = "board" | "list";

function Head({
  board,
  view,
  onView,
  onRefresh,
  loading = false,
}: {
  board: Board | null;
  view?: View;
  onView?: (view: View) => void;
  onRefresh: () => void;
  loading?: boolean;
}) {
  const { t, section } = useI18n();
  return (
    <div className="ds-page-head">
      <div className="ds-page-title">
        <h1 className="ds-h1">{section("Доска задач")}</h1>
        {board && <BoardFacts board={board} />}
      </div>
      <div className="ds-head-actions">
        {view && onView && (
          <span className="ds-filter ds-bd-view" role="group" aria-label={t("Вид доски")}>
            {(
              [
                ["board", t("Доска")],
                ["list", t("Список")],
              ] as const
            ).map(([id, label]) => (
              <button key={id} type="button" id={`board-view-${id}`} aria-pressed={view === id} onClick={() => onView(id)}>
                {label}
              </button>
            ))}
          </span>
        )}
        <RefreshButton className="ds-btn ds-btn-sm" id="board-refresh" iconClassName="ds-bd-ic" loading={loading} onClick={onRefresh}>
          {" "}{t("Обновить")}
        </RefreshButton>
      </div>
    </div>
  );
}

/** The bar island under the title: the spec select and the spec number, then the filters. */
function Bar({ specs, spec, onChoose, children }: { specs: BoardSpecs; spec: string; onChoose: (spec: string) => void; children?: ReactNode }) {
  const { t } = useI18n();
  const [number, setNumber] = useState("");
  // The number asked with Enter: typing "1066" never opens #1, #10 and #106 on the way.
  const [asked, setAsked] = useState<string | null>(null);
  const wanted = asked === null ? null : specNumber(asked);
  const missing = asked !== null && asked.trim() !== "" && (wanted === null || !specs.specs.some((item) => item.n === wanted));
  const find = (event: FormEvent) => {
    event.preventDefault();
    setAsked(number);
    const n = specNumber(number);
    const found = n === null ? undefined : specs.specs.find((item) => item.n === n);
    if (found && found.id !== spec) onChoose(found.id);
  };
  return (
    <div className="ds-bd-bar" id="board-bar">
      <select
        id="board-spec"
        className="ds-select ds-bd-spec"
        aria-label={t("Выбрать спеку")}
        value={spec}
        onChange={(event) => onChoose(event.target.value)}
      >
        {specs.specs.map((item) => (
          <option
            key={item.id}
            value={item.id}
            title={item.tickets_total === null ? t("нет данных") : t("{count} задач", { count: item.tickets_total })}
          >
            {item.n === null ? item.id : `#${item.n}`} · {item.title}
          </option>
        ))}
      </select>
      <form className="ds-bd-search ds-bd-number" role="search" onSubmit={find}>
        <span className="ds-bd-hash" aria-hidden="true">
          #
        </span>
        <input
          id="board-spec-number"
          type="search"
          inputMode="numeric"
          value={number}
          placeholder={t("Номер спеки")}
          aria-label={t("Найти спеку по номеру")}
          onChange={(event) => {
            setNumber(event.target.value);
            setAsked(null);
          }}
        />
      </form>
      {missing && (
        <span className="ds-bd-missing" id="board-spec-missing" role="status">
          {t("Спека #{n} не найдена", { n: (asked ?? "").trim().replace(/^#/, "") })}
        </span>
      )}
      {children}
    </div>
  );
}

function ScreenRefusal({ screen }: { screen: Screen<unknown> }) {
  const { t } = useI18n();
  if (!screen.error || screen.data) return null;
  return (
    <p className="ds-alert ds-alert-err" role="alert" id="board-refusal" data-code={screen.error.code}>
      {t("Доска не построена")}: {screen.error.message || screen.error.code}
    </p>
  );
}

function SpecBoard({
  specs,
  specsLoading,
  spec,
  onChoose,
  onRefreshSpecs,
}: {
  /** Null while the specs load: the remembered spec's board is read in parallel with them. */
  specs: BoardSpecs | null;
  specsLoading: boolean;
  spec: string;
  onChoose: (spec: string) => void;
  onRefreshSpecs: () => void;
}) {
  const { board: screen, refreshing, updating, refresh, reload } = useBoard(spec);
  const loading = screen.loading || specsLoading;
  const [filters, setFilters] = useState<BoardFilters>(NO_FILTERS);
  // «Открыть задачу» of the session route opens the board on its ticket card (#/board?ticket=…).
  const [params] = useSearchParams();
  const [selected, setSelected] = useState<string | null>(() => params.get("ticket"));
  const board = screen.data;
  const open = board?.tickets.find((card) => card.id === selected) ?? null;
  const refreshAll = () => {
    onRefreshSpecs();
    refresh();
  };
  const change = useStatusChange(spec, reload);
  const [view, setView] = useState<View>("board");
  const unavailable = board?.stale && board.tickets.length === 0;
  const filterable = board !== null && board.tickets.length > 0;
  return (
    <>
      <Head board={board} view={view} onView={setView} onRefresh={refreshAll} loading={loading} />
      {specs && (
        <Bar specs={specs} spec={spec} onChoose={onChoose}>
          {filterable && <BoardToolbar board={board} filters={filters} onChange={setFilters} />}
        </Bar>
      )}
      <ScreenRefusal screen={screen} />
      <StatusNoticeLine notice={change.notice} running={change.running} />
      {refreshing || !board ? (
        <>
          <BoardFrame />
          {screen.loading && <BoardUpdating />}
        </>
      ) : (
        <>
          {board.stale && <BoardBanner stale={board.stale} age={unavailable ? null : board.age_seconds} />}
          {unavailable ? (
            <BoardStatePanel kind="nosnapshot" onRefresh={refreshAll} loading={loading} />
          ) : board.tickets.length === 0 ? (
            <BoardStatePanel kind="empty" onRefresh={refreshAll} loading={loading} />
          ) : (
            <>
              {view === "board" ? (
                <BoardColumns
                  board={board}
                  filters={filters}
                  onOpen={(card) => setSelected(card.id)}
                  onMove={change.request}
                />
              ) : (
                <BoardList board={board} filters={filters} onOpen={(card) => setSelected(card.id)} />
              )}
              {(change.running || updating) && <BoardUpdating />}
            </>
          )}
        </>
      )}
      {board && open && (
        <TicketModal
          key={open.id}
          card={open}
          board={board}
          onClose={() => setSelected(null)}
          onMove={change.request}
          notice={change.notice}
          running={change.running}
        />
      )}
      {board && change.pending && (
        <StatusConfirm
          move={change.pending}
          tracker={board.tracker}
          onClose={change.cancel}
          onConfirm={() => {
            change.confirm();
            setSelected(null);
          }}
        />
      )}
    </>
  );
}

export function TaskBoard() {
  const { specs: screen, spec, choose } = useBoardSpecs();
  const specs = screen.data;
  const refreshSpecs = () => screen.refresh(true);
  return (
    <div className="ds-page ds-fit ds-bd-page" data-section="Доска задач">
      {spec ? (
        <SpecBoard key={spec} specs={specs} specsLoading={screen.loading} spec={spec} onChoose={choose} onRefreshSpecs={refreshSpecs} />
      ) : (
        <>
          <Head board={null} onRefresh={refreshSpecs} loading={screen.loading} />
          <ScreenRefusal screen={screen} />
          {specs?.stale && <BoardBanner stale={specs.stale} age={null} />}
          {!specs ? (
            <>
              <BoardFrame />
              {screen.loading && <BoardUpdating />}
            </>
          ) : (
            <BoardStatePanel kind={specs.stale ? "nosnapshot" : "nospecs"} onRefresh={refreshSpecs} loading={screen.loading} />
          )}
        </>
      )}
    </div>
  );
}
