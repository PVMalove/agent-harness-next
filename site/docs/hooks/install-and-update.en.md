# install-and-update

## 1. Name and localization
- **English name:** Hook installation and update (settings merge, settings of every AI, hooks.policy check)
- **Translation / Gist:**

```text
Hook installation and update: the merge of the managed entries of the settings file with the user's entries, the settings of every AI, and the hooks.policy check in harness health.
```
## 2. Full description
`harness init`, `harness adopt`, and [`harness update`](../guides/update.md) for projects with the `engineering-suite` capability install the scripts in `.claude/hooks/` and wire them into the runtime settings files. The settings file belongs to both the harness and the user, so the commands do not rewrite it entirely: they merge the managed entries of the template into it and preserve everything else.

### Merge by command path
- **Unit of merge.** A managed entry is a handler whose command references a script `.claude/hooks/<name>` from the template. The unit of merge is the template pair "event and script"; the command path determines what counts as managed, not the order and not the entry number in the file.
- **What the merge does.** A missing managed entry is added. An outdated entry that the harness wrote earlier is replaced with the template one. A user entry whose command does not reference a script from the template is not changed and is not deleted.
- **Fingerprints.** What the harness has ever written is stored as fingerprints (`managed_entries`) in the integration record `.harness/integrations.json`. The merge uses them to tell an outdated managed entry from an entry the user changed. The fingerprints do not copy the command text.
- **No file or an unreadable file.** If the file is absent, `harness` writes the template bytes. A file that does not read as a JSON object or has a mismatched `hooks` shape stays unchanged, and the report says `cannot merge` with the reason.
- **Flags replace the merge.** `--force-seed-file .claude/settings.local.json`, `--force-seed-files` and `--force` keep their former meaning: the whole file is replaced with the template, and the user's entries in it are lost. Before a differing file is replaced, its previous bytes are saved to the backup directory (see "Seed file baseline and update groups"). The merge does not replace them.
- **Move from scripts to the single entry.** Before the core `guard.sh`, the harness installed one script per rule. The first `harness update` after that replaces the whole `.claude/hooks/` directory, deletes the old scripts, and removes their entries from the settings of every AI (`retired` in the report). The previous bytes stay in the backup, and the user's entries stay in place. Restart the open AI sessions afterwards: they call the deleted scripts.

### Conflict without overwrite
If the user changed a managed entry in the same event (another command or another matcher with the same script, extra handler fields), the merge does not know whose change is correct and does not overwrite it. The merge treats an entry moved to another event as a user entry and does not change it, and adds the template entry on its own event anew, without a conflict. A changed entry in the same event stays as it is; `harness` prints the `[WARNING]` warning, lists each entry with the line `hooks conflict: <file>: <event> [<matcher>] <script>`, and suggests the command `--force-seed-file <file>`, which after a review replaces the file with the template. A conflict entry does not get into the written fingerprints, so a repeated `update` reports it again until the owner decides its fate.

### Seed file baseline and update groups
Seed files are the `.claude/hooks/` scripts, rules, subagents, `.harness/instructions/`, `.harness/.gitignore`, the `.gitignore` of the scratch directory, `.harness/project.schema.json` and, when the project has orchestration, `.harness/orchestration.json`. `harness init`, `adopt` and `update` record the sha256 of every seed file they wrote or found equal to the template in the optional `seed_files` key of `.harness/harness.lock`: a project-relative POSIX path → a lowercase sha256 hex or `null`. The settings files of the AIs and `.harness/project.json` are not in the baseline: the settings files are merged entry by entry, and `project.json` is rendered once. The lock `schema` stays `1`; a lock without `seed_files` is valid and means "no baseline".

A plain `harness update` sorts the existing seed files into groups:

- **current** — the file equals the template; its baseline entry gets the template hash;
- **outdated** — the file equals its baseline hash, and the template is newer. `update` replaces the file with the template without a flag, makes a backup and sets the baseline to the template hash;
- **locally modified** — the file has a baseline (a hash or `null`) and equals neither it nor the template. The file and its entry stay unchanged. A hooks runtime file that differs from the template also goes here;
- **unbaselined** — there is no entry, and the file differs from the template. This is an installation made before the baseline existed; the file and the lock stay unchanged.

