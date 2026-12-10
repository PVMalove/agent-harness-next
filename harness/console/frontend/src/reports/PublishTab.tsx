/* «Публикация и Release Gate» (v4 R8) over the read-only publish view of reports.snapshot
   (kernel/publish_view.py): the candidates — the batches with a review report — and the other
   batches of the ledger, the chosen batch's evidence row and PR receipt; on the right its Release
   candidate with the tree, QA and Review facts, the preflight rows, the reasons the gate refuses and
   the human decision. The console never creates a PR and never merges: the live ledger decisions
   keep their own confirmation inside a `ds-legacy-island`. A batch without a review report has no
   candidate: its gate is not computed and the screen says so. */
import { DecisionPanel } from "../decisions/DecisionPanel";
import { Panel } from "../ds";
import { useI18n } from "../i18n";
import { useCopy } from "../project/bits";
import type { BatchSummary, PublishEntry, ReportsSnapshot } from "../ws/ledger";
import { batchStatus, batchTimingText, statusWords } from "./format";
import { passes, preflightRows, short } from "./preflight";
import { CELL_TONE, CELL_WORD, DOT_OF, Dot, EVIDENCE_COLUMNS, Pill, VERDICT_TONE, tree } from "./ReportViews";
import { checklistText, otherBatches, prNumber, roleLabel } from "./view";
import type { DotTone } from "./view";

/** The verdict pill of a batch: the gate's verdict for a candidate; a batch without one shows its
    PR, or that it has no candidate yet. */
function batchVerdict(batch: BatchSummary, t: (text: string, values?: Record<string, string | number>) => string, language: "ru" | "en"): [string, DotTone] {
  if (batch.pr_state === "found") return [t("Архив · PR {number}", { number: prNumber(batch.pr_url) }), "ok"];
  if (batch.state === "active") return [t("Нет кандидата"), "idle"];
  return [statusWords(batchStatus(batch), language), "idle"];
}

