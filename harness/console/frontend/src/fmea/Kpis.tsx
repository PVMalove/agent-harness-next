/* The four summary cards of the FMEA screen (v4 R9): the catalog and its FmeaId module, the
   recovery tests, the SQLite index and the retry budget of ADR 0046. Facts of fmea.snapshot; a
   card without its fact shows a dash. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import type { FmeaSnapshot } from "../ws/fmea";
import { testModules } from "./model";
import type { Tone } from "./model";

function Card({ id, label, corner, value, sub }: { id: string; label: string; corner: ReactNode; value: ReactNode; sub: string }) {
  return (
    <div className="ds-fm-kpi" id={id}>
      <div className="ds-fm-kpi-top">
        <span>{label}</span>
        {corner}
      </div>
      <div className="ds-fm-kpi-row">
        <b className="ds-fm-kpi-value">{value}</b>
        <span className="ds-fm-kpi-sub" title={sub}>
          {sub}
        </span>
      </div>
    </div>
  );
}

function Dot({ tone, word, text }: { tone: Tone; word: string; text?: string }) {
  return (
    <span className="ds-fm-kpi-corner">
      <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />
      {text ?? <span className="ds-sr">{word}</span>}
    </span>
  );
}

const DB_WORD: Readonly<Record<FmeaSnapshot["integrity"]["db"]["state"], string>> = {
  built: "Собран",
  stale: "Устарел",
  missing: "Не собран",
  unreadable: "Не читается",
};
const IDS_WORD: Readonly<Record<FmeaSnapshot["integrity"]["ids"]["state"], string>> = {
  synced: "ids.py синхр.",
  drift: "ids.py дрейф",
  missing: "ids.py нет",
};

export function Kpis({ snapshot }: { snapshot: FmeaSnapshot | null }) {
  const { t, plural } = useI18n();
  if (!snapshot) {
    return (
      <section className="ds-fm-kpis" id="fmea-kpis" aria-label={t("Сводка FMEA")}>
        {[t("Режимов в каталоге"), t("Автотесты восстановления"), t("Индекс .harness/fmea.db"), t("Бюджет автоповтора")].map((label, index) => (
          <Card key={index} id={`fmea-kpi-${index}`} label={label} corner={null} value="—" sub={t("Недоступно в текущем снимке")} />
        ))}
      </section>
    );
  }
  const { entries, integrity, budget } = snapshot;
  const domains = snapshot.domains.filter((domain) => domain.count > 0).length;
  const recovery = entries.length ? Math.round((entries.filter((entry) => entry.recovery.trim()).length / entries.length) * 100) : 0;
  const tests = integrity.tests;
  const testTone: Tone = !tests.checked ? "idle" : tests.found === tests.total ? "ok" : "warn";
  const db = integrity.db;
  const dbTone: Tone = db.state === "built" ? "ok" : db.state === "stale" ? "warn" : "err";
  const idsTone: Tone = integrity.ids.state === "synced" ? "ok" : integrity.ids.state === "drift" ? "warn" : "err";
  return (
    <section className="ds-fm-kpis" id="fmea-kpis" aria-label={t("Сводка FMEA")}>
      <Card
        id="fmea-kpi-catalog"
        label={t("Режимов в каталоге")}
        corner={<Dot tone={idsTone} word={t(IDS_WORD[integrity.ids.state])} text={t(IDS_WORD[integrity.ids.state])} />}
        value={integrity.catalog.state === "ok" ? entries.length : t("Ошибка")}
        sub={`${plural(domains, ["домен", "домена", "доменов"], ["domain", "domains"])} · ${recovery}% recovery`}
      />
      <Card
        id="fmea-kpi-tests"
        label={t("Автотесты восстановления")}
        corner={<Dot tone={testTone} word={t(testTone === "ok" ? "все найдены" : testTone === "warn" ? "есть пропуски" : "не проверено")} />}
        value={tests.checked ? `${tests.found} / ${tests.total}` : "—"}
        sub={
          tests.checked
            ? `${plural(testModules(entries), ["модуль", "модуля", "модулей"], ["module", "modules"])} · pytest -m fmea`
            : t("тесты восстановления не поставлены")
        }
      />
      <Card
        id="fmea-kpi-db"
        label={t("Индекс .harness/fmea.db")}
        corner={<Dot tone={dbTone} word={t(DB_WORD[db.state])} />}
        value={t(DB_WORD[db.state])}
        sub={db.rows === null ? `SQLite · ${t("строк нет")}` : `SQLite · ${plural(db.rows, ["строка", "строки", "строк"], ["row", "rows"])}`}
      />
      <Card
        id="fmea-kpi-budget"
        label={t("Бюджет автоповтора")}
        corner={<span className="ds-fm-kpi-corner ds-fm-mono">ADR 0046</span>}
        value={t("до {count}", { count: budget })}
        sub={t("{next}-й сбой / без FMEA → RCA", { next: budget + 1 })}
      />
    </section>
  );
}
