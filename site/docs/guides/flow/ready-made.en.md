# Built-in and ready-made flows

You do not have to build a graph from scratch. Harness contains the built-in flow `builtin-backend`, which
repeats the standard pipeline, and roles for UI tasks that form a ready-made frontend flow. The
[flow overview](../custom-flows.md) explains stages, outcomes and limits.

## The built-in flow builtin-backend {#builtin-backend}

You do not describe `builtin-backend` in `flows`: harness builds its graph itself. The flow is available
even without `.harness/flows.json`:

```bash
harness flows . --flow builtin-backend
```

| Stage | Role | `completed` | `changes_requested` | `max_visits` |
| --- | --- | --- | --- | --- |
| `architect` | `architect` | `developer` | `architect` | 3 |
| `developer` | The writer of the batch, `developer` by default | `code-review` | `developer` | 1 + `max_developer_retries` |
| `code-review` | `code-review` | `qa` | `developer` | 1 + `max_developer_retries` |
| `qa` | `qa` | `publish` or `mutation-qa` | `developer` | 1 + `max_developer_retries` |
| `mutation-qa` | `mutation-qa` | `publish` | `developer` | 1 + `max_developer_retries` |
| `publish` | The same writer | `end` | — | Not set |

- The graph has the `mutation-qa` stage only if the project
  [enables mutation QA](mutation-qa.md#when). Otherwise `qa` leads straight to `publish`.
- A batch takes the visit limit from
  [`retry_policy.max_developer_retries`](../../getting-started/settings/orchestration/policies.md#retries).
  `harness flows` does not read this setting and always prints the graph for the value 3.
- The `--writer-role` option of `batch create` sets the writer. Besides `developer` it accepts
  `database-migrations`, `messaging-integration` and `frontend-developer`.
- The graph has no `blocked` and `failed` transitions: `blocked` waits for a human decision, `failed`
  stops the flow.

To run a batch through this graph, pass `--flow builtin-backend` or set this name in `default_flow`:
[Several flows in one project](multiple.md#two-flows) has an example. The built-in graph cannot be
changed. If you need other stages, [build your own flow](build.md) under another name.

## The ready-made frontend flow {#frontend}

The ready-made flow takes a UI task from development to a published branch:

```text
dev → review-standards → review-spec → review-unslop → review-gate → qa
          ↑                                                 │         │
          └────────── fix / fix-unslop ←── findings ────────┴─────────┘

qa → pr-preparation → pr-confirm → publish
```

| Role | Mode | What it does |
| --- | --- | --- |
| `frontend-developer` | `write` | Writes code with the `modern-web-guidance` skill and fixes findings. The `publish` stage is assigned to this role too, but the coordinator itself pushes the branch. |
| `review-standards` | `read-only` | Checks the code against the documented standards of the project. |
| `review-spec` | `read-only` | Checks the code against every acceptance criterion and looks for changes outside the allowed paths. |
| `review-unslop` | `read-only` | Reviews the quality of the interface with the `unslop` skill. |
| `qa` | `read-only` | Runs the checks on the approved code in a [clean environment](../orchestration/qa.md). |
| `pr-preparation` | `read-only` | Prepares the title, description and target branch of the PR. It does not open the PR. |

### Preparation {#frontend-setup}

1. Prepare the pinned Modern Web Guidance CLI. It needs Node.js 22 or later and access to
   `registry.npmjs.org`:

    ```bash
    python .harness/adapters/modern_web_guidance.py prepare --repo .
    ```

    The command downloads the version pinned by harness and verifies its checksums. Without access to the
    registry, pass an archive you downloaded earlier with `--tarball`. If the CLI is not prepared or is
    damaged, the coordinator does not launch `frontend-developer` and names the preparation command. The
    `verify` command with the same `--repo` checks the installation.

2. Check the role assignments in `assignment_plans`. A new `.harness/orchestration.json` already has them;
   copy them into an older file from `.harness/orchestration.example.json`, as in
   [step 3](build.md#assignment) of the guide. The provider profile of `frontend-developer` must have the
   `frontend-development` capability.
3. Save the file below as `.harness/flows.json` and validate it with `harness flows .`.

??? example "The complete `.harness/flows.json` for frontend"

    ```json
    {
      "$schema": "./flows.schema.json",
      "version": 1,
      "default_flow": "frontend",
      "resources": {
        "modern-web-guidance": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "path": "skills/modern-web-guidance"
          }
        },
        "unslop": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/heydamir/unslop",
            "commit": "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd",
            "path": "skills/unslop"
          }
        }
      },
      "profiles": {
        "frontend-dev": {"resources": ["modern-web-guidance"]},
        "unslop-review": {"resources": ["unslop"]},
        "unslop-fix": {"resources": ["modern-web-guidance", "unslop"]}
      },
      "flows": {
        "frontend": {
          "start": "dev",
          "stages": {
            "dev": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards", "changes_requested": "dev"}
            },
            "review-standards": {
              "kind": "role", "role": "review-standards",
              "max_visits": 4, "on": {"completed": "review-spec"}
            },
            "review-spec": {
              "kind": "role", "role": "review-spec",
              "max_visits": 4, "on": {"completed": "review-unslop"}
            },
            "review-unslop": {
              "kind": "role", "role": "review-unslop", "profile": "unslop-review",
              "max_visits": 4, "on": {"completed": "review-gate"}
            },
            "review-gate": {
              "kind": "gate", "gate": "review-gate", "max_visits": 4,
              "on": {
                "approved": "qa",
                "changes_requested": "fix",
                "changes_requested_unslop": "fix-unslop"
              }
            },
            "fix": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "fix-unslop": {
              "kind": "role", "role": "frontend-developer", "profile": "unslop-fix",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "qa": {
              "kind": "role", "role": "qa", "max_visits": 4,
              "on": {"completed": "pr-preparation", "changes_requested": "fix", "failed": "fix"}
            },
            "pr-preparation": {
              "kind": "role", "role": "pr-preparation",
              "max_visits": 3, "on": {"completed": "pr-confirm"}
            },
            "pr-confirm": {
              "kind": "gate", "gate": "human-approval",
              "max_visits": 3, "on": {"approved": "publish", "rejected": "halt"}
            },
            "publish": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "purpose": "publish", "on": {"completed": "end"}
            }
          }
        }
      }
    }
    ```

If you create a batch by hand, pass `--writer-role frontend-developer` to `batch create` and
`batch preflight`. [`/implement`](../implement.md) does this itself.

### Role rules {#frontend-rules}

- `review-gate` requires at least one of the three review stages, and the fix path must pass again
  through every review present in the flow.
- A separate stage with the `unslop` skill in its profile fixes the `review-unslop` findings. The
  profile of regular development must not contain this skill.
- There must be no path from `pr-preparation` to `end` that bypasses `human-approval`, and the stage
  itself must not have `"purpose": "publish"`.
- The `qa` and `publish` stages are required if you open the PR with
  [`/to-pull-requests`](../../skills/to-pull-requests.md): the `integration prepare` command looks for a
  green QA and an accepted publish of the same commit.
- A red QA returns the code to `fix` both on the `retry` decision (the `changes_requested` transition)
  and on the `fail` decision (the `failed` transition).
- If mutation QA is enabled in the project, put a [`mutation-qa`](mutation-qa.md#stage) stage between `qa`
  and `pr-preparation`: the `completed` transition of `qa` leads to `mutation-qa`, and in the new stage
  `completed` leads to `pr-preparation` and `changes_requested` to `fix`. Without this stage
  `batch create` refuses.

!!! note "If you created the file from the 2.5.0 guide"
    In that example the flow ended at `pr-confirm`, so the branch stayed unpublished. Add the `qa` and
    `publish` stages and change two transitions: `approved` of `review-gate` to `qa`, and `approved` of
    `pr-confirm` to `publish`. The new graph applies to new batches.

## The shared review gate: batch review-gate {#review-gate}

`review-gate` merges the findings of all reviews into one fix task, after which the reviews run again on
the new commit. The coordinator computes the outcome from the reports, so you cannot pass it by hand:

| What the reports contain | Outcome |
| --- | --- |
| No warnings or blocking findings, all acceptance criteria are met | `approved` |
| A warning, a blocking finding or an unmet criterion | `changes_requested` |
| `review-unslop` has findings, and they have a separate transition | `changes_requested_unslop` |
| The report of a review is missing, belongs to another commit or names a blocker | `blocked` |

If a criterion needs a command that `qa` runs later, the review marks it as unverified, and the gate does
not return the work because of that.

For visible UI files `review-unslop` attaches visual evidence: a screenshot or the result of a browser
check on the same commit. If the evidence is missing or a skipped review is not justified, `review-gate`
returns `blocked`.

Under `approval_policy: auto`, `batch auto-decide` evaluates the gate. Under another policy run the
command yourself:

```bash
python .harness/orchestration/coordinator.py --repo . batch review-gate \
  --batch <batch-id> --approved-by <name> --approved-at <ISO-8601>
```

A human can accept warnings with `--override-warning` and an explanation in `--note`. The option does not
remove blocking findings.

## Confirming the PR {#pr-confirm}

`pr-confirm` is a `human-approval` gate after `pr-preparation`, so the decision is bound to a commit. The
`batch gate` command requires the full SHA:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved --candidate-commit <full-sha> \
  --approved-by <name> --approved-at <ISO-8601>
```

After the confirmation the `publish` stage publishes the branch. A human opens the PR;
[Publish and PR](../orchestration/publish.md#pr-preparation-role) describes the procedure.

## See also {#see-also}

- [Project settings](../../getting-started/settings/index.md#flows): the fields of the flow file and Git resource sources.
- [Several flows in one project](multiple.md): how to run backend tickets through `builtin-backend` and UI tickets through the ready-made flow.
- [Publish and PR](../orchestration/publish.md): the `pr-preparation` data, `batch pr-handoff` and opening the PR.
- [Code review](../code-review.md): the Standards and Spec axes of the standard review.
- [/to-pull-requests](../../skills/to-pull-requests.md): how a published branch becomes a PR.
- [Flow diagnostics](troubleshooting.md): file errors and reasons for a stop.
