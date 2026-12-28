# Review benchmark

Стенд сравнивает ревьюеров (модель, промпт, набор инструментов) на парах кода с известным дефектом.
Это исследовательский контур: он не запускается на PR, не пишет в `qa-artifacts/` и не влияет на
Release Gate и `Publisher`. Контракт описан в
[ADR 0055](../docs/adr/0055-review-benchmark-protocol.md).

- `review-corpus/` — данные: `manifest.v1.json` и пары набора `calibration`.
- `review_benchmark/` — код: валидатор, слепой runner и скорер.

## Проверить корпус

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark validate
```

Валидатор собирает и запускает обе версии каждой пары. Код 0 означает валидный корпус, 1 —
бракованный, 3 — среда не готова. Для C#-пар нужен .NET SDK: без него они получают статус
`not_verified`, и команда возвращает 3. Флаг `--language python` проверяет только Python-пары.

## Состояние проверки человеком

Подпись `reviewed_by` и `reviewed_at` в манифесте версии 1.0.0 проставлена заранее. Владелец проверяет
каждую пару до слияния #1632 и обновляет `reviewed_at`; до этого корпус нельзя считать проверенным.

При правке пары обновите её `sha256`: валидатор печатает новое значение в диагностике
`case-hash-mismatch`. Затем поднимите `corpus_version` и проверьте пару заново. Кейсы `holdout` в
репозиторий не добавляются.

## Запустить сравнение

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark run \
  --reviewer-config reviewer.json --adjudicator-config judge.json \
  --holdout-dir /path/to/private-holdout --repeats 3
```

Без `--holdout-dir` прогон идёт на `calibration`. Каталог `holdout` лежит вне репозитория и устроен так
же: `manifest.v1.json` со `"split": "holdout"` и кейсы в `holdout/<case_id>/`. Нужен Linux с
bubblewrap и непривилегированными user namespaces; внутри другой песочницы команда отказывает с кодом 3.

Конфигурация ревьюера и адъюдикатора имеет один формат, все ключи обязательны:

```json
{
  "label": "baseline",
  "model": "model-name",
  "runtime": "cli-name 1.2.3",
  "command": ["/usr/local/bin/review-wrapper", "--json"],
  "tools": ["read", "grep"],
  "instruction_paths": ["prompt.md"],
  "writable_paths": ["~/.cache/cli-name"],
  "masked_paths": ["~/notes"],
  "budget": {"timeout_seconds": 600}
}
```

Относительные пути считаются от каталога файла. Команда запускается отдельно для каждого checkout и
получает переменные:

- `REVIEW_CHECKOUT` — каталог с кодом и `BRIEF.md`, где описаны задача и формат ответа;
- `REVIEW_INSTRUCTIONS_DIR` — копии `instruction_paths` с именами `1-prompt.md`, `2-…`;
- `REVIEW_FINDINGS_PATH` — файл, в который команда пишет JSON-ответ.

Содержимое `writable_paths` копируется в начале прогона, и каждая сессия получает свою копию по тому же
пути. Записи сессии удаляются вместе с копией: каталоги хоста не меняются, а следующая сессия снова
начинает с исходного содержимого. Указывайте небольшие каталоги, потому что они копируются для каждой
сессии, и не указывайте пути внутри `/tmp` и `/run`. Если команда обновляет одноразовый токен входа
в таком каталоге, новый токен не сохранится: используйте для прогона ключ API.

Repro запускается рядом со скомпилированным кодом, без исходных файлов. Он должен вызывать код, а не
читать его текст.

Репозиторий, корпус и отчёты внутри песочницы пусты, поэтому сама команда должна лежать вне
репозитория. Остальные файлы хоста доступны на чтение: добавьте в `masked_paths` другие клоны
репозитория и историю сессий, иначе ревьюер может найти ответы. Runner применяет только
`timeout_seconds`; другие лимиты в `budget` он записывает в отчёт, а соблюдает их команда.

## Утвердить спорные находки

`run` печатает путь к `report.json`. Рядом лежит `adjudications.json` с пустым `decisions`. Для каждой
записи из `adjudication.open` добавьте решение:

```json
{
  "finding_id": "0123456789abcdef",
  "verdict": "confirmed-FP",
  "adjudicated_by": "login",
  "adjudicated_at": "2026-12-28",
  "rationale": "Инвариант соблюдён: граница включена."
}
```

`verdict` — `confirmed-TP`, `confirmed-FP` или `other-valid-finding`. Затем пересчитайте отчёт:

```bash
.harness/.venv/bin/python -m benchmarks.review_benchmark score --run-dir <каталог прогона>
```

Пока `adjudication.status` равен `pending`, метрики предварительные. Сравнивайте только отчёты с
одинаковым `comparison_fingerprint`.
