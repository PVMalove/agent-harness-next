# Engineering standards library

The standards library gives the architect, the developer and the reviewer one verifiable set of architecture and
code rules. The standards live in the project; the harness selects the ones that fit the language, technologies and
scale of the project and puts them into the role's [Context Package](../concepts/context.md). No cloud service is
needed.

The library holds norms, not history. Another feature, [project memory](../concepts/memory.md), searches past
decisions and reports.

<span id="how-it-works"></span>

## What it contains {#contents}

Standards are connected as separate capabilities. Add them to any build by repeating the `--capability` flag:

| Capability | Contents |
| --- | --- |
| `standards-core` | The `standards` skill, documents on architecture and common technologies, templates |
| `standards-python` | On top of `standards-core`: rules for Python |
| `standards-csharp` | On top of `standards-core`: rules for C# |

The documents go to `.harness/standards/`, and the list with their identifiers goes to `.harness/standards/INDEX.md`.
Each document has a language, technologies, a tier (`core`, `production` or `highload`) and a maturity. A document
with the maturity `theory-only` is not confirmed by code, so the agent treats it as a warning, not a requirement.

The [Updating](update.md) guide describes how to add a capability to a project that is already set up.

## How standards reach the roles {#roles}

1. The coordinator assembles the Context Package and selects standards by the project settings.
2. If the standards do not fit the budget, surplus supplied documents are dropped, starting with the highest tier.
   The project's local standards stay. If even they do not fit, the package assembly fails with an error.
3. The role reads the rules meant for it from the package. [Code review](code-review.md) checks them on the Standards axis,
   separately from the specification.

In an ordinary session without the coordinator, the agent finds rules with the `standards` skill: it reads the index
and runs the search.

<span id="settings-in-harnessprojectjson"></span>

## Configure the selection {#settings}

The `.harness/standards.json` file sets the selection. The installer does not create it: without the file the
defaults apply. The schema `.harness/standards.schema.json` lies next to it, and an editor uses it to suggest fields.
You can also edit the file in the [console](../console-configuration.md), on the "Settings → Standards" tab.

```json
{
  "$schema": "./standards.schema.json",
  "languages": ["any", "python"],
  "technologies": ["postgresql", "kafka"],
  "scale_profile": "production",
  "context_package": {"max_tokens": 4000}
}
```

| Field | Value | Default |
| --- | --- | --- |
| `languages` | Project languages: `any`, `python`, `csharp`. Documents that are not tied to a language are always selected; the roles get the Python and C# rules only if the language is named here | `["any"]` |
| `technologies` | Project technologies from the closed list in the schema, for example `postgresql`, `redis`, `kafka`, `docker` | empty |
| `custom_technologies` | Your own technology names for local standards | empty |
| `scale_profile` | The highest document tier: `core`, `production` or `highload` | `core` |
| `architecture` | The service style: `monolith`, `modular-monolith` or `microservices` | not set |
| `context_package.max_tokens` | The budget for standards in the Context Package, in tokens | `4000` |
| `rag.enabled` | Warn in `harness health` when the search cache is missing | `false` |
| `rag.vector` | Warn in `harness health` when the vector search model is missing | `false` |
| `rag.top_k` | How many documents the search returns | `5` |
| `rag.min_similarity` | The minimum similarity in meaning, from 0 to 1. It applies only to the vector search | `0.0` |
| `rag.max_tokens` | The budget for found standards, in tokens | `4000` |
| `rag.model` | The embedding model, if you need another one than the default | not set |

The `standards_rag` object in [project.json](../getting-started/settings/project.md) does not affect the search: the
harness checks only its shape.

After an edit, check the file and the documents:

```bash
harness standards validate .
```

<span id="boundaries"></span>

## Your own standards {#local}

Project standards live in `.harness/standards/local/`. `harness update` does not overwrite them. A local document can
stand alone or override a supplied one through the `overrides` field:

| Mode | What it does | When to choose it |
| --- | --- | --- |
| `replace` | Replaces the supplied document completely | The project follows a different rule |
| `extend` | Adds the project's rules, exceptions, examples and anti-patterns to the supplied document | The rule fits but needs refinement |

An exception to a rule in the `extend` mode must refer to an architectural decision of the project.

1. Copy a template from `.harness/standards/_templates/` and write the document.
2. Check it: `harness standards validate . --file <path>`.
3. Pin the local documents: `harness standards lock-local .`. The command writes the hashes to
   `.harness/overlays/standards-local.lock`.

When an update changes a document that you extended, `harness health` reports `stale_extension`. Read the new version
and confirm that the extension is still correct:

```bash
harness standards verify-local . <id>
```

<span id="cli-commands"></span>

## Find a rule {#search}

```bash
harness standards search . "error handling and retry"
harness standards search . "retry" --language python --technology kafka --top-k 3
```

The filters `--audience`, `--language`, `--technology` and `--scale-profile` narrow the selection for one query.
`--json` prints the result for scripts.

The search needs a cache. This command builds it:

```bash
harness standards index . --rebuild-cache
```

Without the `--rebuild-cache` flag the command updates only `INDEX.md`. The cache is in
`.harness/.sandboxes/cache/standards/` and does not get into Git.

<span id="vector-search-packages"></span>

## Enable vector search {#vector}

By default the search is full-text (`fts5_fallback`). The hybrid mode (`hybrid`) also finds texts that are close in
meaning. It needs packages and a model, which are downloaded once:

```bash
harness standards rag-runtime-install
harness standards rag-install .
harness standards index . --rebuild-cache
```

- `rag-runtime-install` installs pinned versions of `onnxruntime`, `tokenizers` and `numpy` into the Python that runs
  `harness`. Run the command in the same environment where you later search, for example with a virtual environment
  activated. The command does not modify an externally managed system Python.
- `rag-install` downloads the `intfloat/multilingual-e5-small` model into the local cache and checks it against the
  pinned SHA-256. The model runs on the CPU, and its weights do not get into Git.

If the packages or the model are missing, the search does not stop: it works in the `fts5_fallback` mode.

`harness standards eval .` measures the search quality on a control set of queries. You prepare the set yourself: the
harness does not install it. By default the command reads `tests/standards/golden_standards.json` in the project, and
the `--dataset` flag names another file. The command fails if the recall of
the first five results is below `--min-recall` (default `0.75`) or the share of irrelevant ones is above `--max-noise`
(default `0.5`).

<span id="health-checks"></span>

## Check the state {#health}

If standards are connected, [`harness health`](../reference/cli.md) shows a group of checks:

| Check | What it checks | How to fix it |
| --- | --- | --- |
| `standards.config` | `.harness/standards.json` matches the schema | Fix the named field |
| `standards.catalog` | The documents are intact and the extensions are not stale | `harness standards verify-local . <id>` |
| `standards.index` | `INDEX.md` matches the documents | `harness health . --fix` |
| `standards.rag` | The search cache exists and is not stale | `harness standards index . --rebuild-cache` |
| `standards.rag_model` | The model and the vector search packages are in place | `harness standards rag-install .` or `rag-runtime-install` |

## See also {#see-also}

- [Context Package](../concepts/context.md): what else a role receives besides the standards.
- [Code review](code-review.md): how rules become findings.
- [Configuring in the console](../console-configuration.md): how to edit `standards.json` in a form.
- [Updating](update.md): how to add a capability and what happens to local files.
- [The architect skill](../skills/architect.md): how the architect relies on standards in the plan.
