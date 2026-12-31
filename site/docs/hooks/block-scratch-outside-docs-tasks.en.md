# block-scratch-outside-docs-tasks

## 1. Name and localization
- **English name:** Block Scratch Outside Docs Tasks
- **Translation / Essence:**

```text
The edit tools write only inside the project, and PR and comment bodies only to their own directory
```
## 2. Full description
The script is a pre-hook (`PreToolUse(Write/Edit)`, called before the file write or edit tools run). Its main goal is to enforce the [artifact](../agents/artifacts.md) storage standards (according to `.harness/instructions/artifacts.md` and `.harness/instructions/git-workflow.md`).

Internal logic:
1. Reads JSON from STDIN and extracts `tool_input.file_path` with a JSON parser, normalizing
   Windows separators before the check. A path outside the project (`CLAUDE_PROJECT_DIR`) is blocked with
   a message that names the exit from the project. The exception is the memory of the AI itself. Its
   adapter names the place: `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/<slug>/memory/` in Claude Code. When
   `CLAUDE_PROJECT_DIR` is a linked [worktree](../concepts/worktrees.md), a `.json` file directly in the main checkout's
   `.harness/.sandboxes/scratch/inbox/` is also allowed: an external worker writes its role report
   there. The hook finds the main checkout through the worktree's `.git` file and `commondir`. A path that
   cannot be resolved, or a payload without `tool_input.file_path`, is blocked too.
2. If the file name (basename) contains `pr-body`, `pr-comment`, or `issue-comment`, and its suffix is `.md`, `.markdown`, `.txt`, or none, the file is a PR body or a comment. Source files with such a name (`pr-comment.yml`, `src/pr-body.ts`) are ordinary files of the project. For a body:
   - The script allows writing only directly in the publication file directory `.harness/.sandboxes/pr_body/` (for example, `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md`) and blocks any other path, including `docs/tasks/`. After a successful submission through `gh`/`glab`, the file is deleted; on an error, it stays for a retry.
   - Any other file in `.harness/.sandboxes/pr_body/` is blocked.
3. For all other files (working files, drafts, specifications):
   - The exception is the bound session scratchpad: `.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`. Writing there is allowed only if `<session_id>` in the path equals `session_id` from the input JSON and matches `[A-Za-z0-9][A-Za-z0-9_-]{0,127}`. A path of another session is blocked. The scratchpad that the runtime itself assigns to the session outside the project (`<temp>/claude-<uid>/<project>/<session_id>/scratchpad/`) is allowed when `<session_id>` in the path equals `session_id` from the input JSON. The hook recognizes the short form of the same directory, `<temp>/claude-<uid>/s/<number>/scratchpad/`, by the shape of the path alone: the number is not the `session_id`, so the session cannot be checked by it. A PR or comment body is never written to either form, and the rest of the system temp stays closed.
   - A path inside a linked worktree of the project (a directory with a `.git` file) is checked against that worktree's root: its `docs/tasks/` and `.harness/.sandboxes/pr_body/` are allowed as in the main checkout.
   - A block of a PR or comment body outside its folder or with a wrong name carries the code `pr-body-location` and an FMEA entry; the other path blocks carry the code `scratch-location`.
   - The other directories of the project are allowed, `tmp` and `scratchpad` included: only a directory of the system is temporary, and it lies outside the project.
4. Codex sends an edit as `apply_patch`, with the patch in `tool_input.command`. The rule parses it the same way Codex does and checks every path of the headers `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:`. A patch for several files is refused if even one path is refused. A patch that cannot be parsed is refused with the reason `[apply-patch-unparseable]` and a hint about the format. The rule does not check the shell call `apply_patch <<'EOF'`: it is wired only to file-editing tools.
5. If none of the blocking conditions fired, the script exits successfully (allows the operation).
## 3. Contracts
- **Input (Input/Brief):** JSON through STDIN that contains information about the tool call, including `tool_input.file_path` and `session_id`.
- **Output (Output/Report):** Return code `0` (allow the tool to run), or `2` (block) with an error message in STDERR that names the violated rule from the documentation. In the verdict, a block gets the `reason_code` `scratch-location`, and an unparseable `apply_patch` gets `apply-patch-unparseable`.
## Source

[scratch_location.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/scratch_location.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py)

## See also {#see-also}

- [Artifacts and scratchpads](../agents/artifacts.md): where to keep drafts, briefs, and PR bodies.
- [protect-files](protect-files.md): what commands must not do outside the project.
- [/to-pull-requests](../skills/to-pull-requests.md): who writes the file with the PR body and deletes it.
- [Worktrees](../concepts/worktrees.md): how the working directories of tasks are arranged.
