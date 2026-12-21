/* «ИИ-чат» of the Parameters tab: the user's own Codex CLI or Claude Code CLI login, used only on
   an explicit press. «Проверить CLI» sends advisor.check (presence, version and login, never a
   model call); «Подобрать для …» and «Риски и компромиссы» send advisor.ask with the file and path
   of the selected parameter only; «Отменить», another parameter or another provider cancel the
   ask. An answer offers its value «В черновик»: the page writes nothing, the draft takes the value.
   A refusal, a timeout or an invalid answer shows the console recommendation instead. */
import { useEffect, useRef, useState } from "react";
import { RefreshButton } from "../ds";
import { useI18n } from "../i18n";
import { useConsole } from "../useConsole";
import type { AdvisorProvider, CliStatus, FallbackCause } from "../ws/advisor";
import type { WizardParam } from "../ws/projectScreens";
import { Pill } from "./bits";
import { leafOf, shown } from "./model";

const PROVIDERS: readonly (readonly [AdvisorProvider, string, string])[] = [
  ["codex", "Codex", "Codex CLI"],
  ["claude", "Claude", "Claude CLI"],
  ["gemini", "Gemini", "Gemini CLI"],
];
const CAUSES: Readonly<Record<FallbackCause, string>> = {
  refused: "CLI отказал в подсказке",
  invalid: "Ответ ИИ не прошёл проверку",
  timeout: "ИИ не ответил за 90 с",
  cancelled: "Запрос отменён",
  closed: "Соединение с сервером прервано",
};

type Topic = "pick" | "risks";
type Message =
  | { role: "user"; text: string }
  | { role: "ai"; text: string; detail?: string[]; value?: { set: unknown } }
  | { role: "note"; text: string; tone: "warn" | "err" };

const stage = (value: boolean | null) => (value === null ? "не проверено" : value ? "да" : "нет");

