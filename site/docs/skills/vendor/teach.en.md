# teach — Teaching in the working environment

## 1. Name and localization

- **English name:** `teach`
- **Translation:** Teaching in the working environment.
- **Source skill:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/teach/SKILL.md)

<span id="2-russian-description"></span>

## 2. Description

Teaches the user a new skill or concept over several sessions. The current directory becomes a teaching
workspace: it holds the goal of the learning (`MISSION.md`), the sources, HTML lessons, reference
materials and records of what the user has already learned. The skill chooses the next lesson from these
records.

Run the skill in a separate directory rather than in the project repository: it creates its own files
there. You can name the topic right after the command.

## 3. Application

Run the skill with `/teach`: the model never chooses it by itself. The source `SKILL.md` defines the order
of steps, the entry conditions and the limits. This page only describes the pinned upstream version
briefly.

This skill has no project version: the [`engineering-suite`](../../harness-guide.md) capability installs
it unchanged.

## See also {#see-also}

- [wait-what](wait-what.md): explaining an unclear answer again.
- [research](research.md): gathering facts from primary sources into a repository file.
- [Glossary](../../reference/glossary.md): the harness terms.
- [Map of skills and roles](../index.md): the project skills and orchestration roles by stage of work.
