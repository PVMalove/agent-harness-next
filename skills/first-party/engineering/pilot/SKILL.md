---
name: pilot
description: "Starts, inspects, or stops an epic in auto_pilot mode via harness-runtime and coordinator.py. Use explicitly with /pilot <epic_id>; use /implement for a single ticket. Never auto-merges into base_branch."
disable-model-invocation: true
---

# /pilot

Управляет встроенным демоном `auto_pilot` в `harness-runtime serve` по IPC (`autopilot.start`, `autopilot.status`, `autopilot.stop`, `saga.status`).

## Режимы вызова

- `/pilot <epic_id>` — проверить готовность, собрать очередь дочерних тикетов и запустить `epic_autopilot`.
- `/pilot status` — показать статус текущего/последнего прогона и незавершённых саг.
- `/pilot stop` — запросить корректную остановку активного прогона.
- `/pilot saga <saga_id>` — показать полный replay шагов `saga_steps` и `rollback_plan`.

## Порядок действий при запуске (`/pilot <epic_id>`)

1. Проверить `.harness/orchestration.json`:
   - `approval_policy` должен быть `"auto_pilot"`;
   - `human_approval_gate` не должен быть `"tty"`;
   - `worker_attestation_required` должен быть `true`.
   Если условия не выполнены — остановиться и назвать недостающее поле.
2. Проверить, что `harness-runtime serve` запущен и отвечает:
   ```bash
   python3 -m harness.orchestration.coordinator runtime status
   ```
   В `features` должны присутствовать `autopilot.start`, `autopilot.status`, `autopilot.stop`, `saga.status`.
3. Получить `## Integration Branch` из эпика (`gh issue view <epic_id> --json body`) и `base_branch` из `.harness/project.json`. Убедиться, что интеграционная ветка начинается с `integration/` и отличается от `base_branch` — авто-merge в `base_branch` и `release/*` запрещён.
4. Собрать список открытых дочерних тикетов эпика (через `gh issue list` и открытые PR для их веток) и сохранить JSON-массив во временный файл `.harness/.sandboxes/pr_body/pr-body-<epic_id>-tickets.json` (поля `ticket_id`, `branch`, опционально `depends_on`, `pr_number`, `head_sha`).
5. Запустить эпик через IPC:
   ```bash
   python3 -m harness.orchestration.coordinator pilot start \
     --epic <epic_id> \
     --integration-branch <integration-branch> \
     --base-branch <base-branch> \
     --tickets-file <tickets-json-path>
   ```
   При наличии команды-воркера для тикетов без открытого PR передать `--worker-command '<cmd>'`.
6. Показать пользователю `saga_id`, `correlation_id`, состояние прогона и команды наблюдения:
   - `python3 -m harness.orchestration.coordinator pilot status`
   - `python3 -m harness.orchestration.coordinator saga status --saga-id <saga_id>`
   - `python3 -m harness.orchestration.coordinator pilot stop`
   - логи и телеметрия: `.harness/.sandboxes/logs/runtime/`, вкладка «Логи» веб-консоли и экран телеметрии TUI.

## Границы

- Финальный PR эпика в `base_branch` открывается с `auto_merge: false` и всегда сливается человеком.
- Команды `pilot` и `saga` работают только через IPC `harness-runtime` и никогда не пишут в SQLite напрямую.
- Опция `--worker-command` принимает только разрешённый бинарь из allowlist (`claude`, `codex`, `harness`) без путей и оболочек (`sh`/`bash`/`cmd`).
- Многошаговые Python-контуры `ticket_batch` и `release_cut` остаются за пределами Rust runtime (наблюдение доступно через `coordinator.py saga status --contour ...`; полный перенос их бизнес-шагов вынесен в отдельный этап).
