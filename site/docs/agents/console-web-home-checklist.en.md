# Manual acceptance of the web console SPA Home page

The checklist describes how a person accepts the Home page of the web console before a PR in the repository of
the harness itself. The accepted mockup is the reference, and the [demo](../demo/index.md) shows the current
console. The Home page is a React SPA from `harness/console/frontend`. The console server serves it as the static
`dist/` build, and the facts arrive only over the authenticated WebSocket `/ws`.

Check the real console started by [`harness console --web`](../reference/cli.md) in an isolated project. Do not put
the token, the sign-in URL with `?token=`, cookies, or the content of the discovery file in screenshots, reports,
or logs.

## What is checked automatically

- `tests/console/test_console_admission.py` checks the parsing of the Cookie header and the sign-in rule:
  the URL `/?token=` answers 303; a wrong token, extra parameters, HEAD, a repeated cookie, and a
  cookie of another port are rejected.
- Playwright `tests/web/home.spec.ts` against a real server checks that the sign-in URL opens the
  clean `/#/?lang=ru` and sets the cookie `console_token_<port>` (HttpOnly, SameSite=Strict, Path=/),
  that with this cookie Home gets a snapshot over `/ws`, and that a wrong token gets 401 without a cookie.
- `tests/console/test_web_catalog.py` compares `src/i18n/catalog.json` with the TUI translation tables.
- Vitest in `tests/web/*.test.ts(x)` checks the shell (14 sections in three groups,
  `aria-current`, collapsing, the mobile menu, Esc, the shortcuts), ru/en without a reload,
  the Home blocks, the WebSocket client (reconnect, backoff, cursor, `cursor_expired`), the five
  connection states, `protocol.gen.ts` drift, and the build: byte-for-byte equality of
  `dist/execution-console.css` with `legacy/execution-console.css`, and no external URLs.
- Playwright in `tests/web/*.spec.ts` checks in Chromium the sign-in by link, the cookie, language
  switching without a reload, no CSP violations, no console errors, and no requests to other origins, all
  five states, and the structure of the screens. Home fits 1440×900 and 1920×1080 without a page scroll and has
  no horizontal scrolling at 1440 and 390 px. These are DOM checks without screenshot comparison: the owner
  accepts the appearance by hand against the mockup.

Automated tests do not replace a human review: 200 % zoom, a real tracker, and a long
connection loss are checked by hand.

## Commands

```bash
cd harness/console/frontend
npm ci
npm run build
npm run typecheck
npm test
npm run test:e2e
```

`npm run test:e2e` itself rebuilds `dist/`, installs Chromium for Playwright and runs the tests.

From the repository root: `make web-install`, `make web-build`, `make web-typecheck`, `make web-test`,
`make web-e2e`.
The Python part: `.harness/.venv/bin/python -m pytest tests/console/test_console_admission.py
tests/console/test_web_catalog.py`.

## Manual checklist for the PR

In the PR, give the browser, viewport, zoom, commit SHA, the result for each item, and links to the screenshots
without credentials. A partial observation does not close an item.

- [ ] Wide screen (≥ 1440 px), narrow screen (390 px), and 200 % zoom: no horizontal scrolling
  of the page, the menu collapses to icons and expands again, the state is remembered after a
  reload, and on a narrow screen the menu opens as a drawer and closes by the backdrop and Esc.
- [ ] All 14 sections of the "Browse", "Work" and "Context" groups open from the menu. The keys `g`, `d`, `o`
  and `?` open Home, Diagnostics, Orchestration and Help, `[` folds the menu, and Ctrl+K (⌘K on macOS) opens the
  command palette.
- [ ] Home shows a strip of five figures ("Harness version", "Checks passed", "Errors · warnings", "Active
  batches", "Events/min"), the "Topology and live flows" card, the "Requires attention" block, a card with
  the "Recent tasks" and "Events" tabs, and the "Health" and "Context" blocks on the right. The "Harness
  version" figure opens the update section. A fact that is not in the snapshot reads "no data" instead of an
  invented value, and `null` is not shown as `0`.
- [ ] RU/EN switch without a reload: headings, navigation, labels, and `lang` on `<html>`.
  Check messages stay data and are not translated.
- [ ] DevTools: the Console has no errors and no CSP violations. In Network, all requests go to
  `127.0.0.1:<port>`, the fonts and icons are local, and there are no external URLs.
- [ ] Connection loss: after the server stops, a reconnect banner appears with the attempt number,
  the delay, a note that the snapshot is stale, and the "Retry now" button. After a restart (a new link), Home
  gets a snapshot again without a page reload.
- [ ] Five connection states: "online", "reconnecting", "no server", "error" (for example, when the port is
  opened without a cookie) and "empty". Each has its own chip; reconnecting shows a banner, while "no server" and
  "error" replace the content with a page. The shared "empty" page appears only on Home and in Diagnostics.
- [ ] Sign-in: after the link from `harness console --web`, the URL is clean (`/#/?lang=…`, no token).
  The cookie `console_token_<port>` has the HttpOnly and SameSite=Strict flags. Two consoles of different
  projects in one browser work at the same time and do not knock each other out.
- [ ] The screenshots show no token, cookie, or sign-in URL.

## See also {#see-also}

- [Web console](../demo/index.md): the console screens and a demo.
- [Project setup in the console](../console-configuration.md): what you can change on the settings screen.
- [Useful commands](../guides/commands.md): checking the installation, starting the runtime and cleanup.
- [Secrets and tokens](../getting-started/settings/secrets.md): where to keep credentials.
- [Git workflow](git-workflow.md): branches, commits, the PR body template and ticket closure.
- [CLI](../reference/cli.md): every `harness` command and its flags.
