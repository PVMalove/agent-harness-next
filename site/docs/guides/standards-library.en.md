# Engineering Standards Library for Architect and Developer

The engineering standards library gives the `architect`, `developer`, and `code-review` roles a single, validated source of architecture, style, and code quality conventions (including Python and C# profiles). Standards stay local, are schema-validated, and are indexed by a local hybrid RAG — with no cloud APIs and no model weights committed to Git.

## How It Works

1. **Standards catalog** — Markdown documents with structured metadata define rules, boundaries, and antipatterns for specific languages and layers.
2. **Validation and resolution** — `harness/standards/validate.py` validates catalog integrity, and `harness/standards/resolver.py` deterministically resolves the applicable ruleset.
3. **Local hybrid RAG** — `harness/standards/rag.py` combines **FTS5** full-text search with local vector embeddings (ONNX, default `intfloat/multilingual-e5-small`, dimension `384`, `CPUExecutionProvider`). Model artifacts are SHA-256 pinned in `harness/standards/rag_lock.json` and downloaded only into the local cache.
4. **Role integration**:
   - `architect` applies standards when designing interfaces and choosing patterns;
   - `developer` receives relevant rules in the task's Context Package;
   - `code-review` checks changes along the **Standards** axis independently of **Spec**.

## CLI Commands

```bash
# Download and verify the pinned ONNX embedding model into the local cache
harness standards rag-install

# Install the pinned vector search packages (onnxruntime, tokenizers, numpy) into the harness Python
harness standards rag-runtime-install

# Rebuild the local RAG index / cache
harness standards index --rebuild-cache

# Search relevant standards by query
harness standards search "error handling and retry"

# Evaluate retrieval quality against the golden dataset (Recall@5 and noise ratio)
harness standards eval
```

## Vector Search Packages

Vector search needs the `onnxruntime`, `tokenizers` and `numpy` packages. They are not part of the
base install: their versions are pinned in the optional `standards-rag` dependency group of
`pyproject.toml` and recorded in `uv.lock`.

`harness standards rag-runtime-install` installs these packages into the Python that runs `harness`,
because search looks for them there. The global `harness` command runs the first `python3` on
`PATH`, so run the install in the same environment where you later call `harness`, for example with
`.harness/.venv` activated. The command takes the exact package versions with their hashes from
`uv.lock` (`uv export`), installs them with `uv pip install --require-hashes`, leaves the other
packages of the environment untouched, and then checks that the packages import. It does not modify
an externally managed system Python (PEP 668): run `harness` from a virtual environment instead. The
`--json` flag prints the interpreter, the group and the packages as JSON.

After the packages and the model (`harness standards rag-install`) are installed,
`harness standards index --rebuild-cache` builds an index with vectors, and
`harness standards search` runs in `hybrid` mode instead of `fts5_fallback`.

When the packages are in `.harness/.venv` of the harness repository, environment syncing keeps them:
`make` (through `scripts/sync_dev_venv.py`) and the `environment.dev_env` check find every package of
the group in the venv and add `--group standards-rag` to `uv sync`, so they neither remove these
packages nor report the environment as out of sync.

## Health Checks

`harness health` runs non-blocking checks for the library and RAG:

- `standards.rag` — checks local standards index readiness.
- `standards.rag_model` — checks presence and integrity of downloaded model artifacts from `rag_lock.json`.
  When the model is present but the Python that runs `harness` lacks the vector search packages, the
  check warns, names that Python and suggests `harness standards rag-runtime-install`; search keeps
  working on FTS5.

## Settings in `.harness/project.json`

The optional `standards_rag` section can be edited in `.harness/project.json` or in the web console (**Settings → Parameters**):

```json
{
  "standards_rag": {
    "enabled": true,
    "top_k": 5,
    "min_recall_at_5": 0.75,
    "max_noise_ratio": 0.5
  }
}
```

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `enabled` | `boolean` | `true` | Enables local hybrid RAG search over engineering standards. |
| `top_k` | `integer >= 1` | `5` | Maximum number of standards chunks returned per search query. |
| `min_recall_at_5` | `number [0..1]` | `0.75` | Minimum Recall@5 threshold for `standards eval`. |
| `max_noise_ratio` | `number [0..1]` | `0.5` | Maximum allowed noise ratio for `standards eval`. |

Both `validate_project_json` and `harness/project/project.schema.json` enforce types, bounds, and reject unknown keys inside `standards_rag`.

## Boundaries

- ONNX model weights are **never** committed to Git or mixed with `harness.memory`.
- If the embedding model is not installed yet, checks remain non-blocking and FTS5 lexical search remains available.
