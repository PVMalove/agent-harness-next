import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { draftRequest, holdsMask, leafChanges } from "../../harness/console/frontend/src/configuration/changes";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { parseConfiguration } from "../../harness/console/frontend/src/ws/projectScreens";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import CATALOG from "./fixtures/configuration-catalog.json";
import FACTS from "./fixtures/configuration-facts.json";
import CONFIGURATION from "./fixtures/configuration.json";
import SKILL_PROFILES from "./fixtures/skill-profiles.json";

function renderPage(value: unknown = CONFIGURATION, profiles: unknown = SKILL_PROFILES) {
  window.location.hash = "#/configuration";
  const client = createConsoleClient({
    url: "ws://127.0.0.1:1/ws",
    WebSocket: FakeSocket,
    timers: new ManualClock(),
    probeHealth: async () => false,
  });
  render(
    <LanguageProvider>
      <App client={client} />
    </LanguageProvider>,
  );
  const socket = FakeSocket.last;
  act(() => socket.open());
  const request = socket.request("configuration.snapshot");
  act(() => socket.reply(screenPage(request.id, "configuration.snapshot", JSON.stringify(value), { cached: true, age: 3 })));
  const skills = socket.request("skill_profiles.snapshot");
  act(() => socket.reply(screenPage(skills.id, "skill_profiles.snapshot", JSON.stringify(profiles))));
  const catalog = socket.sent.find((body) => body.type === "job.catalog");
  if (catalog) act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, ...CATALOG }));
  return { socket, request };
}

const fieldsPanel = () => document.querySelector("#configuration-fields") as HTMLElement;
const content = () => document.querySelector("main#content")?.textContent ?? "";
const starts = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "job.start");
const tab = (name: string) => act(() => fireEvent.click(screen.getByRole("tab", { name: new RegExp(name) })));
const button = (command: string) => document.querySelector(`[data-run="${command}"]`) as HTMLButtonElement;
const confirm = () => act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Запустить" })));
const fileButton = (name: string) => act(() => fireEvent.click(within(document.querySelector("#configuration-json") as HTMLElement).getByRole("button", { name })));
/** Opens the raw JSON editor of one file on the «Diff и версии» tab and types the document into it. */
const edit = (name: string, document: unknown) => {
  tab("Diff и версии");
  fileButton(name);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Править JSON" })));
  const text = typeof document === "string" ? document : JSON.stringify(document, null, 2);
  act(() => fireEvent.change(screen.getByRole("textbox", { name }), { target: { value: text } }));
};
/** A draft row as text: a list or a map is printed as indented lines, read back here as compact JSON. */
const changeRows = () =>
  [...document.querySelectorAll("#configuration-changes li")].map((item) => {
    const lines = [...item.querySelectorAll(".ds-cf-j-code")].map((line) => line.textContent ?? "");
    const head = item.querySelector("span")!.cloneNode(true) as HTMLElement;
    head.querySelector(".ds-cf-code")?.remove();
    return lines.length > 0 ? `${head.textContent}${JSON.stringify(JSON.parse(lines.join("")))}` : head.textContent;
  });
const param = (key: string) => document.querySelector(`[data-param="${key}"]`) as HTMLElement;
const PROJECT = CONFIGURATION.files["project.json"].document;
const WIZARD = [
  { group: "orchestrator", file: "orchestration.json", path: ["approval_policy"], label: "Политика согласования", type: "enum",
    choices: ["manual_all", "milestone", "low_risk", "auto"], default: "manual_all", minimum: null, description: "Политика согласования шагов.",
    recommendation: { value: "manual_all", reason: "Ручное согласование безопасно для первой настройки." } },
  { group: "project", file: "project.json", path: ["language"], label: "Язык отчётов", type: "enum", choices: ["ru", "en"], default: null, minimum: null, description: "",
    recommendation: null },
  { group: "qa", file: "orchestration.json", path: ["execution_policy", "qa_lease_seconds"], label: "Аренда QA lane, с", type: "integer",
    choices: [], default: 1800, minimum: 1, description: "Срок аренды QA lane в секундах.", recommendation: null },
  { group: "dispatch", file: "orchestration.json", path: ["execution_policy", "dispatch_poll_interval_seconds"], label: "Интервал опроса dispatch, с",
    type: "integer", choices: [], default: 5, minimum: 1, description: "", recommendation: null },
  { group: "hooks", file: "project.json", path: ["branch_pattern"], label: "Шаблон имени ветки", type: "string", choices: [], default: null, minimum: null, description: "",
    recommendation: null },
];
const VERSION_ID = "20261116T101500Z-0123456789ab";
const VERSIONS = [
  { id: VERSION_ID, created_at: "2026-11-16T10:15:00+00:00", description: "перед QA", files: ["project.json"], package_version: "2.1.0", problem: "" },
];

