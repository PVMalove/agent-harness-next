/* The detail of one check, design v4 R2: the status dot, the catalog title with its group and
   status word, «Исправить» (the server's internal fixers), the result (what was checked and why it
   matters, from the kernel catalog of check rationales; an unknown id says no data), the block
   «Как исправить» with the report's remedy and its copyable manual command, the skip callout, and
   the source line at the bottom. The console never runs a remedy command. */
import { useState } from "react";
import type { ReactNode } from "react";
import { checkRationale, groupLabel, useI18n } from "../i18n";
import { canFixCheck, isAutoFixable } from "../ws/screens";
import type { HealthCheck } from "../ws/screens";
import { STATUS_DOT } from "./CheckList";

export function CheckDetail({
  check,
  cli,
  online,
  clock,
  onFix,
  children,
}: {
  check: HealthCheck | null;
  cli: string;
  online: boolean;
  clock: string;
  onFix: (checkId: string) => void;
  /** The applied fixes and the fix command panel, under the check. */
  children?: ReactNode;
}) {
  const { t, language, state, check: checkName } = useI18n();
  const [copied, setCopied] = useState<string | null>(null);
  const command = check?.fix?.command ?? null;
  const copy = () => {
    if (check === null || command === null) return;
    void navigator.clipboard?.writeText(command).then(
      () => setCopied(check.id),
      () => setCopied(null),
    );
  };
  const rationale = check ? checkRationale(language, check.id) : null;
  const autoFixable = check ? isAutoFixable(check) : false;
  const fixableNow = check ? canFixCheck(check) : false;
  const manualOnly = check !== null && !autoFixable && check.status !== "ok";
  return (
    <section className="ds-panel ds-diag-detail" id="diag-detail-panel" aria-label={t("Детали проверки")}>
      <div className="ds-panel-body ds-diag-card" id="diag-detail" data-scroll="text" role="region" tabIndex={0} aria-label={t("Детали проверки")}>
        {check === null ? (
          <p className="ds-diag-none">
            <b>{t("Проверка не выбрана")}</b> {t("Выберите строку слева.")}
          </p>
        ) : (
          <>
            <div className="ds-diag-head" data-check={check.id}>
              <div className="ds-diag-head-main">
                <div className="ds-diag-title">
                  <i className={STATUS_DOT[check.status]} aria-hidden="true" />
                  <h2>{checkName(check.id)}</h2>
                </div>
                <p className="ds-diag-desc">
                  {groupLabel(language, check.group)} · {state(check.status)}
                </p>
              </div>
              <button
                className="ds-btn ds-btn-sm ds-btn-primary"
                type="button"
                id="diag-fix"
                data-auto-fixable={String(autoFixable)}
                disabled={!fixableNow}
                title={
                  manualOnly
                    ? t("Автофикс недоступен: выполните рекомендацию из блока «Как исправить».")
                    : t("Применяются только внутренние фиксы. Команды «Как исправить» остаются ручными.")
                }
                onClick={() => onFix(check.id)}
              >
                {manualOnly ? t("Только вручную") : t("Исправить")}
              </button>
            </div>

            {manualOnly && (
              <p className="ds-diag-note" id="diag-manual-note">
                {t("Автофикс недоступен: выполните рекомендацию из блока «Как исправить».")}
              </p>
            )}

            <div className="ds-diag-box">
              <dl className="ds-diag-kv ds-diag-prose">
                <div className="ds-diag-kv-row">
                  <dt>{t("Что проверено")}</dt>
                  <dd>{check.message}</dd>
                </div>
                <div className="ds-diag-kv-row">
                  <dt>{t("Почему важно")}</dt>
                  {rationale !== null ? (
                    <dd data-rationale="catalog">{rationale}</dd>
                  ) : (
                    <dd className="ds-diag-faint" data-rationale="none" title={t("Описания этой проверки в каталоге нет")}>
                      {t("нет данных · обоснование для проверки не записано")}
                    </dd>
                  )}
                </div>
              </dl>
            </div>

            <div className="ds-diag-box" id="diag-howto" role="group" aria-labelledby="diag-howto-title">
              <div className="ds-diag-box-head">
                <span id="diag-howto-title">{t("Как исправить")}</span>
              </div>
              <p className="ds-diag-text">{check.fix ? check.fix.text : t("Рекомендация отсутствует")}</p>
              {command !== null ? (
                <div className="ds-diag-cmd">
                  <code>{command}</code>
                  <button className="ds-btn ds-btn-sm" type="button" id="diag-copy" onClick={copy}>
                    {copied === check.id ? t("Скопировано ✓") : t("Копировать")}
                  </button>
                  {copied === check.id && (
                    <span className="ds-sr" role="status">
                      {t("Команда скопирована")}
                    </span>
                  )}
                </div>
              ) : (
                <span className="ds-diag-faint">{t("Команда отсутствует — проверьте настройки вручную")}</span>
              )}
            </div>

            {check.status === "skipped" && (
              <p className="ds-diag-box ds-diag-callout" id="diag-skip-note">
                {t("Пропуск не считается успехом. Онлайн-проверки требуют сети и прав.")}
              </p>
            )}
          </>
        )}
        {children}
        <div className="ds-diag-foot">
          <span>
            {t("Источник")}: <code>{cli}</code> · {online ? t("онлайн") : t("офлайн")} · {clock}
          </span>
          <span>{t("Применяются только внутренние фиксы")}</span>
        </div>
      </div>
    </section>
  );
}
