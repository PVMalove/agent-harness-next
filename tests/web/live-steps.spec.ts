/* «Ход работы» (v4 R6) in the real build over a mocked socket: the sessions island on the left, the
   session island with its route and tabs on the right, at 1440 and 390 px without overflow. DOM
   assertions only; the owner accepts the look by hand against
   .harness/.sandboxes/v4/agent-activity.html:
   - [ ] Шапка: «Ход работы», подзаголовок, вкладки-пилюли «Обзор · Таймлайн · Статистика» и «Обновить».
   - [ ] «Сессии»: «N из M», чипы статусов, выбор задачи и роли, группы batch (задача · batch · дата)
         с корзиной только при наведении на заголовок batch; строка — статус, значок роли, роль,
         dispatch, runtime и вид лога, ⎇ коммиты, время работы и момент; внизу источники шагов.
   - [ ] Справа: заголовок сессии с веткой, временем и runtime, маршрут Architect › … › PR с пульсом
         живого шага, вкладки «Сессия · События · Коммиты · Repo Map · Хронология batch · Выполнение · Доступы».
   - [ ] Нет thinking, входов инструментов и сырого JSON; длинные списки прокручиваются внутри панелей. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as unknown;
const HOME = read("home-snapshot.json");
const FEED = read("live-steps.json") as { roster: Body & { dispatches: Body[] }; steps: Body; later: Body };
const COMMITS = read("batch-commits.json") as Body;
const MAP = read("context-map.json") as Body;
const TIMELINE = read("reports-timeline.json") as Body;
const ORCH = read("orch-snapshot.json") as Body;

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));
const paged = (ws: WebSocketRoute, id: unknown, type: string, value: unknown) => {
  const text = JSON.stringify(value);
  send(ws, { id, type, snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 0 });
};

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

/** Answers Home, the ledger, the step feed and the reads of the session island; counts the
    requests that were unanswered at once, as the server's limit of four does. */
async function mockSocket(page: Page, roster: Body = FEED.roster) {
  const subscriptions: Body[] = [];
  const reads: Body[] = [];
  const sent: string[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      const id = request.id;
      const type = String(request.type);
      sent.push(type);
      if (type === "home.snapshot") {
        send(ws, { id, type, cached: true, age_seconds: 3, snapshot: HOME });
      } else if (type === "orchestration.snapshot") paged(ws, id, type, ORCH);
      else if (type === "batch.commits") paged(ws, id, type, COMMITS);
      else if (type === "context_package.map") paged(ws, id, type, MAP);
      else if (type === "reports.timeline") paged(ws, id, type, TIMELINE);
      else if (type === "reports.report") {
        ws.send(JSON.stringify({ v: 1, id, type, ok: false, error: { code: "not_found", message: "" } }));
      }
      else if (type === "steps.subscribe") {
        subscriptions.push(request);
        send(ws, { id, type, ...roster });
        send(ws, { id, type, ...FEED.steps });
      } else if (type === "worker.steps") {
        reads.push(request);
        const steps = Number(request.offset) === 0 ? WORKER_STEPS : [];
        const body = {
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
        send(ws, { id, type, page: body });
      } else if (type === "worker.context") {
        send(ws, { id, type, context: { ...CONTEXT, dispatch_id: request.dispatch_id } });
      } else if (type === "decisions.snapshot") {
        send(ws, { id, type, snapshot: { version: 1, items: [], total: 0, unavailable: false } });
      } else if (type === "job.catalog") send(ws, { id, type, commands: [], cancel_reason: "" });
      else if (type === "job.list") send(ws, { id, type, jobs: [] });
    });
  });
  return { subscriptions, reads, sent };
}

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.clock.setFixedTime(new Date("2026-11-06T10:35:00Z"));
  await page.goto(`${base()}/#/agent-activity`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator('#work-chat .ds-aa-step[data-kind="output"]')).toHaveCount(1);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const island = (page: Page) => page.locator("#work-session");
const tab = (page: Page, name: string) => island(page).getByRole("tab", { name: new RegExp(name) });

