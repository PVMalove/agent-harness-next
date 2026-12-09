/* «Контур срабатываний и RCA» of the FMEA screen (v4 R9): the recovery contract of ADR 0041 and
   ADR 0046 as a scheme, the trigger feed of the project's FMEA journal (a row with a catalog
   failure mode opens its card) and the coverage of the harness areas by the catalog. A CLI error
   without FMEA is its own stopped row (ADR 0046); an empty or absent journal is said so, never
   filled. */
import { useI18n } from "../i18n";
import type { FmeaSnapshot, FmeaTrigger } from "../ws/fmea";
import { Pill } from "./bits";
import { COVERAGE, OUTCOME_LABEL, OUTCOME_TONE, coverageFacts } from "./model";

function Scheme({ entries, budget }: { entries: number; budget: number }) {
  const { t } = useI18n();
  return (
    <div className="ds-fm-loop">
      <svg className="ds-fm-loop-svg" viewBox="0 0 1240 282" role="img" aria-label={t("Схема обработки ошибок FMEA и фазы RCA")}>
        <defs>
          <marker id="ds-fm-arrow-ok" viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6.5" markerHeight="6.5" orient="auto">
            <path d="M0 0.7 7 3.5 0 6.3z" className="ds-fm-arrow-ok" />
          </marker>
          <marker id="ds-fm-arrow-warn" viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6.5" markerHeight="6.5" orient="auto">
            <path d="M0 0.7 7 3.5 0 6.3z" className="ds-fm-arrow-warn" />
          </marker>
        </defs>
        <rect className="ds-fm-lane" x="268" y="34" width="778" height="96" rx="14" />
        <text className="ds-fm-lane-label" x="1032" y="48" textAnchor="end" fontSize={9.5}>
          {t("01 · Автовосстановление по каталогу (без участия человека)")}
        </text>
        <rect className="ds-fm-lane" x="268" y="156" width="960" height="114" rx="14" />
        <text className="ds-fm-lane-label" x="282" y="172" fontSize={9.5}>
          {t("02 · Остановка, фаза RCA и пополнение каталога (ADR 0046)")}
        </text>

        <path className="ds-fm-edge ds-fm-edge-ok" d="M 218 122 L 240 122 Q 248 122 248 114 L 248 96 Q 248 88 256 88 L 284 88" markerEnd="url(#ds-fm-arrow-ok)" />
        <path className="ds-fm-edge ds-fm-edge-warn" d="M 218 162 L 240 162 Q 248 162 248 170 L 248 214 Q 248 222 256 222 L 548 222" markerEnd="url(#ds-fm-arrow-warn)" />
        <path className="ds-fm-edge ds-fm-edge-ok" d="M 500 88 L 548 88" markerEnd="url(#ds-fm-arrow-ok)" />
        <path className="ds-fm-edge-live" d="M 500 88 L 548 88" />
        <path className="ds-fm-edge ds-fm-edge-ok" d="M 780 88 L 826 88" markerEnd="url(#ds-fm-arrow-ok)" />
        <path className="ds-fm-edge-live" d="M 780 88 L 826 88" />
        <path className="ds-fm-edge ds-fm-edge-warn" d="M 664 122 L 664 186" markerEnd="url(#ds-fm-arrow-warn)" />
        <path className="ds-fm-edge ds-fm-edge-warn" d="M 780 222 L 826 222" markerEnd="url(#ds-fm-arrow-warn)" />
        <path className="ds-fm-edge ds-fm-edge-ok" d="M 1030 222 L 1062 222" markerEnd="url(#ds-fm-arrow-ok)" />
        <path className="ds-fm-edge ds-fm-edge-ok" d="M 1140 188 L 1140 24 Q 1140 14 1130 14 L 402 14 Q 392 14 392 24 L 392 52" markerEnd="url(#ds-fm-arrow-ok)" />

        <g className="ds-fm-tag">
          <rect x="316" y="211" width="166" height="22" rx="11" />
          <text x="399" y="225.5" textAnchor="middle" fontSize={10.5}>{t("без FMEA: · legacy")}</text>
        </g>
        <g className="ds-fm-tag">
          <rect x="676" y="138" width="116" height="20" rx="10" />
          <text x="734" y="151.5" textAnchor="middle" fontSize={10.5}>{t("{count}-е появление", { count: budget + 1 })}</text>
        </g>
        <g className="ds-fm-tag">
          <rect x="756" y="4" width="292" height="20" rx="10" />
          <text x="902" y="17.5" textAnchor="middle" fontSize={10.5}>{t("← после фикса бага запись в catalog.toml")}</text>
        </g>

        <Node x={14} y={102} w={204} h={82} tone="idle" title={t("Ошибка харнесса")} sub={t("HarnessError или блок хука")} meta={t("проверка поля FMEA: <guid>")} />
        <Node x={286} y={56} w={214} h={64} tone="ok" title={t("Найдена запись FMEA")} sub={t("FMEA: <guid> · {count} режимов", { count: entries })} meta={t("готовый recovery → remedy")} />
        <Node x={550} y={56} w={230} h={64} tone="ok" title={t("Автоповтор (1–{count} попытки)", { count: budget })} sub={t("применить remedy и повторить")} meta={t("бюджет: не более {count} попыток", { count: budget })} />
        <Node x={828} y={56} w={202} h={64} tone="ok" title={t("Работа продолжена")} sub={t("человек не прерывается")} meta={t("шаг завершён штатно")} />
        <Node x={550} y={188} w={230} h={68} tone="err" title={t("Остановка и фаза RCA")} sub={t("дерево причин · diagnosing-bugs")} meta={t("ветка и статус тикета не трогаются")} />
        <Node x={828} y={188} w={202} h={68} tone="warn" title={t("Черновик + баг-тикет")} sub="type::bug · rca::done" meta={t("агент берёт следующий тикет")} />
        <Node x={1064} y={188} w={152} h={68} tone="ok" title={t("Новая запись")} sub={t("catalog.toml + тест")} meta="pytest -m fmea" />
      </svg>
    </div>
  );
}

