# Guides

Choose a route for your task or find a chapter by title. The first three groups are the chapters of this tab; the others lead to the key pages of the neighbouring tabs. [Quick start](../getting-started/index.md) covers installation, and the [skills](../skills/index.md) and [hooks](../hooks/index.md) have their own catalogs.

<div data-ah-directory>
  <div class="ah-ref-glossary">
    <div class="ah-ref-glossary-head">
      <div>
        <b>All guides</b>
        <span>Chapters by route, command and topic. Search filters the cards below.</span>
      </div>
    </div>
    <form class="ah-ref-glossary-search" role="search">
      <input type="search" aria-label="Find a guide chapter" placeholder="Find a chapter: implement, QA, worktree…" autocomplete="off" spellcheck="false">
      <button type="submit">Search</button>
      <button type="button" data-ah-clear>Clear</button>
    </form>
    <p role="status" aria-live="polite"></p>
  </div>

  <section data-ah-group>
    <h2>Daily work</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="workflow/">
        <span class="i">→</span>
        <b>Workflow</b>
        <span>Choose a route from the task state: stages, artifacts and the next step.</span>
      </a>
      <a class="ah-card" data-ah-entry href="implement/">
        <span class="i">⌘</span>
        <b>/implement</b>
        <span>The full ticket route: roles, gates and independent QA.</span>
      </a>
      <a class="ah-card" data-ah-entry href="fast-implement/">
        <span class="i">⚡</span>
        <b>/fast-implement</b>
        <span>A small ticket in the current session without a separate batch.</span>
      </a>
      <a class="ah-card" data-ah-entry href="fix-bug/">
        <span class="i">✕</span>
        <b>/fix-bug</b>
        <span>A bug: the red test and the cause first, then the fix.</span>
      </a>
      <a class="ah-card" data-ah-entry href="examples/">
        <span class="i">▣</span>
        <b>Full examples</b>
        <span>End-to-end scenarios on concrete tasks.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../harness-guide/">
        <span class="i">✦</span>
        <b>How Harness works</b>
        <span>What an installation contains and which checks it adds.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Standards</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="standards-library/">
        <span class="i">§</span>
        <b>Engineering standards library</b>
        <span>Architecture and code rules for the roles, their selection and search.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Diagnostics and commands</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="commands/">
        <span class="i">›</span>
        <b>Useful commands</b>
        <span>Ready-to-use CLI and coordinator commands by task.</span>
      </a>
      <a class="ah-card" data-ah-entry href="troubleshooting/">
        <span class="i">⌁</span>
        <b>Troubleshooting</b>
        <span>Refusal messages, their causes and next actions.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Flow</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="custom-flows/">
        <span class="i">⑃</span>
        <b>Flow overview and structure</b>
        <span>Skills, roles, assignments and the stage graph.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/build/">
        <span class="i">✎</span>
        <b>Custom skills and pipelines</b>
        <span>Build your own flow step by step.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/ready-made/">
        <span class="i">▤</span>
        <b>Built-in and ready-made flows</b>
        <span>The flows you can use as they are.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/multiple/">
        <span class="i">⑂</span>
        <b>Several flows in one project</b>
        <span>Different stages for different tickets of one repository.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/mutation-qa/">
        <span class="i">⊗</span>
        <b>Flows and mutation QA</b>
        <span>Where the mutation check runs in your own flow.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/troubleshooting/">
        <span class="i">?</span>
        <b>Flow diagnostics</b>
        <span>Graph errors and stage stops.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Orchestration</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../backend-orchestration/">
        <span class="i">⊕</span>
        <b>Orchestration overview</b>
        <span>The coordinator, roles, batches and gates.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/setup/">
        <span class="i">⚙</span>
        <b>Enable and configure</b>
        <span>First start, the runtime and orchestration.json.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/run/">
        <span class="i">▶</span>
        <b>Run and report</b>
        <span>Role dispatches, their status and reports.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/recovery/">
        <span class="i">↺</span>
        <b>Recovery</b>
        <span>What to do after a batch stops.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>QA and tests</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="tdd/">
        <span class="i">✓</span>
        <b>TDD</b>
        <span>Red-green-refactor and independent expectations.</span>
      </a>
      <a class="ah-card" data-ah-entry href="qa-gate/">
        <span class="i">◈</span>
        <b>QA gate and Release Gate</b>
        <span>Local QA, clean-room verification and publishing.</span>
      </a>
      <a class="ah-card" data-ah-entry href="mutation-qa/">
        <span class="i">⊗</span>
        <b>Mutation QA</b>
        <span>A check that the tests notice faults in the code.</span>
      </a>
      <a class="ah-card" data-ah-entry href="code-review/">
        <span class="i">◇</span>
        <b>Code review</b>
        <span>Standards and spec review before QA.</span>
      </a>
      <a class="ah-card" data-ah-entry href="review-benchmark/">
        <span class="i">◎</span>
        <b>Review benchmark</b>
        <span>The bench that measures review quality.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Context</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../concepts/context/">
        <span class="i">▥</span>
        <b>Context Package</b>
        <span>What a role receives as input and how it is pinned.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/repo-map/">
        <span class="i">⌗</span>
        <b>Repo Map</b>
        <span>A map of repository symbols and links.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/memory/">
        <span class="i">◌</span>
        <b>Project memory</b>
        <span>Local search over allowed sources.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/mcp/">
        <span class="i">⇄</span>
        <b>MCP server</b>
        <span>Agent access to harness data through MCP.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Project and releases</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../architecture/">
        <span class="i">△</span>
        <b>Architecture</b>
        <span>Layers, data owners and trust boundaries.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/worktrees/">
        <span class="i">◫</span>
        <b>Worktrees</b>
        <span>A separate directory and branch for each task.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../skills/delivery-stats/">
        <span class="i">◔</span>
        <b>Delivery statistics</b>
        <span>The /delivery-stats command: how much work a closed epic took.</span>
      </a>
      <a class="ah-card" data-ah-entry href="release/">
        <span class="i">⬆</span>
        <b>Releasing a version</b>
        <span>Changelog fragments, the version and release publication.</span>
      </a>
      <a class="ah-card" data-ah-entry href="update/">
        <span class="i">↻</span>
        <b>Updating</b>
        <span>A new harness version: review the changes, write and check.</span>
      </a>
      <a class="ah-card" data-ah-entry href="upgrade-2-0/">
        <span class="i">⇪</span>
        <b>Upgrade to 2.0</b>
        <span>Moving from 1.x, migrate and rollback.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Web console</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../demo/">
        <span class="i">▢</span>
        <b>Web console</b>
        <span>Tasks, orchestration, reports and pending decisions in the browser.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../console-configuration/">
        <span class="i">⚙</span>
        <b>Configuring in the console</b>
        <span>A project setup wizard with recommendations and versions.</span>
      </a>
    </div>
  </section>

  <div data-ah-directory-art>
    <p class="ah-core-hint">Full route from idea to PR. Choose a stage for details.</p>
    <div class="ah-flow" id="ah-guide-diagram"><div class="ah-core-flow" id="ah-guide-flow"></div><div class="ah-flow-note" id="ah-guide-note" aria-live="polite"></div></div>
  </div>
</div>
