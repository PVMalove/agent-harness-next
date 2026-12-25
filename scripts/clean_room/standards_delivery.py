"""Поставка стандартов, локальные оверлеи, stale_extension и harness health: clean-room сценарий."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from scripts.clean_room.support import (
    HARNESS,
    capture_json,
    fill_agents,
    find_check,
    run_health,
    run_ok,
    run_step,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _health_json_any_exit(repo: Path, *extra_args: str) -> dict[str, object]:
    result = run_step(
        HARNESS + ["health", str(repo), *extra_args, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    try:
        parsed: object = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        sys.exit(
            f"standards_delivery: invalid health --json output (exit={result.returncode}): "
            f"{exc}\n{result.stderr}"
        )
    if not isinstance(parsed, dict):
        sys.exit("standards_delivery: health --json output is not a JSON object")
    return parsed


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    run_step(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    run_step(["git", "config", "user.name", "Clean Room"], cwd=repo, check=True)
    run_step(
        ["git", "config", "user.email", "clean-room@example.invalid"],
        cwd=repo,
        check=True,
    )
    (repo / "README.md").write_text("# Demo project\n", encoding="utf-8")
    run_step(["git", "add", "README.md"], cwd=repo, check=True)
    run_step(
        ["git", "commit", "-q", "-m", "test: initial commit"], cwd=repo, check=True
    )


def run(ctx: SimpleNamespace) -> None:
    """Проверить opt-in изоляцию стандартов и сквозной сценарий First demonstrable scenario.

    Читает из контекста: `test_root`.
    """
    test_root: Path = ctx.test_root

    # [R1] Opt-in isolation: engineering-suite alone delivers zero standards files and no docs/.
    baseline_repo = test_root / "standards_baseline"
    _init_git_repo(baseline_repo)
    run_ok(
        HARNESS
        + [
            "init",
            str(baseline_repo),
            "--capability",
            "engineering-suite",
            "--base-branch",
            "main",
            "--language",
            "ru",
            "--pr-base-branch",
            "main",
            "--qa-gate-command",
            "echo test",
        ]
    )
    fill_agents(baseline_repo)
    baseline_lock = json.loads(
        (baseline_repo / ".harness/harness.lock").read_text(encoding="utf-8")
    )
    baseline_files = cast(dict[str, str], baseline_lock["files"])
    if any(path.startswith(".harness/standards/") for path in baseline_files):
        sys.exit(
            "engineering-suite alone unexpectedly recorded .harness/standards/ files"
        )
    if ".harness/standards.schema.json" in baseline_files:
        sys.exit("engineering-suite alone unexpectedly recorded standards.schema.json")
    if (baseline_repo / ".harness/standards").exists():
        sys.exit("engineering-suite alone unexpectedly created .harness/standards/")
    if (baseline_repo / "docs").exists():
        sys.exit("engineering-suite alone unexpectedly created target docs/")
    baseline_health = capture_json(HARNESS + ["health", str(baseline_repo), "--json"])
    for check_id in ("standards.config", "standards.catalog", "standards.index"):
        status = find_check(baseline_health, check_id)["status"]
        if status != "skipped":
            sys.exit(
                f"expected {check_id} to be skipped without opt-in, got {status!r}"
            )

    # [R1] [R2] [R3] [R4] First demonstrable scenario end-to-end with standards-core + standards-csharp.
    demo_repo = test_root / "standards_csharp_demo"
    _init_git_repo(demo_repo)
    run_ok(
        HARNESS
        + [
            "init",
            str(demo_repo),
            "--capability",
            "engineering-suite",
            "--capability",
            "standards-core",
            "--capability",
            "standards-csharp",
            "--base-branch",
            "main",
            "--language",
            "ru",
            "--pr-base-branch",
            "main",
            "--qa-gate-command",
            "echo test",
        ]
    )
    fill_agents(demo_repo)

    demo_lock = json.loads(
        (demo_repo / ".harness/harness.lock").read_text(encoding="utf-8")
    )
    demo_files = cast(dict[str, str], demo_lock["files"])
    required_locked = (
        ".harness/standards.schema.json",
        ".harness/standards/architecture/A01-bounded-contexts.md",
        ".harness/standards/common/C01-folder-structure-checklist.md",
        ".harness/standards/_templates/architect-doc.md",
        ".harness/standards/_templates/developer-doc.md",
        ".harness/standards/csharp/S18-redis-stackexchange.md",
        ".harness/standards/csharp/references/S18.cs.txt",
    )
    for rel in required_locked:
        if rel not in demo_files or not (demo_repo / rel).is_file():
            sys.exit(f"missing expected locked standard file: {rel}")
    if ".harness/standards/INDEX.md" in demo_files:
        sys.exit("generated INDEX.md must not be listed in harness.lock files")
    if (demo_repo / ".harness/standards/python").exists():
        sys.exit(
            "standards-csharp install unexpectedly created .harness/standards/python/"
        )
    if list((demo_repo / ".harness/standards").rglob("*.py")):
        sys.exit(
            "standards install unexpectedly placed Python files under .harness/standards/"
        )
    if (demo_repo / "docs").exists():
        sys.exit("standards install unexpectedly created target docs/")

    # Without .harness/standards.json, health warns read-only without creating the file.
    no_cfg_health = _health_json_any_exit(demo_repo)
    if find_check(no_cfg_health, "standards.config")["status"] != "warn":
        sys.exit(
            "expected standards.config warn when .harness/standards.json is absent"
        )
    if (demo_repo / ".harness/standards.json").exists():
        sys.exit("read-only health unexpectedly created .harness/standards.json")

    # Write .harness/standards.json and local extend overlay.
    (demo_repo / ".harness/standards.json").write_text(
        json.dumps(
            {
                "$schema": "./standards.schema.json",
                "languages": ["csharp"],
                "technologies": ["postgresql", "redis"],
                "scale_profile": "core",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    base_file = demo_repo / ".harness/standards/csharp/S18-redis-stackexchange.md"
    base_sha = _sha256(base_file)
    local_file = demo_repo / ".harness/standards/local/S18.md"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text(
        "---\n"
        "id: S18\n"
        "title: C# Redis Streams\n"
        "audience:\n"
        "  - developer\n"
        "  - code-review\n"
        "languages:\n"
        "  - csharp\n"
        "technologies:\n"
        "  - redis\n"
        "tier: core\n"
        "maturity: theory-only\n"
        "evidence: []\n"
        "overrides:\n"
        "  id: S18\n"
        "  mode: extend\n"
        f"  base_sha256: {base_sha}\n"
        "---\n"
        "## Additional Rules\n\n"
        "- Service stream keys must include tenant prefix `t:`.\n",
        encoding="utf-8",
    )

    run_ok(HARNESS + ["standards", "lock-local", str(demo_repo)])
    local_lock_path = demo_repo / ".harness/overlays/standards-local.lock"
    local_lock = json.loads(local_lock_path.read_text(encoding="utf-8"))
    if local_lock["standards"][0]["overrides"]["base_sha256"] != base_sha:
        sys.exit("standards-local.lock did not record expected base_sha256")

    run_ok(HARNESS + ["standards", "index", str(demo_repo)])
    index_path = demo_repo / ".harness/standards/INDEX.md"
    expected_index = index_path.read_text(encoding="utf-8")
    for token in (
        "A01-bounded-contexts",
        "C01-folder-structure-checklist",
        "S18-redis-stackexchange.md",
        "local (extend)",
    ):
        if token not in expected_index:
            sys.exit(f"INDEX.md missing expected token {token!r}")
    if "P01-project-layout" in expected_index:
        sys.exit("INDEX.md unexpectedly included Python standard for csharp-only slice")
    if "stale_extension" in expected_index:
        sys.exit("INDEX.md unexpectedly marked fresh local extend as stale_extension")

    run_health(demo_repo)
    clean_health = capture_json(HARNESS + ["health", str(demo_repo), "--json"])
    for check_id in (
        "standards.config",
        "standards.catalog",
        "standards.index",
        "files.overlay_locks",
    ):
        status = find_check(clean_health, check_id)["status"]
        if status != "ok":
            sys.exit(f"expected {check_id} ok in clean demo repo, got {status!r}")

    # [R4] Stale INDEX.md -> read-only health fails without writing, --fix deterministically rebuilds.
    index_path.write_text("# drifted index\n", encoding="utf-8")
    drifted_health = _health_json_any_exit(demo_repo)
    if find_check(drifted_health, "standards.index")["status"] != "fail":
        sys.exit("expected standards.index fail on drifted INDEX.md")
    if index_path.read_text(encoding="utf-8") != "# drifted index\n":
        sys.exit("read-only health unexpectedly modified drifted INDEX.md")

    fixed_health = capture_json(HARNESS + ["health", str(demo_repo), "--fix", "--json"])
    if find_check(fixed_health, "standards.index")["status"] != "ok":
        sys.exit("expected standards.index ok after harness health --fix")
    if index_path.read_text(encoding="utf-8") != expected_index:
        sys.exit("harness health --fix did not rebuild deterministic INDEX.md")

    # [R2] Mutate base file -> stale_extension in health -> clears after verify-local.
    base_file.write_text(
        base_file.read_text(encoding="utf-8")
        + "\n<!-- base updated in clean-room -->\n",
        encoding="utf-8",
    )
    new_base_sha = _sha256(base_file)
    stale_health = _health_json_any_exit(demo_repo)
    stale_check = find_check(stale_health, "standards.catalog")
    stale_msg = str(stale_check.get("message", ""))
    stale_fix = cast(dict[str, object], stale_check.get("fix") or {})
    if stale_check["status"] != "warn" or "stale_extension" not in stale_msg:
        sys.exit(
            f"expected stale_extension warning in standards.catalog, got {stale_check!r}"
        )
    if "verify-local" not in str(stale_fix.get("command", "")):
        sys.exit(
            f"expected verify-local fix command for stale_extension, got {stale_fix!r}"
        )

    run_ok(HARNESS + ["standards", "verify-local", str(demo_repo), "S18"])
    updated_lock = json.loads(local_lock_path.read_text(encoding="utf-8"))
    if updated_lock["standards"][0]["overrides"]["base_sha256"] != new_base_sha:
        sys.exit("verify-local did not update base_sha256 in standards-local.lock")
    if "stale_extension" in index_path.read_text(encoding="utf-8"):
        sys.exit("verify-local did not clear stale_extension from INDEX.md")

    recovered_health = _health_json_any_exit(demo_repo)
    for check_id in ("standards.config", "standards.catalog", "standards.index"):
        status = find_check(recovered_health, check_id)["status"]
        if status != "ok":
            sys.exit(f"expected {check_id} ok after verify-local, got {status!r}")
