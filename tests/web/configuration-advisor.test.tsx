import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { AiChat } from "../../harness/console/frontend/src/configuration/AiChat";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { ConsoleProvider } from "../../harness/console/frontend/src/useConsole";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import CONFIGURATION from "./fixtures/configuration.json";

const WIZARD = [
  { group: "project", file: "project.json", path: ["language"], label: "Язык отчётов", type: "enum", choices: ["ru", "en"], default: null, minimum: null,
    description: "", recommendation: { value: "ru", reason: "Сохранить текущую настройку проекта." } },
  { group: "hooks", file: "project.json", path: ["branch_pattern"], label: "Шаблон имени ветки", type: "string", choices: [], default: null, minimum: null,
    description: "", recommendation: null },
];
const STATUS = { provider: "codex", found: true, version_supported: true, authorized: false, ready: false, message: "Нет действующей авторизации Codex CLI." };

function renderParameters() {
  window.location.hash = "#/configuration";
  const clock = new ManualClock();
  const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: clock, probeHealth: async () => false });
  render(
    <LanguageProvider>
      <App client={client} />
    </LanguageProvider>,
  );
  const socket = FakeSocket.last;
  act(() => socket.open());
  const request = socket.request("configuration.snapshot");
  act(() => socket.reply(screenPage(request.id, "configuration.snapshot", JSON.stringify({ ...CONFIGURATION, wizard: WIZARD }))));
  tab("Параметры");
  return { socket, panel: () => document.querySelector("#configuration-advisor") as HTMLElement };
}

const tab = (name: string) => act(() => fireEvent.click(screen.getByRole("tab", { name: new RegExp(name) })));
const advisorFrames = (socket: FakeSocket) => socket.sent.filter((body) => String(body.type).startsWith("advisor."));
const starts = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "job.start");
const press = (panel: HTMLElement, name: string | RegExp) => act(() => fireEvent.click(within(panel).getByRole("button", { name })));
const provider = (panel: HTMLElement, name: string) => press(panel, name);
const advice = () => document.querySelector("#configuration-advisor [data-advice]");
const changes = () => {
  tab("Diff и версии");
  return [...document.querySelectorAll("#configuration-changes li")].map((item) => item.textContent);
};