A missing seed file is created and gets a baseline. Instead of a single warning, `update` prints up to three blocks; an empty block is not printed:

```text
[INFO] Заменены seed-файлы, прежние байты сохранены в бэкапе: .harness/.sandboxes/seed-backups/20261111T153000Z
  - .claude/rules/token-efficiency.md (устарел по версии)
[WARNING] Seed-файлы изменены локально и оставлены без изменений:
  - .claude/agents/test-author.md
    После просмотра: --force-seed-file .claude/agents/test-author.md
[WARNING] Seed-файлы без baseline в .harness/harness.lock отличаются от шаблона и оставлены без изменений:
  - .harness/instructions/git-workflow.md
  Записать baseline: harness update <repo> --record-seed-baseline
```

- **Backup.** Before every overwrite of an existing seed file (an outdated replacement, `--force-seed-file`, `--force-seed-files`, `--force`), the previous bytes are copied to `.harness/.sandboxes/seed-backups/<UTC time>/<project-relative path>`. The timestamp has no `:` (for example `20261111T153000Z`); one run makes one directory, and a name clash adds the suffix `-1`, `-2`. The directory is created only when an overwrite happens, and the hook executable bit is kept. If the backup cannot be written, the file stays unchanged and the command exits with code `1`. The command neither restores from a backup nor cleans up old directories.
- **`--record-seed-baseline`.** `harness update <repo> --record-seed-baseline` only adds to `seed_files`: every seed file without an entry gets the template hash when the file equals the template, otherwise `null`. Files on disk and existing entries do not change, and the `files` snapshot is not updated. The flag does not combine with `--force`, `--force-managed-files`, `--force-seed-files` and `--force-seed-file`. The next `update` treats a `null` file that differs from the template as locally modified; after a review, `--force-seed-file <path>` replaces it with a backup and a real baseline.
- **`harness diff`.** `diff --json` keeps the `seed_differing` key, the union of the three groups that the console update screen reads, and adds `seed_outdated`, `seed_modified` and `seed_unbaselined`. Text `diff` prints the group next to the path (`seed_differing: <path> (устарел по версии)`) and a hint for the group.
- **The `files.seed_baseline` check.** [`harness health`](../guides/commands.md) gives `fail` when `seed_files` is not an object, a key is not a relative POSIX path (absolute, with `..` or `\`) or a value is neither a sha256 hex nor `null`; `warn` with the command `harness update <repo> --record-seed-baseline` when the lock exists without `seed_files`; `ok` otherwise. Without a lock or with a corrupt lock the check is skipped: `files.lock` reports it. A project without `engineering-suite` and `backend-orchestration` gets `skipped`. The CLI and `health` check the format by the same rules; an invalid `seed_files` stops `update`, `adopt` and `diff` before any file is written.

### Runtime rules and the Codex pointer
Mandatory project rules are seeded from `harness/project/rules/` into `.claude/rules/`: `karpathy-guidelines.md`, `token-efficiency.md`, `git-delivery.md` (former section 1 of `.harness/instructions/git-workflow.md`) and `worktree-conventions.md` (the mandatory Conventions items of `.harness/instructions/worktrees.md`). Loading depends on the runtime:

- **Claude Code** loads `.claude/rules/*.md` automatically; a file without `paths:` frontmatter always applies.
- **Codex** does not load that directory and has no path-scoped rules. The Runtime section of `AGENTS.md` tells it to read each file in `.claude/rules/` at the start of every session. This is an explicit read through a pointer: the harness promises no automatic loading or enforcement of these rules for Codex.

`update` moves the guides that earlier releases installed in `docs/agents/` to `.harness/instructions/`, together with the project's edits and the lock baseline. When the new place already holds a different file with the same name, the old copy stays and `update` names it; files the harness does not install stay as well. An empty `docs/agents/` is removed.

Old sections keep working: section 1 of `.harness/instructions/git-workflow.md` is now a pointer with the list of rule names, and one pointer item replaces the three Conventions items in `.harness/instructions/worktrees.md`. `update` installs the new rule files and records their baseline. When the project edited `.harness/instructions/git-workflow.md` or `.harness/instructions/worktrees.md`, the file stays (the "modified locally" or "without baseline" group), and `update` and the text `harness diff` print a line under the path: `Источник правил переехал: … → .claude/rules/… — локальный текст старого раздела больше не грузится как правило; сверьте правку с новым файлом` (the rule source moved; the local text of the old section no longer loads as a rule). The `diff --json` format does not change.

Procedures moved the same way: the Coordinator issue worktree section of `.harness/instructions/worktrees.md` moved to `.harness/skills/implement/references/issue-worktree.md`, and sections 6 and 7 of `.harness/instructions/test-author.md` moved to `.harness/skills/fast-implement/SKILL.md` and `.harness/orchestration/roles/references/developer-test-author.md`. The old sections stay as pointers with their former anchors. `update` replaces unedited old copies with a backup ("устарел по версии"). A project-edited copy stays, and `update` and the text `harness diff` print one line per move under the path: `Источник процедуры переехал: <раздел> → <цель> — локальный текст старого раздела больше не читается как источник; сверьте правку с новым файлом` (the procedure source moved; the local text of the old section is no longer read as its source).

The CLI never rewrites an existing project's `AGENTS.md` or `CLAUDE.md`. When the active text of `AGENTS.md` (outside fenced code) does not mention `.claude/rules`, `harness diff` and `harness update` print a proposal to add the pointer (`seed_link_proposals` in `diff --json`). When `AGENTS.md`, `CLAUDE.md` or a project-edited agent seed links a moved path (`docs/agents/` is now `.harness/instructions/`, the contract `.harness/instructions/technical-english.md` is now the rule `.claude/rules/technical-english.md`), the proposal rewrites those links as well; each file gets one diff. Apply it by hand or with `git apply` after review.

### Idempotent update
A repeated `harness update` with no changes in the project does not change a single byte in the settings file or in `.harness/integrations.json`, does not duplicate managed entries, and prints a report for each runtime file:

```text
hooks merge: .claude/settings.local.json: added=0 replaced=0 current=<N> retired=0 user=<M> conflicts=0
hooks check: .claude/settings.local.json: critical wired 12/12
```

- `hooks merge` — the result of the merge. The counters count "event and script" units: `added` added, `replaced` replaced with the template ones, `current` already matched the template, `retired` — the removed entries of the old scripts, `user` — the user entries, `conflicts` — the changed managed entries. On installation from the template the line has the form `installed from template`.
- `hooks conflict` — one line per conflict, after the warning.
- `hooks check` — how many critical hooks are wired out of the total and which ones are missing (`missing: <hook>`), for example when a conflict entry changed the matcher of a critical hook in the same event and the hook stopped covering its tool.

### The effective hook policy file
After the hook files, the installation writes `.harness/hook-policy.json`. This is the only writer of the file: `harness health` does not write it, and the hook decisions, the coordinator, and the Rust runtime do not read it.

- **Contents.** `schema` (1); `policy` — the normalized profile and escalations of the [`hook_policy`](../reference/hooks.md) key from `.harness/project.json` (a project without the key gets `standard` without escalations); `hook_policy_sha256` — the digest of the `policy` section; `critical_guards` — the hook_id of the critical rows of the matrix; `hook_versions` — SHA-256 of the bytes of each file of `.claude/hooks/`. The file is JSON with 2-space indentation and sorted keys, UTF-8 without BOM, and the lines end with LF.
- **Link to the brief.** The `hook_policy_sha256` of the file is computed by the same function and from the same `hook_policy` key as the `hook_policy_sha256` that pins the brief at `dispatch create`. For one configuration the values match.
- **Report and idempotency.** The command prints the line `hooks policy: .harness/hook-policy.json: written|unchanged hook_policy_sha256=<hex>`. A repeated `harness update` without a configuration change does not rewrite the file.
- **Error.** An invalid `hook_policy` or an unreadable `.harness/project.json` ends the command with code 2, a message, and a fix hint; the existing file stays as it was.
- **Lock and removal.** The file is not part of `harness.lock` and is not accepted by `--force-seed-file`. `harness uninstall` deletes it together with `.harness/` without a backup, because the next installation creates it anew.

### Settings of every AI
The adapter of the AI builds the settings file from the rule table; there are no templates that list scripts. Every file calls the same `guard.sh`, so the decisions are the same for every AI, and every file is merged by the same rules.

| AI | File | Events |
| --- | --- | --- |
| Claude Code | `.claude/settings.local.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart`, `UserPromptSubmit`, `PreCompact` |
| Codex | `.codex/hooks.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart`, `UserPromptSubmit` |
| Gemini CLI | `.gemini/settings.json` | `BeforeTool`, `AfterTool`, `AfterAgent`, `SessionStart`, `BeforeAgent` |
| Antigravity | `.agents/hooks.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SessionStart`, `PreInvocation` |
| Grok Build, the `grok` terminal | `.grok/hooks/agent-harness.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart` |
| Grok Build, the app (formerly Cursor) | `.cursor/hooks.json` | `preToolUse`, `postToolUse`, `stop`, `subagentStop`, `sessionStart` |

- **Edits by patch.** Codex sends an edit as `apply_patch`, and so does `grok` with some models. The rules read every path of the patch, including both sides of a rename, and answer once for the whole patch. Critical rules refuse a patch that cannot be parsed.
- **MCP and PowerShell.** The settings hand MCP calls to the hook too: `mcp__*` in Claude Code and Codex, `mcp_*` in Gemini CLI, `call_mcp_tool` and `mcp_*` in Antigravity, `<server>__<tool>` in `grok`. For Claude Code they also name the tools `PowerShell` and `Monitor`. The Grok Build app does not publish a full list of its tools, so it hands every tool to the hook before the action.
- **Reads and pages.** For [protect-secrets](protect-secrets.md), the hook gets reads and searches of files and opened pages: `Read`, `Grep`, `WebFetch`, and `WebSearch` in Claude Code, `read_file`, `read_many_files`, `grep_search`, `web_fetch`, and `google_web_search` in Gemini CLI, `read_file` and `search_web` in Antigravity, `read_file`, `grep`, `web_fetch`, and `web_search` in `grok`. Codex reads files with shell commands and does not hand its web search to hooks.
- **Settings in a worktree.** `worktree create` copies the hook settings of every AI into the new worktree when Git ignores them. The hooks of the main checkout check a worktree created by another command, as long as it has the settings file.
- **What the other AIs lack.** `runtime-autostart`, `mark-qa-gate-passed`, and `session-start` work only in Claude Code. The event after a command also comes after a failure in the other AIs, so a QA mark based on it would appear after a failed run too. There the `qa-gate` skill records it through `record-qa-gate-pass.sh`. Every AI gets the memo about the project at the moments when it allows this ([session-context](session-context.md)).
- **Project trust.** Codex runs hooks only after the `.codex/` layer is trusted and the entry is confirmed by hash; the other AIs, after the project folder is trusted. The `grok` terminal may not ask about the trust: before the command `/hooks-trust` or a start with `--trust` it silently works without hooks, and nothing checks its actions. So look at [`hooks.activity`](#hooks-activity) after the installation: it names the AIs whose hooks have never run. After a `harness update` that changed the settings file of Codex, confirm the entry again.
- **Grok Build and the settings of Claude Code.** The terminal and the app read the hooks of Claude Code too. The terminal runs an identical command once, and the app checks the action twice. The decision stays the same. The app setting **Agents → Third-Party Imports → Include Third-Party Plugins, Skills, and Other Configs** turns the second check off.
- **Your own hooks in `.cursor/hooks.json`.** Write them without a nested `hooks` list, like the entries of the harness. The app does not read a file at all if it contains such a group.
- **`grok` on Windows.** The terminal starts hooks through PowerShell, where `bash` is WSL or is absent. Set the variable `GROK_SHELL=bash` so that the hooks run in Git Bash. Without it the hook does not start, and `grok` refuses every action.

### Git hooks of the repository {#git-hooks}
The settings of an AI act only in its own session. For Git itself to check the protected branches and the secrets in a commit, `harness init` and `harness update` install the files `pre-commit`, `pre-merge-commit`, `commit-msg`, `pre-push`, and `reference-transaction` in `.git/hooks` of the main checkout; the worktrees use the same directory. Each file calls the hook with the same name in `.claude/hooks` ([block-direct-master](block-direct-master.md), [protect-secrets](protect-secrets.md)). These files do not get into the repository, so every developer receives them with their own `harness update`.

- **Foreign hooks stay.** The harness knows its own file by the line `# harness: Git-hook` and does not touch a name that another hook holds. If a hook manager renamed the file of the harness to `<name>.legacy`, as pre-commit does, the check keeps working.
- **Your own `core.hooksPath`.** If the project set it (husky does), Git does not read `.git/hooks`, and the harness installs nothing there. Then add the call to the hook of the project, for example to `.husky/pre-commit`: `[ ! -x .claude/hooks/pre-commit ] || HARNESS_ONLY_CHECK=1 .claude/hooks/pre-commit "$@"`.
- **Check.** `hooks.policy` warns when the files are absent or outdated, and names the taken names and the `core.hooksPath` of the project.
- **Removal.** `harness uninstall` removes only its own files.

### The hooks.policy check in harness health
`harness health . --hook block-scratch-outside-docs-tasks --json` shows the source and installed
script, events, matchers, and bindings for each runtime. `last_observation` contains the latest
local verdict of the rule. The record includes the timestamp, the AI, the event, the tool, the
reason code, and whether the rule ran. It lives
under `.harness/.sandboxes/logs/` of the main checkout, also for a hook that ran in an issue
worktree, and omits tool arguments and affected file paths. A value of `null` means no execution
was recorded. `stale: true` means the module of the rule is gone or the record's runtime no longer binds the
hook to its event. Configuration wiring alone does not prove execution.

`harness health` contains the `hooks.policy` check for projects with `engineering-suite` or `backend-orchestration`. It shows:

- **Profile and source.** `профиль standard (.harness/project.json)` or `профиль standard (по умолчанию)` when there is no `hook_policy` key, plus the list of escalations. An invalid `hook_policy` is `fail`, because the hooks apply `strict`.
- **Files.** The core, the adapters, and the modules of critical rules must exist, and the scripts that an AI or Git starts must have the execute bit. A violation is `fail`; for a module of the other rules it is `warn`.
- **Switches.** A project setting that turns off all hooks of an AI is `fail` with the name of the file and the key: `disableAllHooks: true` in `.claude/settings*.json`, `hooks = false` in the `[features]` section of `.codex/config.toml`, `hooksConfig.enabled: false` in `.gemini/settings.json`, `enabled: false` of the `agent-harness-guards` block in `.agents/hooks.json`. Remove it yourself: `harness update` does not change a setting of others. The check does not see the settings of the home directory and the launch options.
- **Wiring.** `claude: критических hooks подключено 12/12`, `11/11` for the other AIs. When the settings do not pass `guard.sh` an action that a critical rule checks, the check is `fail` and names the event, the tools, and the rules: `<file>: PreToolUse (Bash) не подключён к guard.sh, не работают критические hooks: …`. A missing settings file is `fail` for Claude Code and `warn` for the others.
- **Events the runtime does not have.** The line `нет события или действия: <hook>` for each hook whose event or action the AI does not report. If a critical hook has no check outside the hook, this is `warn` with the mark `нет проверки вне hook`, not a silent skip; a hook that has such a check is marked with its name (`вне hook: …`).
- **Drift from the template.** Conflicts of managed entries, entries to add or replace, and hook files whose bytes differ from the template. If the project templates are absent (a standalone run of the health package), the check reports `дрейф не проверен`.
- **The effective policy file.** No `.harness/hook-policy.json` — `warn` `.harness/hook-policy.json отсутствует: effective policy hooks не записана`. Content that does not parse as JSON or differs from the effective policy of the current configuration — `warn` `дрейф: .harness/hook-policy.json не совпадает с effective policy текущей конфигурации`. The parsed JSON is compared, so CRLF line endings do not count as drift. Without the project templates only the presence of the file is verified; with an invalid `hook_policy` the comparison is skipped, because the check already gives `fail`. `harness update` fixes both warnings.

A project installed now gets `ok`: every AI wires every critical rule whose actions it reports, and the rules without an event have a check outside the hook. `harness update` fixes the missing files and entries; after a review, `--force-seed-file <path>` replaces a changed file and saves its previous bytes to `.harness/.sandboxes/seed-backups/<UTC time>/`.

### The hooks.activity check in harness health {#hooks-activity}
The files and the settings can be in place while the hooks do not answer: there is no Python, a module is damaged, or the AI does not trust the project folder. So `hooks.activity` works next to `hooks.policy`. It shows:

- **Whether the hooks answer.** The check takes the hook command from the settings of every AI and runs it in a copy of the hooks in a temporary repository. The hook must stop the command `gh pr merge 1` and pass `git status`; the commands themselves do not run. Any other answer is `fail` `hooks отвечают неверно: <AI> (…)`. `harness update` restores a missing file but leaves a changed one, so the check prints a ready command with `--force-seed-file <path>` for every changed hook file.
- **What the hooks decided in 7 days.** The number of decisions, of stopped actions, and of questions to a person, and the three most frequent reasons. The numbers come from the [decision journal](../reference/hooks.md#decision-journal). If a decision could not be written in these days, the check is `warn` `журнал решений не записан …` with the cause.
- **Who works under protection.** The date of the last hook run for every AI and the line `ещё ни разу не запускались: …` (have never run). If you work in a named AI, confirm in it that you trust the project folder.

```text
hooks отвечают: antigravity, claude, codex, cursor, gemini, grok (остановили «gh pr merge 1», пропустили «git status»); за 7 дней решений 412: остановлено 9, с вопросом человеку 2, с подсказкой 5; чаще всего остановлено: secret-access 4, dangerous-git 3, direct-commit 2; последний запуск: claude 2026-12-30, codex 2026-12-28; ещё ни разу не запускались: Antigravity, Grok Build (Cursor), Gemini CLI, Grok Build; если вы в них работаете, подтвердите в самом ИИ доверие к каталогу проекта
```

The check writes nothing to the project or its journal.

## 3. Contracts
- **Input (Input/Brief):** `harness init|adopt|update <repo> --capability engineering-suite`, `harness update <repo> --record-seed-baseline`, the `seed_files` key of `.harness/harness.lock`, the rule table `guard_rules.py` and the AI adapters, and the integration records `.harness/integrations.json`.
- **Output (Output/Report):**
  - **Files:** the settings file of every AI with the managed entries and the unchanged user entries; the integration record of every AI with the `managed_entries` fingerprints; the generated `.harness/hook-policy.json`; the `seed_files` baseline in `.harness/harness.lock`; the previous bytes of overwritten seed files in `.harness/.sandboxes/seed-backups/<UTC time>/`.
  - **Report:** the `hooks merge`, `hooks conflict`, and `hooks check` lines for each file and the `hooks policy` line; return code `0`, and a conflict does not make the command unsuccessful; an invalid `hook_policy` is code `2`; the blocks of replaced, locally modified and unbaselined seed files; a failed backup or an invalid `seed_files` is code `1`; `harness diff --json` with the keys `seed_differing`, `seed_outdated`, `seed_modified` and `seed_unbaselined`.
  - **Check:** the `hooks.policy`, `hooks.activity`, and `files.seed_baseline` records in `harness health --json` with the status `ok`, `warn`, `fail`, or `skipped`.
## Source

[harness.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/bin/harness.py), [hook_settings.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/hook_settings.py), [hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/checks/hooks.py), [hook_activity.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/checks/hook_activity.py), [hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/hook_policy.py), [hook_catalog.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/hook_catalog.py)

## See also {#see-also}

- [Updating Harness](../guides/update.md): the order of a project update and the handling of conflicts.
- [Useful commands](../guides/commands.md): how to read `harness health` and answer a hook request.
- [Hook policy and profiles](../reference/hooks.md): the `hook_policy` key and the decision journal.
- [Skill discovery and profiles](../runtime-discovery.md): where every AI looks for the skills of a project.
- [Troubleshooting](../guides/troubleshooting.md): what to do when the hooks do not answer.
