# setup-matt-pocock-skills — Configuring engineering skills

## 1. Name and localization

- **English name:** `setup-matt-pocock-skills`
- **Translation:** Configuring engineering skills.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/setup-matt-pocock-skills/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Configures the repository once for the engineering skills: the issue tracker, the triage label vocabulary,
and the location of the domain documents. The upstream version writes this to `docs/agents/` and adds an
`## Agent skills` section to `CLAUDE.md` or `AGENTS.md`.

## 3. Application

Run the skill with `/setup-matt-pocock-skills`: the model never chooses it by itself. The source
`SKILL.md` defines the order of steps, the entry conditions and the limits. This page only describes the
pinned upstream version briefly.

!!! note "`engineering-suite` replaces this skill"

    In the [`engineering-suite`](../../harness-guide.md) capability a [first-party
    override](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/setup-matt-pocock-skills/SKILL.md)
    works instead. It writes the tracker to the `tracker` field of
    [`.harness/project.json`](../../getting-started/settings/project.md) and keeps the guides in
    `.harness/instructions/`, where `harness update` installs them. The labels in the tracker are created by
    [`/setup-labels`](../setup-labels.md). `mattpocock-suite` ships the unchanged upstream version.

## See also {#see-also}

- [Issue tracker](../../agents/issue-tracker.md): the GitHub, GitLab and local tracker commands.
- [Triage labels](../../agents/triage-labels.md): what the labels mean and how the states change.
- [project.json settings](../../getting-started/settings/project.md): the tracker, branch and check fields.
- [/setup-labels](../setup-labels.md): how to create the project labels in the tracker.
- [Skills index](../../reference/skills.md): what the project versions change compared with upstream.
