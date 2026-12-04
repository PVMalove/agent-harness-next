/* Agent activity in the real build over a mocked socket: the sessions on the left, the route and
   the session tabs of the TUI on the right (#1388), at 1440 and 390 px without horizontal overflow.

   Manual mockup-match checklist (docs/design/web-console-mockups, #agent-activity; PR body):
   - [ ] Заголовок «Ход работы», подзаголовок о том, что внутренние рассуждения не показываются,
         кнопка «Оркестрация» справа, как в .page-title.work-title макета.
   - [ ] Панель «Сессии» слева на всю высоту сетки: заголовок batch одной строкой (задача · batch ·
         дата) с одной корзиной, строка .work-row — значок статуса, роль, dispatch, дата без года и
         время работы; статусы, задача, роль и корзина выбранной задачи в одной строке .work-filters.
   - [ ] Справа «Маршрут сессии» — только схема шагов без статуса в шапке, под ним вкладки как в TUI: «Сессия»,
         «События», «Хронология batch», «Выполнение», «Доступы».
   - [ ] «Сессия» — чат: сообщения ИИ пузырями с аватаром роли, вызов инструмента строкой
         со свёрнутым результатом, итог и ошибка карточками; прокрутка внутри вкладки.
   - [ ] «События» — строка на шаг со значком вида, фильтр видов и легенда.
   - [ ] Нет thinking, входов инструментов и сырого JSON.
   - [ ] Плашек KPI нет; источники шагов — два компактных чипа в шапке рядом с кнопками.
   - [ ] Маршрут и вкладки — одна панель; шаги маршрута появляются по очереди, живой шаг «дышит».
   - [ ] Страница помещается в окно без прокрутки; на 390 px сетка в одну колонку,
         горизонтального скролла нет. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as unknown;
const HOME = read("home-snapshot.json");
const FEED = read("live-steps.json") as { roster: Body; steps: Body; later: Body };

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

const WORKER_STEPS = [
  { kind: "output", text: "Смотрю тесты сервера" },
  { kind: "tool", text: "Read" },
  { kind: "tool-result", text: "line 1\nline 2", thinking: "THINK-SECRET" },
  { kind: "error", text: "Тест упал" },
  { kind: "result", text: "Тесты сервера прошли" },
];

const CONTEXT = {
  role: "developer",
  runtime: "claude",
  model: "claude-opus-5-5",
  effort: "high",
  access_mode: "container",
  runtime_session_id: "sess-1",
  snapshot_commit: "0123456789ab",
  worktree: "issue-885-x",
  failure_kind: "",
  failure_error: "",
  readiness: [
    { name: "Checkout", state: "ok" },
    { name: "Git metadata", state: "skipped" },
    { name: "Ledger / inbox", state: "skipped" },
    { name: "Self-report", state: "ok" },
  ],
};

/** Answers Home, the step feed and the reads of the session tabs. */
async function mockSocket(page: Page, roster: Body = FEED.roster) {
  const subscriptions: Body[] = [];
  const reads: Body[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const id = request.id;
      if (request.type === "home.snapshot") {
        send(ws, { id, type: "home.snapshot", cached: true, age_seconds: 3, snapshot: HOME });
      } else if (request.type === "steps.subscribe") {
        subscriptions.push(request);
        send(ws, { id, type: "steps.subscribe", ...roster });
        send(ws, { id, type: "steps.subscribe", ...FEED.steps });
      } else if (request.type === "worker.steps") {
        reads.push(request);
        const steps = Number(request.offset) === 0 ? WORKER_STEPS : [];
        const page = {
          dispatch_id: request.dispatch_id,
          source: "structured",
          structure: "available",
          state: "connected",
          reason: null,
          message: "",
          offset: Number(request.offset) + 400,
          reset: false,
          more: false,
          last_step_age_seconds: 1,
          steps,
        };
        send(ws, { id, type: "worker.steps", page });
      } else if (request.type === "worker.context") {
        send(ws, { id, type: "worker.context", context: { ...CONTEXT, dispatch_id: request.dispatch_id } });
      }
    });
  });
  return { subscriptions, reads };
}

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.clock.setFixedTime(new Date("2026-11-06T10:35:00Z"));
  await page.goto(`${base()}/#/agent-activity`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator("#work-chat .chat-msg")).toHaveCount(1);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const tabs = (page: Page) => page.locator("#work-session");

