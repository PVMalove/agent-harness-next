# Web console

The TUI and the browser are clients of one Console server. Below is the real web console, version 4,
running on synthetic data: choose a section in the console menu, and the block under it shows its
description.

<div class="ah-demo-wrap">
  <iframe class="ah-demo" id="ah-demo-frame" src="../../demo/console/index.html?lang=en#/" title="Web console demo" loading="lazy"></iframe>
</div>

<p class="ah-demo-note">The data is synthetic: commands do not run, and files are not read or changed.
  If the console did not load, <a href="../../demo/console/index.html?lang=en#/" target="_blank" rel="noreferrer">open
  the demo on a separate page</a>.</p>

<div class="ah-demo-about" markdown="1">
<img class="ah-demo-about-mascot" src="../../assets/mascot.svg" alt="Voxel mascot of Agent Harness Next" width="120" height="156">

<div class="ah-demo-about-current" aria-live="polite">
<p class="ah-demo-about-kicker">Current section</p>
<p class="ah-demo-about-title" id="ah-demo-title">Home</p>
<p class="ah-demo-about-text" id="ah-demo-text">Harness version and key figures, the runtime topology with live flows, project health, context, and recent tasks.</p>
</div>

## What the web console is

`harness console . --web` starts the Console server and opens the web console in the browser. The web
console and the TUI show the same facts: harness state, tasks, agent activity, orchestration, reports,
and recovery. The console does not make decisions for a human: it shows what happened and what to do
next, and every change runs as an explicit command.

### Sections

The menu splits 14 sections into three groups: Browse, Work, and Context. Reports and publication
share one section, so publication opens as the "Publication and Release Gate" tab.

| Section | What it shows |
| --- | --- |
| Home | Five key figures led by the Harness version, the runtime topology with live flows and a node inspector, offline and online project health, context, problems, and recent tasks. |
| Diagnostics | The Features tab shows the readiness, settings, and links of each feature; the Checks tab shows each check result with search, status filters, and the fix command. The checks include the state of hooks. |
| Update | Update modes with the CLI command, the managed file list with a unified diff, and the Changes, Seed, and Store migration tabs. |
| Project | The five-stage adoption scheme, the project list, and the Install and composition tab with capabilities, skills, and hooks. |
| Task board | Spec tickets in five columns from Backlog to Done, filters by number, priority, and blockers, a list mode, and a ticket card with acceptance criteria and the prompt. |
| Agent activity | Agent sessions grouped by batch with status filters; for the selected session: the step thread, events, branch commits, the Context Package Repo Map, batch chronology, execution, and access. |
| Orchestration | The batch and dispatch pipeline, including bugfix and hotfix batches with their own stages; flow and quality, runtime, containers and route, pending decisions, and recovery. The Logs tab shows console and runtime events, the Saga tree, and the state of its steps. |
| Reports & publish | Role reports with the QA lane, publication with Release Gate and the PR/MR draft, evidence, and chronology. |
| Harness | Execution architecture and loop, runtime and adapter infrastructure, maintenance with safe cleanup, and the harness command catalog. |
| Repo Map | Files and symbols in the General and By task modes, RAG memory, and the link graph with hubs. |
| FMEA | The failure-mode catalog by domain, the trigger and RCA loop, catalog integrity, and check commands. |
| Review benchmark | Reviewer benchmark runs with metrics by category, a baseline and variant comparison on one corpus version, and human adjudication of disputed and side findings. |
| Settings | File overview, adapters, a parameter editor with live JSON and an AI chat, skill profiles, diff, and saved versions. |
| Help | Getting started, sections, hotkeys, statuses, safety, questions, and documentation with search across all tabs. |

### Controls

- The menu on the left floats over the canvas. The `H‹` button or the `[` key collapses it to icons
  and expands it again.
- `⌘K` on macOS and `Ctrl+K` elsewhere open the palette: type part of a name, and the palette jumps
  to the section. The `g`, `d`, `o`, and `?` keys open Home, Diagnostics, Orchestration, and Help.
- The switches at the bottom of the menu change the light or dark theme and the `RU`/`EN` language.
  The browser remembers the choice.

### How to read the console

The top line shows the branch, the commit, and the connection state. `online` means that the server
responds; it does not mean that all checks passed. A skipped check does not count as passed.

