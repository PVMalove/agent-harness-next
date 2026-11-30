# Расширение scope батча append-only записью в том же `batch_id`

**Статус: ACCEPTED (2026-11-30).** Эпик #1022, тикет #1330. Дополняет неизменяемый план батча
(`allowed_paths`) списком одобренных расширений; маршрут `supersede` остаётся для тупиков, но не
нужен для недостающего пути.

## Контекст системы

`batch create` замораживает `allowed_paths` в неизменяемом плане, и хранилище runtime
(`native/harness-runtime/crates/state/src/policy.rs`, `immutable_plan`) требует, чтобы батч и
план совпадали. Когда архитектор или writer обнаруживал, что работе нужен файл вне scope (реестр,
сгенерированная пара, тест изменяемого модуля), отчёт отклонялся, а батч бросали и пересоздавали
через `--supersedes` с повтором флагов, одобрений и стадий. По журналам это самая частая причина
брошенных батчей: 12 из 36.

## Действующий контракт

- `allowed_paths` батча всегда равен плану. Одобренное расширение дописывается в список
  `scope_extensions` записи батча; запись `{paths, reason, approved_by, approved_at, approver,
  dispatch_id, extended_at}`, `approver` — `human` или `policy`. Список только растёт: хранилище
  runtime отклоняет замену батча, в которой прежние записи изменены или исчезли
  (`write.rs`, `policy::scope_extensions_append_only`), а `ledger validate` проверяет форму записей.
- Действующий scope батча — `allowed_paths` плюс пути всех расширений по порядку
  (`harness/orchestration/core/scope.py`, `effective_allowed_paths`). Его получают `write_paths`
  и `allowed_paths` следующего брифа, transition, проверка плана архитектора и гейт плана под
  `approval_policy: auto`. Профиль проверки по-прежнему выбирается по замороженному
  `allowed_paths`.
- Dispatch, созданный до расширения, хранит scope момента создания; проверка целостности
  принимает любой исторический scope: план плюс первые `k` расширений (`historical_scopes`).
- Роль просит путь полем отчёта `scope_extension: {"paths": [...], "reason": "..."}`. План
  архитектора с путём вне scope записывается, если путь объявлен в `scope_extension`.
- Под `approval_policy: auto` расширение дописывает политика (`policy:auto`) — в цепочке
  `report submit` и в `batch auto-decide` — если пути внутри write ceiling роли-writer. Путь за
  пределами ceiling останавливает батч штатной остановкой авто-пути: ceiling — решение человека.
- При остальных политиках расширение дописывает `batch extend-scope --batch <id>
  --approved-by <who> --approved-at <time>` (пути и причину он берёт из ожидающего отчёта или из
  `--add-allowed-path`/`--reason`). Ручной accept отчёта с неприменённым расширением отказывает с
  FMEA `scope-extension-pending`.
- Протокол runtime не меняется: расширение — поле JSON записи батча, которое прежняя версия
  хранилища сохраняет как есть; новая версия добавляет только проверку формы и append-only.

## Операционные последствия

- Отказы scope несут записи FMEA с тестами восстановления: `report-plan-outside-scope`,
  `report-changed-files-outside-scope`, `scope-extension-pending`.
- История батча показывает исходный scope в плане и каждое расширение с причиной, одобрившим и
  отчётом, который его запросил; audit-запись замены батча несёт решение `scope-extension`.
- Developer, которому нужен путь вне scope, возвращает `outcome: blocked` со `scope_extension`;
  следующий dispatch получает расширенные `write_paths`, принятые стадии не повторяются.