describe("the Configuration route", () => {
  beforeEach(() => FakeSocket.reset());

  test("has six pill tabs: Overview, Adapters, Parameters, Skill profiles, Standards, Diff and versions", () => {
    renderPage({ ...CONFIGURATION, wizard: WIZARD, versions: VERSIONS });
    expect(screen.getAllByRole("tab").map((item) => item.textContent)).toEqual(["1Обзор", "2Адаптеры1/3", "3Параметры5", "4Профили скиллов2", "5Стандарты", "6Diff и версии1"]);
    expect(document.querySelectorAll("main [role=tablist]")).toHaveLength(1);
    expect(document.querySelector("main [role=tablist]")?.className).toBe("ds-pipe");
    expect([...document.querySelectorAll("#configuration-file-state .ds-cf-pill")].map((item) => item.textContent)).toEqual(["project.json", "orchestration.json", "skill-profiles.json", "standards.json"]);
  });

  test("shows every fact the TUI shows on the Adapters tab and the store root on Diff and versions", () => {
    renderPage();
    const store = CONFIGURATION.store_root;
    tab("Адаптеры");
    // The TUI glyph of a state is the dot of the web pill.
    const facts = (FACTS as string[]).filter((fact) => fact !== store).map((fact) => fact.replace(/^[✔⚠○] /, ""));
    expect(facts.filter((fact) => !content().includes(fact))).toEqual([]);
    tab("Diff и версии");
    expect(content()).toContain(store);
    expect(content()).toContain("Восстановление версии доступно в TUI.");
  });

  test("the overview lists the files with the hook policy, the key policies and the section commands", () => {
    renderPage({ ...CONFIGURATION, wizard: WIZARD });
    const actions = [...document.querySelectorAll(".ds-page-head .ds-head-actions > :is(button, a)")];
    expect(actions.map((item) => item.textContent?.trim())).toEqual(["Проверить", "Экспорт"]);
    const rows = [...document.querySelectorAll("#configuration-files [data-file]")];
    expect(rows.map((row) => row.getAttribute("data-file"))).toEqual(["project.json", "orchestration.json", "skill-profiles.json", "hook-policy.json", "standards.json", "runtime-store"]);
    const hooks = document.querySelector('#configuration-files [data-file="hook-policy.json"]')?.textContent ?? "";
    expect(hooks).toContain("standard");
    expect(hooks).toContain("3 критичных guard");
    expect([...document.querySelectorAll("#configuration-commands [data-command]")].map((item) => item.getAttribute("data-command"))).toContain("configuration-skill-profiles");
    act(() => fireEvent.click(document.querySelector('#configuration-policy [data-param="project.json:branch_pattern"]')!));
    expect(screen.getByRole("tab", { name: /Параметры/ }).getAttribute("aria-selected")).toBe("true");
    expect(param("project.json:branch_pattern").hasAttribute("data-active")).toBe(true);
  });

  test("the adapters tab names the CLI each adapter starts and runs the update behind the dialog", () => {
    const { socket } = renderPage();
    tab("Адаптеры");
    const row = (path: string) => document.querySelector(`[data-adapter="${path}"]`)?.textContent ?? "";
    expect(row(".harness/adapters/claude_worker.py")).toContain("CLI claude: найден в PATH");
    expect(row(".harness/adapters/codex_worker.py")).toContain("CLI codex: не найден в PATH");
    expect(row(".harness/adapters/worker_write_probe.py")).toContain("CLI: встроен");
    expect(document.querySelector("#configuration-adapter-diagnosis")?.textContent).toContain("codex_worker");
    act(() => fireEvent.click(button("configuration-adapters")));
    confirm();
    expect(starts(socket).at(-1)).toMatchObject({
      command_id: "configuration-adapters",
      values: { request: JSON.stringify({ fingerprint: "f".repeat(64) }) },
      confirmed: true,
    });
  });

  test("the leaf change set is that of the TUI draft; an untouched masked secret is not sent", () => {
    const edited = { ...PROJECT, tracker: { ...PROJECT.tracker, kind: "gitlab" }, qa_gate_commands: ["make lint", "make test"] };
    const { branch_pattern: _removed, ...rest } = edited;
    expect(leafChanges(PROJECT, rest, "project.json")).toEqual([
      { file: "project.json", path: ["branch_pattern"], remove: true },
      { file: "project.json", path: ["qa_gate_commands"], value: ["make lint", "make test"] },
      { file: "project.json", path: ["tracker", "kind"], value: "gitlab" },
    ]);
    expect(holdsMask({ a: ["••••••"] })).toBe(true);
    expect(draftRequest([], {}, "")).toBe('{"changes":[],"expected":{},"description":""}');
  });

  test("a JSON edit is applied from Diff and versions with only the changed file's digest after a confirmation", () => {
    const { socket } = renderPage();
    tab("Diff и версии");
    expect(button("configuration-apply").disabled).toBe(true);
    expect(within(screen.getByRole("group", { name: "Файл" })).getAllByRole("button").map((item) => item.textContent)).toEqual(["project.json", "orchestration.json"]);
    edit("project.json", { ...PROJECT, tracker: { ...PROJECT.tracker, kind: "gitlab" } });
    expect(starts(socket)).toEqual([]);
    expect(changeRows()).toEqual(['project.json → tracker.kind "gitlab"']);
    act(() => fireEvent.click(button("configuration-apply")));
    act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Отмена" })));
    expect(starts(socket)).toEqual([]);
    act(() => fireEvent.click(button("configuration-apply")));
    confirm();
    const [start] = starts(socket);
    expect(start).toMatchObject({ command_id: "configuration-apply", confirmed: true });
    expect(JSON.parse(String((start!.values as Record<string, string>).request))).toEqual({
      changes: [{ file: "project.json", path: ["tracker", "kind"], value: "gitlab" }],
      expected: { "project.json": "d".repeat(64) },
      description: "",
    });
  });

  test("a change is dropped from the draft with its own button", () => {
    renderPage();
    edit("project.json", { ...PROJECT, tracker: { ...PROJECT.tracker, kind: "gitlab" }, language: "en" });
    expect(changeRows()).toHaveLength(2);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Убрать правку tracker.kind" })));
    expect(changeRows()).toEqual(['project.json → language "en"']);
  });

  test("a mask typed into a value and broken JSON are refused in the page", () => {
    const { socket } = renderPage();
    edit("orchestration.json", { roles: { developer: { model: "••••••" } } });
    expect(content()).toContain("Скрытое значение нельзя записать: введите его заново");
    expect(button("configuration-save-draft").disabled).toBe(true);
    act(() => fireEvent.change(screen.getByRole("textbox", { name: "orchestration.json" }), { target: { value: "{" } }));
    expect(button("configuration-apply").disabled).toBe(true);
    expect(starts(socket)).toEqual([]);
  });

  test("the current version and a pending write each run behind the dialog", () => {
    const { socket } = renderPage({ ...CONFIGURATION, transaction_pending: true });
    tab("Адаптеры");
    expect(button("configuration-adapters").disabled).toBe(true);
    act(() => fireEvent.click(button("configuration-recover")));
    confirm();
    expect(starts(socket).at(-1)).toMatchObject({ command_id: "configuration-recover", values: {}, confirmed: true });
    FakeSocket.reset();
    document.body.innerHTML = "";
    const next = renderPage();
    tab("Diff и версии");
    act(() => fireEvent.click(button("configuration-save-current")));
    confirm();
    expect(starts(next.socket).at(-1)).toMatchObject({
      command_id: "configuration-save-current",
      values: { request: '{"description":""}' },
      confirmed: true,
    });
  });

  test("a Parameters answer and the console recommendation change only the draft; Diff and versions writes it", () => {
    const { socket } = renderPage({ ...CONFIGURATION, wizard: WIZARD });
    tab("Параметры");
    const tree = screen.getByRole("tree");
    expect(within(tree).getAllByRole("treeitem").map((item) => item.querySelector(".ds-cf-t-label")?.textContent)).toEqual([
      "orchestration.json", "корневые ключи", "execution_policy", "project.json", "корневые ключи",
    ]);
    expect(document.querySelector("#configuration-fields-title")?.textContent).toBe("$ (root)");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Справка: Политика согласования" })));
    expect(document.querySelector("#configuration-recommendation-orchestration\\.json\\:approval_policy")?.textContent).toContain("Ручное согласование безопасно");
    expect(document.querySelectorAll("#configuration-fields [data-run]")).toHaveLength(0);
    act(() => fireEvent.click(within(param("orchestration.json:approval_policy")).getByRole("button", { name: "Принять рекомендацию" })));
    expect(document.querySelector("#configuration-live-json")?.textContent).toContain('"approval_policy": "manual_all"');
    act(() => fireEvent.click(within(tree).getByRole("treeitem", { name: /execution_policy/ })));
    expect(document.querySelector("#configuration-fields-title")?.textContent).toBe("$.execution_policy");
    act(() => fireEvent.change(screen.getByLabelText("Аренда QA lane, с"), { target: { value: "900" } }));
    expect(starts(socket)).toEqual([]);
    tab("Diff и версии");
    expect(changeRows()).toEqual([
      'orchestration.json → approval_policy "manual_all"',
      "orchestration.json → execution_policy {\"qa_lease_seconds\":900}",
    ]);
    act(() => fireEvent.click(button("configuration-apply")));
    confirm();
    const [start] = starts(socket);
    expect(start).toMatchObject({ command_id: "configuration-apply", confirmed: true });
    expect(JSON.parse(String((start!.values as Record<string, string>).request))).toMatchObject({
      expected: { "orchestration.json": CONFIGURATION.files["orchestration.json"].digest },
      description: "",
    });
  });

  test("a parameter is reset to the served value with Reset", () => {
    renderPage({ ...CONFIGURATION, wizard: WIZARD });
    tab("Параметры");
    act(() => fireEvent.change(screen.getByLabelText("Политика согласования"), { target: { value: "auto" } }));
    expect(param("orchestration.json:approval_policy").hasAttribute("data-dirty")).toBe(true);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Сбросить" })));
    expect(param("orchestration.json:approval_policy").hasAttribute("data-dirty")).toBe(false);
    tab("Diff и версии");
    expect(changeRows()).toEqual([]);
  });

  // Review of PR #1186: the controlled number field snapped back on Backspace and swallowed "-".
  test("a number field can be emptied and retyped; only a valid number reaches the draft", () => {
    renderPage({ ...CONFIGURATION, wizard: WIZARD });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getByRole("treeitem", { name: /execution_policy/ })));
    const field = screen.getByLabelText("Аренда QA lane, с") as HTMLInputElement;
    act(() => fireEvent.change(field, { target: { value: "" } }));
    expect(field.value).toBe("");
    act(() => fireEvent.change(field, { target: { value: "-" } }));
    expect(field.value).toBe("-");
    expect(field.getAttribute("aria-invalid")).toBe("true");
    act(() => fireEvent.change(field, { target: { value: "1200" } }));
    expect(field.value).toBe("1200");
    expect(field.getAttribute("aria-invalid")).toBeNull();
    tab("Diff и версии");
    expect(changeRows()).toEqual(["orchestration.json → execution_policy {\"qa_lease_seconds\":1200}"]);
  });

  test("a list setting is a JSON field: broken text is refused, a valid list reaches the draft", () => {
    const list = { group: "project", file: "project.json", path: ["qa_gate_commands"], label: "qa_gate_commands", type: "array", choices: [], default: null, minimum: null, description: "", recommendation: null };
    renderPage({ ...CONFIGURATION, wizard: [...WIZARD, list] });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getAllByRole("treeitem", { name: /корневые ключи/ })[1]!));
    const field = screen.getByLabelText("qa_gate_commands") as HTMLTextAreaElement;
    act(() => fireEvent.change(field, { target: { value: '["make test"' } }));
    expect(field.getAttribute("aria-invalid")).toBe("true");
    act(() => fireEvent.change(field, { target: { value: '["make lint", "make test"]' } }));
    expect(field.getAttribute("aria-invalid")).toBeNull();
    tab("Diff и версии");
    expect(changeRows().join(" ")).toContain("qa_gate_commands");
  });

  test("a list of scalars is edited one item per line; a bad line is refused, a good text reaches the draft", () => {
    const list = { group: "project", file: "project.json", path: ["qa_gate_commands"], label: "qa_gate_commands", type: "array", item_type: "string", choices: [], default: null, minimum: null, description: "", recommendation: null };
    const numbers = { group: "project", file: "project.json", path: ["story_points", "scale"], label: "scale", type: "array", item_type: "integer", choices: [], default: null, minimum: null, description: "", recommendation: null };
    renderPage({ ...CONFIGURATION, wizard: [...WIZARD, list, numbers] });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getAllByRole("treeitem", { name: /корневые ключи/ })[1]!));
    const field = screen.getByLabelText("qa_gate_commands") as HTMLTextAreaElement;
    act(() => fireEvent.change(field, { target: { value: "make lint\nmake test" } }));
    expect(field.getAttribute("aria-invalid")).toBeNull();
    tab("Diff и версии");
    expect(changeRows().join(" ")).toContain('qa_gate_commands');
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getByRole("treeitem", { name: /story_points/ })));
    const scale = screen.getByLabelText("scale") as HTMLTextAreaElement;
    act(() => fireEvent.change(scale, { target: { value: "1\n2\nx" } }));
    expect(scale.getAttribute("aria-invalid")).toBe("true");
  });

  test("the fields of an object follow the order of the file, then the catalog order", () => {
    const base = { group: "project", file: "project.json", label: "", type: "integer", choices: [], default: null, minimum: null, description: "", recommendation: null };
    const wizard = ["scale", "fast_threshold", "gray_zone", "full_threshold"].map((key) => ({ ...base, path: ["story_points", key], label: key }));
    const document = { ...PROJECT, story_points: { fast_threshold: 3, full_threshold: 5, gray_zone: 4 } };
    renderPage({ ...CONFIGURATION, files: { ...CONFIGURATION.files, "project.json": { ...CONFIGURATION.files["project.json"], document } }, wizard });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getByRole("treeitem", { name: /story_points/ })));
    const order = [...fieldsPanel().querySelectorAll("[data-param]")].map((item) => item.getAttribute("data-param"));
    expect(order).toEqual(["fast_threshold", "full_threshold", "gray_zone", "scale"].map((key) => `project.json:story_points.${key}`));
  });

  test("a JSON edit and a Parameters answer share one draft", () => {
    renderPage({ ...CONFIGURATION, wizard: WIZARD });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getAllByRole("treeitem", { name: /корневые ключи/ })[1]!));
    act(() => fireEvent.change(screen.getByLabelText("Шаблон имени ветки"), { target: { value: "feature/{id}" } }));
    tab("Diff и версии");
    fileButton("project.json");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Править JSON" })));
    expect((screen.getByRole("textbox", { name: "project.json" }) as HTMLTextAreaElement).value).toContain('"branch_pattern": "feature/{id}"');
    expect(changeRows()).toEqual(['project.json → branch_pattern "feature/{id}"']);
  });

  test("without a wizard catalog the Parameters tab says why", () => {
    renderPage({ ...CONFIGURATION, wizard: null });
    tab("Параметры");
    expect(document.querySelector("#configuration-wizard")?.textContent).toContain("Каталог параметров не получен");
  });

  test("the history lists the versions and shows the JSON of the selected one", () => {
    const { socket } = renderPage({ ...CONFIGURATION, versions: VERSIONS });
    tab("Diff и версии");
    const row = document.querySelector(`[data-version="${VERSION_ID}"]`) as HTMLElement;
    expect(row.getAttribute("aria-pressed")).toBe("false");
    act(() => fireEvent.click(row));
    expect(row.getAttribute("aria-pressed")).toBe("true");
    const asked = socket.sent.filter((body) => body.type === "configuration.snapshot" && (body.params as Record<string, unknown> | undefined)?.version === VERSION_ID || body.version === VERSION_ID);
    expect(asked).toHaveLength(1);
    const version = {
      id: VERSION_ID,
      error: "",
      files: {
        "project.json": { exists: true, digest: "a".repeat(64), document: { language: "ru", tracker: { token: "••••••" } }, error: "" },
        "orchestration.json": { exists: false, digest: "", document: {}, error: "" },
      },
    };
    act(() => socket.reply(screenPage(asked[0]!.id, "configuration.snapshot", JSON.stringify({ ...CONFIGURATION, versions: VERSIONS, version }))));
    const shown = document.querySelector("#configuration-version-json")?.textContent ?? "";
    expect(shown).toContain('"language": "ru"');
    expect(shown).toContain("••••••");
    expect(shown).toContain("Файла нет в этой версии");
  });

  test("a version that cannot be read is a clear error, not an empty panel", () => {
    const { socket } = renderPage({ ...CONFIGURATION, versions: VERSIONS });
    tab("Diff и версии");
    act(() => fireEvent.click(document.querySelector(`[data-version="${VERSION_ID}"]`)!));
    const asked = socket.sent.filter((body) => body.type === "configuration.snapshot" && body.version === VERSION_ID).at(-1)!;
    const version = { id: VERSION_ID, error: `Версия «${VERSION_ID}» не найдена в .harness/config_versions.`, files: {} };
    act(() => socket.reply(screenPage(asked.id, "configuration.snapshot", JSON.stringify({ ...CONFIGURATION, versions: VERSIONS, version }))));
    const alert = document.querySelector("#configuration-version-error");
    expect(alert?.getAttribute("role")).toBe("alert");
    expect(alert?.textContent).toContain("не найдена в .harness/config_versions");
  });

  test("without the schema no file can be written", () => {
    renderPage({ ...CONFIGURATION, schema_installed: false });
    expect(content()).toContain("Сначала установите engineering-suite или backend-orchestration через меню подключения проекта");
    tab("Diff и версии");
    expect(button("configuration-apply").disabled).toBe(true);
  });
});

