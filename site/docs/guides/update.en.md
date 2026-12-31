# Updating Harness

An update goes in order: new harness code, a review of the changes, a write into the project, a check,
and the runtime. Only the third step, `update`, changes the project. Everything before it is safe to run.

```bash {.ah-code-wrap}
harness self-update
harness diff /path/to/repository
harness update /path/to/repository
harness health /path/to/repository
```

If the `harness` command is [not installed](../getting-started/index.md#the-harness-command), run
`python3 harness/bin/harness.py` from the harness clone.

!!! warning "Moving from 1.x"

    On a project with a version-3 `ledger.json`, `harness update` with the approval flags moves the
    orchestration state to the runtime store. Only a human runs that command; the
    [upgrade guide to 2.0](upgrade-2-0.md) describes the procedure.

## 1. Update the harness clone: self-update {#self-update}

A project receives the files of the harness version the command runs from, so update the clone first:

```bash {.ah-code-wrap}
harness self-update                  # the branch of origin/HEAD
harness self-update --ref <branch>   # another origin branch
```

`harness self-update` fetches the branch from `origin` and detaches the clone at its latest commit.
The command refuses and leaves the clone unchanged when:

- the clone has uncommitted changes or commits that are not on `origin`;
- `origin` has no such branch;
- the CLI lies inside another repository.

Keep a separate clone for this that nobody develops in: `self-update` moves its HEAD.

## 2. Review the changes: diff {#diff}

```bash {.ah-code-wrap}
harness diff /path/to/repository
```

The command writes nothing. Exit code `0` means the snapshot matches the harness version, `1` means
there are differences. `--json` prints a machine-readable report.

| Group | What happened to the file | What `update` does |
| --- | --- | --- |
| `added`, `missing` | New in this version, or deleted in the project | Writes it |
| `package_changed` | Changed only in harness | Replaces it |
| `retired` | No longer part of the set, and you did not change it | Deletes it |
| `local_changed` | Changed only in the project | Stops |
| `conflict` | Changed both in the project and in harness | Stops |

`seed_differing` lines describe seed files: [hooks](../concepts/hooks.md), rules, subagents and instructions that
a project may edit itself. They do not stop `update`.

## 3. Update the project: update {#update}

Commit or save your own edits, then run:

```bash {.ah-code-wrap}
harness update /path/to/repository
```

When managed files have local edits, the command lists them, exits with an error and changes nothing.
Decide what to do with the edits and, if needed, repeat the command with a flag:

| Flag | What it overwrites | Backup |
| --- | --- | --- |
| no flag | Unmodified managed files, and seed files that are outdated by version | for seed files |
| `--force-managed-files` | All managed files; modified seed files stay | no |
| `--force-seed-file PATH` | One seed file; the flag is repeatable | yes |
| `--force-seed-files` | All seed files that differ | yes |
| `--force` | Managed and seed files | for seed files only |

Seed file backups go to `.harness/.sandboxes/seed-backups/<UTC time>/`. The
[merge contract](../hooks/install-and-update.md) describes how `update` merges hook settings and groups
seed files.

`--capability` sets the whole set anew, for example when you enable
[orchestration](orchestration/setup.md#1-enabling). Repeat the flag for every capability you want to keep:
`update` removes the files of the others. Without the flag the set stays the same.

### Updating from an agent sandbox {#sandbox}

The agent sandbox does not allow writes to `.claude/hooks`, `.claude/settings*.json` or the skills
directory, so `harness update` run by an agent fails with `Read-only file system`. An exemption by
command name does not depend on the clone path. Add to `sandbox.excludedCommands` in
`~/.claude/settings.json`:

```json
["harness update *", "harness health *", "harness self-update *"]
```

An excluded command still goes through the runtime permission check. A write into `.claude/` may
ask for confirmation.

## 4. Check the installation: health {#health}

```bash {.ah-code-wrap}
harness health /path/to/repository
```

On `fail`, the command prints the cause and the fix command. [Useful commands](commands.md#health) explains how to
read the report, and [Troubleshooting](troubleshooting.md) explains common messages.

Codex runs project hooks only after you confirm them. If `update` changed `.codex/hooks.json`, confirm
them again. The other AIs must trust the project folder. The line
`ещё ни разу не запускались` (have never run) in `harness health` names the AIs whose hooks have not worked
yet ([details](../hooks/install-and-update.md#hooks-activity)).

## 5. Update the runtime {#runtime}

This step applies only with `backend-orchestration`. `harness update` does not update the
`harness-runtime` binary, so rebuild it in the harness clone:

```bash {.ah-code-wrap}
cd ~/.local/share/agent-harness/native/harness-runtime
cargo build --release
```

If `PATH` holds a copy of the binary, replace the copy too. `harness health` does not warn about an
outdated copy: the `orchestration.runtime_build` check compares the build with its sources only when
they are in the checked repository itself.

A running `serve` keeps executing the old code, so restart it after the build:

```bash {.ah-code-wrap}
harness-runtime restart --repo /path/to/repository
```

Restart a `systemd` service through `systemd` itself:
`systemctl --user restart harness-runtime.service`.

The [Runtime](orchestration/setup.md#runtime) section covers startup, the `systemd` service and autostart.

<span id="next"></span>

## See also {#see-also}

- [Releases](../releases/index.md): what changed in each version of harness.
- [Upgrade to 2.0](upgrade-2-0.md): the move from 1.x, the transfer of the orchestration state and the rollback.
- [Hook installation and update](../hooks/install-and-update.md): how `update` merges hook settings and treats seed files.
- [Project setup in the console](../console-configuration.md): the same update with a diff of each file.
- [CLI and configuration](../reference/cli.md): the flags of `self-update`, `diff`, `update` and `health`.
- [Troubleshooting](troubleshooting.md): the installer messages and what to do about them.
