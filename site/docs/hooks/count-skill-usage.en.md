# count-skill-usage

## 1. Name and localization
- **English name:** count-skill-usage
- **Translation / Essence:**

```text
Collection of skill usage statistics.
```
## 2. Full description
The `PreToolUse(Skill)` hook counts the calls of [each skill](../reference/skills.md) for later analysis. It keeps a record and bans nothing, so it does not stop the agent: if the counter cannot be written, the [hook core](hook-response.md) allows the call and reports the error.

How the hook counts:
1. It takes the name of the skill from the data of the call. Without a name, it does nothing.
2. It reads the counters from `.claude/.skill-usage.json` in the project directory. If the file is missing or damaged, the count starts again.
3. It adds one to the counter of the skill.
4. It writes a new file next to the old one and replaces the old one with it, so an interrupted write does not damage the counters.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the tool call through stdin: the name of the skill is in `tool_input.skill`.
- **Output (Output/Report):** Code `0`. Creates or updates the file `.claude/.skill-usage.json` and saves the updated skill statistics.
## Source

[skill_usage.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/skill_usage.py)

## See also {#see-also}

- [Skills reference](../reference/skills.md): which skills exist and when to call them.
- [Delivery Stats](../skills/delivery-stats.md): the delivery statistics: the time and the cost of tasks.
- [hook-response](hook-response.md): why a failure of the counter does not stop the agent.
