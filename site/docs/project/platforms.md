# Платформы

CI проверяет Agent Harness Next на платформах из таблицы ниже. Данные и имена заданий взяты из
файлов `.github/workflows/verify.yml` и `.github/workflows/podman-smoke.yml`.

## Поддерживаемые платформы

| Платформа | Что проверяет CI |
| --- | --- |
| Linux | Полный набор тестов harness и clean-room установка, `harness-runtime` (Rust-тесты, Unix domain socket, супервизор процессов), веб-консоль, сайт, матрица сбоев |
| Windows | Полный набор тестов harness и clean-room установка, `harness-runtime` через named pipe и супервизор на Job Object |
| Docker (rootful) | Сквозной smoke: dispatch worker и QA в контейнерах |
| Fedora, SELinux enforcing, rootless Podman | Сквозной smoke контейнерного исполнителя на self-hosted runner |

Ни одно задание CI не проверяет macOS, поэтому работа на ней не подтверждена. Rootless Docker тоже
не покрыт: `docker-smoke` проверяет только rootful Docker. Что нужно хосту для контейнеров, описано на странице
[«Контейнерный исполнитель»](../getting-started/settings/container.md).

## Задания CI

### Linux (`ubuntu-latest`)

| Задание | Что проверяет |
| --- | --- |
| `lint` | ruff, mypy, `cargo fmt --check`, Clippy, публичные метаданные Git |
| `rust` | `cargo test` workspace `native/harness-runtime` |
| `runtime-build` | Одна debug-сборка `harness-runtime`, которую скачивают остальные задания Linux |
| `docs` | Строгая сборка публичного сайта |
| `verify` | Полный `make verify`: тесты harness и clean-room установка. На pull request только clean-room установка, тесты идут отдельными группами |
| `console-spa` | Сборка веб-консоли, Vitest и Playwright в Chromium |
| `diff-coverage` | Покрытие изменённых строк pull request |
| `docker-smoke` | Coordinator, настоящий `harness-runtime`, worktree и store запускают dispatch worker и QA в контейнерах Docker |
| `fault-injection` | Матрица сбоев и границ безопасности: coordinator против debug-сборки `harness-runtime` |
| `parser-bundle`, `repo-map-bundle` | Офлайн-пакет парсеров tree-sitter и тесты Repo Map на нём |
| `verify-light` | Только для pull request в `integration/**`: `make lint`, `cargo fmt --check`, Clippy, сборка `harness-runtime`, тесты по diff pull request и публичные метаданные Git |
| `verify-linux-unit`, `verify-linux-integration` | Только для pull request: группы тестов unit и integration на Linux |
| `verify-test-groups` | Только для pull request: сводный узел, падает, если не прошла одна из трёх групп: unit и integration на Linux, unit на Windows |
| `private-terms` | Только для pull request: коммиты, ветка, заголовок и тело против списка закрытых терминов |
| `changelog-fragment` | Только для pull request тикета, то есть не из `integration/*`, `release/*` или ветки по умолчанию: [фрагмент](../guides/release.md) `changelog.d/<issue>.md` есть, а `CHANGELOG.md` и версия в `harness/VERSION` и `pyproject.toml` не меняются, кроме PR «Выпуск vX.Y.Z». PR только с документацией фрагмента не требует |
| `dashboard` | Сводная страница прогона: какие задания и тесты упали и почему. Само задание ничего не проверяет |

### Windows (`windows-latest`)

| Задание | Что проверяет |
| --- | --- |
| `verify-windows (tests)` | Полный набор тестов harness. На pull request подтверждает результат `verify-windows-unit` |
| `verify-windows (clean-room)` | Clean-room установка |
| `verify-windows-unit` | Только для pull request: группа тестов unit на Windows |
| `verify-windows-integration` | Группа тестов integration на Windows. На pull request не запускается, потому что идёт долго |
| `runtime-ipc-windows` | Контрактные тесты IPC runtime через named pipe на Python и Rust и Rust-тесты Job Object супервизора |

### Fedora, SELinux, rootless Podman (self-hosted)

| Задание | Что проверяет |
| --- | --- |
| `podman-smoke` | Сквозной smoke контейнерного исполнителя на rootless Podman с SELinux в режиме enforcing |

## Когда задания запускаются

- **Pull request в `integration/**`** получает лёгкий путь: `verify-light`, `docs`, `console-spa`,
  `parser-bundle`, `private-terms`, `changelog-fragment`, три группы тестов (unit и integration на Linux, unit
  на Windows) и `verify-test-groups`.
- **Pull request в другие ветки** получает полный путь: все задания Linux и Windows, кроме `verify-light` и
  `verify-windows-integration`.
- **Push в `master`, ночной запуск в 03:00 UTC, ручной запуск и вызов из выпуска релиза** тоже идут полным
  путём, и к нему добавляется `verify-windows-integration`. Задания, которым нужен pull request, не
  запускаются: `diff-coverage`, `private-terms`, `changelog-fragment`, `verify-linux-unit`,
  `verify-linux-integration`, `verify-windows-unit` и `verify-test-groups`.
- **`dashboard`** запускается после всех заданий на любом пути, каким бы ни был их результат.
- **`podman-smoke`** не запускается на pull request, потому что репозиторий публичный. Self-hosted
  runner запускает его только на push, который меняет контейнерный исполнитель или runtime, и вручную.
  Если runner выключен, проверки pull request и релиз его не ждут.

## Смотрите также {#see-also}

- [Зависимости и окружение](../getting-started/settings/environment.md): какие инструменты нужны на вашей машине.
- [Контейнер](../getting-started/settings/container.md): подробные требования к Docker и Podman.
- [Rust runtime](../architecture/runtime.md): чем отличается работа runtime на Linux и Windows.
- [Выпуск версии](../guides/release.md): как результаты CI допускают релиз к публикации.
