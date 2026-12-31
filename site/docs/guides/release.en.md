# Releasing a version

The `/release` command releases a version of the project. Every ticket puts a changelog fragment into the
repository in advance. `/release` computes the version number from the fragments, assembles them into a
changelog section and opens the release PR. You choose the moment, and you merge.

The skill is part of `engineering-suite` and needs no orchestration. It goes through these steps:

1. It shows the released branch, the new version and every fragment. You confirm the plan.
2. It creates the release ticket and branch, assembles the changelog section, raises the version and runs the
   full QA gate.
3. It asks for a second confirmation and opens the release PR.
4. It checks that the full run passed on the last commit of the PR. You merge.
5. It waits for the tag and the publication, and after a release from a release branch it offers a Sync-PR.

## Set up the project {#settings}

Harness needs three paths: the version files, the changelog and the fragment directory. The `release` object
of [`.harness/project.json`](../getting-started/settings/project.md) sets them; every field is optional:

```json
{
  "release": {
    "version_files": ["VERSION", "pyproject.toml"],
    "changelog": "CHANGELOG.md",
    "fragments_dir": "changelog.d"
  }
}
```

- **`version_files`.** Supported files are `VERSION`, `pyproject.toml`, `package.json`, `Cargo.toml`,
  `gradle.properties` and `*.csproj`. If you list several files, they must hold the same version. Without this
  field, harness looks for a version file in the repository root and stops when there are several.
- **`changelog`.** A file in the Keep a Changelog format, `CHANGELOG.md` by default. It must exist before the
  first release.
- **`fragments_dir`.** The fragment directory, `changelog.d` by default.

