/* The loading indicator (#1419): one component with the mini mascot, and screens that show it
   until their first data, so "still loading" never reads as "no data". */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { Loading } from "../../harness/console/frontend/src/ds";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, ROSTER, rosterReply, snapshotReply } from "./fake-socket";
import home from "./fixtures/home-snapshot.json";

const MASCOT = resolve(__dirname, "../../harness/console/frontend/src/assets/mascot.svg");

function renderApp(hash: string) {
  window.location.hash = hash;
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
  return socket;
}

describe("Loading", () => {
  test("is a busy status with its caption; the mascot is decoration", () => {
    render(
      <LanguageProvider>
        <Loading label="Загрузка сессий…" />
      </LanguageProvider>,
    );
    const status = screen.getByRole("status");
    expect(status.getAttribute("aria-busy")).toBe("true");
    expect(status.textContent).toBe("Загрузка сессий…");
    const mascot = status.querySelector("img")!;
    expect(mascot.getAttribute("alt")).toBe("");
    expect(mascot.getAttribute("aria-hidden")).toBe("true");
  });

  test("defaults to «Загрузка…» and sits inline in a line of text", () => {
    render(
      <LanguageProvider>
        <p>
          <Loading inline />
        </p>
      </LanguageProvider>,
    );
    const status = screen.getByRole("status");
    expect(status.tagName).toBe("SPAN");
    expect(status.textContent).toBe("Загрузка…");
  });

  test("the mascot drawing has no floor shadow", () => {
    const svg = readFileSync(MASCOT, "utf-8");
    expect(svg).not.toContain("<ellipse");
  });
});

describe("screens before their first data", () => {
  beforeEach(() => FakeSocket.reset());

  test("Home shows the loading indicator, not «нет данных», until the snapshot", () => {
    const socket = renderApp("#/");
    const home_ = document.getElementById("home")!;
    expect(document.getElementById("connection-banner")).toBeNull();
    expect(document.querySelectorAll("[data-loading]")).toHaveLength(1);
    expect(document.querySelectorAll(".ds-loading-mascot")).toHaveLength(1);
    expect(home_.querySelector('[role="status"][aria-busy="true"]')!.textContent).toBe("Загрузка снимка «Главной»…");
    expect(home_.textContent).not.toContain("нет данных");
    act(() => socket.reply(snapshotReply(socket.request("home.snapshot").id, home)));
    expect(home_.querySelector('[aria-busy="true"]')).toBeNull();
    expect(document.querySelector(".ds-home-kpis")).not.toBeNull();
  });

  test("Agent Activity shows the loading indicator, not «Сессий пока нет», until the roster", () => {
    const socket = renderApp("#/agent-activity");
    const list = document.getElementById("work-list")!;
    expect(list.querySelector('[aria-busy="true"]')!.textContent).toBe("Загрузка сессий…");
    expect(document.querySelector(".ds-aa-page")!.textContent).not.toContain("Сессий пока нет");
    act(() => socket.reply(rosterReply(socket.request("steps.subscribe").id, true, [])));
    expect(list.querySelector('[aria-busy="true"]')).toBeNull();
    expect(list.textContent).toContain("Сессий пока нет");
  });

  test("an arrived roster lists its sessions without the indicator", () => {
    const socket = renderApp("#/agent-activity");
    act(() => socket.reply(rosterReply(socket.request("steps.subscribe").id, true, ROSTER)));
    expect(document.getElementById("work-list")!.querySelector('[aria-busy="true"]')).toBeNull();
    expect(document.querySelectorAll("#work-list .ds-aa-row").length).toBeGreaterThan(0);
  });
});