test("the session island reads the shown session: thread, events with a filter, commits, Repo Map, access", async ({ page }) => {
  const feed = await mockSocket(page);
  await open(page, 1440);
  expect(feed.subscriptions).toHaveLength(1);
  await expect(island(page).locator(".ds-pipe-label")).toHaveText(["Сессия", "События", "Коммиты", "Repo Map", "Хронология batch", "Выполнение", "Доступы"]);
  const chat = page.locator("#work-chat");
  await expect(chat.locator('.ds-aa-step[data-kind="output"] .ds-aa-step-text')).toHaveText("Смотрю тесты сервера");
  await expect(chat.locator(".ds-aa-tool .ds-aa-verb")).toHaveText("Read");
  await expect(chat.locator(".ds-aa-tool .ds-aa-arg")).toHaveText("line 1");
  await expect(chat).not.toContainText("THINK-SECRET");
  // Commits, map and chronology arrive one after another, and their counts stand in the tabs.
  await expect(tab(page, "Коммиты").locator(".ds-pipe-badge")).toHaveText("3");
  await expect(tab(page, "Хронология batch").locator(".ds-pipe-badge")).not.toBeEmpty();

  await tab(page, "События").click();
  await expect(page.locator("#work-steps .ds-aa-vtl-item")).toHaveCount(4);
  await expect(page.locator("#work-steps")).not.toContainText("{");
  await expect(page.locator("#work-steps")).not.toContainText("THINK-SECRET");
  await island(page).getByLabel("Фильтр событий").selectOption("tool");
  await expect(page.locator("#work-steps .ds-aa-vtl-title")).toHaveText(["#1 · инструмент · Read"]);
  await expect(page.locator("#work-steps .ds-aa-vtl-body")).toHaveText(["line 1\nline 2"]);

  await tab(page, "Коммиты").click();
  await expect(page.locator("#work-commits [data-sha]")).toHaveCount(3);
  // The batch/role switch stays in the head row: the Gantt bar's absolute `.ds-aa-seg` once
  // stretched it over the page.
  const scope = island(page).getByRole("group", { name: "Коммиты batch или роли" });
  const head = await island(page).locator(".ds-aa-git-head").boundingBox();
  const box = await scope.boundingBox();
  expect(await scope.evaluate((node) => getComputedStyle(node).position)).toBe("static");
  expect(box!.y).toBeGreaterThanOrEqual(head!.y - 1);
  expect(box!.y + box!.height).toBeLessThanOrEqual(head!.y + head!.height + 1);
  await tab(page, "Repo Map").click();
  await expect(page.locator('#work-repomap [data-step="1"] [data-path]')).toHaveCount(3);
  await expect(page.locator("#work-open-repomap")).toHaveAttribute("href", "#/repo-map");

  await tab(page, "Доступы").click();
  await expect(page.locator("#work-access .ds-aa-fact dt")).toHaveCount(9);
  await expect(page.locator("#work-access .ds-aa-readiness li")).toHaveCount(4);

  await page.locator('.ds-aa-row[data-dispatch="dispatch-rev"]').click();
  await expect.poll(() => feed.reads.at(-1)?.dispatch_id).toBe("dispatch-rev");
  expect(feed.reads.at(-1)?.offset).toBe(0);
});

test("only a batch header carries a trash icon, shown on hover", async ({ page }) => {
  await mockSocket(page);
  await open(page, 1440);
  const heads = page.locator("[data-batch-title]");
  const count = await heads.count();
  expect(count).toBeGreaterThan(0);
  for (let index = 0; index < count; index += 1) await expect(heads.nth(index).locator(".ds-aa-trash")).toHaveCount(1);
  await expect(page.locator(".ds-aa-trash")).toHaveCount(count);
  // The fixture's batches are open: the trash is disabled, hidden until its header is hovered, then dimmed.
  const trash = heads.first().locator(".ds-aa-trash");
  await expect(trash).toBeDisabled();
  expect(await trash.evaluate((node) => getComputedStyle(node).opacity)).toBe("0");
  await heads.first().hover();
  await expect.poll(() => trash.evaluate((node) => getComputedStyle(node).opacity)).toBe("0.45");
});

test("a long session list scrolls inside its panel, never the window", async ({ page }) => {
  const first = FEED.roster.dispatches[0];
  const dispatches = Array.from({ length: 80 }, (_, index) => ({
    ...first,
    dispatch_id: `dispatch-${index}`,
    batch_id: `batch-${Math.floor(index / 5)}`,
    ticket: `#${1300 + Math.floor(index / 10)}`,
  }));
  await mockSocket(page, { ...FEED.roster, dispatches });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${base()}/#/agent-activity`);
  await expect(page.locator("#work-list .ds-aa-row")).toHaveCount(80);
  const list = await page.locator("#work-list").evaluate((node) => ({ overflowY: getComputedStyle(node).overflowY, scrolls: node.scrollHeight > node.clientHeight }));
  expect(list).toEqual({ overflowY: "auto", scrolls: true });
  expect(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true);
});