Write the version as `X.Y.Z` without suffixes: `/release` cannot raise a pre-release or build version.
[`harness health`](commands.md#health) warns when it cannot determine the version file.

Harness adds neither a CI check of fragments nor a publication workflow to the project. Set them up in your
own CI: the [publication step](#publication) puts the `vX.Y.Z` tag on the merged commit, and `/release` waits
for that tag.

## Add a fragment in a ticket {#fragments}

Every ticket that changes behavior for the user needs a fragment. Add it in the same PR as the change. A
ticket that edits only documentation needs none. The file is named after the ticket number, for example
`changelog.d/142.md`:

```markdown
---
bump: minor
category: Added
---

- **[Report export]:** You can export the shift report to CSV. (#142)
```

- `bump` sets the level of the change: `patch`, `minor` or `major`.
- `category` sets the changelog section: `Breaking Changes`, `Added`, `Changed`, `Deprecated`, `Removed`,
  `Fixed` or `Security`.
- The text starts with `- ` and ends with the ticket number.

There are no other keys. A ticket has one fragment. A ticket PR edits neither `CHANGELOG.md` nor the version:
so parallel PRs do not conflict in one file, and nobody has to guess the version number in advance. The
developer writes the fragment; for a bug, [`/fix-bug`](fix-bug.md) adds it.

## How the version is computed {#version}

`/release` takes the current version of the released branch and raises it by the highest level among the
fragments.

| Current version | Fragment levels | New version |
| --- | --- | --- |
| `2.4.1` | `patch`, `patch` | `2.4.2` |
| `2.4.1` | `patch`, `minor` | `2.5.0` |
| `2.4.1` | `minor`, `major` | `3.0.0` |

Commit messages and PR titles do not affect the version. You can look at the plan in advance; the command
writes nothing:

```bash {.ah-code-wrap}
python .harness/skills/release/scripts/release_cut.py plan --repo .
```

## Release {#run}

```text
/release               # release from base_branch
/release --line 2.4    # release from release/2.4
```

In Codex, call `$release`. The working tree must be clean.

**First confirmation: the plan.** The skill names the branch and its commit, the current and the new version,
the version files and every fragment. Before your "yes" it writes nothing to the tracker or to Git. After it,
the skill creates the ticket "Release vX.Y.Z" and an issue branch, writes the section `## [X.Y.Z] - <date>`
into the changelog, deletes the collected fragments, raises the version and runs the full
[`/qa-gate`](qa-gate.md). If a `uv.lock` lies next to `pyproject.toml`, the project version is updated there
too.

**Second confirmation: the PR.** When the QA gate has passed, the skill names the target branch, the version
and the commit, and asks whether to open the PR. The first consent does not replace the second.

**You merge.** Before that, the full `/qa-gate` and the full CI must pass on the last commit of the PR. If the
project uses [orchestration](../backend-orchestration.md), only a full run confirms the pair of the candidate
and the target branch too. A new commit in the PR voids the earlier results.

## Publication {#publication}

After the merge, the CI of your project publishes the release: it puts the `vX.Y.Z` tag on the merged commit
and creates the release. The skill itself never creates or moves a tag; it only checks that the tag appeared
on the remote.

When you set up this workflow, take into account:

- run it on a push to `base_branch` and to `release/**`, and end it without a publication when the tag of the
  current version already exists: a hotfix merge does not change the version;
- compare the tag, the version file and the changelog section before the build;
- do not mark a release of an old line as the latest: `2.4.3` after `2.5.0` does not become the latest.

The tag is needed later as well: harness finds the released lines by the `vX.Y.Z` tags, and without them there
is nothing to create a hotfix from. [Harness next releases](../agents/releases.md) shows how harness itself
is published.

## Hotfix and the release/X.Y branch {#hotfix}

A hotfix corrects a released version and does not bring new features from `base_branch`. For this, the
released line `X.Y` gets its own protected branch.

1. Create a ticket labeled `type::hotfix`. The simplest way to fix it is [`/fix-bug`](fix-bug.md); the
   `--target hotfix=X.Y` flag names the line.
2. If there is no `release/X.Y` branch yet, the first hotfix of the line creates it: from the latest `vX.Y.Z`
   tag and only after your confirmation.
3. The hotfix PR goes into `release/X.Y`. The branch collects fixes until you decide to release them.
4. `/release --line X.Y` releases the next patch version of this line.

If the fix is already in `base_branch`, bring it to `release/X.Y` in a separate `type::hotfix` ticket that
cherry-picks the commit. Direct commits to `release/*` are not allowed: the
[`block-direct-master`](../hooks/block-direct-master.md) hook blocks them.

## Sync-PR after a line release {#sync}

After a release from `release/X.Y`, the fixes must return to the other branches. `/release` offers a chain of
Sync-PRs:

1. From `release/X.Y` into `base_branch`.
2. After that merge, from `base_branch` into every open `integration/*`.

The skill opens each Sync-PR after a separate confirmation, and you merge it. It carries the `pr::sync`
[label](../reference/labels.md) and closes no tickets. It never goes from the release branch straight into
`integration/*`: otherwise you would resolve the same conflict in every branch. The next release of
`base_branch` counts its version from the value that arrived.

## Why /release stops {#refusals}

| Reason | What to do |
| --- | --- |
| There are no fragments | There is nothing to release. Check that the tickets added fragments |
| Several version files were found | List the right ones in `release.version_files` in an ordinary ticket |
| The versions in the files differ | The message names every file and value. Make them equal in a separate ticket |
| A fragment has an error | The message starts with the file name. Correct `bump`, `category` or the text |
| The changelog already has a section of this version | Check that the version file is not behind the previous release |
| There is no `release/X.Y` branch | The first hotfix of the line creates it, not `/release` |
| The working tree is not clean | Commit or remove your edits |
| The released branch moved, or the fragments changed after the plan | The skill starts again and shows a new plan |
| `/qa-gate` failed | The PR is not opened. Fix the cause and repeat the release |

## See also {#see-also}

- [The release skill](../skills/release.md): the exact steps and commands the agent runs.
- [/fix-bug](fix-bug.md): how to fix a bug and prepare a hotfix.
- [Git workflow](../agents/git-workflow.md): protected branches, the ticket PR and the integration PR.
- [project.json settings](../getting-started/settings/project.md): the full contract of the `release` object.
- [QA gate and Release Gate](qa-gate.md): what counts as a full run before the merge.
- [Releases](../releases/index.md): the version history of harness itself in the same changelog format.
