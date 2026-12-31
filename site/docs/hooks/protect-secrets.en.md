# protect-secrets

## 1. Name and localization
- **English name:** protect-secrets (PreToolUse Hook, the Git hook `pre-commit`)
- **Translation / Gist:**

```text
Protection of secrets: the value of a key does not get into the conversation with the model or a commit, does not leave for the network or a public text, and is not lost from its file.
```
## 2. Full description
A critical `PreToolUse` hook for commands, reads and searches of files, edits, opened pages, and MCP calls. Everything that the agent has read stays in the conversation and the logs, so a key shown to it has to be replaced. And a file with keys that Git does not store cannot be restored after a deletion.

| Reason | What the hook stops | Can a person allow it |
| --- | --- | --- |
| `secret-access` | The model would see the secret, or the secret would get into a file with another name or be lost | Yes, [once](../concepts/hooks.md#approval) |
| `secret-leak` | The secret would leave for the network, a published text, the address of a page, or the data of an MCP call | No: a person does this action |
| `secret-in-commit` | The commit would add a secret to the Git history | Yes, once |

**The hook follows the value, not the name of the file.** It finds the secrets in the file and traces which lines remain after `grep`, `cut`, `sed`, `awk`, and `jq`, and where the output goes. So ordinary work with settings is not stopped:

| Allowed | Stopped |
| --- | --- |
| `grep PORT .env`, `cut -d= -f1 .env`, `grep -c KEY .env` | `cat .env`, `grep -i key .env`, a read of `.env` with a tool |
| `source .env && make run`, `docker run --env-file .env web` | `echo $API_TOKEN`, `gh auth token` |
| `cp .env .env.local` | `cp .env notes.txt` |
| `echo DEBUG=1 >> .env`, a replacement of `PORT=3000` in `.env` | `rm .env`, `echo PORT=1 > .env`, an edit that removes a key |
| `curl -H "Authorization: Bearer $TOKEN" …`, `ssh -i id_ed25519 prod` | `curl -d @.env …`, `scp .env prod:/tmp/`, `gh gist create .env` |

The hook stops a search over a directory (`grep -r`, `rg`) only when the expression finds a line with a secret: `grep -rn PORT .` passes also when the directory contains a `.env`.

**What counts as a secret:**

- the values of keys and passwords in the files that usually hold them: `.env*`, `*.pem`, `*.key`, `*.tfvars`, `credentials.json`, `secrets.yaml`, `.npmrc`, `.pypirc`, and similar ones;
- the files that are secret as a whole: private SSH keys, `*.p12`, `*.jks`, `.netrc`, `.pgpass`;
- the directories where programs and the AIs themselves store the login of a person: `~/.ssh`, `~/.aws`, `~/.kube`, `~/.config/gh`, `~/.codex/auth.json`;
- environment variables with keys, because every command of the agent inherits them;
- a key of a known form, for example a GitHub token, in the command itself, the text of a PR, the address of a page, or the data of an MCP call.

A file that Git stores and a file without the values of keys (`.env.example`) do not count as a secret.

**In a commit** the hook checks only the lines that the commit adds. In an ordinary file it looks for a key of a known form and for a password in the address of a remote machine; in `.env` and similar files, for any value that is named as a secret. It does not let a key file (`id_rsa`, `*.p12`) through at all. The Git hook `pre-commit` does the same check, so it also covers a commit from a script and a commit of a person: Git asks the person in the terminal. The lines that a merge brings are already in the history, so the hook does not check them.

Known limitations:

- The hook does not see a file that a script reads (`python show.py`) and a variable that the script prints.
- Codex does not show its web search to hooks.
- The hook does not compute a complex `sed` or `awk` expression: it assumes that such a command prints the whole file.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the tool call through stdin: the command, the path, the new text of the file, the address of the page, or the data of the MCP call, and the directory `cwd`.
- **Output (Output/Report):** code `0` when the secret stays where it is. Otherwise code `2`, the `reason_code` `secret-access`, `secret-leak`, or `secret-in-commit`, and a message in `stderr`: where the secret is and how to do without it. The message does not contain the value.
## Source

[protect_secrets.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_secrets.py), [commit_secrets.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/commit_secrets.py), [secret_patterns.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/secret_patterns.py), [text_filters.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/text_filters.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py)

## See also {#see-also}

- [Secrets and tokens](../getting-started/settings/secrets.md): where the harness expects tokens and how to keep them out of Git.
- [check-prompt-secrets](check-prompt-secrets.md): what to do when a key is already in the prompt.
- [install-and-update](install-and-update.md): how the `pre-commit` that looks for secrets in a commit is installed.
- [Useful commands](../guides/commands.md): how to show the agent a needed value once.
- [Hook policy and profiles](../reference/hooks.md): what the decision journal records.
