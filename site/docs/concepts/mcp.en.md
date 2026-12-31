# MCP server

`harness mcp` is a local MCP server through which an agent reads project data: the installed skills
and hooks, the [Repo Map](repo-map.md), the [Context Package](context.md) and the accepted QA result.
It gives an MCP client this data in a structured form, without parsing harness files and command
output.

The server changes and runs nothing: it has no checks, no builds and no writes to the project.

## Connect {#connect}

The server uses the stdio transport: the client starts the process itself and exchanges messages with
it through stdin and stdout. No port is opened. Set these values in the MCP client:

| Parameter | Value |
| --- | --- |
| Transport | `stdio` |
| Command | `python3` |
| Arguments | `/path/to/harness/bin/harness.py`, `mcp`, `/path/to/repository` |

The last argument is the project path. Use absolute paths, because the client chooses the working
directory. One server serves one project; add a second entry for a second project. Where these
settings are stored depends on the client: installing harness does not change them. The
[`protect-hook-policy`](../hooks/protect-hook-policy.md) hook stops an agent's edit of `.mcp.json` and
`.cursor/mcp.json` until a human approves it.

You can check the server without a client by one JSON-RPC line:

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \
  | python3 harness/bin/harness.py mcp /path/to/repository
```

The answer lists five tools. The server declares no resources and no prompts.

## Tools {#tools}

All arguments are non-empty strings. An unknown argument is rejected.

| Tool | Arguments | What it returns |
| --- | --- | --- |
| `skill_inventory` | `name`: optional, a filter by skill name | The project skills: path, source, capabilities and local changes, and the paths where the AI runtimes find skills |
| `artifact_inventory` | `kind`: optional, `discovery`, `skills`, `hooks` or `templates` | The full inventory of what is installed or one part of it, as `harness inventory --json` prints it |
| `repo_map` | `commit`: required, a full SHA; `seed`: optional, a file path | The repository map at that commit |
| `context_package` | `batch_id` and `package_id` are required; `section`: `summary` (default), `diff`, `symbol_graph`, `file_hashes` or `full` | A registered role package or one section of it |
| `accepted_qa` | `ticket`, `branch` and `candidate_commit` (a full SHA) are required | The accepted QA result: `candidate_commit`, `batch_id` and `outcome` |

Details:

- `repo_map` writes no cache and installs no parsers. When a map with signatures already exists for
  this commit with the same parameters, the server returns it. Otherwise the answer holds only paths
  and names the reason in `degradation_reason`. The map budget is at most 4000 tokens.
- `context_package` and `accepted_qa` work only with
  [orchestration](../backend-orchestration.md) installed. The `harness-runtime` process holds its
  records and must be running.

## Errors and limits {#errors}

| Answer | Cause and what to do |
| --- | --- |
| `-32602` | Invalid arguments, for example a short SHA or an unknown `section` |
| `-32603` `Project data unavailable` | The data was not read: no package with this id, `harness-runtime` is not running, or an unknown commit |
| `-32000` `Response too large` | The answer is larger than 1 MiB. The message says how to narrow the request of this tool |
| `-32700` `Request too large` | The request is larger than 1 MiB |
| `orchestration_not_installed`, `retryable: false` | `accepted_qa` was called in a project without orchestration |
| `qa_evidence_unavailable`, `retryable: true` | There is no accepted QA for this commit, or the data is unavailable now |

The last two errors arrive in the tool result with `isError: true`, the others as protocol errors.
The server never cuts an answer silently.

## What it is not {#limits}

- The server does not replace the orchestration CLI: you cannot start roles, accept reports or change
  state through it.
- [Project memory](memory.md) is not among the tools: search it with `harness memory search`.
- The server reads the data that your user account can read and has no authorization of its own.
  Connect it only to a client that may see the project code.

## See also {#see-also}

- [Repo Map](repo-map.md): how to build a map with signatures that the server can then return.
- [Context for roles](../guides/orchestration/context.md): how a package is registered and which sections it has.
- [Clean-room QA](../guides/orchestration/qa.md): where the accepted QA result comes from.
- [Runtime discovery](../runtime-discovery.md): where the AI runtimes look for project skills.
- [CLI and configuration](../reference/cli.md): the `mcp`, `inventory` and other commands.
- [protect-hook-policy](../hooks/protect-hook-policy.md): why an agent cannot change MCP settings by itself.
