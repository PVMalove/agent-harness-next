# Библиотека стандартов: выделенный контур, локальный оверлей и нормативный RAG

**Статус: ACCEPTED (2026-12-21).** Предложен 2026-12-14. Задача #834 (по итогам `/grill-with-docs`); реализация срезов — #1462, #1466, #1467, #1548.

## Контекст системы

Навыки и роли оркестрации (`architect`, `developer`, `implement`, `code-review`, `test-author`)
нуждаются в переносимой, версионируемой базе инженерных стандартов (теория архитектуры и
реализации для Python и C#), а проекты — в способе добавлять и переопределять правила без потери
обновлений харнесса и без засорения проектной папки `docs/`. При этом стандарты нормативны, а
существующая память проекта (`harness memory`, ADR 0010) по дизайну историческая и недоверенная
(`history_to_verify: true`, без текста источника), тогда как `.harness/project.json` уже нагружен
и не должен раздуваться настройками RAG и каталога из 321 связанного документа.

## Действующий контракт

1. **Выделенный контур `standards/` по симметричной модели `skills/` (ничего в `docs/`).**
   Исходники поставляемых стандартов живут в корне репозитория в
   `standards/first-party/{architecture,common,python,csharp}/` и подключаются через opt-in
   capabilities в `harness/CAPABILITIES.json` (`standards-core`, `standards-python`,
   `standards-csharp`). Устанавливаются в `.harness/standards/` под `harness.lock`.
   Project-owned стандарты и переопределения размещаются исключительно в
   `.harness/standards/local/` под отдельным provenance-локом
   `.harness/overlays/standards-local.lock` и не перезаписываются при `harness update`.
   Навигацию обеспечивает генерируемый производный файл `.harness/standards/INDEX.md` (вне lock,
   по аналогии с `.harness/skills/REGISTRY.md`) и тонкий скилл-маршрутизатор `standards`.
2. **Семантика `overrides` и формат документов.**
   Локальные документы поддерживают `overrides: <id>` в двух режимах: `replace` (полная замена
   документа) и секционный `extend` (дополнение поверх обновляемой базы). Документ в режиме
   `extend` фиксирует `base_sha256` базового стандарта (через `harness standards lock-local`) и
   допускает только типизированные аддитивные секции (`Additional Rules`, `Exceptions` со ссылкой
   на ADR проекта, `Project Examples`, `Project Anti-Patterns`); индекс, RAG и `Context Package`
   подают базу вместе с локальным блоком с приоритетом локального, а суммарный размер
   `base + extend` ограничен ≤ 180 строк. При обновлении базового стандарта через `harness update`
   расхождение `base_sha256` даёт диагностику `stale_extension` в `harness health` с командой
   `harness standards verify-local <id>`. Лимит на один базовый документ — ≤ 120 строк
   (~1 200 токенов); тела пишутся на техническом английском (ASD-STE100), русские описания для
   людей — в `site/docs/standards/`. Во front-matter фиксируются `maturity`
   (`reference | example | theory-only`) и `evidence` (`repo`, `path`, `kind`). При расхождениях
   между исходными эталонами приоритет у `PVMalove/CommerceFlow` (`CSharp/ProductsFlow`).
3. **Разделение с исторической памятью и двухуровневая выдача.**
   Библиотека стандартов не смешивается с `harness memory` (ADR 0010). Обязательное ядро
   стандартов попадает в отдельный детерминированный слот `standards` внутри `Context Package`
   (без LLM и сети, с проверкой SHA-256 freshness по эффективным файлам после `overrides`). Для
   длинного хвоста и интерактивных сессий (`architect`, `grill-*`, `code-review`) строится
   отдельный гибридный локальный RAG в `.harness/.sandboxes/cache/standards/`: обязательный
   pre-filter по метаданным (`audience`, `languages`, `technologies`, `scale_profile`,
   `overrides`) → SQLite FTS5 + точный cosine-поиск по `BLOB`-эмбеддингам в стандартном SQLite
   (без нативного C-расширения `sqlite-vec`: на корпусе ≤ 1 000 чанков скан занимает < 5 мс).
   Pinned ONNX-модель эмбеддингов ставится только явной командой `harness standards rag-install`
   с проверкой SHA-256 по lock-файлу (вне Git); при её отсутствии поиск детерминированно
   деградирует до FTS5 (`engine: "fts5_fallback"`), не блокируя `Context Package` и базовый CI.
   Качество поиска подтверждается golden-eval гейтом в отдельном CI-job.
4. **Выделенный конфиг `.harness/standards.json`.**
   По образцу `.harness/skill-profiles.json` (ADR 0044) и `.harness/orchestration.json`
   настройки контура вынесены в project-owned `.harness/standards.json` с управляемой схемой
   `.harness/standards.schema.json`: `languages`, `technologies` (закрытый enum стандарта),
   `custom_technologies` (для локальных документов), `scale_profile` (`core | production |
   highload`), `architecture` (`monolith | modular-monolith | microservices`), `context_package`
   и `rag`. `.harness/project.json` не расширяется настройками стандартов.

## Рассмотренные альтернативы

- **Размещение проектного слоя в `docs/standards/` или через `seed_files`:** отклонено —
  загрязняет `docs/` целевого проекта, смешивает владение и отрезает правленые seed-файлы от
  обновлений харнесса.
- **Хранение стандартов внутри `skills/first-party/standards/` как обычных скиллов:** отклонено —
  смешивает процедурные скиллы («как работать») с нормативной базой («что считается правильным»)
  и осложняет выделенный слот `Context Package` и машинный `overrides`.
- **Помещение стандартов в `harness memory` (ADR 0010), отказ от вектора или нативный `sqlite-vec`:**
  смешение с исторической памятью отклонено из-за противоположной модели доверия
  (`history_to_verify: true`); отказ от векторного RAG отклонён ради кросс-языкового поиска
  (RU-запрос → EN-документ) и поиска по антипаттернам; нативный `sqlite-vec` отклонён в пользу
  `BLOB` + точного cosine в стандартном SQLite, чтобы снять риск сборки и ABI на Windows/WSL/CI
  (урок #431) при размере корпуса ≤ 1 000 чанков.
- **Свободный `extend` без `base_sha256`:** отклонено из-за риска скрытого конфликта локального
  дополнения с обновившимся базовым стандартом.
- **Расширение `.harness/project.json`:** отклонено, чтобы не перегружать общую схему проекта
  спецификой opt-in контура стандартов и RAG.

## Операционные последствия

- Эпик `#834` реализован 4 независимыми вертикальными срезами (с учётом #1462, #1466, #1467 и #1548):
  1. каркас, CLI (`harness standards {index,validate,lock-local,verify-local}`), схема
     `.harness/standards.schema.json` (36 встроенных технологий), opt-in capabilities,
     `standards-local.lock` и проверки `harness health` (включая `stale_extension`);
  2. полный доставленный корпус из 321 связанного документа (`199 architecture`, `18 common`,
     `45 python`, `59 csharp`; без заглушек `P45–P57`), тонкий скилл-маршрутизатор `standards` и
     интеграция `architect`, `developer`, `code-review`, `code-review-standards` (#1462, #1548);
  3. детерминированный слот `standards` в `harness/context_builder/context_builder.py` с
     отдельным токен-бюджетом, усечением по приоритету `local > core > scale` и SHA-256 freshness
     (#1466);
  4. нормативный гибридный RAG (`harness/standards/{rag.py,eval.py,rag_lock.json}`,
     `harness standards {search,rag-install,eval,index --rebuild-cache}`, неблокирующие проверки
     `standards.rag` и `standards.rag_model`), эталонный набор
     `tests/standards/golden_standards.json` (32 запроса: RU→EN, антипаттерны и нормативные
     EN-запросы по всем 4 разделам корпуса) и отдельный CI-workflow
     `.github/workflows/standards-rag-eval.yml` (#1467).
- Базовый CI на Linux/Windows проверяет FTS5-контур и детерминированный `fts5_fallback` без
  скачивания модели; векторный golden-eval гоняется в выделенном CI-workflow.
- Статус ADR переведён в `ACCEPTED (2026-12-21)` по завершении всех срезов эпика `#834`.
