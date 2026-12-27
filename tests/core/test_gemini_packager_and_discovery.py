"""Tests for Gemini packager, GEMINI.md, discovery, skill_session, publication and install-global (#1452)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from harness import seed_links
from harness.adapters import skill_session
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import publication
from harness.uninstall import GEMINI_MD_SEED, apply_uninstall, plan_uninstall

ROOT = Path(__file__).resolve().parents[2]
HARNESS_CLI = ROOT / "harness/bin/harness.py"
INSTALL_GLOBAL = ROOT / "bin/install-global.py"


def _init_git(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"], cwd=path, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    (path / "README.md").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)


def test_init_update_seed_links_and_uninstall_preserve_user_gemini_settings(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "proj"
    _init_git(repo)

    done = subprocess.run(
        [
            sys.executable,
            str(HARNESS_CLI),
            "init",
            str(repo),
            "--capability",
            "engineering-suite",
            "--project-type",
            "software",
            "--stack",
            "python",
            "--base-branch",
            "main",
            "--language",
            "ru",
            "--qa-gate-command",
            "pytest -q",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr

    gemini_md = repo / "GEMINI.md"
    assert gemini_md.is_file()
    content = gemini_md.read_text(encoding="utf-8")
    assert "@AGENTS.md" in content
    assert ".claude/rules" in content
    assert content == GEMINI_MD_SEED

    # .gemini/settings.json is created, .gemini/skills is NOT created.
    gemini_settings = repo / ".gemini/settings.json"
    assert gemini_settings.is_file()
    assert not (repo / ".gemini/skills").exists()
    assert not (repo / ".gemini/skills").is_symlink()

    # seed_links detects missing .claude/rules pointer in GEMINI.md.
    gemini_md.write_text("# Gemini CLI\n\n@AGENTS.md\n", encoding="utf-8")
    proposals = seed_links.propose_contract_links(repo, ROOT / "harness/project")
    assert any(
        p["path"] == "GEMINI.md" and ".claude/rules/" in p["diff"] for p in proposals
    )
    gemini_md.write_text(GEMINI_MD_SEED, encoding="utf-8")

    # Add user section to .gemini/settings.json, then run update & uninstall.
    doc = json.loads(gemini_settings.read_text(encoding="utf-8"))
    doc["theme"] = "user-dark"
    gemini_settings.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    upd = subprocess.run(
        [sys.executable, str(HARNESS_CLI), "update", str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert upd.returncode == 0, upd.stderr
    assert (
        json.loads(gemini_settings.read_text(encoding="utf-8"))["theme"] == "user-dark"
    )

    plan = plan_uninstall(repo)
    apply_uninstall(repo, plan, confirm="UNINSTALL")
    assert not (repo / ".harness").exists()
    assert not gemini_md.exists()
    # User-modified .gemini/settings.json is backed up and user section is preserved.
    assert ".gemini/settings.json" in plan["backup"]


def test_skill_session_handles_manual_gemini_skills_and_publication_blocks_changes(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    _init_git(main)
    skill_dir = main / ".harness/skills/demo"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("# Demo\n", encoding="utf-8")
    sha = hashlib.sha256(skill_md.read_bytes()).hexdigest()

    (main / ".gitignore").write_text(
        "/.agents/skills\n/.claude/skills\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", ".gitignore"], cwd=main, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "ignore links"], cwd=main, check=True)

    brief = {
        "dispatch_id": "dispatch-1452",
        "skill_profile": {
            "profile": "dev",
            "skills": [{"name": "demo", "sha256": sha}],
        },
    }

    # 1. Absent .gemini/skills -> not created.
    state = skill_session.apply(main, main, brief)
    assert state is not None
    assert not (main / ".gemini/skills").is_symlink()
    skill_session.restore(state)

    # 2. Untracked, non-ignored .gemini/skills -> refused with remedy.
    (main / ".gemini").mkdir(exist_ok=True)
    (main / ".gemini/skills").symlink_to("../.harness/skills", target_is_directory=True)
    with pytest.raises(
        skill_session.SkillSessionError, match="neither tracks nor ignores"
    ):
        skill_session.apply(main, main, brief)

    # 3. Gitignored .gemini/skills -> switched and restored cleanly.
    (main / ".gitignore").write_text(
        "/.agents/skills\n/.claude/skills\n/.gemini/skills\n", encoding="utf-8"
    )
    state2 = skill_session.apply(main, main, brief)
    assert state2 is not None
    assert str(main / ".harness/.sandboxes/skill-sessions/dispatch-1452") == str(
        (main / ".gemini/skills").resolve()
    )
    skill_session.restore(state2)
    assert Path((main / ".gemini/skills").readlink()).as_posix() == "../.harness/skills"

    # 4. Tracked .gemini/skills -> switched, restored, and publication blocks commits touching it.
    (main / ".gitignore").write_text(
        "/.agents/skills\n/.claude/skills\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", ".gitignore", ".gemini/skills"], cwd=main, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "track gemini link"], cwd=main, check=True
    )
    base_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=main, text=True
    ).strip()

    state3 = skill_session.apply(main, main, brief)
    assert state3 is not None
    status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=main, text=True
    )
    assert ".gemini/skills" not in status
    skill_session.restore(state3)
    restored_status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=main, text=True
    )
    assert ".gemini/skills" not in restored_status

    # Commit altering .gemini/skills must be blocked by publication._require_untouched_discovery_links.
    (main / ".gemini/skills").unlink()
    (main / ".gemini/skills").symlink_to("../other", target_is_directory=True)
    subprocess.run(["git", "add", ".gemini/skills"], cwd=main, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "change gemini link"], cwd=main, check=True
    )
    head_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=main, text=True
    ).strip()
    with pytest.raises(CoordinatorError, match=r"\.gemini/skills"):
        publication._require_untouched_discovery_links(
            main, {"base_commit": base_sha}, head_sha
        )


def test_install_global_gemini_and_list_adapters(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()

    install = subprocess.run(
        [
            sys.executable,
            str(INSTALL_GLOBAL),
            "--target-home",
            str(home),
            "--runtime",
            "gemini",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert install.returncode == 0, install.stderr
    assert (home / ".gemini/GEMINI.md").is_file()
    assert (home / ".agents/skills/start-project").is_symlink()
    assert (home / ".agents/skills/integrate-project").is_symlink()

    check = subprocess.run(
        [
            sys.executable,
            str(INSTALL_GLOBAL),
            "--target-home",
            str(home),
            "--runtime",
            "gemini",
            "--check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr

    listed = subprocess.run(
        [
            sys.executable,
            str(HARNESS_CLI),
            "runtime-events",
            str(ROOT),
            "--list-adapters",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert listed.returncode == 0, listed.stderr
    data = json.loads(listed.stdout)
    runtimes = [item["runtime"] for item in data["adapters"]]
    assert "gemini" in runtimes
