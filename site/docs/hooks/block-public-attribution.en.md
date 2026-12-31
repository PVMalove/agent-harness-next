# block-public-attribution

## 1. Name and localization

- **English name:** block-public-attribution
- **Translation / Essence:**

```text
Blocking of AI attribution in public Git metadata
```

## 2. Full description

The hook runs at the `PreToolUse` stage for `Bash` and guards the [Git workflow rules](../agents/git-workflow.md). It checks commit messages, PR/MR titles and bodies, pushes, and tracker text: issues, comments and notes in GitHub and GitLab.

Assistant and model names — Claude, Codex, OpenAI, ChatGPT, GPT, Copilot, Gemini — are allowed as project vocabulary, including paths such as `.claude/` and `CLAUDE.md`. Human developer `Co-Authored-By` trailers are also allowed. When forming a commit, the agent must never add itself as an author or coauthor.

Every publication surface uses the same rule: reject known assistant signatures in `Co-Authored-By`, claims such as "generated/written/created/authored/produced by/with/using/via <assistant>" (the standalone word `AI` counts as an assistant here), an `AI-generated` mark, and assistant session URLs (`claude.ai/`, `chatgpt.com/`, `chat.openai.com/`). The check recognizes known signatures by assistant name; it does not establish a person's identity. Ordinary names and human developer coauthor trailers pass.

The execution logic includes:
1. Safe JSON parsing (through Python) to extract the command being run from `tool_input.command`.
2. Parsing of the command with the parser that the other hooks use. A heredoc body is stdin, not command words, so the hook checks it only when it becomes the value of an argument, for example `-m "$(cat <<'EOF' ... EOF)"` or `--body "$(cat <<'EOF' ... EOF)"`.
3. A search for publications among the programs that the command runs, also inside `bash -c`, a loop, and brackets: `git commit`, `git merge`, `git tag`, `git push`, creation and edits of a PR/MR and an issue, comments, `gh pr review`, `gh pr close` and `gh issue close` with a comment, `gh release create|edit`, notes `glab issue|mr note`, `gh api`, and `glab api`. An MR created through `glab api` on `…/merge_requests` counts as a PR publication, like `glab mr create`.
4. For `git commit`, `git merge`, and `git tag`, the hook checks `-m`/`--message`, `--trailer`, and the file `-F`/`--file`. For each publishing command, a table defines which short and long flags carry text in exactly this CLI:
   - `gh pr create|new|edit|comment|close`, `gh issue create|new|edit|comment|close` — `-t`/`--title`, `-b`/`--body`, `-c`/`--comment`, and the file `-F`/`--body-file`;
   - `gh pr review` — `-b`/`--body` and the file `-F`/`--body-file`; `gh release create|edit` — `-t`/`--title`, `-n`/`--notes`, and the file `-F`/`--notes-file`;
   - `glab mr create|new|edit|update`, `glab issue create|new|update` — `-t`/`--title`, `-d`/`--description`, and the file `--description-file`;
   - `glab issue note`, `glab mr note` — `-m`/`--message`;
   - `gh api`, `glab api` — the fields `-F`/`--field` and `-f`/`--raw-field` with the key `body`, `description`, or `title`; the value `-F key=@<path>` is read from a file.

   In gh, `-d` is `--draft`, in glab `-b` is `--target-branch`, and `-m` outside notes is a milestone: such flags do not count as text. All forms are read: `-t X`, `-tX`, `-t=X`, the cluster `-dt X`, `--title=X`, and repeated flags.
5. Check of the string values and of the content of the specified files against the shared attribution pattern. The file must be reachable by a literal path (a relative path starts at the directory that the command entered with `cd`): a shell variable, `-` or `@-` (stdin), and a nonexistent path block the command with the code `public-metadata-file-unreadable` and an [FMEA](../concepts/fmea.md) entry: write the text to a file with a separate call, then repeat the publication with the literal path.
6. For push commands and for PR/MR create/edit commands, the messages of local (unpushed) commits reachable from `HEAD` (`git log --no-merges HEAD --not --remotes`) are also checked.
7. If the script finds prohibited substrings or hits an error while reading files or strings, it aborts the command, returns error code `2`, and prints a warning to stderr.

## 3. Contracts

- **Input (Input/Brief):** A JSON object passed on `stdin` that contains the parameters of the tool call (in particular, `tool_input.command`). When needed, it reads message files (by the paths from the command arguments) and the history of local commits.
- **Output (Output/Report):** If the check succeeds, it returns code `0` (the command is allowed). If it finds AI attribution, it prints an error message to `stderr` and exits with code `2` (execution is prohibited). The message names the level: Git metadata or tracker text. If the payload has no string `tool_input.command` or Python 3.9+ is not found, the hook also returns code `2`.

## Source

[public_attribution.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/public_attribution.py)

## See also {#see-also}

- [Git workflow](../agents/git-workflow.md): the rules for commits and for PR titles and bodies.
- [PR Composer](../agents/pr-composer.md): who writes the PR body and which template it uses.
- [Issue tracker](../agents/issue-tracker.md): how to publish issues and comments through a file.
- [Artifacts and scratchpads](../agents/artifacts.md): where the file with the PR body stays before it is sent.
- [FMEA catalog](../concepts/fmea.md): the catalog of causes and recoveries that the refusal refers to.