for (const width of [1920, 1440, 1280, 390]) {
  test(`agent activity at ${width} px`, async ({ page }) => {
    const feed = await mockSocket(page);
    await open(page, width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await expect(page.locator("#work-list .ds-aa-row")).toHaveCount(7);
    const wide = await page
      .locator(".ds-aa-page .ds-panel")
      .evaluateAll((items) => items.filter((item) => getComputedStyle(item).overflowX === "visible" && item.scrollWidth > item.clientWidth + 1).map((item) => item.id || item.className));
    expect(wide).toEqual([]);
    // The page never asked more than the screens it shows: the deletion's command panel waits for a marking.
    expect(feed.sent.filter((type) => type === "job.catalog")).toHaveLength(1);
    if (width > 980) {
      const fits = await page.evaluate(() => {
        const main = document.querySelector("main#content") as HTMLElement;
        return main.scrollHeight <= main.clientHeight + 1 && document.documentElement.scrollHeight <= innerHeight;
      });
      expect(fits).toBe(true);
      // The moment of every session row ends at one right edge.
      const rights = await page.locator("#work-list .ds-aa-at").evaluateAll((items) => [...new Set(items.map((item) => Math.round(item.getBoundingClientRect().right)))]);
      expect(rights).toHaveLength(1);
      const chat = await page.locator("#work-chat").evaluate((node) => getComputedStyle(node).overflowY);
      expect(chat).toBe("auto");
    }
  });
}

test("timeline supports keyboard expansion, visible focus, WCAG AA muted contrast, and no raw report text", async ({ page }) => {
  await mockSocket(page);
  await open(page, 1280);
  const summary = page.locator('#work-chat .ds-aa-step[data-kind="tool"] summary').first();
  await summary.focus();
  const focusOutline = await summary.evaluate((node) => getComputedStyle(node).outlineStyle);
  expect(focusOutline).not.toBe("none");
  await page.keyboard.press("Enter");
  await expect(page.locator('#work-chat .ds-aa-step[data-kind="tool"] details').first()).toHaveAttribute("open", "");
  // An expanded step must keep its full content height (flex: none) and never paint over the next step.
  const noOverlap = await page.evaluate(() => {
    const toolStep = document.querySelector('#work-chat .ds-aa-step[data-kind="tool"]') as HTMLElement;
    const detail = toolStep.querySelector(".ds-aa-row-detail") as HTMLElement;
    const nextStep = toolStep.nextElementSibling as HTMLElement | null;
    if (!nextStep) return true;
    return detail.getBoundingClientRect().bottom <= nextStep.getBoundingClientRect().top + 1;
  });
  expect(noOverlap).toBe(true);
  // Check computed WCAG AA contrast (>= 4.5:1) for muted row text against surface background.
  const contrast = await page.evaluate(() => {
    const parseRgb = (str: string) => {
      const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(str);
      return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [0, 0, 0];
    };
    const lum = ([r, g, b]: number[]) => {
      const f = (c: number) => {
        const s = c / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * f(r!) + 0.7152 * f(g!) + 0.0722 * f(b!);
    };
    const arg = document.querySelector('#work-chat .ds-aa-step-sub .ds-aa-arg') as HTMLElement;
    const panel = document.querySelector("#work-session") as HTMLElement;
    const l1 = lum(parseRgb(getComputedStyle(arg).color));
    const l2 = lum(parseRgb(getComputedStyle(panel).backgroundColor));
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  });
  expect(contrast).toBeGreaterThanOrEqual(4.5);
  // Key events have no colored dots: filled --ds-fg dot.
  const dotColors = await page.evaluate(() => {
    const keyDot = document.querySelector('#work-chat .ds-aa-step[data-kind="error"] .ds-aa-pin') as HTMLElement;
    const panel = document.querySelector("#work-session") as HTMLElement;
    return { dot: getComputedStyle(keyDot).backgroundColor, fg: getComputedStyle(panel).color };
  });
  expect(dotColors.dot).toBe(dotColors.fg);
  // Raw step text on result is never rendered.
  await expect(page.locator('#work-chat .ds-aa-step[data-kind="result"]')).not.toContainText("Тесты сервера прошли");
});
