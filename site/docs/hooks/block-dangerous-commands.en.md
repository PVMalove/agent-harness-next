# block-dangerous-commands

## 1. Name and localization
- **English name:** block-dangerous-commands (PreToolUse Hook)
- **Translation / Gist:**

```text
A stop for commands whose effects Git cannot undo: the system, code from the network, publication, infrastructure, databases, and a start of an AI without limits.
```
## 2. Full description
A critical hook for `PreToolUse(Bash)` and MCP calls. The other hooks protect the repository and the files. This one protects everything else that the agent can reach from the command line: the machine itself, package registries, the cloud, and databases. The refusal names a safe option. If the stopped command is the one that is needed, a person [allows it once](../concepts/hooks.md#approval).

| Reason | What the hook stops | Examples | What the hook offers |
| --- | --- | --- | --- |
| `system-change` | Administrator rights, services and the schedule, programs and settings of the whole machine, processes of others, disk partitions, a write permission for everyone, a container with access to the whole machine, a login to services | `sudo …`, `crontab -r`, `apt-get install`, `npm install -g`, `killall node`, `git config --global`, `docker run --privileged`, `gh auth login` | An installation into the project, `kill <pid>`, `git config --local` |
| `remote-code` | Code from the network or an encoded text that runs before anyone reads it | `curl … \| sh`, `bash <(curl …)`, `base64 -d \| sh`, a download of a file and its run in one command | Save it to a file, read it, and run it with a separate command |
| `publication` | A release of a package or an image, a GitHub release, and access to the machine from the internet | `npm publish`, `docker push`, `gh release create`, `ngrok http 3000` | `--dry-run`, `npm pack`, `docker build` |
| `infrastructure-change` | A change of the cloud, a cluster, or servers, a deployment of a new version, the settings of the repository on the server | `terraform apply`, `kubectl delete`, `helm upgrade`, `aws s3 rm`, `npm run deploy:prod`, `gh secret set` | `terraform plan`, `kubectl diff`, `gh secret list` |
| `data-loss` | A deletion of data in a database, of volumes, and of queues | `DROP TABLE`, `TRUNCATE`, `DELETE` and `UPDATE` without `WHERE`, `redis-cli FLUSHALL`, `prisma migrate reset`, `docker compose down -v` | `SELECT`, a `WHERE` condition, a test database |
| `unrestricted-agent` | A start of an AI with its confirmations, sandbox, or hooks turned off | `claude --dangerously-skip-permissions`, `codex --yolo`, `gemini --approval-mode yolo` | A start without this option, or a subagent |

**What passes.** The hook stops an action, not a program, so these are allowed:

- a read and a trial run: `systemctl status`, `crontab -l`, `terraform plan`, `npm publish --dry-run`, `--help`;
- work with this machine and its own cluster: `docker push localhost:5000/web`, `kubectl --context kind-dev delete ns demo`;
- system changes inside a container: `docker exec web sudo apt-get install -y jq`, or a session that itself works in a container;
- a deletion of test data, when the name of the database, the volume, or the environment has the word `test`, `tmp`, or `temp`: `dropdb app_test`;
- the same words in a commit message, a `grep` pattern, or a file name.

**The catalog of commands.** `CATALOG` in `dangerous_commands.py` consists of groups: what the command threatens, the program with its subcommand and options, and a safe option. A new dangerous command is a new line of the catalog. Separate functions look for what a line cannot describe: downloaded code, SQL in the arguments and on the stdin of a database client, a change of the repository settings through `gh api`, and the options that turn off the protection of an AI (the adapters name them). The hook also finds a program behind wrappers: `sudo`, `env`, `timeout`, `npx`, `uv run`, `xargs`, `find -exec`, `ssh`.

**MCP.** The hook checks a call that runs a command or SQL as the command itself. It judges the other tools by their names: it stops `delete_records` and `deploy_service` and lets `list_deployments` pass.

Known limitation: the hook sees the command, not what a script started by it does. Inside a script only `git`, `gh`, and `glab` are checked ([call-guard](call-guard.md)). A script with a neutral name (`./run.sh`, `npm run sync`) can do any of these operations, so the rights of keys and servers remain the last line of defense.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the tool call through stdin: the command in `tool_input.command`, or the name and the data of the MCP call.
- **Output (Output/Report):** code `0` when the command is not in the catalog or is safe where it runs. Otherwise code `2`, a `reason_code` from the table above, and a message in `stderr`: what the command threatens, its dangerous part, and a safe option.
## Source

[dangerous_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/dangerous_commands.py)

## See also {#see-also}

- [Useful commands](../guides/commands.md): how to allow a needed command once.
- [call-guard](call-guard.md): what is checked inside a script.
- [Releasing a version](../guides/release.md): how to release a project version without a publication by the agent.
- [Worker access plan](../guides/orchestration/access.md): which network and commands a worker can use.
- [Hook policy and profiles](../reference/hooks.md): the reason codes and the lifetimes of permissions.