function CandidateList({
  ledger,
  selected,
  onSelect,
}: {
  ledger: ReportsSnapshot;
  selected: string | null;
  onSelect: (batchId: string) => void;
}) {
  const { t, state, language } = useI18n();
  const others = otherBatches(ledger);
  return (
    <div className="ds-rp-scroll ds-rp-cands" data-scroll="list" role="region" tabIndex={0} aria-label={t("Кандидаты")}>
      {ledger.publish.length + others.length === 0 && <p className="ds-rp-empty">{t("Batch для публикации нет")}</p>}
      {ledger.publish.length > 0 && <p className="ds-rp-group">{t("Активный Release Gate (publish[])")}</p>}
      {ledger.publish.map((entry) => {
        const rows = preflightRows(entry);
        return (
          <button key={entry.batch_id} type="button" className="ds-rp-cand" data-batch={entry.batch_id} aria-pressed={entry.batch_id === selected} onClick={() => onSelect(entry.batch_id)}>
            <span className="ds-rp-cand-top">
              <span className="ds-rp-cand-id">
                <b>{entry.ticket || entry.batch_id}</b>
                <span className="ds-rp-sha">{entry.candidate ? short(entry.candidate) : t("нет SHA")}</span>
              </span>
              <Pill tone={DOT_OF[VERDICT_TONE[entry.verdict]]!} strong>
                {state(entry.verdict)}
              </Pill>
            </span>
            <span className="ds-rp-cand-sub">
              <span className="ds-rp-mono ds-rp-muted">{entry.branch || "—"}</span>
              <span className="ds-rp-mono ds-rp-faint">{`preflight ${rows.filter(passes).length}/${rows.length}`}</span>
            </span>
          </button>
        );
      })}
      {others.length > 0 && <p className="ds-rp-group">{t("Остальные batch из ledger (batches[])")}</p>}
      {others.map((batch) => {
        const [word, tone] = batchVerdict(batch, t, language);
        const working = ledger.stages.find((stage) => stage.batch_id === batch.batch_id && stage.state === "working");
        return (
          <button key={batch.batch_id} type="button" className="ds-rp-cand" data-batch={batch.batch_id} aria-pressed={batch.batch_id === selected} onClick={() => onSelect(batch.batch_id)}>
            <span className="ds-rp-cand-top">
              <span className="ds-rp-cand-id">
                <b>{batch.ticket || batch.batch_id}</b>
                <span className="ds-rp-sha">{batch.pr_state === "found" ? `PR ${prNumber(batch.pr_url)}` : working ? t("в работе") : "—"}</span>
              </span>
              <Pill tone={tone} strong>
                {word}
              </Pill>
            </span>
            <span className="ds-rp-cand-sub">
              <span className="ds-rp-mono ds-rp-muted">{batch.branch || "—"}</span>
              <span className="ds-rp-mono ds-rp-faint">
                {batch.pr_state === "found" ? `${statusWords(batchStatus(batch), language)} · ${batchTimingText(batch, language)}` : t("нет review-отчёта")}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** The chosen batch's row of the evidence matrix and its PR receipt, under the candidate list. */
function CandidateFacts({ ledger, batch, entry }: { ledger: ReportsSnapshot; batch: BatchSummary | null; entry: PublishEntry | null }) {
  const { t, state } = useI18n();
  const batchId = entry?.batch_id ?? batch?.batch_id ?? "";
  const ticket = entry?.ticket || batch?.ticket || batchId;
  const row = ledger.evidence.find((item) => item.batch_id === batchId) ?? null;
  const present = row ? (["developer", "review", "qa", "qa_run"] as const).filter((field) => row[field] === "present").length : 0;
  const prUrl = entry?.pr_url ?? batch?.pr_url ?? "";
  const prState = entry?.pr_state ?? batch?.pr_state ?? "";
  const target = entry ? (entry.integration_ref ?? (entry.target ? short(entry.target) : null)) : null;
  return (
    <>
      <section className="ds-rp-section" id="publish-evidence" aria-labelledby="publish-evidence-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-evidence-title">
            {t("Evidence кандидата · {ticket}", { ticket })}
          </h3>
          <span className="ds-rp-mono ds-rp-faint">{row ? t("{count} / 4 базовых", { count: present }) : t("нет данных")}</span>
        </div>
        {row && (
          <div className="ds-rp-ev-grid">
            {EVIDENCE_COLUMNS.map(([field, label]) => (
              <span className="ds-rp-ev-cell" key={field} data-cell={row[field]}>
                <b>{label}</b>
                <span className="ds-rp-cell">
                  <Dot tone={CELL_TONE[row[field]]} />
                  {t(CELL_WORD[row[field]])}
                </span>
              </span>
            ))}
          </div>
        )}
      </section>
      <section className="ds-rp-section" id="publish-pr" aria-labelledby="publish-pr-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-pr-title">
            {t("PR / MR receipt · {ticket}", { ticket })}
          </h3>
          <Pill tone={prState === "found" ? "ok" : "idle"}>{state(prUrl ? prState || "found" : "missing")}</Pill>
        </div>
        <dl className="ds-rp-kv">
          <div>
            <dt>Base / Target</dt>
            <dd>{target ?? t("нет данных")}</dd>
          </div>
          <div>
            <dt>{t("PR ссылка")}</dt>
            <dd title={prUrl || undefined}>{prUrl ? `pull/${prNumber(prUrl).slice(1)}` : "—"}</dd>
          </div>
        </dl>
        <p className="ds-rp-faint">{t("Черновик PR, provider и repo консоль не формирует — создание PR и merge остаются человеку.")}</p>
      </section>
    </>
  );
}

function Decision({
  title,
  blocked,
  note,
  copy,
  onReports,
  onTimeline,
}: {
  title: string;
  blocked: boolean;
  note: string;
  copy: string | null;
  onReports: () => void;
  onTimeline: () => void;
}) {
  const { t } = useI18n();
  const [copied, onCopy] = useCopy();
  return (
    <div className="ds-rp-decision-row">
      <section className="ds-rp-decision" id="publish-decision" data-state={blocked ? "blocked" : "ready"} aria-label={t("Решение человека")}>
        <div className="ds-rp-section-head">
          <b className="ds-rp-decision-title">
            <Dot tone={blocked ? "err" : "ok"} />
            {title}
          </b>
          <span className="ds-rp-mono ds-rp-faint">{t("read-only · merge человеком")}</span>
        </div>
        <p className="ds-rp-muted">{note}</p>
        <div className="ds-rp-actions">
          {copy !== null && (
            <button type="button" id="publish-copy-checklist" className="ds-btn ds-btn-sm" onClick={() => void onCopy(copy)}>
              {copied && copied === copy ? t("✓ Скопировано") : t("Копировать чеклист")}
            </button>
          )}
          <button type="button" className="ds-btn ds-btn-sm" id="publish-to-reports" onClick={onReports}>
            {t("Отчёты →")}
          </button>
          <button type="button" className="ds-btn ds-btn-sm" id="publish-to-timeline" onClick={onTimeline}>
            {t("Хронология →")}
          </button>
        </div>
      </section>
      <div className="ds-rp-live ds-legacy-island" id="publish-decisions">
        <DecisionPanel kinds={["report-decision", "attention"]} hideWhenEmpty />
      </div>
    </div>
  );
}

function EntryDetail({ entry, onReports, onTimeline }: { entry: PublishEntry; onReports: () => void; onTimeline: () => void }) {
  const { t, state } = useI18n();
  const rows = preflightRows(entry, state);
  const passed = rows.filter(passes).length;
  const blocked = rows.some((row) => !passes(row));
  const reasons = [
    ...entry.refusals,
    ...rows.filter((row) => !passes(row)).map((row) => `${row.label}: ${state(row.status)}${row.detail && row.detail !== "—" ? ` · ${row.detail}` : ""}`),
  ];
  const published = entry.pr_state === "found" && entry.pr_url !== "";
  return (
    <>
      <dl className="ds-rp-kv ds-rp-kv-4" id="publish-gate">
        <div>
          <dt>{t("Дерево (tree)")}</dt>
          <dd>{t(tree(entry.head_matches)[0])}</dd>
        </div>
        <div>
          <dt>QA</dt>
          <dd>{entry.qa ? state(entry.qa.outcome) : "—"}</dd>
        </div>
        <div>
          <dt>Review</dt>
          <dd>{entry.review ? state(entry.review.outcome) : "—"}</dd>
        </div>
        <div>
          <dt>Merge</dt>
          <dd>{t("только человек")}</dd>
        </div>
      </dl>
      <section className="ds-rp-block" id="publish-preflight" aria-labelledby="publish-preflight-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-preflight-title">
            {`Preflight · ${t("{passed} / {total} пройдено", { passed, total: rows.length })}`}
          </h3>
          <span className="ds-rp-mono ds-rp-faint">candidate ↔ target SHA</span>
        </div>
        <div className="ds-rp-checks">
          {rows.map((row) => (
            <div className="ds-rp-pf" key={row.label} data-check={row.label}>
              <b>{row.label}</b>
              <small title={row.detail}>{row.detail}</small>
              <Pill tone={DOT_OF[row.tone]!}>{state(row.status)}</Pill>
            </div>
          ))}
        </div>
      </section>
      <section className="ds-rp-reasons" id="publish-reasons" aria-labelledby="publish-reasons-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-reasons-title">
            {reasons.length ? t("Причины блокировки Release Gate ({count})", { count: reasons.length }) : t("Отказов гейта нет")}
          </h3>
          <span className="ds-rp-mono ds-rp-faint">{`refusals: ${entry.refusals.length} · preflight`}</span>
        </div>
        {reasons.length > 0 && (
          <ul className="ds-rp-reason-list" id="publish-why">
            {reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </section>
      <Decision
        title={published ? t("PR уже опубликован ({number})", { number: prNumber(entry.pr_url) }) : blocked ? t("PR не готов к созданию") : t("PR готов к созданию")}
        blocked={blocked && !published}
        note={
          reasons.length
            ? t("Устраните замечания выше и повторите clean-room QA перед открытием PR.")
            : published
              ? t("Отказов гейта нет — проверьте PR в репозитории.")
              : t("Отказов гейта нет — PR открывает человек.")
        }
        copy={checklistText(entry, state(entry.verdict), rows)}
        onReports={onReports}
        onTimeline={onTimeline}
      />
    </>
  );
}

function BatchDetail({ ledger, batch, onReports, onTimeline }: { ledger: ReportsSnapshot; batch: BatchSummary; onReports: () => void; onTimeline: () => void }) {
  const { t, state, language } = useI18n();
  const qa = ledger.reports.filter((report) => report.batch_id === batch.batch_id && report.role === "qa")[0];
  const working = ledger.stages.find((stage) => stage.batch_id === batch.batch_id && stage.state === "working");
  const published = batch.pr_state === "found" && batch.pr_url !== "";
  const reason = working
    ? t("Batch {ticket} на этапе {role}: кандидат SHA ещё не сформирован", { ticket: batch.ticket || batch.batch_id, role: roleLabel(working.role) })
    : t("У batch {ticket} нет review-отчёта: кандидат не определён", { ticket: batch.ticket || batch.batch_id });
  return (
    <>
      <dl className="ds-rp-kv ds-rp-kv-4" id="publish-gate">
        <div>
          <dt>{t("Дерево (tree)")}</dt>
          <dd>{t("неизвестно")}</dd>
        </div>
        <div>
          <dt>QA</dt>
          <dd>{qa ? state(qa.outcome) : "—"}</dd>
        </div>
        <div>
          <dt>Review</dt>
          <dd>—</dd>
        </div>
        <div>
          <dt>Merge</dt>
          <dd>{t("только человек")}</dd>
        </div>
      </dl>
      <section className="ds-rp-block" id="publish-preflight" aria-labelledby="publish-preflight-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-preflight-title">
            {`Preflight · ${t("нет кандидата")}`}
          </h3>
        </div>
        <p className="ds-rp-faint">{t("Release Gate считается для batch с review-отчётом; у этого batch кандидата нет.")}</p>
      </section>
      <section className="ds-rp-reasons" id="publish-reasons" aria-labelledby="publish-reasons-title">
        <div className="ds-rp-section-head">
          <h3 className="ds-rp-label" id="publish-reasons-title">
            {published ? t("Статус публикации PR {number}", { number: prNumber(batch.pr_url) }) : t("Причины блокировки Release Gate ({count})", { count: 1 })}
          </h3>
          <span className="ds-rp-mono ds-rp-faint">{`${statusWords(batchStatus(batch), language)} · ${batchTimingText(batch, language)}`}</span>
        </div>
        {published ? (
          <p className="ds-rp-muted">
            {t("Кандидат опубликован в")} <code>{batch.pr_url}</code>
          </p>
        ) : (
          <ul className="ds-rp-reason-list" id="publish-why">
            <li>{reason}</li>
          </ul>
        )}
      </section>
      <Decision
        title={published ? t("PR уже опубликован ({number})", { number: prNumber(batch.pr_url) }) : t("PR не готов к созданию")}
        blocked={!published}
        note={published ? t("Отказов гейта нет — проверьте PR в репозитории.") : t("Кандидата нет: сначала нужен review-отчёт.")}
        copy={null}
        onReports={onReports}
        onTimeline={onTimeline}
      />
    </>
  );
}

export function PublishTab({
  ledger,
  selected,
  onSelect,
  onOpenDrawer,
  onReports,
  onTimeline,
}: {
  ledger: ReportsSnapshot;
  selected: string | null;
  onSelect: (batchId: string) => void;
  onOpenDrawer: () => void;
  onReports: (batchId: string) => void;
  onTimeline: (batchId: string) => void;
}) {
  const { t, state, language } = useI18n();
  const entry = ledger.publish.find((item) => item.batch_id === selected) ?? null;
  const batch = entry ? null : (ledger.batches.find((item) => item.batch_id === selected) ?? null);
  const blocked = ledger.publish.filter((item) => item.verdict === "blocked").length;
  const total = ledger.publish.length + otherBatches(ledger).length;
  const ticket = entry?.ticket || batch?.ticket || "";
  const [word, tone]: [string, DotTone] = entry ? [state(entry.verdict), DOT_OF[VERDICT_TONE[entry.verdict]]!] : batch ? batchVerdict(batch, t, language) : ["—", "idle"];
  const id = entry?.batch_id ?? batch?.batch_id ?? "";
  return (
    <div className="ds-rp-split ds-rp-split-publish">
      <Panel
        title={t("Кандидаты и Release Gate")}
        meta={t("{count} batch · {blocked} блок", { count: total, blocked })}
        id="publish-candidates"
        className="ds-rp-island"
      >
        <CandidateList ledger={ledger} selected={id || null} onSelect={onSelect} />
        {(entry || batch) && <CandidateFacts ledger={ledger} batch={batch} entry={entry} />}
      </Panel>
      <Panel
        title={
          <>
            {`Release candidate · ${ticket || "—"}`}
            <span className="ds-rp-sha">{entry?.candidate ? short(entry.candidate) : "—"}</span>
            <Pill tone={tone} strong id="publish-verdict" verdict={entry?.verdict}>
              {word}
            </Pill>
          </>
        }
        label="Release candidate"
        id="publish-candidate"
        className="ds-rp-island"
        actions={
          entry ? (
            <button id="publish-open-candidate" className="ds-btn ds-btn-sm" type="button" onClick={onOpenDrawer}>
              {t("Карточка кандидата")}
            </button>
          ) : null
        }
      >
        <div className="ds-rp-scroll ds-rp-detail" data-scroll="text" role="region" tabIndex={0} aria-label="Release candidate">
          {entry ? (
            <EntryDetail entry={entry} onReports={() => onReports(entry.batch_id)} onTimeline={() => onTimeline(entry.batch_id)} />
          ) : batch ? (
            <BatchDetail ledger={ledger} batch={batch} onReports={() => onReports(batch.batch_id)} onTimeline={() => onTimeline(batch.batch_id)} />
          ) : (
            <p className="ds-rp-empty">{t("Batch для публикации нет")}</p>
          )}
        </div>
      </Panel>
    </div>
  );
}
