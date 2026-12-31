# wizard — Interactive action wizard

## 1. Name and localization

- **English name:** `wizard`
- **Translation:** Interactive action wizard.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/wizard/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Creates an interactive bash wizard for the steps only a human can do: infrastructure, credentials and CI
secrets, an unfamiliar third-party dashboard, a one-off migration or cutover. The script opens the pages,
explains what to click, takes the values and writes them to `.env` or to GitHub secrets. The secrets you
type are not shown on the screen.

The skill agrees the list of steps with you before it generates the wizard and does not run the finished
wizard itself. By default the wizard is for one run: commit it to the repository only when the procedure
will be repeated.

## 3. Application

The model can choose the skill itself, and you can call it with `/wizard`. The source `SKILL.md` defines
the order of steps, the entry conditions and the limits. This page only describes the pinned upstream
version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [Secrets and tokens](../../getting-started/settings/secrets.md): where to keep credentials.
- [Integrations](../../getting-started/settings/integrations.md): the inventory of the project MCP servers, plugins and hooks.
- [Dependencies and environment](../../getting-started/settings/environment.md): tool versions and preparing the environment.
- [block-scratch-outside-docs-tasks](../../hooks/block-scratch-outside-docs-tasks.md): why writing a draft was refused and where to put it.
