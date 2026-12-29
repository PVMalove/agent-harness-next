# Acceptance commands that QA runs

Read this only when the brief carries `acceptance_commands`.

Each record `{"dod_item": <n>, "command": "<command>"}` names a project command that the numbered
`definition_of_done` item asks for. QA runs the command once on the exact candidate, after
code-review. A failure there returns the work through a developer-retry with its evidence.

- If the brief's `verification_commands` does not list the command, do not run it, and do not start it
  in a clone or another checkout. Do not report the missing run as a blocker, a risk or a `not_run`
  check.
- If `verification_commands` lists the command, run it as any other approved check.
- If `verification_commands` is empty, QA runs the whole gate: report `checks_run` as `[]` and name the
  focused tests you ran in `output`.
- Finish and commit every other part of the item, such as its code, tests or documentation.
- When the report carries `dod_coverage`, list the commits of the item as usual. If the item needs no
  commit, because only its command is left, record `{"dod_item": <n>, "qa_command": "<command>"}` with
  the exact command of the brief. If other work of the item is open, record it as `not_covered`.