test("the session tabs read the selected session: chat, events with a filter, access", async ({ page }) => {
  const feed = await mockSocket(page);
  await open(page, 1440);
  expect(feed.subscriptions).toHaveLength(1);
  await expect(tabs(page).getByRole("tab")).toHaveText(["Сессия", "События", "Хронология batch", "Выполнение", "Доступы"]);
  const chat = page.locator("#work-chat");
  await expect(chat.locator(".chat-bubble").first()).toHaveText("Смотрю тесты сервера");
  await expect(chat.locator(".chat-tool summary")).toHaveText("line 1 · ещё 1 строк");
  await expect(chat.locator(".chat-card")).toHaveCount(2);
  await expect(chat).not.toContainText("THINK-SECRET");

  await tabs(page).getByRole("tab", { name: "События" }).click();
  // A tool call and what it returned are one event of the timeline (#1388).
  await expect(page.locator("#work-steps .work-event")).toHaveCount(4);
  await expect(page.locator("#work-steps")).not.toContainText("{");
  await expect(page.locator("#work-steps")).not.toContainText("THINK-SECRET");
  await tabs(page).getByLabel("Фильтр событий").selectOption("tool");
  await expect(page.locator("#work-steps .work-event-head")).toHaveText(["1 · инструмент · Read"]);
  await expect(page.locator("#work-steps .work-event-text")).toHaveText(["line 1\nline 2"]);

  await tabs(page).getByRole("tab", { name: "Доступы" }).click();
  await expect(page.locator("#work-access .work-access-facts dt")).toHaveCount(9);
  await expect(page.locator("#work-access .work-readiness li")).toHaveCount(4);

  await page.locator('[data-dispatch="dispatch-rev"]').click();
  await expect.poll(() => feed.reads.at(-1)?.dispatch_id).toBe("dispatch-rev");
  expect(feed.reads.at(-1)?.offset).toBe(0);
});

test("a task, a batch and a dispatch each carry one trash icon", async ({ page }) => {
  await mockSocket(page);
  await open(page, 1440);
  const heads = page.locator("[data-batch-title]");
  const count = await heads.count();
  expect(count).toBeGreaterThan(0);
  for (let index = 0; index < count; index += 1) await expect(heads.nth(index).locator(".work-trash")).toHaveCount(1);
  await expect(page.locator('.work-filters [data-trash="ticket"]')).toHaveCount(0);
  const ticket = page.locator("#work-ticket");
  const value = await ticket.locator("option").nth(1).getAttribute("value");
  await ticket.selectOption(value!);
  await expect(page.locator('.work-filters [data-trash="ticket"]')).toHaveCount(1);
});

test("a long session list scrolls inside its panel, never the window", async ({ page }) => {
  // The hidden status label of a row deep in the list must not stretch the document (#1388).
  const first = (FEED.roster as { dispatches: Body[] }).dispatches[0];
  const dispatches = Array.from({ length: 80 }, (_, index) => ({
    ...first,
    dispatch_id: `dispatch-${index}`,
    batch_id: `batch-${Math.floor(index / 5)}`,
    ticket: `#${1300 + Math.floor(index / 10)}`,
  }));
  await mockSocket(page, { ...FEED.roster, dispatches });
  await open(page, 1440);
  await expect(page.locator(".work-sessions .work-row")).toHaveCount(80);
  expect(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true);
});

for (const width of [1440, 390]) {
  test(`agent activity at ${width} px`, async ({ page }) => {
    await mockSocket(page);
    await open(page, width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await expect(page.locator(".work-sessions .work-row")).toHaveCount(7);
    const wide = await page
      .locator(".work-page .panel")
      .evaluateAll((items) => items.filter((item) => item.scrollWidth > item.clientWidth + 1).map((item) => item.className));
    expect(wide).toEqual([]);
    if (width > 980) {
      // The page fits the window; the chips and pickers share one row.
      const fits = await page.evaluate(() => {
        const main = document.querySelector("main#content") as HTMLElement;
        return main.scrollHeight <= main.clientHeight + 1 && document.documentElement.scrollHeight <= innerHeight;
      });
      expect(fits).toBe(true);
      // The date and the run time of every session row start at one left edge.
      const lefts = await page
        .locator(".work-sessions .work-row .work-moment")
        .evaluateAll((items) => [...new Set(items.map((item) => Math.round(item.getBoundingClientRect().left)))]);
      expect(lefts).toHaveLength(1);
      const tops = await page
        .locator(".work-filters :is(.chips, select)")
        .evaluateAll((items) => items.map((item) => Math.round(item.getBoundingClientRect().top)));
      expect(Math.max(...tops) - Math.min(...tops)).toBeLessThanOrEqual(8);
      const chat = await page.locator("#work-chat").evaluate((node) => getComputedStyle(node).overflowY);
      expect(chat).toBe("auto");
    }
  });
}