describe("the hook policy and the adapter CLI facts", () => {
  test("are parsed when present and refused when malformed", () => {
    expect(parseConfiguration(CONFIGURATION)?.hook_policy).toMatchObject({ profile: "standard", critical_guards: 3, hooks: 2 });
    expect(parseConfiguration(CONFIGURATION)?.adapter_cli?.map((item) => item.found)).toEqual([true, false, null]);
    const { hook_policy: _policy, adapter_cli: _cli, ...older } = CONFIGURATION;
    expect(parseConfiguration(older)).not.toBeNull();
    expect(parseConfiguration({ ...CONFIGURATION, hook_policy: { ...CONFIGURATION.hook_policy, hooks: "2" } })).toBeNull();
    expect(parseConfiguration({ ...CONFIGURATION, adapter_cli: [{ path: "a", cli: "x", found: true, extra: 1 }] })).toBeNull();
  });
});

describe("the Skill profiles tab", () => {
  beforeEach(() => FakeSocket.reset());

  const json = () => [...document.querySelectorAll("#configuration-skill-code .ds-cf-j-code")].map((line) => line.textContent).join("\n");
  const budget = (runtime: string) => document.querySelector(`#configuration-skill-profile [data-runtime="${runtime}"] .ds-cf-bnum`)?.textContent;

  test("a role profile and the skill set change the JSON draft and the estimate, never the file", () => {
    const { socket } = renderPage();
    tab("Профили скиллов");
    expect(button("configuration-skill-profiles").disabled).toBe(true);
    expect(budget("claude")).toMatch(/^39 \/ 5\s000$/);
    act(() => fireEvent.change(screen.getByLabelText("Профиль developer"), { target: { value: "review" } }));
    expect(json()).toContain('"developer": "review"');
    expect(document.querySelector("#configuration-skill-lock")?.textContent).toBe("lock устареет");
    act(() => fireEvent.click(screen.getByRole("button", { name: /^gamma/ })));
    expect(screen.getByRole("alert").textContent).toBe("Профиль не может стать пустым");
    act(() => fireEvent.click(screen.getByRole("button", { name: /^beta/ })));
    expect(json()).toMatch(/"review": \{\s*"skills": \[\s*"gamma",\s*"beta"/);
    expect(budget("claude")).toBe("39 / 100");
    expect(starts(socket)).toEqual([]);
  });

  test("the profiles are read only after the configuration snapshot answers, also on a refresh", () => {
    window.location.hash = "#/configuration";
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: new ManualClock(), probeHealth: async () => false });
    render(
      <LanguageProvider>
        <App client={client} />
      </LanguageProvider>,
    );
    const socket = FakeSocket.last;
    act(() => socket.open());
    const asked = (type: string) => socket.sent.filter((body) => body.type === type).length;
    expect(asked("skill_profiles.snapshot")).toBe(0);
    act(() => socket.reply(screenPage(socket.request("configuration.snapshot").id, "configuration.snapshot", JSON.stringify(CONFIGURATION))));
    expect(asked("skill_profiles.snapshot")).toBe(1);
    act(() => socket.reply(screenPage(socket.request("skill_profiles.snapshot").id, "skill_profiles.snapshot", JSON.stringify(SKILL_PROFILES))));
    act(() => fireEvent.click(document.querySelector("#configuration-refresh")!));
    expect([asked("configuration.snapshot"), asked("skill_profiles.snapshot")]).toEqual([2, 1]);
    act(() => socket.reply(screenPage(socket.request("configuration.snapshot").id, "configuration.snapshot", JSON.stringify(CONFIGURATION))));
    expect(asked("skill_profiles.snapshot")).toBe(2);
  });

  test("a missing hard dependency blocks the write until the skill is added", () => {
    renderPage();
    tab("Профили скиллов");
    act(() => fireEvent.change(screen.getByLabelText("Профиль developer"), { target: { value: "review" } }));
    act(() => fireEvent.click(within(screen.getByRole("group", { name: "Профиль" })).getByRole("button", { name: "core" })));
    act(() => fireEvent.click(screen.getByRole("button", { name: /^beta/ })));
    const apply = button("configuration-skill-profiles");
    expect(apply.disabled).toBe(true);
    expect(apply.title).toBe("Отсутствует жёсткая зависимость: добавьте скилл в профиль");
    act(() => fireEvent.click(within(document.querySelector("#configuration-skill-deps") as HTMLElement).getByRole("button", { name: "+ beta" })));
    expect(apply.disabled).toBe(false);
  });

  test("Apply writes the document against the served digest behind the dialog", () => {
    const { socket } = renderPage();
    tab("Профили скиллов");
    act(() => fireEvent.change(screen.getByLabelText("Профиль qa"), { target: { value: "" } }));
    act(() => fireEvent.click(button("configuration-skill-profiles")));
    confirm();
    const start = starts(socket).at(-1)!;
    expect(start).toMatchObject({ command_id: "configuration-skill-profiles", confirmed: true });
    const request = JSON.parse(String((start.values as Record<string, string>).request));
    expect(request.expected).toBe(SKILL_PROFILES.config.sha256);
    expect(request.document.worker).toEqual({ default: "core" });
  });

  test("without a file a new profile starts the document", () => {
    const empty = { ...SKILL_PROFILES, config: { ...SKILL_PROFILES.config, exists: false, document: null, sha256: "" }, assignments: [] };
    const { socket } = renderPage(CONFIGURATION, empty);
    tab("Профили скиллов");
    expect(document.querySelectorAll("#configuration-skill-profile [data-skill]")).toHaveLength(3);
    act(() => fireEvent.change(screen.getByLabelText("Имя нового профиля"), { target: { value: "Bad Name" } }));
    act(() => fireEvent.click(screen.getByRole("button", { name: "+ профиль" })));
    expect(screen.getByRole("alert").textContent).toContain("Имя профиля");
    act(() => fireEvent.change(screen.getByLabelText("Имя нового профиля"), { target: { value: "core" } }));
    act(() => fireEvent.click(screen.getByRole("button", { name: "+ профиль" })));
    expect(json()).toContain('"core"');
    act(() => fireEvent.click(button("configuration-skill-profiles")));
    confirm();
    expect(JSON.parse(String((starts(socket).at(-1)!.values as Record<string, string>).request)).expected).toBe("");
  });
});