The console runs only the commands from its catalog: the same `harness` and
`.harness/orchestration/coordinator.py` processes as the CLI. Before an irreversible command the
console asks for a confirmation and explains the reason: deleting data, a coordinator decision, an
external change, overwriting files, or a download from the network. A project runs only one mutating
command at a time. A human makes decisions, for example a batch approve, in the console with the same
commands, and the coordinator and runtime check them again. The pending decisions also include an action of
a running worker that a hook stopped: you can allow it once or deny it. The same request of an ordinary AI
session is answered with the [`harness allow`](../guides/commands.md) command in your terminal.
The AI chat in Settings writes only to the draft.

### Limits of the demo

- the data is synthetic: the demo takes it from the console's test fixtures, so any match with a real
  project is accidental, and some sample values stay in Russian;
- commands, approve, publication, and merge do not run: the console answers a command start with the
  refusal "The command is unavailable in this project", and the AI chat does not call a model;
- files, Git, and `.harness` are not read and not changed;
- no network is used: the page itself answers for the server, and draft edits last only until reload.
</div>

## See also {#see-also}

- [Configuring in the console](../console-configuration.md): the draft, versions, and applying the project configuration.
- [Useful commands](../guides/commands.md): starting the console, checking the project, and answering a hook stop.
- [Diagnostics and state](../guides/orchestration/operations.md): the same batches, runtime events, and Sagas from the CLI.
- [/fix-bug](../guides/fix-bug.md): the stages of a bugfix batch that the pipeline shows.
- [Review benchmark](../guides/review-benchmark.md): where the runs, metrics, and findings for adjudication come from.
- [How hooks work](../concepts/hooks.md): what hooks stop and how to allow an action once.

<script>
  (function () {
    const frame = document.getElementById("ah-demo-frame");
    const title = document.getElementById("ah-demo-title");
    const text = document.getElementById("ah-demo-text");
    const screens = {
      home: ["Home", "Harness version and key figures, the runtime topology with live flows, project health, context, and recent tasks."],
      diagnostics: ["Diagnostics", "Features with readiness, settings, and links; checks with search, status filters, and the fix command."],
      "update-harness": ["Update", "Update modes with the CLI command, managed files with a unified diff, seed files, and the store migration."],
      "open-project": ["Project", "The five-stage adoption scheme, the project list, and the install and composition of capabilities."],
      board: ["Task board", "Spec tickets in five columns, filters by number, priority, and blockers, and a ticket card with acceptance criteria and the prompt."],
      "agent-activity": ["Agent activity", "Agent sessions grouped by batch; for a session: the step thread, events, commits, the Context Package Repo Map, chronology, execution, and access."],
      orchestration: ["Orchestration", "The batch and dispatch pipeline, flow and quality, runtime, containers and route, decisions, recovery, and logs with the Saga tree."],
      reports: ["Reports & publish", "Role reports with the QA lane, publication with Release Gate and the PR/MR draft, evidence, and chronology."],
      harness: ["Harness", "Execution architecture and loop, runtime and adapter infrastructure, maintenance, cleanup, and the command catalog."],
      "repo-map": ["Repo Map", "Files and symbols in the General and By task modes, RAG memory, and the link graph with hubs."],
      fmea: ["FMEA", "The failure-mode catalog by domain, the trigger and RCA loop, catalog integrity, and check commands."],
      "review-benchmark": ["Review benchmark", "Reviewer benchmark runs with metrics, a baseline and variant comparison, and adjudication of disputed and side findings."],
      configuration: ["Settings", "File overview, adapters, parameters with live JSON and the AI chat, skill profiles, diff, and versions."],
      help: ["Help", "Getting started, sections, hotkeys, statuses, safety, questions, and documentation."]
    };
    // Routes without a menu item belong to the section that opens them.
    const owners = { publish: "reports", recovery: "orchestration", "container-route": "orchestration" };
    // The lazy frame starts as about:blank: bind to each loaded console document once.
    let boundDocument = null;

    function update(route) {
      const entry = screens[owners[route] || route] || ["Web console", "Choose a section in the console menu, and its description appears here."];
      title.textContent = entry[0];
      text.textContent = entry[1];
    }

    function bind() {
      const view = frame.contentWindow;
      const page = frame.contentDocument;
      if (!view || !page || page === boundDocument || page.URL === "about:blank") return;
      boundDocument = page;
      const sync = () => {
        const route = view.location.hash.replace(/^#\/?/, "").split(/[?/]/)[0] || "home";
        update(route);
      };
      view.addEventListener("hashchange", sync);
      sync();
    }

    frame.addEventListener("load", bind);
    if (frame.contentDocument && frame.contentDocument.readyState === "complete") bind();
  })();
</script>