export function AiChat({ param, refusal, onAccept }: {
  param: WizardParam;
  /** Why the draft cannot take a value now (broken JSON), or null. */
  refusal: string | null;
  /** Puts the value into the draft; false when the draft refused it. */
  onAccept: (value: unknown) => boolean;
}) {
  const { t } = useI18n();
  const { client } = useConsole();
  const [provider, setProvider] = useState<AdvisorProvider>("codex");
  const [status, setStatus] = useState<CliStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const pending = useRef<{ id: string; topic: Topic } | null>(null);
  const pendingCheck = useRef<string | null>(null);
  const log = useRef<HTMLDivElement | null>(null);
  const paramKey = `${param.file}:${param.path.join(".")}`;
  const recommendation = param.recommendation ?? null;
  const add = (message: Message) => setMessages((known) => [...known, message]);

  useEffect(
    () =>
      client.subscribeAdvisor((event) => {
        if (event.type === "advisor-status" || (event.type === "advisor-error" && event.request === "check")) {
          if (event.requestId === null || event.requestId !== pendingCheck.current) return;
          pendingCheck.current = null;
          setChecking(false);
          if (event.type === "advisor-status") setStatus(event.status);
          else add({ role: "note", tone: "err", text: event.code === "closed" ? t(CAUSES.closed) : event.message || event.code });
          return;
        }
        if (event.type === "advisor-error" && event.request === "cancel") return;
        const asked = pending.current;
        if (event.requestId === null || asked === null || event.requestId !== asked.id) return;
        pending.current = null;
        setAsking(false);
        if (event.type === "advisor-advice") {
          const { advice } = event;
          const detail = asked.topic === "risks"
            ? advice.comparison.map((row) => `${row.option} — ${row.tradeoff}`)
            : [advice.impact, ...advice.comparison.map((row) => `${row.option} — ${row.tradeoff}`)];
          add({ role: "ai", text: asked.topic === "risks" ? advice.impact : advice.why, detail: detail.filter(Boolean), value: { set: advice.value } });
        } else {
          const cause = event.type === "advisor-fallback" ? event.cause : "refused";
          const reason = event.type === "advisor-fallback" ? event.reason : event.message || event.code;
          add({
            role: "note",
            tone: "warn",
            text: [t(CAUSES[cause]), reason, `${t("Рекомендация консоли:")} ${recommendation ? shown(recommendation.value) : t("нет рекомендации")}`].filter(Boolean).join(" · "),
          });
        }
      }),
    [client, t, recommendation],
  );
  useEffect(() => {
    log.current?.scrollTo?.({ top: log.current.scrollHeight });
  }, [messages, asking]);

  const cancel = () => {
    const asked = pending.current;
    if (asked === null) return;
    pending.current = null;
    setAsking(false);
    client.cancelAdvice(asked.id);
  };
  // Another parameter starts a new conversation and cancels the ask of the previous one.
  useEffect(() => {
    setMessages([]);
    return cancel;
    // `cancel` reads the ref only.
  }, [paramKey]);

  const choose = (next: AdvisorProvider) => {
    if (next === provider) return;
    cancel();
    pendingCheck.current = null;
    setChecking(false);
    setProvider(next);
    setStatus(null);
    setMessages([]);
  };
  const check = () => {
    const id = client.checkAdvisor(provider);
    pendingCheck.current = id;
    setChecking(id !== null);
    if (id === null) add({ role: "note", tone: "err", text: t("Нет соединения с сервером консоли") });
  };
  const ask = (topic: Topic) => {
    add({ role: "user", text: topic === "pick" ? t("Подобрать для {leaf}", { leaf: leafOf(param) }) : t("Риски и компромиссы") });
    const id = client.askAdvisor(provider, param.file, param.path);
    pending.current = id === null ? null : { id, topic };
    setAsking(id !== null);
    if (id === null) add({ role: "note", tone: "err", text: t("Нет соединения с сервером консоли") });
  };
  const accept = (value: unknown) => {
    if (!onAccept(value)) add({ role: "note", tone: "err", text: t("Черновик файла не разобран: исправьте JSON на вкладке «Diff и версии».") });
  };
  const label = PROVIDERS.find(([id]) => id === provider)![2];
  const tone = status === null ? "idle" : status.ready ? "ok" : status.found ? "warn" : "err";

  return (
    <section className="ds-panel ds-cf-island ds-cf-chat" id="configuration-advisor" aria-labelledby="configuration-advisor-title">
      <div className="ds-cf-head ds-cf-head-nowrap">
        <div className="ds-cf-head-main">
          <h2 className="ds-cf-title" id="configuration-advisor-title">{t("ИИ-чат")}</h2>
          <Pill tone={tone} id="configuration-advisor-cli">{status === null ? label : `${label} · ${status.ready ? t("готов") : t("не готов")}`}</Pill>
        </div>
        <div className="ds-cf-seg" role="group" aria-label={t("Источник подсказки")}>
          {PROVIDERS.map(([id, name]) => (
            <button key={id} type="button" aria-pressed={provider === id} onClick={() => choose(id)}>
              {name}
            </button>
          ))}
        </div>
      </div>
      <div className="ds-cf-chat-log" ref={log} data-scroll="list" role="log" tabIndex={0} aria-label={t("ИИ-чат")} aria-live="polite">
        <div className="ds-cf-msg" data-role="ai">
          {t("Спросите про параметр — ИИ объяснит риски и предложит значение для черновика через ваш {cli}. Запрос уходит только по кнопке; в запросе — файл и путь параметра, без значений.", { cli: label })}
        </div>
        {status && (
          <dl className="ds-cf-msg ds-cf-chat-status" data-role="note" id="configuration-advisor-status">
            <div><dt>{t("CLI найден")}</dt><dd data-tone={status.found ? "ok" : "err"}>{t(status.found ? "да" : "нет")}</dd></div>
            <div><dt>{t("Версия CLI")}</dt><dd data-tone={status.version_supported === false ? "err" : status.version_supported ? "ok" : undefined}>{t(stage(status.version_supported))}</dd></div>
            <div><dt>{t("Авторизация")}</dt><dd data-tone={status.authorized === false ? "err" : status.authorized ? "ok" : undefined}>{t(stage(status.authorized))}</dd></div>
            <div><dt>{t("Итог")}</dt><dd>{status.message}</dd></div>
          </dl>
        )}
        {messages.map((message, index) =>
          message.role === "ai" ? (
            <div className="ds-cf-msg" data-role="ai" key={index} data-advice>
              <span>{message.text}</span>
              {message.detail && message.detail.length > 0 && (
                <ul className="ds-cf-msg-list">
                  {message.detail.map((line) => <li key={line}>{line}</li>)}
                </ul>
              )}
              {message.value && (
                <span className="ds-cf-msg-act">
                  <code>{`${leafOf(param)} = ${shown(message.value.set)}`}</code>
                  <button type="button" className="ds-btn ds-btn-sm ds-btn-primary" disabled={refusal !== null} title={refusal ?? undefined} onClick={() => accept(message.value!.set)}>
                    {t("В черновик")}
                  </button>
                </span>
              )}
            </div>
          ) : (
            <div className="ds-cf-msg" data-role={message.role} data-tone={message.role === "note" ? message.tone : undefined} key={index} role={message.role === "note" ? "status" : undefined}>
              {message.text}
            </div>
          ),
        )}
        {asking && <div className="ds-cf-msg" data-role="note" role="status">{t("Жду ответ ИИ, не дольше 90 с…")}</div>}
      </div>
      <div className="ds-cf-chips">
        <button type="button" className="ds-cf-chip" disabled={asking} onClick={() => ask("pick")}>
          {t("Подобрать для {leaf}", { leaf: leafOf(param) })}
        </button>
        <button type="button" className="ds-cf-chip" disabled={asking} onClick={() => ask("risks")}>
          {t("Риски и компромиссы")}
        </button>
        {recommendation && (
          <button type="button" className="ds-cf-chip" disabled={refusal !== null} title={recommendation.reason} onClick={() => accept(recommendation.value)}>
            {t("Рекомендация консоли: {value}", { value: shown(recommendation.value) })}
          </button>
        )}
      </div>
      <div className="ds-cf-actions-row">
        <span className="ds-cf-meta ds-cf-sans">{t("Совет пишется только в черновик")}</span>
        <span className="ds-cf-actions">
          {asking && (
            <button type="button" className="ds-btn ds-btn-sm" onClick={cancel}>
              {t("Отменить")}
            </button>
          )}
          <RefreshButton className="ds-btn ds-btn-sm" loading={checking} disabled={checking} onClick={check}>
            {" "}{t("Проверить CLI")}
          </RefreshButton>
        </span>
      </div>
    </section>
  );
}
