"""The «Открыть проект» and «Справка» snapshots: their wire codecs, the facts the console server
collects for the one project it serves and the installation it runs as a server job."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Literal, cast

import pytest

from harness.console.backend import composition
from harness.console.kernel.help_text import HelpSections, help_sections
from harness.console.kernel.open_project_snapshot import (
    Candidate,
    OpenProjectFacts,
    open_command,
)
from harness.console.kernel.project_target import ProjectTarget


def _git_project(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path.resolve()


@pytest.fixture
def git_toplevel(monkeypatch: pytest.MonkeyPatch) -> None:
    """`git -C <path> rev-parse --show-toplevel` answers the path itself when it holds `.git`."""

    def rev_parse(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        path = Path(argv[2])
        if (path / ".git").exists():
            return subprocess.CompletedProcess(argv, 0, f"{path}\n", "")
        return subprocess.CompletedProcess(argv, 128, "", "fatal: not a git repository")

    monkeypatch.setattr(subprocess, "run", rev_parse)


def test_the_help_sections_are_the_guide_split_at_its_second_level_headings() -> None:
    sut = help_sections("en")

    assert sut.intro.startswith("# ")
    assert [title for title, _ in sut.sections][:3] == [
        "Console window",
        "Sections",
        "Keys",
    ]
    assert all(body.startswith(f"## {title}\n") for title, body in sut.sections)
    payload = sut.to_payload()
    first = cast(list[dict[str, object]], payload["sections"])[0]
    assert set(first) == {"title", "markdown"} and first["title"] == "Console window"
    assert HelpSections.from_payload(payload) == sut


@pytest.mark.parametrize(
    "payload",
    [
        {"language": "en", "intro": "# x"},
        {"language": "en", "intro": "# x", "sections": [], "extra": 1},
        {"language": "de", "intro": "# x", "sections": []},
        {"language": "en", "intro": 1, "sections": []},
        {"language": "en", "intro": "# x", "sections": [["a", "## a"]]},
        {"language": "en", "intro": "# x", "sections": [{"title": "a", "markdown": 2}]},
        {"language": "en", "intro": "# x", "sections": [{"title": "a"}]},
    ],
)
def test_a_help_snapshot_off_the_schema_is_refused(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        HelpSections.from_payload(payload)


def test_the_command_for_another_project_starts_the_web_console_there() -> None:
    assert open_command("/work/other") == "harness console --web /work/other"


def test_the_open_project_facts_round_trip_and_off_schema_is_refused() -> None:
    sut = OpenProjectFacts(
        repo="/work/project",
        target=ProjectTarget(
            Path("/work/project"),
            "update",
            ("engineering-suite",),
            (".claude/skills",),
            ("AGENTS.md", ".claude/skills"),
        ),
        error="",
        blockers={"engineering-suite": (), "backend-orchestration": ("AGENTS.md",)},
        candidates=(
            Candidate(
                "/work/project",
                installed=True,
                current=True,
                branch="main",
                commit="b52e0c0d",
                version="2.1.4",
                tracker="github",
                remote="github.com/acme/project",
            ),
            Candidate("/work/other", installed=False, current=False, worktree=True),
        ),
    )

    payload = sut.to_payload()

    assert OpenProjectFacts.from_payload(payload) == sut
    candidates = cast(list[dict[str, object]], payload["candidates"])
    assert candidates[1]["command"] == "harness console --web /work/other"
    for broken in (
        {**payload, "extra": 1},
        {
            **payload,
            "target": {**cast(dict[str, object], payload["target"]), "action": "x"},
        },
        {**payload, "candidates": [{"path": "/x", "installed": True}]},
        {
            **payload,
            "candidates": [
                {**cast(list[dict[str, object]], payload["candidates"])[0], "branch": 1}
            ],
        },
    ):
        with pytest.raises(ValueError):
            OpenProjectFacts.from_payload(broken)


@pytest.mark.usefixtures("git_toplevel")
def test_the_served_project_comes_first_then_its_git_siblings_with_their_installation(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.screen_facts import open_project_facts

    project = _git_project(tmp_path / "project")
    installed = _git_project(tmp_path / "alpha")
    (installed / ".harness").mkdir()
    (installed / ".harness" / "harness.lock").write_text("{}", encoding="utf-8")
    worktree = (tmp_path / "beta").resolve()
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    (tmp_path / "plain").mkdir()
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    sut = OpenProjectFacts.from_payload(open_project_facts(project))

    assert sut.candidates == (
        Candidate(str(project), installed=False, current=True),
        Candidate(str(installed), installed=True, current=False),
        Candidate(str(worktree), installed=False, current=False, worktree=True),
    )
    assert sut.repo == str(project) and sut.error == ""
    assert sut.target is not None and sut.target.action == "init"
    assert sut.target.capabilities == ()
    assert set(sut.blockers) >= {"project-foundation", "engineering-suite"}
    assert sut.blockers["engineering-suite"] == ()
    assert composition.screen_service(project)._collect_open_project is (
        open_project_facts
    )


@pytest.mark.usefixtures("git_toplevel")
def test_a_served_directory_that_is_not_a_git_project_has_no_target_but_a_reason(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.screen_facts import open_project_facts

    folder = (tmp_path / "folder").resolve()
    folder.mkdir()

    sut = OpenProjectFacts.from_payload(open_project_facts(folder))

    assert sut.target is None and sut.blockers == {}
    assert sut.error.startswith("Это не Git-проект")
    assert sut.candidates == (Candidate(str(folder), installed=False, current=True),)


@pytest.mark.parametrize("action", ["init", "adopt", "update"])
def test_the_job_service_installs_the_chosen_capability_into_the_served_project(
    tmp_path: Path, action: str
) -> None:
    from harness.console.backend.application.jobs import JobService
    from harness.console.backend.domain.jobs import JobRejected
    from harness.console.kernel.catalog import SETUP_COMMANDS

    ran: list[list[str]] = []

    async def executor(
        argv: object, *, cwd: Path, on_output: object, cancel_event: object
    ) -> int:
        ran.append(list(cast(list[str], argv)))
        cast(Callable[[str, str], None], on_output)("stdout", "ok")
        return 0

    async def scenario() -> None:
        served = composition.job_service(tmp_path, executor=executor)
        start = {
            "command_id": f"setup-{action}",
            "values": {"capability": "engineering-suite"},
            "client": "tui",
        }
        # The served command needs the operator's confirmation: it overwrites managed files.
        with pytest.raises(JobRejected) as refused:
            served.start(start)
        assert refused.value.code == "confirmation_required" and ran == []
        sut = JobService(
            tmp_path,
            catalog={entry.key: entry for entry in SETUP_COMMANDS},
            executor=executor,
            journal=lambda repo, record: None,
            new_id=lambda: "job-1",
            now=lambda: "t",
        )

        job = sut.start({**start, "confirmed": True})
        while job.phase == "running":
            await job.next_change.wait()

        assert (job.phase, job.returncode) == ("completed", 0)
        assert ran[0][-4:] == [
            action,
            str(tmp_path),
            "--capability",
            "engineering-suite",
        ]
        assert {entry.key for entry in SETUP_COMMANDS} == {
            "setup-init",
            "setup-adopt",
            "setup-update",
        }

    asyncio.run(scenario())


@pytest.mark.parametrize("action", ["init", "adopt", "update"])
def test_the_shown_installation_command_is_the_one_the_server_job_runs(
    action: str,
) -> None:
    from harness.console.kernel.catalog import SETUP_COMMANDS
    from harness.console.kernel.project_target import installation_entry

    repo = Path("/work/project")
    target = ProjectTarget(
        repo, cast(Literal["init", "adopt", "update"], action), (), ()
    )
    served = next(entry for entry in SETUP_COMMANDS if entry.key == f"setup-{action}")

    sut = installation_entry(target, "engineering-suite")

    assert sut.cli_argv(repo) == served.cli_argv(
        repo, {"capability": "engineering-suite"}
    )
    assert (sut.key, sut.title, sut.reversibility, sut.function) == (
        served.key,
        served.title,
        served.reversibility,
        served.function,
    )
    assert sut.inputs == ()


def _git_files(
    path: Path, *, head: str, config: str = "", refs: dict[str, str] | None = None
) -> Path:
    git = path / ".git"
    git.mkdir(parents=True)
    (git / "HEAD").write_text(head, encoding="utf-8")
    (git / "config").write_text(config, encoding="utf-8")
    for ref, sha in (refs or {}).items():
        (git / ref).parent.mkdir(parents=True, exist_ok=True)
        (git / ref).write_text(sha + "\n", encoding="utf-8")
    return path.resolve()


SHA = "b52e0c0df2de5848b755ffa2bd8cb85c79a0aa8f"


def test_candidate_files_give_branch_commit_version_tracker_and_a_clean_remote(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.candidate_facts import (
        CandidateFiles,
        candidate_files,
    )

    project = _git_files(
        tmp_path / "project",
        head="ref: refs/heads/master\n",
        config=(
            '[core]\n\tbare = false\n[remote "upstream"]\n\turl = https://example.com/x/y\n'
            '[remote "origin"]\n\turl = https://user:ghp_SECRET@github.com/acme/project.git\n'
        ),
        refs={"refs/heads/master": SHA},
    )
    (project / ".harness").mkdir()
    (project / ".harness" / "harness.lock").write_text(
        '{"package_version": "2.1.4"}', encoding="utf-8"
    )
    (project / ".harness" / "project.json").write_text(
        '{"tracker": {"type": "github"}}', encoding="utf-8"
    )

    facts = candidate_files(project)

    assert facts == CandidateFiles(
        False, "master", "b52e0c0d", "2.1.4", "github", "github.com/acme/project"
    )
    assert "SECRET" not in repr(facts)


def test_a_worktree_candidate_reads_its_head_and_the_common_config(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.candidate_facts import candidate_files

    main = _git_files(
        tmp_path / "main",
        head="ref: refs/heads/master\n",
        config='[remote "origin"]\n\turl = git@gitlab.example:group/app.git\n',
    )
    (main / ".git" / "packed-refs").write_text(
        f"# pack-refs\n{SHA} refs/heads/feature/x\n", encoding="utf-8"
    )
    linked = main / ".git" / "worktrees" / "x"
    linked.mkdir(parents=True)
    (linked / "HEAD").write_text("ref: refs/heads/feature/x\n", encoding="utf-8")
    (linked / "commondir").write_text("../..\n", encoding="utf-8")
    tree = (tmp_path / "x").resolve()
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {linked}\n", encoding="utf-8")

    facts = candidate_files(tree)

    assert facts.worktree is True
    assert (facts.branch, facts.commit) == ("feature/x", "b52e0c0d")
    assert facts.remote == "gitlab.example/group/app"
    assert (facts.version, facts.tracker) == ("", "")


def test_a_detached_head_a_local_remote_and_unreadable_files_leave_facts_unknown(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.candidate_facts import (
        CandidateFiles,
        candidate_files,
    )

    detached = _git_files(
        tmp_path / "detached",
        head=SHA + "\n",
        config='[remote "origin"]\n\turl = /srv/git/project.git\n',
    )
    (detached / ".harness").mkdir()
    (detached / ".harness" / "harness.lock").write_text("{broken", encoding="utf-8")
    assert candidate_files(detached) == CandidateFiles(False, None, "b52e0c0d")
    assert candidate_files(tmp_path / "missing") == CandidateFiles()


@pytest.mark.usefixtures("git_toplevel")
def test_the_candidate_facts_stop_being_read_past_their_time(tmp_path: Path) -> None:
    from harness.console.backend.infrastructure import screen_facts

    project = _git_files(tmp_path / "project", head="ref: refs/heads/main\n")
    other = _git_files(tmp_path / "other", head="ref: refs/heads/dev\n")
    ticks = iter([0.0, 0.5, 5.0])

    found = screen_facts._candidates(project, clock=lambda: next(ticks))
    late = screen_facts._candidates(project, clock=iter([0.0, 5.0]).__next__)

    assert [item.branch for item in found] == ["main", "dev"]
    assert [item.branch for item in late] == ["main", None]
    assert late[1].path == str(other)


def test_each_capability_counts_what_its_resolved_install_plan_brings() -> None:
    from harness.console.kernel.project_target import (
        CapabilityContents,
        capability_contents,
    )
    from harness.package_snapshot import (
        capabilities,
        package_files,
        resolve_capability_skills,
    )

    catalog = capabilities()

    sut = capability_contents()

    assert list(sut) == list(catalog)
    for name in catalog:
        assert sut[name].files == len(package_files([name]))
        assert sut[name].skills == len(resolve_capability_skills(name, catalog))
    # `extends` inherits the parent's skills and `resources` add managed files on top of them.
    assert sut["engineering-suite"].skills >= sut["mattpocock-suite"].skills
    assert sut["backend-orchestration"].files > sut["engineering-suite"].files
    # Only the seed capabilities wire the runtime hooks; the others install none.
    assert sut["project-foundation"].hooks == sut["mattpocock-suite"].hooks == 0
    assert sut["engineering-suite"].hooks == sut["backend-orchestration"].hooks > 0
    assert isinstance(sut["engineering-suite"], CapabilityContents)


def test_the_capability_contents_are_resolved_once_per_package_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import harness.package_snapshot as package_snapshot
    from harness.console.kernel import project_target

    resolved: list[list[str]] = []
    real = package_snapshot.package_files

    def counting(
        names: list[str], explicit: set[str] | None = None
    ) -> dict[str, bytes]:
        resolved.append(names)
        return real(names, explicit)

    key = ["2.1.5", 1]
    monkeypatch.setattr(package_snapshot, "package_files", counting)
    monkeypatch.setattr(project_target, "_contents_key", lambda: tuple(key))
    project_target._CONTENTS.clear()

    first = project_target.capability_contents()
    calls = len(resolved)
    assert calls == len(first) > 0
    assert project_target.capability_contents() == first and len(resolved) == calls
    key[1] = 2  # CAPABILITIES.json or a hook template changed: resolve again
    assert project_target.capability_contents() == first and len(resolved) == 2 * calls


def test_the_open_project_contents_round_trip_and_off_schema_is_refused() -> None:
    from harness.console.kernel.project_target import CapabilityContents

    sut = OpenProjectFacts(
        repo="/work/project",
        target=None,
        error="Это не Git-проект",
        blockers={},
        candidates=(),
        contents={"engineering-suite": CapabilityContents(205, 34, 16)},
    )

    payload = sut.to_payload()

    assert payload["contents"] == {
        "engineering-suite": {"files": 205, "skills": 34, "hooks": 16}
    }
    assert OpenProjectFacts.from_payload(payload) == sut
    for broken in (
        {key: value for key, value in payload.items() if key != "contents"},
        {**payload, "contents": {"x": {"files": 1, "skills": 1}}},
        {**payload, "contents": {"x": {"files": -1, "skills": 1, "hooks": 0}}},
        {**payload, "contents": {"x": {"files": "1", "skills": 1, "hooks": 0}}},
        {**payload, "contents": {"x": {"files": True, "skills": 1, "hooks": 0}}},
    ):
        with pytest.raises(ValueError):
            OpenProjectFacts.from_payload(broken)


@pytest.mark.usefixtures("git_toplevel")
def test_the_served_project_facts_carry_the_contents_of_every_capability(
    tmp_path: Path,
) -> None:
    from harness.console.backend.infrastructure.screen_facts import open_project_facts
    from harness.console.kernel.project_target import capability_contents

    project = _git_project(tmp_path / "project")
    folder = (tmp_path / "folder").resolve()
    folder.mkdir()

    sut = OpenProjectFacts.from_payload(open_project_facts(project))
    # A served folder that cannot be installed into still shows what each capability brings.
    unservable = OpenProjectFacts.from_payload(open_project_facts(folder))

    assert sut.contents == capability_contents() == unservable.contents
    assert set(sut.contents) == set(sut.blockers)
