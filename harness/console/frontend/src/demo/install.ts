/* Runs before the console module (src/demo/main.ts imports it first): DemoSocket replaces the
   browser WebSocket, and the page's `?lang=ru|en` becomes the console's first language. */
import { LANGUAGE_KEY } from "../i18n";
import { DemoSocket } from "./fakeSocket";

Object.defineProperty(window, "WebSocket", { configurable: true, writable: true, value: DemoSocket });

const language = new URLSearchParams(window.location.search).get("lang");
if (language === "ru" || language === "en") {
  try {
    localStorage.setItem(LANGUAGE_KEY, language);
  } catch {
    /* Storage is optional: the hash query below still carries the language. */
  }
  if (!window.location.hash.includes("lang=")) {
    const route = window.location.hash.replace(/^#\/?/, "").split("?")[0] ?? "";
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#/${route}?lang=${language}`);
  }
}
