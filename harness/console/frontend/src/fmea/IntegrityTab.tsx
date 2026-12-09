/* «Целостность и команды» of the FMEA screen (v4 R9): the four integrity checks of the catalog
   artifacts with the fix of a failed one, the distribution by domain (a click filters the
   catalog) and the catalog commands to copy. The job catalog has no FMEA command, so the page
   runs none of them: it only shows and copies them. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import type { FmeaDomain, FmeaEntry, FmeaSnapshot } from "../ws/fmea";
import { CopyButton, Pill } from "./bits";
import { DOMAIN_LABEL, checks, worst } from "./model";

const GENERATE = "python scripts/fmea_catalog.py generate";

function Row({ id, tone, path, note, status }: { id: string; tone: "ok" | "warn" | "err" | "idle"; path: string; note: ReactNode; status: string }) {
  return (
    <div className="ds-fm-check" data-check={id} data-tone={tone}>
      <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />
      <div className="ds-fm-check-main">
        <b>{path}</b>
        <small>{note}</small>
      </div>
      <Pill tone={tone}>{status}</Pill>
    </div>
  );
}

export function IntegrityTab({ snapshot, entry, onDomain }: { snapshot: FmeaSnapshot; entry: FmeaEntry | null; onDomain: (domain: FmeaDomain) => void }) {
  const { t, plural } = useI18n();
  const { integrity } = snapshot;
  const { catalog, ids, db, tests } = integrity;
  const tones = Object.fromEntries(checks(snapshot).map((check) => [check.id, check.tone]));
  const overall = worst(Object.values(tones));
  const passed = Object.values(tones).filter((tone) => tone === "ok").length;
  const max = Math.max(1, ...snapshot.domains.map((domain) => domain.count));
  const commands: { id: string; title: string; command: string; note: string }[] = [
    ...(entry ? [{ id: "show", title: t("Показать запись из SQLite-индекса"), command: entry.show_command, note: t("Принимает slug или полный UUIDv4; читает .harness/fmea.db.") }] : []),
    { id: "db", title: t("Пересобрать read-only индекс .harness/fmea.db"), command: db.build_command, note: t("Файл не коммитится и собирается локально из catalog.toml.") },
    { id: "new", title: t("Добавить новую запись каталога"), command: "python scripts/fmea_catalog.py new <slug>", note: t("Генерирует UUIDv4, дописывает заготовку и обновляет ids.py.") },
    { id: "check", title: t("Проверить синхронность FmeaId (CI / verify)"), command: `${GENERATE} --check`, note: t("Код 1 при любом расхождении между catalog.toml и harness/fmea/ids.py.") },
    { id: "suite", title: t("Запустить все автотесты восстановления"), command: snapshot.suite_command, note: t("Проверяет обнаружение, сценарий recovery и снятие отказа.") },
  ];
  const DB_NOTE: Record<typeof db.state, string> = {
    built: t("read-only SQLite индекс для harness fmea show"),
    stale: t("индекс устарел: строки расходятся с catalog.toml"),
    missing: t("FmeaId.FMEA_DB_NOT_BUILT · индекс отсутствует"),
    unreadable: t("индекс не читается как SQLite"),
  };
  const DB_STATUS: Record<typeof db.state, string> = { built: t("собран"), stale: t("устарел"), missing: t("нет"), unreadable: t("сбой") };
  return (
    <div className="ds-fm-split ds-fm-split-even ds-fm-grow">
      <section className="ds-panel ds-fm-island" id="fmea-integrity" aria-labelledby="fmea-integrity-title">
        <div className="ds-fm-head">
          <h2 className="ds-fm-title" id="fmea-integrity-title">{t("Целостность артефактов FMEA")}</h2>
          <Pill tone={overall}>{t("{passed}/4 ок", { passed })}</Pill>
        </div>
        <div className="ds-fm-checks">
          <Row
            id="catalog"
            tone={tones.catalog!}
            path={snapshot.catalog_path}
            note={catalog.state === "ok" ? t("{count} · валидный TOML, уникальные UUIDv4 и slug", { count: plural(catalog.entries, ["запись", "записи", "записей"], ["entry", "entries"]) }) : (snapshot.error ?? t("каталог не читается"))}
            status={catalog.state === "ok" ? t("норма") : t("сбой")}
          />
          <Row
            id="ids"
            tone={tones.ids!}
            path={ids.path}
            note={ids.state === "synced" ? t("fmea_catalog.py generate --check · расхождений нет") : ids.state === "drift" ? t("рассинхрон с catalog.toml: {count}", { count: ids.differences.length }) : t("модуль FmeaId не найден")}
            status={ids.state === "synced" ? t("синхр.") : ids.state === "drift" ? t("дрейф") : t("нет")}
          />
          <Row id="db" tone={tones.db!} path={db.path} note={DB_NOTE[db.state]} status={DB_STATUS[db.state]} />
          <Row
            id="tests"
            tone={tones.tests!}
            path="tests/fmea/"
            note={!tests.checked ? t("тесты восстановления не поставлены с пакетом") : tests.missing.length ? t("не найдены тесты: {count}", { count: tests.missing.length }) : t("все node id тестов каталога найдены")}
            status={tests.checked ? `${tests.found} / ${tests.total}` : t("не проверено")}
          />
        </div>
        <Verdict snapshot={snapshot} overall={overall} />
        <div className="ds-fm-dist" id="fmea-distribution">
          <div className="ds-fm-dist-head">
            <span className="ds-fm-label">{t("Распределение по доменам (клик фильтрует каталог)")}</span>
            <span className="ds-fm-meta">{t("всего {count}", { count: snapshot.entries.length })}</span>
          </div>
          {snapshot.domains.map((domain) => (
            <button key={domain.id} type="button" className="ds-fm-dom" data-jump-domain={domain.id} onClick={() => onDomain(domain.id)}>
              <span>{t(DOMAIN_LABEL[domain.id])}</span>
              <span className="ds-fm-bar" aria-hidden="true">
                <span style={{ width: `${Math.round((domain.count / max) * 100)}%` }} />
              </span>
              <b>{domain.count}</b>
            </button>
          ))}
        </div>
      </section>

      <section className="ds-panel ds-fm-island" id="fmea-commands" aria-labelledby="fmea-commands-title">
        <div className="ds-fm-head">
          <h2 className="ds-fm-title" id="fmea-commands-title">{t("Команды каталога и предпросмотр CLI")}</h2>
          <span className="ds-fm-meta">{t("build-time · копирование, без запуска")}</span>
        </div>
        <div className="ds-fm-cmds">
          {commands.map((item) => (
            <div className="ds-fm-cmd" key={item.id} data-command={item.id}>
              <div className="ds-fm-cmd-top">
                <b title={item.note}>{item.title}</b>
                <CopyButton text={item.command} label={t("Копировать")} target={`fmea-cmd-${item.id}`} ghost />
              </div>
              <code className="ds-fm-cmd-line" id={`fmea-cmd-${item.id}`}>
                {item.command}
              </code>
            </div>
          ))}
        </div>
        {entry && (
          <pre className="ds-fm-term" id="fmea-preview" data-scroll="text" role="region" tabIndex={0} aria-label={t("Предпросмотр вывода harness fmea show по каталогу")}>
            <b>$ {entry.show_command}</b>
            {`\nFMEA: ${entry.id} (${entry.title})\nrecovery: ${entry.recovery}\ntest:     ${entry.test}`}
          </pre>
        )}
      </section>
    </div>
  );
}

/** The verdict under the checks: all passed, or each failed check with its fix. */
function Verdict({ snapshot, overall }: { snapshot: FmeaSnapshot; overall: "ok" | "warn" | "err" | "idle" }) {
  const { t } = useI18n();
  const { ids, db, tests, catalog } = snapshot.integrity;
  if (overall === "ok") {
    return (
      <div className="ds-fm-alert" data-tone="ok" id="fmea-verdict">
        <b>{t("Все 4 проверки целостности пройдены")}</b>
        <span>{t("Каталог, FmeaId, локальная SQLite-база и ссылки автотестов синхронизированы.")}</span>
      </div>
    );
  }
  const issues: { key: string; text: string; command?: string }[] = [];
  if (catalog.state !== "ok") issues.push({ key: "catalog", text: t("Каталог не читается: {error}", { error: snapshot.error ?? "—" }) });
  if (ids.state !== "synced") issues.push({ key: "ids", text: t("Расхождение catalog.toml ↔ {path}: {list}", { path: ids.path, list: ids.differences.slice(0, 3).join(", ") || "—" }), command: GENERATE });
  if (db.state !== "built") issues.push({ key: "db", text: t("Индекс {path} нужно пересобрать", { path: db.path }), command: db.build_command });
  if (tests.checked && tests.missing.length) {
    const titles = snapshot.entries.filter((entry) => tests.missing.includes(entry.id)).map((entry) => entry.title);
    issues.push({ key: "tests", text: t("Нет тестов восстановления: {list}", { list: titles.slice(0, 3).join(", ") }) });
  }
  if (!tests.checked) issues.push({ key: "tests", text: t("Тесты восстановления не поставлены: проверка ссылок пропущена") });
  return (
    <div className="ds-fm-alert" data-tone={overall} id="fmea-verdict" role="status">
      {issues.map((issue) => (
        <span key={issue.key} className="ds-fm-issue">
          <b>{issue.text}</b>
          {issue.command && (
            <>
              {" "}
              {t("Выполните")} <code className="ds-fm-code">{issue.command}</code>
            </>
          )}
        </span>
      ))}
    </div>
  );
}
