/* «Адъюдикация» of the Review benchmark (ADR 0055, layer 3): the unique findings of one run, the
   facts of the selected one and the form of the human decision. The advice of the adjudicating model
   is shown as advisory and never fills the form. A finding on the correct version cannot be a
   `confirmed-TP`: that version has no defect. The texts of a finding are untrusted plain text. */
import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { useLazyScreen } from "../steps/useLazyScreen";
import { VERDICTS, VERSIONS, parseFindings } from "../ws/reviewBenchmark";
import type { BenchmarkFinding, BenchmarkRun, Verdict } from "../ws/reviewBenchmark";
import { Dot } from "./RunsTab";
import { CATEGORY_LABELS, DISPUTE_LABELS, FILTERS, FILTER_LABELS, VERDICT_LABELS, filterFindings, readableRuns, runLabel } from "./model";
import type { FindingFilter } from "./model";
import { MAX_AUTHOR, MAX_RATIONALE } from "./useAdjudication";
import type { Adjudication } from "./useAdjudication";

const place = (item: { file: string; symbol: string | null }, lines: readonly [number, number]) =>
  `${item.file}:${lines[0]}-${lines[1]}${item.symbol ? ` · ${item.symbol}` : ""}`;

export function AdjudicationTab({ runs, runId, round, adjudication, author, onAuthor, onRun }: {
  runs: readonly BenchmarkRun[];
  runId: string | null;
  /** Grows with every new run list and every decision: the findings are read again. */
  round: number;
  adjudication: Adjudication;
  author: string;
  onAuthor: (author: string) => void;
  onRun: (runId: string) => void;
}) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<FindingFilter>("pending");
  const [selected, setSelected] = useState<string | null>(null);
  const found = useLazyScreen({ type: "review_benchmark.findings", params: { run: runId ?? "" } }, parseFindings, runId !== null, round);
  if (runId === null) {
    return (
      <section className="ds-panel ds-panel-fill">
        <p className="ds-empty">{t("Нет прогона с читаемыми файлами.")}</p>
      </section>
    );
  }
  const data = found.data;
  const shown = data ? filterFindings(data.findings, filter) : [];
  const finding = shown.find((item) => item.finding_id === selected) ?? shown[0] ?? null;
  return (
    <>
      <div className="ds-toolbar ds-rb-bar">
        <select id="benchmark-judged-run" className="ds-select" aria-label={t("Прогон")} value={runId} onChange={(event) => onRun(event.target.value)}>
          {readableRuns(runs).map((run) => <option key={run.run_id} value={run.run_id}>{runLabel(run)}</option>)}
        </select>
        <div className="ds-filter" role="group" aria-label={t("Находки")} id="benchmark-filter">
          {FILTERS.map((id) => (
            <button key={id} type="button" aria-pressed={filter === id} data-filter={id} onClick={() => setFilter(id)}>
              {t(FILTER_LABELS[id])} {data ? filterFindings(data.findings, id).length : ""}
            </button>
          ))}
        </div>
      </div>
      {adjudication.notice && (
        <p className={`ds-alert ds-rb-alert${adjudication.notice.kind === "err" ? " ds-alert-err" : ""}`} role="status" id="benchmark-notice" data-reason={adjudication.notice.reason}>
          {adjudication.notice.text}
        </p>
      )}
      <ScreenState screen={found} noun="Находки прогона недоступны" />
      {data && !finding && (
        <section className="ds-panel ds-panel-fill">
          <p className="ds-empty" id="benchmark-findings-empty">
            {filter === "pending" ? t("Все находки этого прогона имеют вердикт.") : t("Таких находок в прогоне нет.")}
          </p>
        </section>
      )}
      {data && finding && (
        <div className="ds-rb-judge">
          <section className="ds-panel ds-rb-island" aria-label={t("Находки")}>
            <div className="ds-rb-list" id="benchmark-findings" data-scroll="list" role="region" tabIndex={0} aria-label={t("Список находок")}>
              {shown.map((item) => (
                <button
                  key={item.finding_id}
                  type="button"
                  className="ds-rb-row"
                  data-finding={item.finding_id}
                  aria-pressed={item.finding_id === finding.finding_id}
                  onClick={() => setSelected(item.finding_id)}
                >
                  <span className="ds-rb-row-title">{item.summary}</span>
                  <span className="ds-rb-row-sub">{item.case_id} · {item.version} · {t("Повтор {n}", { n: item.repeat })}</span>
                  <span className="ds-rb-row-sub">
                    <Dot tone={item.decision ?? item.machine_verdict ? "ok" : "warn"} /> {item.decision?.verdict ?? item.machine_verdict ?? t("ждёт решения")}
                  </span>
                </button>
              ))}
            </div>
          </section>
          <Facts finding={finding} />
          <DecisionForm
            // A stored decision clears the form; a refused one keeps the text.
            key={`${data.run_id} ${finding.finding_id} ${JSON.stringify(finding.decision)}`}
            finding={finding}
            author={author}
            onAuthor={onAuthor}
            blocked={adjudication.running || !found.settled}
            running={adjudication.running}
            onSubmit={(verdict, rationale) =>
              adjudication.submit({
                run: data.run_id,
                finding: finding.finding_id,
                verdict,
                by: author.trim(),
                rationale,
                expected: data.adjudications_sha256,
              })
            }
          />
        </div>
      )}
    </>
  );
}