describe("the Standards tab and standards_rag maximum", () => {
  beforeEach(() => FakeSocket.reset());

  test("edits .harness/standards.json and submits confirmed configuration-standards job", () => {
    const { socket } = renderPage();
    tab("Стандарты");
    expect(document.querySelector("#standards-rag-card")).toBeTruthy();
    const profile = screen.getByLabelText("scale_profile") as HTMLSelectElement;
    act(() => fireEvent.change(profile, { target: { value: "production" } }));
    const save = document.querySelector("#standards-save") as HTMLButtonElement;
    expect(save.disabled).toBe(false);
    act(() => fireEvent.click(save));
    confirm();
    const start = starts(socket).at(-1)!;
    expect(start).toMatchObject({ command_id: "configuration-standards", confirmed: true });
    const req = JSON.parse(String((start.values as Record<string, string>).request));
    expect(req.document.scale_profile).toBe("production");
    expect(req.expected).toBe("");
  });

  test("validates JSON draft and blocks invalid standards.json", () => {
    renderPage();
    tab("Стандарты");
    act(() => fireEvent.click(document.querySelector("#standards-toggle-json")!));
    const input = document.querySelector("#standards-json-input") as HTMLTextAreaElement;
    act(() => fireEvent.change(input, { target: { value: '{"scale_profile":"nope"}' } }));
    expect(document.querySelector("#standards-problems")?.textContent).toContain("scale_profile");
    expect((document.querySelector("#standards-save") as HTMLButtonElement).disabled).toBe(true);
  });

  test("NumberField enforces schema maximum on standards_rag.min_recall_at_5", () => {
    const param = {
      group: "project",
      file: "project.json" as const,
      path: ["standards_rag", "min_recall_at_5"],
      label: "Standards RAG: минимум Recall@5",
      type: "number",
      choices: [],
      default: 0.7,
      minimum: 0,
      maximum: 1,
      description: "Recall@5 threshold",
      recommendation: null,
    };
    renderPage({ ...CONFIGURATION, wizard: [...WIZARD, param] });
    tab("Параметры");
    act(() => fireEvent.click(within(screen.getByRole("tree")).getByRole("treeitem", { name: /standards_rag/ })));
    const field = screen.getByLabelText("Standards RAG: минимум Recall@5") as HTMLInputElement;
    act(() => fireEvent.change(field, { target: { value: "1.5" } }));
    expect(field.getAttribute("aria-invalid")).toBe("true");
    act(() => fireEvent.change(field, { target: { value: "0.8" } }));
    expect(field.getAttribute("aria-invalid")).toBeNull();
  });
});
