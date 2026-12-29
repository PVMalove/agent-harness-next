# block-pr-merge

## 1. Name and localization
- **English name:** block-pr-merge (PreToolUse Hook)
- **Translation / Essence:**

```text
Ban on PR/MR auto-merge / Blocking of the agent running the commands `gh pr merge` and `glab mr merge` (including the alias `glab mr accept`) to keep merging under manual control.
```
## 2. Full description
This script is an interceptor (a PreToolUse hook for Bash) that implements the "Zero Auto-Merge" policy described in the workflow documentation `.harness/instructions/git-workflow.md`, in the same way for GitHub (`gh`) and GitLab (`glab`).
The hook's responsibility is to stop the AI agent from completing the lifecycle of a Pull Request or Merge Request on its own by merging it.

`pr_commands.py` makes the decision: it parses the command and looks at the programs that the command starts.

- **A run is blocked** for `gh pr merge`, `glab mr merge`, and `glab mr accept`, also in a chain, after `sudo`, `env`, or `timeout`, inside `bash -c`, `eval`, `$(…)`, in text that a shell executes (a heredoc, `echo … | sh`), and through a variable with a literal value (`G=gh; $G …`).
- **A merge through the API is blocked.** This is a `gh api`, `glab api`, `curl`, or `wget` call that merges a PR/MR or a branch: `PUT …/pulls/<n>/merge`, `PUT …/merge_requests/<n>/merge`, `POST repos/<owner>/<repo>/merges`, and the GraphQL mutations `mergePullRequest`, `enablePullRequestAutoMerge`, `enqueuePullRequest`, `mergeBranch`, `mergeRequestAccept`. A read of the same address is allowed: `gh api repos/o/r/pulls/5/merge` only tells whether the PR is merged.
- **Text is not blocked.** The same words in an argument of `grep` or `echo`, in a commit message, in the text of a comment, and in a heredoc that goes to a file or to Python are data.
- The hook checks a payload without a string command by its raw text. Without Python, and with a partial copy of `pr_commands.py`, it blocks any command.

**Boundary.** The hook stops an explicit command of the agent. It passes a command that it cannot parse, and a merge from a script, through a computed variable, or through an alias. The server gives the final ban: branch rules of GitHub or GitLab that require the approval of a person. The owner of the repository turns them on.
## 3. Contracts
- **Input (Input/Brief):** The JSON payload of the Bash tool call through standard input (`stdin`); the decision is made from the field `tool_input.command`.
- **Output (Output/Report):**
  - **Success (Allow):** Return code `0` (empty output) if the command does not start a merge.
  - **Failure (Block):** Return code `2` and a text message in `stderr` that explains the reason for the ban, if the command starts a merge, if Python is not found, or if `pr_commands.py` gave no decision.
## Source

[block-pr-merge.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/block-pr-merge.sh), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)