function Block({ title, id, children }: { title: string; id?: string; children: ReactNode }) {
  return (
    <div className="ds-rb-block" id={id}>
      <h3>{title}</h3>
      {children}
    </div>
  );
}

function Facts({ finding }: { finding: BenchmarkFinding }) {
  const { t } = useI18n();
  const { label, advice, decision, repro_results: results } = finding;
  return (
    <section className="ds-panel ds-rb-island" id="benchmark-finding" data-finding={finding.finding_id} aria-labelledby="benchmark-finding-title">
      <div className="ds-rb-head">
        <h2 className="ds-rb-title" id="benchmark-finding-title">{finding.case_id} · {finding.version}</h2>
        <span className="ds-rb-meta">{t(CATEGORY_LABELS[finding.category])} · {finding.language} · {finding.finding_id}</span>
      </div>
      <div className="ds-rb-scroll" data-scroll="text" role="region" tabIndex={0} aria-label={t("Факты находки")}>
        <Block title={t("Что написал ревьюер")}>
          <p>{finding.summary}</p>
          <code>{place(finding, [finding.line_start, finding.line_end])} · {finding.invariant_id}</code>
        </Block>
        <Block title={t("Дефект кейса на версии faulty")}>
          <code>{place(label, label.lines)} · {label.invariant_id}</code>
        </Block>
        <Block title={t("Вывод машины")} id="benchmark-machine">
          <p>{finding.reason === null ? finding.machine_verdict : t(DISPUTE_LABELS[finding.reason])}</p>
        </Block>
        <Block title="Repro" id="benchmark-repro">
          {results && <p>{VERSIONS.map((version) => `${version}: ${results[version].outcome}`).join(" · ")}</p>}
          {finding.repro === null ? <p>{t("Ревьюер не приложил repro.")}</p> : <pre className="ds-rb-code">{finding.repro}</pre>}
        </Block>
        <Block title={t("Совет модели-адъюдикатора (advisory, на метрики не влияет)")} id="benchmark-advice">
          <p>{advice ? `${advice.verdict}: ${advice.rationale}` : t("Совета нет.")}</p>
        </Block>
        {decision && (
          <Block title={t("Решение человека")} id="benchmark-decision">
            <p>{decision.verdict}: {decision.rationale}</p>
            <small>{decision.adjudicated_by} · {decision.adjudicated_at}</small>
          </Block>
        )}
      </div>
    </section>
  );
}

function DecisionForm({ finding, author, onAuthor, blocked, running, onSubmit }: {
  finding: BenchmarkFinding;
  author: string;
  onAuthor: (author: string) => void;
  blocked: boolean;
  running: boolean;
  onSubmit: (verdict: Verdict, rationale: string) => void;
}) {
  const { t } = useI18n();
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [rationale, setRationale] = useState("");
  const ready = verdict !== null && author.trim() !== "" && rationale.trim() !== "" && !blocked;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (ready) onSubmit(verdict, rationale.trim());
  };
  return (
    <section className="ds-panel ds-rb-island" aria-labelledby="benchmark-form-title">
      <h2 className="ds-rb-title" id="benchmark-form-title">{finding.decision ? t("Заменить решение") : t("Решение человека")}</h2>
      <form className="ds-rb-scroll" id="benchmark-form" data-scroll="text" onSubmit={submit}>
        <fieldset className="ds-rb-verdicts">
          <legend>{t("Вердикт")}</legend>
          {VERDICTS.map((id) => {
            const off = id === "confirmed-TP" && finding.version === "correct";
            return (
              <label key={id} className="ds-rb-verdict" data-off={off}>
                <input type="radio" name="verdict" value={id} checked={verdict === id} disabled={off} onChange={() => setVerdict(id)} />
                <span>{id} — {t(VERDICT_LABELS[id])}</span>
              </label>
            );
          })}
        </fieldset>
        {finding.version === "correct" && <small className="ds-rb-meta">{t("На версии correct дефекта нет, поэтому confirmed-TP недоступен.")}</small>}
        <label className="ds-rb-field">
          <span>{t("Кто решает")}</span>
          <input id="benchmark-by" className="ds-input" value={author} maxLength={MAX_AUTHOR} required autoComplete="username" onChange={(event) => onAuthor(event.target.value)} />
        </label>
        <label className="ds-rb-field">
          <span>{t("Обоснование")}</span>
          <textarea id="benchmark-rationale" className="ds-input" value={rationale} maxLength={MAX_RATIONALE} required onChange={(event) => setRationale(event.target.value)} />
        </label>
        <button type="submit" id="benchmark-submit" className="ds-btn ds-btn-primary" disabled={!ready}>
          {running ? t("Записываем…") : t("Записать решение")}
        </button>
        <small className="ds-rb-meta">{t("Решение попадёт в adjudications.json прогона, отчёт будет пересчитан. Код, тесты и политики не меняются.")}</small>
      </form>
    </section>
  );
}