function Node({ x, y, w, h, tone, title, sub, meta }: { x: number; y: number; w: number; h: number; tone: "ok" | "warn" | "err" | "idle"; title: string; sub: string; meta: string }) {
  // The text rows of the mockup's three box heights: dot, subtitle and caption offsets.
  const [dot, sub_, caption] = h > 70 ? [22, 47, 67] : h > 66 ? [21, 44, 58] : [20, 43, 56];
  return (
    <g>
      <rect className={`ds-fm-box ds-fm-box-${tone}`} x={x} y={y} width={w} height={h} rx={h > 66 ? 13 : 12} />
      <circle className={`ds-fm-node-dot ds-fm-node-dot-${tone}`} cx={x + 16} cy={y + dot} r={4} />
      <text className="ds-fm-node-title" x={x + 28} y={y + dot + 4} fontSize={13.5}>{title}</text>
      <text className="ds-fm-node-sub" x={x + 16} y={y + sub_} fontSize={11}>{sub}</text>
      <text className="ds-fm-node-meta" x={x + 16} y={y + caption} fontSize={9.5}>{meta}</text>
    </g>
  );
}

const clock = (at: string) => {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return at;
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(date.getDate())}.${pad(date.getMonth() + 1)} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

function Trigger({ trigger, known, onOpen }: { trigger: FmeaTrigger; known: boolean; onOpen: (id: string) => void }) {
  const { t } = useI18n();
  const id = trigger.fmea_id;
  const name = id === null ? t("Ошибка без FMEA") : (trigger.title ?? id.slice(0, 8));
  const attempt =
    id === null
      ? t("без FMEA: → RCA")
      : trigger.attempt > trigger.budget
        ? t("{count}-е появление", { count: trigger.attempt })
        : t("Попытка {attempt}/{budget}", { attempt: trigger.attempt, budget: trigger.budget });
  const where = trigger.dispatch ?? trigger.batch;
  const detail = [trigger.source, trigger.origin, trigger.reason_code ?? trigger.code, clock(trigger.at)].filter(Boolean).join(" · ");
  return (
    <button
      type="button"
      className="ds-fm-event"
      data-trigger={id === null ? "no-fmea" : (trigger.title ?? id)}
      data-outcome={trigger.outcome}
      disabled={id === null || !known}
      title={id === null ? t("Ошибка без FMEA: остановка и фаза RCA (ADR 0046)") : known ? t("Открыть карточку отказа") : t("Режима нет в каталоге")}
      onClick={() => id !== null && onOpen(id)}
    >
      <span className="ds-fm-event-main">
        <span>
          <b>{name}</b>
          <span className="ds-fm-event-meta">
            {where ? ` · ${where}` : ""} · {attempt}
          </span>
        </span>
        <small title={detail}>{detail}</small>
      </span>
      <Pill tone={OUTCOME_TONE[trigger.outcome]} strong>
        {t(OUTCOME_LABEL[trigger.outcome])}
      </Pill>
    </button>
  );
}

