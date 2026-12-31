# writing-for-agents — Documents for agents

## 1. Name and localization

- **English name:** `writing-for-agents`
- **Translation:** Documents for agents.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/writing-for-agents/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Helps you write documents for agents: skills, `AGENTS.md`, `CLAUDE.md` and the guides they point to. The
skill explains how to word a pointer to a document so that the agent opens it in time, what to keep in the
main text and what to move out, and how to remove sentences that do not change the agent's behavior.

## 3. Application

The model can choose the skill itself, and you can call it with `/writing-for-agents`. The source
`SKILL.md` defines the order of steps, the entry conditions and the limits. This page only describes the
pinned upstream version briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [Map of agents and guides](../../agents/index.md): the other subagents and instructions.
- [Context management](../../concepts/context.md): how the harness limits and assembles the agent context.
- [Skill discovery](../../runtime-discovery.md): the directories agents load skills from.
- [Skill profiles](../../getting-started/settings/skill-profiles.md): how to set the skill set of the project and of a role.
- [Map of skills and roles](../index.md): the project skills and orchestration roles by stage of work.