describe("the AI chat of the Parameters tab", () => {
  beforeEach(() => FakeSocket.reset());

  test("offers Codex, Claude and Gemini and sends nothing before a press", () => {
    const { socket, panel } = renderParameters();
    const choices = within(within(panel()).getByRole("group", { name: "Источник подсказки" })).getAllByRole("button");
    expect(choices.map((item) => [item.textContent, item.getAttribute("aria-pressed")])).toEqual([["Codex", "true"], ["Claude", "false"], ["Gemini", "false"]]);
    provider(panel(), "Claude");
    expect(document.querySelector("#configuration-advisor-cli")?.textContent).toBe("Claude CLI");
    provider(panel(), "Gemini");
    expect(document.querySelector("#configuration-advisor-cli")?.textContent).toBe("Gemini CLI");
    expect(advisorFrames(socket)).toEqual([]);
    // No free-text field: the request carries the file and the path of the parameter only.
    expect(within(panel()).queryByRole("textbox")).toBeNull();
  });

  test("Check CLI sends only advisor.check and shows presence, version and authorization", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Проверить CLI");
    expect(advisorFrames(socket).map((body) => body.type)).toEqual(["advisor.check"]);
    const check = socket.request("advisor.check");
    expect(check).toEqual({ id: check.id, type: "advisor.check", provider: "codex" });
    act(() => socket.reply({ v: 1, id: check.id, type: "advisor.check", ok: true, status: STATUS }));
    const rows = [...document.querySelectorAll("#configuration-advisor-status dd")].map((item) => item.textContent);
    expect(rows).toEqual(["да", "да", "нет", STATUS.message]);
    expect(document.querySelector("#configuration-advisor-cli")?.textContent).toBe("Codex CLI · не готов");
  });

  test("a late status of the previously selected CLI is not shown after a switch", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Проверить CLI");
    const first = socket.request("advisor.check");
    provider(panel(), "Claude");
    act(() => socket.reply({ v: 1, id: first.id, type: "advisor.check", ok: true, status: STATUS }));
    expect(document.querySelector("#configuration-advisor-status")).toBeNull();
    press(panel(), "Проверить CLI");
    const second = socket.request("advisor.check");
    expect(second.provider).toBe("claude");
    act(() => socket.reply({ v: 1, id: second.id, type: "advisor.check", ok: true, status: { ...STATUS, provider: "claude", message: "Claude готов." } }));
    expect(document.querySelector("#configuration-advisor-status")?.textContent).toContain("Claude готов.");
  });

  test("switching the CLI or a connection drop during a check re-enables Check CLI", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Проверить CLI");
    expect(within(panel()).getByRole("button", { name: "Проверить CLI" })).toHaveProperty("disabled", true);
    provider(panel(), "Claude");
    expect(within(panel()).getByRole("button", { name: "Проверить CLI" })).toHaveProperty("disabled", false);
    press(panel(), "Проверить CLI");
    act(() => socket.close());
    expect(within(panel()).getByRole("button", { name: "Проверить CLI" })).toHaveProperty("disabled", false);
    expect(document.querySelector("#configuration-advisor-status")).toBeNull();
  });

  test("an ask names the parameter only, and an accepted advice changes the draft only", () => {
    const { socket, panel } = renderParameters();
    provider(panel(), "Claude");
    press(panel(), "Подобрать для language");
    const ask = socket.request("advisor.ask");
    expect(ask).toEqual({ id: ask.id, type: "advisor.ask", provider: "claude", file: "project.json", path: ["language"] });
    act(() =>
      socket.reply({
        v: 1, id: ask.id, type: "advisor.ask", ok: true, outcome: "advice",
        advice: { value: "en", why: "Команда пишет по-английски", impact: "Отчёты на английском", comparison: [{ option: "ru", tradeoff: "Русские отчёты" }] },
      }),
    );
    expect(advice()?.textContent).toContain("Команда пишет по-английски");
    expect(advice()?.textContent).toContain("language = en");
    press(panel(), "В черновик");
    expect(starts(socket)).toEqual([]);
    expect(changes()).toEqual(['project.json → language "en"×']);
    expect(starts(socket)).toEqual([]);
  });

  test("Risks and trade-offs asks the same parameter and shows the impact", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Риски и компромиссы");
    const ask = socket.request("advisor.ask");
    expect(ask).toMatchObject({ type: "advisor.ask", provider: "codex", file: "project.json", path: ["language"] });
    act(() => socket.reply({ v: 1, id: ask.id, type: "advisor.ask", ok: true, outcome: "advice", advice: { value: "en", why: "w", impact: "Отчёты сменят язык", comparison: [{ option: "ru", tradeoff: "привычно" }] } }));
    expect(advice()?.textContent).toContain("Отчёты сменят язык");
    expect(advice()?.textContent).toContain("ru — привычно");
  });

  test("with broken draft JSON the advice cannot enter the draft and the draft stays unchanged", () => {
    const { socket, panel } = renderParameters();
    tab("Diff и версии");
    act(() => fireEvent.click(screen.getByRole("button", { name: "project.json" })));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Править JSON" })));
    act(() => fireEvent.change(screen.getByRole("textbox", { name: "project.json" }), { target: { value: "{" } }));
    tab("Параметры");
    press(panel(), "Подобрать для language");
    const ask = socket.request("advisor.ask");
    act(() => socket.reply({ v: 1, id: ask.id, type: "advisor.ask", ok: true, outcome: "advice", advice: { value: "en", why: "w", impact: "i", comparison: [] } }));
    const accept = within(panel()).getByRole("button", { name: "В черновик" }) as HTMLButtonElement;
    expect(accept.disabled).toBe(true);
    expect(accept.title).toContain("Черновик файла не разобран");
    tab("Diff и версии");
    act(() => fireEvent.click(screen.getByRole("button", { name: "project.json" })));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Править JSON" })));
    expect((screen.getByRole("textbox", { name: "project.json" }) as HTMLTextAreaElement).value).toBe("{");
  });

  test("a refused accept shows the reason and keeps the advice", () => {
    const clock = new ManualClock();
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: clock, probeHealth: async () => false });
    const accepted: unknown[] = [];
    render(
      <LanguageProvider>
        <ConsoleProvider client={client}>
          <AiChat param={WIZARD[0] as never} refusal={null} onAccept={(value) => (accepted.push(value), false)} />
        </ConsoleProvider>
      </LanguageProvider>,
    );
    const socket = FakeSocket.last;
    act(() => socket.open());
    const panel = document.querySelector("#configuration-advisor") as HTMLElement;
    press(panel, "Подобрать для language");
    const ask = socket.request("advisor.ask");
    act(() => socket.reply({ v: 1, id: ask.id, type: "advisor.ask", ok: true, outcome: "advice", advice: { value: "en", why: "w", impact: "i", comparison: [] } }));
    press(panel, "В черновик");
    expect(accepted).toEqual(["en"]);
    expect(within(panel).getAllByRole("status").at(-1)?.textContent).toContain("Черновик файла не разобран");
    expect(advice()).not.toBeNull();
  });

  test("a fallback shows the reason and the console recommendation and keeps the draft", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Подобрать для language");
    const ask = socket.request("advisor.ask");
    act(() => socket.reply({ v: 1, id: ask.id, type: "advisor.ask", ok: true, outcome: "fallback", cause: "timeout", reason: "CLI не ответил вовремя." }));
    const fallback = within(panel()).getAllByRole("status").at(-1)?.textContent ?? "";
    expect(fallback).toContain("ИИ не ответил за 90 с");
    expect(fallback).toContain("CLI не ответил вовремя.");
    expect(fallback).toContain("Рекомендация консоли: ru");
    expect(advice()).toBeNull();
    expect(changes()).toEqual([]);
  });

  test("the console recommendation chip changes only the draft", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Рекомендация консоли: ru");
    expect(advisorFrames(socket)).toEqual([]);
    expect(changes()).toEqual(['project.json → language "ru"×']);
  });

  test("Cancel, another parameter and another provider cancel the pending ask", () => {
    const { socket, panel } = renderParameters();
    press(panel(), "Подобрать для language");
    const first = socket.request("advisor.ask");
    press(panel(), "Отменить");
    expect(socket.request("advisor.cancel")).toMatchObject({ type: "advisor.cancel", request_id: first.id });
    press(panel(), "Подобрать для language");
    const second = socket.request("advisor.ask");
    act(() => fireEvent.click(document.querySelector('[data-param="project.json:branch_pattern"]')!));
    expect(socket.request("advisor.cancel")).toMatchObject({ request_id: second.id });
    expect(socket.request("advisor.ask")).toBe(second);
    press(panel(), "Подобрать для branch_pattern");
    const third = socket.request("advisor.ask");
    expect(third.path).toEqual(["branch_pattern"]);
    provider(panel(), "Claude");
    expect(socket.request("advisor.cancel")).toMatchObject({ request_id: third.id });
    // A late answer of a cancelled ask is not shown.
    act(() => socket.reply({ v: 1, id: third.id, type: "advisor.ask", ok: true, outcome: "advice", advice: { value: "x", why: "w", impact: "i", comparison: [] } }));
    expect(advice()).toBeNull();
  });
});