export function LoopTab({ snapshot, onOpen }: { snapshot: FmeaSnapshot; onOpen: (id: string) => void }) {
  const { t, plural } = useI18n();
  const { triggers, journal, budget, integrity } = snapshot;
  const known = new Set(snapshot.entries.map((entry) => entry.id));
  const noRecovery = snapshot.hooks.filter((hook) => hook.fmea_id === null).length;
  const hookModes = snapshot.hooks.length - noRecovery;
  const stops = triggers.filter((trigger) => trigger.fmea_id === null).length;
  return (
    <>
      <section className="ds-panel ds-fm-island ds-fm-loop-panel" id="fmea-loop" aria-labelledby="fmea-loop-title">
        <div className="ds-fm-head ds-fm-head-nowrap">
          <div className="ds-fm-head-main">
            <h2 className="ds-fm-title" id="fmea-loop-title">{t("Контракт восстановления (ADR 0041 · 0046)")}</h2>
            <Pill tone="ok">{t("FMEA → автоповтор (до {count})", { count: budget })}</Pill>
            <Pill tone="err">{t("{count}-й сбой / legacy → остановка + RCA", { count: budget + 1 })}</Pill>
          </div>
          <span className="ds-fm-meta">{t("ошибка среды → только черновик")}</span>
        </div>
        <Scheme entries={snapshot.entries.length} budget={budget} />
      </section>

      <div className="ds-fm-split ds-fm-split-even ds-fm-grow">
        <section className="ds-panel ds-fm-island ds-fm-compact" id="fmea-triggers" aria-labelledby="fmea-triggers-title">
          <div className="ds-fm-head">
            <div className="ds-fm-head-main">
              <h2 className="ds-fm-title" id="fmea-triggers-title">{t("Срабатывания FMEA")}</h2>
              <Pill tone={journal.state === "present" ? "ok" : "idle"} id="fmea-journal">
                {journal.state === "present"
                  ? t("журнал · {lines}", { lines: plural(journal.lines, ["строка", "строки", "строк"], ["line", "lines"]) })
                  : t("журнал не создан")}
              </Pill>
            </div>
            <span className="ds-fm-meta">{triggers.length ? t("новые сверху · до 50") : ""}</span>
          </div>
          {triggers.length === 0 ? (
            <div className="ds-fm-alert" id="fmea-triggers-empty" role="status">
              <b>{journal.state === "absent" ? t("Журнал срабатываний FMEA ещё не создан") : t("В журнале нет срабатываний FMEA")}</b>
              <span>
                {journal.state === "absent"
                  ? t("Файл {path} появится после первой ошибки с FMEA в хуке или CLI; запись идёт только при существующем .harness/.sandboxes.", { path: journal.path })
                  : t("Файл {path} есть, но в нём нет ни одного срабатывания с FMEA.", { path: journal.path })}
              </span>
            </div>
          ) : (
            <div className="ds-fm-events" id="fmea-trigger-list" data-scroll="list" role="region" tabIndex={0} aria-label={t("Срабатывания FMEA")}>
              {triggers.map((trigger, index) => (
                <Trigger key={`${trigger.at}-${index}`} trigger={trigger} known={trigger.fmea_id !== null && known.has(trigger.fmea_id)} onOpen={onOpen} />
              ))}
            </div>
          )}
        </section>

        <section className="ds-panel ds-fm-island ds-fm-compact" id="fmea-coverage" aria-labelledby="fmea-coverage-title">
          <div className="ds-fm-head">
            <h2 className="ds-fm-title" id="fmea-coverage-title">{t("Покрытие областей харнесса")}</h2>
            <span className="ds-fm-meta">
              {integrity.tests.checked ? `${integrity.tests.found} / ${integrity.tests.total}` : "—"} · {t("границы ADR 0041")}
            </span>
          </div>
          <div className="ds-fm-cov">
            {COVERAGE.map((area) => {
              const facts = coverageFacts(snapshot, area.domains);
              const tests = facts.tests === null ? t("тесты не поставлены") : t("тесты {found}/{total}", { found: facts.tests, total: facts.entries });
              const note =
                area.id === "hooks"
                  ? `${tests} · ${t("{modes} кодов хуков с FMEA, {none} без сценария", { modes: hookModes, none: noRecovery })}`
                  : `${tests} · ${t("срабатываний в ленте: {count}", { count: facts.triggers })}`;
              return (
                <div className="ds-fm-cov-card" key={area.id} data-area={area.id}>
                  <div className="ds-fm-cov-top">
                    <b>{t(area.title)}</b>
                    <Pill tone={facts.tone}>{plural(facts.entries, ["запись", "записи", "записей"], ["entry", "entries"])}</Pill>
                  </div>
                  <small>{note}</small>
                </div>
              );
            })}
            <div className="ds-fm-cov-card" data-area="outside">
              <div className="ds-fm-cov-top">
                <b>{t("Ошибки без FMEA")}</b>
                <Pill tone="warn">{t("вне каталога")}</Pill>
              </div>
              <small>{t("ADR 0046: остановка сразу и фаза RCA · остановок в ленте: {count}", { count: stops })}</small>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
