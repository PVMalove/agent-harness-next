# Отчёт о контролируемой приёмке frontend-flow (#1177)

Отчёт фиксирует результаты сквозной контролируемой приёмки пользовательских графов `flow` и
frontend-цепочки перед релизом `2.1.0`. Производственный код в `harness/` и `native/` не изменялся:
все сценарии выполнены на неизменённой реализации поверх реальных модулей оркестрации и адаптеров.

## Проверенные ревизии

- **Базовая ревизия (реализация `#1164`–`#1176`, ADR 0057 и ADR 0058):**
  `2c61a5551a38f83753793d32bb621465865674b9`
- **Ветка:** `feature/issue-1177-frontend-flow-acceptance`
- **Кандидат-коммиты с тестами приёмки:**
  - `step-1`: `2a5a2603b93677ef79d12696dfb0693825db4259` —
    `tests/orchestration/_frontend_flow_fixture.py`,
    `tests/orchestration/test_frontend_flow_acceptance.py`
  - `step-2`: `a66ee5d71171b96f52510a6deb2120a86134c379` —
    `tests/orchestration/test_frontend_flow_acceptance_matrix.py`

## Покрытие приёмочных сценариев

| Область приёмки | Node ID | Статус |
| --- | --- | --- |
| Полный цикл: `dev` (`frontend_dev`, MWG без `skill:unslop`), последовательные read-only оси `review-standards`, `review-spec`, `review-unslop` на `C1`, запрет агрегированных оценок, консолидация замечаний в `review-gate`, вытеснение доказательств `C1`, `fix_unslop` с `skill:unslop` и обязательным `carried_item_closure`, повторное ревью на `C2` с отказом устаревшему отчёту на `C1`, `pr-preparation` (`Related to #1177`, запрет `auto_merge`), остановка `auto-decide` на `pr_confirm` и ручное подтверждение перед `pr-handoff` | `tests/orchestration/test_frontend_flow_acceptance.py::test_frontend_flow_full_lifecycle_review_findings_fix_unslop_rereview_and_pr_confirmation` | pass |
| Маршрутизация замечаний без Unslop (`changes_requested`) в `fix` с профилем `frontend_dev` без `skill:unslop` | `tests/orchestration/test_frontend_flow_acceptance.py::test_frontend_flow_non_unslop_findings_route_to_fix_without_unslop_profile` | pass |
| Оба runtime (Claude Code и Codex) в `dry_run=True` на этапах `dev`, `review_unslop` и `fix_unslop`: `require_profile_settled`, `require_worker_ready`, `$HARNESS_MWG_CLI`, запрет `npx modern-web-guidance@latest`, инструкция приоритета требований проекта и дизайн-системы для `skill:unslop` только на `fix_unslop`, запуск закреплённого CLI `1.0.5` через `cli_environment`, корни `.claude/skills`, `.agents/skills` и граница `.claude/agents` (ADR 0058 §6) | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_both_runtimes_claude_and_codex_prompts_cli_and_discovery_boundaries` | pass |
| Fail-closed отказ обоих runtime при отсутствии `SKILL.md` или подготовленного CLI `modern-web-guidance@1.0.5` | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_both_runtimes_fail_closed_when_mwg_skill_or_cli_missing` | pass |
| Визуальные свидетельства `review-unslop`: пропуск с `playwright` + `screenshot-artifact` (`artifact_sha256` на точном коммите), отказ при пустом списке, неверной ревизии, отсутствующем файле скриншота и устаревшем пропуске на UI-диффе, блокировка `review-gate` с `missing-visual-evidence` | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_visual_evidence_presence_absence_and_applicability_gates` | pass |
| Допустимый пропуск Unslop на non-UI диффе (`suggested: false`, `confirmed: false`, непустое обоснование) | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_visual_evidence_skip_allowed_only_on_non_ui_diff` | pass |
| Восстановление после прерывания: отказ обоих runtime при незавершённом журнале `harness-worktree-profile.journal.json` и восстановление через `worktree_profiles.recover_profile` без удаления посторонних файлов; fail-closed отказ `verify_recovery_snapshots` при повреждённом снимке без повторного чтения `.harness/flows.json`; `resume-stop` с монотонным `stage_retries`; `rewind` с монотонными `visits` и `total_transitions`, вытеснением доказательств и запретом переноса подтверждения PR на новый коммит | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_interruption_recovery_profile_journal_snapshot_and_batch_rewind` | pass |
| Отсутствие регрессии backend-flow: legacy-batch без `.harness/flows.json` не получает `flow_contract` автоматически; явный `builtin-backend` работает рядом с frontend-конфигом в `.harness/flows.json` без MWG/`unslop` и без авто-PR | `tests/orchestration/test_frontend_flow_acceptance_matrix.py::test_backend_flow_non_regression_and_legacy_isolation` | pass |

## Выполненные команды проверки

| Команда | Результат | Длительность / примечание |
| --- | --- | --- |
| `.harness/.venv/bin/python .harness/skills/qa-gate/scripts/test_summary.py -- .harness/.venv/bin/python -m pytest -q -p no:cacheprovider tests/orchestration/test_frontend_flow_acceptance.py` | pass | `2 passed`, `7.09s` |
| `.harness/.venv/bin/python .harness/skills/qa-gate/scripts/test_summary.py -- .harness/.venv/bin/python -m pytest -q -p no:cacheprovider tests/orchestration/test_frontend_flow_acceptance_matrix.py` | pass (с целевыми повторами ниже) | Первый запуск: `3 passed, 3 failed` (`11.23s`; причины в тестовой фикстуре: read-only каталог CLI, отсутствует `schema` в журнале, отсутствует каталог `builtin`). После правок: `test_both_runtimes_fail_closed_when_mwg_skill_or_cli_missing` и `test_backend_flow_non_regression_and_legacy_isolation` — `pass`; `test_interruption_recovery_profile_journal_snapshot_and_batch_rewind` — `pass` (`9.70s`) |
| `.harness/.venv/bin/ruff check tests/orchestration/_frontend_flow_fixture.py tests/orchestration/test_frontend_flow_acceptance.py` | pass | `All checks passed!` |
| `.harness/.venv/bin/ruff check tests/orchestration/test_frontend_flow_acceptance_matrix.py` | pass | `All checks passed!` |
| `.harness/.venv/bin/python .harness/skills/qa-gate/scripts/test_summary.py -- make lint` | pass | `58.40s` |
| `.harness/.venv/bin/python .harness/skills/qa-gate/scripts/test_summary.py -- make typecheck` | pass | `52.98s` |

## Не запускалось разработчиком (контур независимого QA)

Полный релизный гейт из `.harness/project.json` не запускался в сессии разработчика и остаётся за
этапом независимого QA:

- сборка Rust runtime (`cargo +1.100.1 build --locked --manifest-path native/harness-runtime/Cargo.toml --bin harness-runtime`) и `cargo +1.100.1 test --locked --workspace --manifest-path native/harness-runtime/Cargo.toml`;
- сборка parser bundle (`scripts/build_parser_bundle.py`) и полный прогон `make verify` с `HARNESS_REQUIRE_RUNTIME=1`;
- `npm --prefix harness/console/frontend ci`, `make web-typecheck`, `make web-build`, `make web-test` и Playwright e2e (`make web-e2e`).

## Ограничения проверки

- **Офлайн-источники вместо сети:** навыки `modern-web-guidance` и `unslop` подключаются из
  локальных bare Git-репозиториев по `file://`, а CLI `modern-web-guidance@1.0.5` ставится из
  фикстурного архива `.tgz` с настоящими хэшами SHA-256/SHA-512/SHA-1. Сетевые загрузки с GitHub и
  `registry.npmjs.org` не проверялись.
- **`dry_run` вместо живых облачных LLM-сессий:** адаптеры `claude_worker` и `codex_worker`
  проверялись в режиме `dry_run=True` с реальным `apply_stage_profile`, `require_profile_settled`,
  `require_worker_ready` и `cli_environment`. Реальная работа моделей и браузерная инспекция через
  живые облачные сессии этим стендом не заменяются.
- **Граница discovery (ADR 0058 §6):** фильтрация ссылок в `.claude/skills`, `.agents/skills` и
  `.claude/agents` не является песочницей файловой системы, сети или глобальных каталогов ресурсов
  (`~/.claude/skills`, `~/.agents/skills`, `~/.gemini/config/skills`). Codex не читает
  `.claude/agents`.
- **Непроверенный живой спайк H4:** поведение Claude Code с подменёнными ссылками в linked worktree
  в живой интерактивной сессии (спайк H4) не выполнялось.
- **Реальная задача веб-консоли:** выбор и выполнение реального тикета в `harness/console/frontend`
  не блокируют релиз `2.1.0` и вынесены в пост-релизный порядок
  [post-release-followup.md](post-release-followup.md).
