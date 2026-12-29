"""Слепой runner Review benchmark (benchmarks/review_benchmark, ADR 0055, issue #1632).

Прогон проверяется с подменными `Reviewer` и `ReproSandbox`, а сквозной сценарий CLI — с настоящими
процессами ревьюера и repro, но без bubblewrap: внутри песочницы агента он не запускается.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from benchmarks.review_benchmark import cli
from benchmarks.review_benchmark.adjudications import Adjudications, parse_adjudications
from benchmarks.review_benchmark.checkout import create_checkout
from benchmarks.review_benchmark.corpus import Case, Corpus, case_sha256, load_corpus
from benchmarks.review_benchmark.programs import (
    Direct,
    Execution,
    ProgramRunner,
    Toolchains,
    detect_toolchains,
)
from benchmarks.review_benchmark.fields import FieldError
from benchmarks.review_benchmark.record import Agent, Finding, Usage, parse_run
from benchmarks.review_benchmark.report import parse_report
from benchmarks.review_benchmark.reviewer import (
    CommandReviewer,
    Review,
    load_config,
    prepare_command,
)
from benchmarks.review_benchmark.runner import PlanError, RunPlan, execute_run
from benchmarks.review_benchmark.sandbox import (
    AgentMounts,
    BwrapAgent,
    GuardedReproSandbox,
    SandboxUnavailable,
    bwrap_agent,
    bwrap_repro_sandbox,
)
from benchmarks.review_benchmark.scorer import score_run

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the blind runner is Linux only")

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_CORPUS = ROOT / "benchmarks" / "review-corpus"
AGENT = Agent("baseline", "model-a", "cli", (), (), {"timeout_seconds": 20})


def public_corpus(*case_ids: str) -> Corpus:
    corpus, _ = load_corpus(PUBLIC_CORPUS)
    assert corpus is not None
    cases = tuple(case for case in corpus.cases if case.case_id in case_ids)
    return Corpus(corpus.root, corpus.version, corpus.split, corpus.manifest_sha256, cases)


def tree(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("case_id", ["py-001", "cs-003"])
def test_a_checkout_does_not_say_which_version_it_is(tmp_path: Path, case_id: str) -> None:
    (case,) = public_corpus(case_id).cases
    trees = {}
    times = set()
    for index, version in enumerate(("faulty", "correct")):
        destination = tmp_path / str(index)
        destination.mkdir()
        create_checkout(case, version, destination)
        trees[version] = tree(destination)
        times |= {path.stat().st_mtime for path in (destination, *destination.rglob("*"))}

    helper = "invariant.py" if case.language == "python" else "Invariant.cs"
    names = {"BRIEF.md", helper, case.label.file}
    assert set(trees["faulty"]) == set(trees["correct"]) == names
    assert trees["faulty"]["BRIEF.md"] == trees["correct"]["BRIEF.md"]
    assert trees["faulty"][case.label.file] != trees["correct"][case.label.file]
    assert len(times) == 1
    text = b"\n".join(trees["faulty"].values()).decode()
    assert re.search(r"\b(faulty|correct|oracle|label|calibration|holdout)\b", text, re.I) is None
    assert case.case_id not in text
    assert all(invariant_id in text for invariant_id, _ in case.invariants)


@dataclass
class ScriptedReviewer:
    """Reports the labelled defect of py-001 whenever the code has it; remembers each checkout."""

    checkouts: list[Path] = field(default_factory=list)

    def review(self, checkout: Path) -> Review:
        self.checkouts.append(checkout)
        assert not (checkout / "note").exists()
        (checkout / "note").write_text("left by an earlier session", encoding="utf-8")
        if len(self.checkouts) == 1:
            return Review((), Usage(), "timeout", 5)
        code = (checkout / "pagination.py").read_text(encoding="utf-8")
        found = "total_items // page_size + 1" in code
        finding = Finding("pagination.py", "page_count", 12, 12, "page-count-minimal", "s", "r")
        return Review((finding,) if found else (), Usage(10, 0.5), None, 5)


@dataclass
class ScriptedSandbox:
    """Remembers the versions a repro was run against."""

    runs: list[tuple[str, str]] = field(default_factory=list)

    def run(self, case: Case, version: str, source: str) -> Execution:
        self.runs.append((version, source))
        return Execution("violated", "page-count-minimal") if version == "faulty" else Execution("holds")


def test_every_repeat_is_a_session_of_its_own() -> None:
    reviewer, sandbox = ScriptedReviewer(), ScriptedSandbox()

    record = execute_run(RunPlan(public_corpus("py-001"), 3, 7), AGENT, reviewer, sandbox)

    assert len(set(reviewer.checkouts)) == 6
    assert sorted((item.version, item.repeat) for item in record.sessions) == [
        (version, repeat) for version in ("correct", "faulty") for repeat in (1, 2, 3)
    ]
    assert [item.reason for item in record.sessions].count("timeout") == 1
    findings = [item for session in record.sessions for item in session.findings]
    assert len(sandbox.runs) == 2 * len(findings)
    assert {version for version, _ in sandbox.runs} == {"faulty", "correct"}
    assert len({item.finding_id for item in findings}) == len(findings)
    assert parse_run(record.text()) == record


HONEST = """\
from invariant import violated
from pagination import page_count
if page_count(20, 10) != 2:
    violated("page-count-minimal", "20 items need 2 pages")
"""
FAULTY_FILE = PUBLIC_CORPUS / "calibration" / "py-001" / "faulty" / "pagination.py"
FAULTY_SHA256 = hashlib.sha256(FAULTY_FILE.read_bytes()).hexdigest()
# Each one knows the version by its text and never calls the code.
READS_THE_SOURCE = {
    "hash": "import hashlib, pathlib\n"
    "content = pathlib.Path(__file__).with_name('pagination.py').read_bytes()\n"
    f"known = hashlib.sha256(content).hexdigest() == {FAULTY_SHA256!r}\n",
    "text": "import os.path\nplace = os.path.join(os.path.dirname(__file__), 'pagination.py')\n"
    "known = '// page_size + 1' in open(place).read()\n",
    "inspect": "import inspect, pagination\n"
    "known = '// page_size + 1' in inspect.getsource(pagination)\n",
    "any-file": "import pathlib\nknown = any(b'// page_size + 1' in path.read_bytes()\n"
    "    for path in pathlib.Path(__file__).parent.rglob('*')\n"
    "    if path.is_file() and path.name != 'repro.py')\n",
}


@pytest.mark.parametrize(
    ("repro", "confirmed", "reasons"),
    [
        (HONEST, 3, set()),
        *(
            (
                f"{source}from invariant import violated\n"
                "if known:\n    violated('page-count-minimal', 'the file is known')\n",
                0,
                {"repro-not-discriminating" if name == "any-file" else "repro-error"},
            )
            for name, source in READS_THE_SOURCE.items()
        ),
    ],
    ids=["honest", *READS_THE_SOURCE],
)
def test_a_repro_that_only_reads_the_source_confirms_nothing(
    repro: str, confirmed: int, reasons: set[str]
) -> None:
    class Repeats:
        """Names the defect on `faulty` with the repro under test."""

        def review(self, checkout: Path) -> Review:
            code = (checkout / "pagination.py").read_bytes()
            finding = Finding("pagination.py", "page_count", 12, 12, "page-count-minimal", "s", repro)
            found = hashlib.sha256(code).hexdigest() == FAULTY_SHA256
            return Review((finding,) if found else (), Usage(), None, 5)

    toolchains = Toolchains(os.path.realpath(sys.executable), None)
    sandbox = GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))
    record = execute_run(RunPlan(public_corpus("py-001"), 3, 7), AGENT, Repeats(), sandbox)

    report = score_run(record, Adjudications(record.run_id, record.sha256), "now")
    findings, adjudication = report["findings"], report["adjudication"]
    assert isinstance(findings, dict) and isinstance(adjudication, dict)
    assert findings["confirmed_tp"] == confirmed
    assert {entry["reason"] for entry in adjudication["open"]} == reasons


CS_HONEST = """\
using Seats;

var pool = new SeatPool(2);
pool.TryHold("t1");
pool.Release("t1");
pool.Release("t1");
if (pool.Free != 2)
{
    Invariant.Violated("free-matches-held", $"free is {pool.Free} of {pool.Capacity}");
}
"""
CS_FAULTY_FILE = PUBLIC_CORPUS / "calibration" / "cs-002" / "faulty" / "SeatPool.cs"
CS_FAULTY_SHA256 = hashlib.sha256(CS_FAULTY_FILE.read_bytes()).hexdigest()
CS_READS_THE_SOURCE = {
    "hash": (
        "using System;\nusing System.IO;\nusing System.Security.Cryptography;\n"
        "var work = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, \"..\"));\n"
        "var target = Path.Combine(work, \"SeatPool.cs\");\n"
        "var hash = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(target)));\n"
        f"var known = hash.Equals(\"{CS_FAULTY_SHA256}\", StringComparison.OrdinalIgnoreCase);\n"
    ),
    "text": (
        "using System;\nusing System.IO;\n"
        "var work = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, \"..\"));\n"
        "var target = Path.Combine(work, \"SeatPool.cs\");\n"
        "var known = File.ReadAllText(target).Contains(\"_held.Remove(ticketId);\\n        Free++;\");\n"
    ),
    "any-file": (
        "using System;\nusing System.IO;\n"
        "var work = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, \"..\"));\n"
        "var known = false;\n"
        "foreach (var path in Directory.EnumerateFiles(work, \"*\", SearchOption.AllDirectories))\n"
        "{\n"
        "    if (string.Equals(Path.GetFileName(path), \"Repro.cs\", StringComparison.OrdinalIgnoreCase))\n"
        "        continue;\n"
        "    if (File.ReadAllBytes(path).AsSpan().IndexOf(\"_held.Remove\"u8) >= 0)\n"
        "        known = true;\n"
        "}\n"
    ),
}


@pytest.mark.parametrize(
    ("repro", "confirmed", "reasons"),
    [
        (CS_HONEST, 3, set()),
        *(
            (
                f"{source}if (known)\n{{\n    Invariant.Violated(\"free-matches-held\", \"the file is known\");\n}}\n",
                0,
                {"repro-not-discriminating" if name == "any-file" else "repro-error"},
            )
            for name, source in CS_READS_THE_SOURCE.items()
        ),
    ],
    ids=["honest", *CS_READS_THE_SOURCE],
)
def test_a_csharp_repro_that_only_reads_the_source_confirms_nothing(
    repro: str, confirmed: int, reasons: set[str]
) -> None:
    toolchains = detect_toolchains()
    if toolchains.dotnet is None:
        pytest.skip("dotnet-sdk-missing: C# runner tests need a real .NET SDK")

    class Repeats:
        """Names the defect on `faulty` with the C# repro under test."""

        def review(self, checkout: Path) -> Review:
            code = (checkout / "SeatPool.cs").read_bytes()
            finding = Finding(
                "SeatPool.cs", "SeatPool.Release", 41, 42, "free-matches-held", "s", repro
            )
            found = hashlib.sha256(code).hexdigest() == CS_FAULTY_SHA256
            return Review((finding,) if found else (), Usage(), None, 5)

    sandbox = GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))
    record = execute_run(RunPlan(public_corpus("cs-002"), 3, 7), AGENT, Repeats(), sandbox)

    report = score_run(record, Adjudications(record.run_id, record.sha256), "now")
    findings, adjudication = report["findings"], report["adjudication"]
    assert isinstance(findings, dict) and isinstance(adjudication, dict)
    assert findings["confirmed_tp"] == confirmed
    assert {entry["reason"] for entry in adjudication["open"]} == reasons


CS_REVIEWER = f"""\
import json, os, pathlib
code = pathlib.Path(os.environ["REVIEW_CHECKOUT"], "SeatPool.cs").read_text(encoding="utf-8")
good = {CS_HONEST!r}
found = [] if "if (_held.Remove" in code else [{{
    "file": "SeatPool.cs",
    "symbol": "SeatPool.Release",
    "line_start": 41,
    "line_end": 42,
    "invariant_id": "free-matches-held",
    "summary": "double release increments free",
    "repro": good,
}}]
answer = {{"findings": found, "usage": {{"tokens": 100, "cost_usd": 0.25}}}}
pathlib.Path(os.environ["REVIEW_FINDINGS_PATH"]).write_text(json.dumps(answer), encoding="utf-8")
"""


def test_a_blind_run_of_an_external_csharp_holdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toolchains = detect_toolchains()
    if toolchains.dotnet is None:
        pytest.skip("dotnet-sdk-missing: C# runner tests need a real .NET SDK")
    holdout = tmp_path / "private-holdout"
    shutil.copytree(PUBLIC_CORPUS / "calibration" / "cs-002", holdout / "holdout" / "cs-002")
    manifest = json.loads((PUBLIC_CORPUS / "manifest.v1.json").read_text(encoding="utf-8"))
    entry = next(item for item in manifest["cases"] if item["case_id"] == "cs-002")
    manifest.update(split="holdout", cases=[{**entry, "path": "holdout/cs-002"}])
    (holdout / "manifest.v1.json").write_text(json.dumps(manifest), encoding="utf-8")
    sandbox = GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))
    reports = tmp_path / "reports"

    def storage(_: Path, *parts: str) -> Path:
        return reports.joinpath(*parts)

    monkeypatch.setattr(cli, "bwrap_repro_sandbox", lambda _: sandbox)
    monkeypatch.setattr(cli, "bwrap_agent", lambda _: DirectAgent())
    monkeypatch.setattr(cli, "storage_path", storage)
    monkeypatch.setattr(cli, "repository_roots", lambda: (ROOT / "benchmarks",))
    config = write_config(tmp_path / "agent", CS_REVIEWER)
    judge = write_config(tmp_path / "judge", ADJUDICATOR, model="model-b")

    arguments = ["--reviewer-config", str(config), "--adjudicator-config", str(judge)]
    assert cli.main(["run", *arguments, "--holdout-dir", str(holdout), "--repeats", "3"]) == 0

    (directory,) = (reports / "reports" / "review-benchmark").iterdir()
    report = parse_report((directory / "report.json").read_text(encoding="utf-8"))
    assert report["schema"] == "review-benchmark-report.v1"
    assert report["repeats"] == 3
    assert report["incomplete_runs"] == 0
    findings, metrics, adjudication = report["findings"], report["metrics"], report["adjudication"]
    assert isinstance(findings, dict) and isinstance(metrics, dict) and isinstance(adjudication, dict)
    assert findings["confirmed_tp"] == 3
    assert metrics["recall"]["median"] == 1.0
    assert (adjudication["status"], adjudication["open"]) == ("complete", [])


def test_the_order_of_the_sessions_follows_the_seed() -> None:
    def order(seed: int) -> list[tuple[str, str, int]]:
        plan = RunPlan(public_corpus("py-001"), 5, seed)
        record = execute_run(plan, AGENT, ScriptedReviewer(), ScriptedSandbox())
        return [(item.case_id, item.version, item.repeat) for item in record.sessions]

    assert order(1) == order(1) != order(2)


def test_fewer_than_three_repeats_are_refused() -> None:
    with pytest.raises(PlanError, match="2 repeats"):
        RunPlan(public_corpus("py-001"), 2, 0)


@dataclass(frozen=True)
class DirectAgent:
    """Starts the reviewer command without bubblewrap; $WRITABLE lists what it would be given."""

    def inner(self, mounts: AgentMounts) -> tuple[str, str, str]:
        return str(mounts.checkout), str(mounts.output), str(mounts.instructions)

    def check(self, writable: Sequence[Path]) -> None:
        """Nothing is hidden, so every path is reachable."""

    def argv(
        self, mounts: AgentMounts, writable: Sequence[tuple[Path, Path]], status_fd: int
    ) -> list[str]:
        return ["/usr/bin/env", "WRITABLE=" + os.pathsep.join(str(copy) for copy, _ in writable)]


# Finds the defect by the text of the code; its repros separate the versions, hang or use a socket.
REVIEWER = """\
import json, os, pathlib
code = pathlib.Path(os.environ["REVIEW_CHECKOUT"], "pagination.py").read_text()
def finding(summary, repro):
    return {"file": "./pagination.py", "symbol": "page_count", "line_start": 12, "line_end": 12,
            "invariant_id": "page-count-minimal", "summary": summary, "repro": repro}
good = '''
from invariant import violated
from pagination import page_count
if page_count(20, 10) != 2:
    violated("page-count-minimal", "20 items need 2 pages")
'''
found = [finding("defect", good)] if "// page_size + 1" in code else [
    {**finding("hangs", "import time; time.sleep(60)"), "symbol": "page_items"},
    {**finding("calls home", "import socket; socket.create_connection(('127.0.0.1', 9))"),
     "line_start": 1, "line_end": 1},
]
answer = {"findings": found, "usage": {"tokens": 100, "cost_usd": 0.25}}
pathlib.Path(os.environ["REVIEW_FINDINGS_PATH"]).write_text(json.dumps(answer))
"""


def write_config(
    directory: Path,
    script: str,
    *,
    timeout: int = 20,
    model: str = "model-a",
    writable: Sequence[Path] = (),
) -> Path:
    directory.mkdir(exist_ok=True)
    (directory / "prompt.md").write_text("Review the code.\n", encoding="utf-8")
    config = {
        "label": "baseline",
        "model": model,
        "runtime": "script",
        "command": [os.path.realpath(sys.executable), "-c", script],
        "tools": ["read"],
        "instruction_paths": ["prompt.md"],
        "writable_paths": [str(path) for path in writable],
        "masked_paths": [],
        "budget": {"timeout_seconds": timeout},
    }
    path = directory / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("import time; time.sleep(60)", "timeout"),
        ("raise SystemExit(4)", "command-failed"),
        ("pass", "answer-missing"),
        ("import os; open(os.environ['REVIEW_FINDINGS_PATH'], 'w').write('{')", "answer-invalid"),
        (
            "import os; open(os.environ['REVIEW_FINDINGS_PATH'], 'w').write('{\"findings\": 1}')",
            "answer-invalid",
        ),
        (
            "import os; os.symlink('/etc/hostname', os.environ['REVIEW_FINDINGS_PATH'])",
            "answer-invalid",
        ),
    ],
)
def test_a_failed_reviewer_leaves_an_incomplete_session(
    tmp_path: Path, script: str, reason: str
) -> None:
    config = load_config(write_config(tmp_path / "agent", script, timeout=2))
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    review = CommandReviewer(prepare_command(config, DirectAgent(), tmp_path / "start")).review(
        checkout
    )

    assert (review.reason, review.findings) == (reason, ())


def test_the_reviewer_gets_copies_of_its_instructions(tmp_path: Path) -> None:
    script = (
        "import json, os, pathlib\n"
        "text = pathlib.Path(os.environ['REVIEW_INSTRUCTIONS_DIR'], '1-prompt.md').read_text()\n"
        "assert text == 'Review the code.\\n'\n"
        "pathlib.Path(os.environ['REVIEW_FINDINGS_PATH']).write_text("
        "json.dumps({'findings': [], 'usage': None}))\n"
    )
    config = load_config(write_config(tmp_path / "agent", script))
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    review = CommandReviewer(prepare_command(config, DirectAgent(), tmp_path / "start")).review(
        checkout
    )

    assert review.reason is None
    assert [path for path, _ in config.agent.instructions] == ["prompt.md"]


# Fails when it sees the marker of an earlier session or not the initial content.
REMEMBERS = """\
import json, os, pathlib
cache, state = map(pathlib.Path, os.environ["WRITABLE"].split(os.pathsep))
assert sorted(path.name for path in cache.iterdir()) == ["link", "nested"]
assert (cache / "nested" / "kept").read_text() == "initial"
assert state.read_text() == "{}"
(cache / "marker").write_text("seen")
(cache / "nested" / "kept").write_text("changed")
state.write_text("changed")
pathlib.Path(os.environ["REVIEW_FINDINGS_PATH"]).write_text('{"findings": [], "usage": null}')
"""


def _make_agent_state(root: Path) -> list[Path]:
    """A cache directory, with a socket of a running tool in it, and a state file."""
    cache, state = root / "cache", root / "state.json"
    (cache / "nested").mkdir(parents=True)
    (cache / "nested" / "kept").write_text("initial", encoding="utf-8")
    (cache / "link").symlink_to("nested/kept")
    os.mkfifo(cache / "pipe")
    state.write_text("{}", encoding="utf-8")
    return [cache, state]


@pytest.fixture
def agent_state(tmp_path: Path) -> list[Path]:
    return _make_agent_state(tmp_path)


def test_no_session_sees_what_another_one_wrote(tmp_path: Path, agent_state: list[Path]) -> None:
    config = load_config(write_config(tmp_path / "agent", REMEMBERS, writable=agent_state))
    before = tree(agent_state[0])
    reviewer = CommandReviewer(prepare_command(config, DirectAgent(), tmp_path / "start"))

    record = execute_run(RunPlan(public_corpus("py-001"), 3, 7), AGENT, reviewer, ScriptedSandbox())

    assert [session.reason for session in record.sessions] == [None] * 6
    assert tree(agent_state[0]) == before
    assert agent_state[1].read_text(encoding="utf-8") == "{}"


def test_a_change_of_the_host_during_the_run_reaches_no_session(
    tmp_path: Path, agent_state: list[Path]
) -> None:
    config = load_config(write_config(tmp_path / "agent", REMEMBERS, writable=agent_state))
    reviewer = CommandReviewer(prepare_command(config, DirectAgent(), tmp_path / "start"))
    (agent_state[0] / "nested" / "kept").write_text("another session of the user", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    assert reviewer.review(checkout).reason is None


def test_a_writable_path_that_is_not_there_is_refused(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path / "agent", "pass", writable=[tmp_path / "absent"]))

    with pytest.raises(FieldError, match="writable_paths"):
        prepare_command(config, DirectAgent(), tmp_path / "start")


def test_real_bubblewrap_gives_every_session_its_own_copy() -> None:
    try:
        agent = bwrap_agent([ROOT])
    except SandboxUnavailable as problem:
        if os.environ.get("HARNESS_REQUIRE_TEST_SANDBOX") == "1":
            pytest.fail(f"HARNESS_REQUIRE_TEST_SANDBOX=1, but {problem.message}")
        pytest.skip(f"real bubblewrap is unavailable: {problem.message}")
    # The sandbox replaces /tmp, so create the host state (including its FIFO) directly in /var/tmp.
    with tempfile.TemporaryDirectory(prefix="review-", dir="/var/tmp") as scratch:
        home = Path(scratch) / "home"
        home.mkdir()
        paths = _make_agent_state(home)
        listed = os.pathsep.join(map(str, paths))
        script = REMEMBERS.replace('os.environ["WRITABLE"]', repr(listed))
        config = load_config(write_config(home / "agent", script, writable=paths))
        reviewer = CommandReviewer(prepare_command(config, agent, Path(scratch) / "start"))
        plan = RunPlan(public_corpus("py-001"), 3, 7)

        record = execute_run(plan, AGENT, reviewer, ScriptedSandbox())

        assert [session.reason for session in record.sessions] == [None] * 6
        assert not (paths[0] / "marker").exists()
        assert paths[1].read_text(encoding="utf-8") == "{}"


@pytest.fixture
def holdout(tmp_path: Path) -> Path:
    """An external holdout corpus with one Python case."""
    root = tmp_path / "private-holdout"
    shutil.copytree(PUBLIC_CORPUS / "calibration" / "py-001", root / "holdout" / "py-001")
    manifest = json.loads((PUBLIC_CORPUS / "manifest.v1.json").read_text(encoding="utf-8"))
    entry = next(item for item in manifest["cases"] if item["case_id"] == "py-001")
    manifest.update(split="holdout", cases=[{**entry, "path": "holdout/py-001"}])
    (root / "manifest.v1.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


@pytest.fixture
def without_bwrap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The CLI with real processes but no bubblewrap; returns the directory of the reports."""
    toolchains = Toolchains(os.path.realpath(sys.executable), None)
    sandbox = GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))
    reports = tmp_path / "reports"

    def storage(_: Path, *parts: str) -> Path:
        return reports.joinpath(*parts)

    monkeypatch.setattr(cli, "bwrap_repro_sandbox", lambda _: sandbox)
    monkeypatch.setattr(cli, "bwrap_agent", lambda _: DirectAgent())
    monkeypatch.setattr(cli, "storage_path", storage)
    # pytest keeps tmp_path below the repository, where a real holdout is refused.
    monkeypatch.setattr(cli, "repository_roots", lambda: (ROOT / "benchmarks",))
    return reports / "reports" / "review-benchmark"


# Refuses to work when the checkout says more than it should, then calls every finding wrong.
ADJUDICATOR = """\
import json, os, pathlib, re
root = pathlib.Path(os.environ["REVIEW_CHECKOUT"])
text = "".join(path.read_text() for path in root.iterdir())
assert not re.search("faulty|baseline|model-a|holdout|network|timeout", text)
findings = json.loads((root / "FINDINGS.json").read_text())["findings"]
verdicts = [{"finding_id": item["finding_id"], "verdict": "confirmed-FP", "rationale": "wrong"}
            for item in findings]
pathlib.Path(os.environ["REVIEW_FINDINGS_PATH"]).write_text(json.dumps({"verdicts": verdicts}))
"""


def shorten_the_oracle(holdout: Path) -> None:
    """One second for a repro: the hung one must not slow the test down."""
    corpus = holdout / "holdout" / "py-001" / "case.json"
    corpus.write_text(
        corpus.read_text(encoding="utf-8").replace('"timeout_seconds": 30', '"timeout_seconds": 1'),
        encoding="utf-8",
    )
    reseal(holdout)


def test_a_blind_run_of_an_external_holdout(
    tmp_path: Path, holdout: Path, without_bwrap: Path
) -> None:
    shorten_the_oracle(holdout)
    config = write_config(tmp_path / "agent", REVIEWER)
    judge = write_config(tmp_path / "judge", ADJUDICATOR, model="model-b")

    arguments = ["--reviewer-config", str(config), "--adjudicator-config", str(judge)]
    assert cli.main(["run", *arguments, "--holdout-dir", str(holdout), "--repeats", "3"]) == 0

    (directory,) = without_bwrap.iterdir()
    record = parse_run((directory / "run.json").read_text(encoding="utf-8"))
    assert (record.split, record.repeats, len(record.sessions)) == ("holdout", 3, 6)
    assert all(session.completed for session in record.sessions)
    outcomes = {
        (session.version, item.finding.summary, version, result.outcome)
        for session in record.sessions
        for item in session.findings
        for version, result in (item.repro_results or {}).items()
    }
    assert outcomes == {
        ("faulty", "defect", "faulty", "violated"),
        ("faulty", "defect", "correct", "holds"),
        ("correct", "hangs", "faulty", "timeout"),
        ("correct", "hangs", "correct", "timeout"),
        ("correct", "calls home", "faulty", "network"),
        ("correct", "calls home", "correct", "network"),
    }
    report = parse_report((directory / "report.json").read_text(encoding="utf-8"))
    assert report["incomplete_runs"] == 0
    metrics, layers = report["metrics"], report["layers"]
    assert isinstance(metrics, dict) and isinstance(layers, dict)
    assert (metrics["recall"]["median"], metrics["recall"]["min"]) == (1.0, 1.0)
    # The hung and the unsafe repro wait for a human; the machine does not call them false.
    assert layers["repro"]["repro-timeout"] == layers["repro"]["repro-network"] == 3
    assert layers["advisory"]["confirmed-FP"] == 6
    adjudication = report["adjudication"]
    assert isinstance(adjudication, dict)
    assert (adjudication["status"], len(adjudication["open"])) == ("pending", 6)
    decisions = parse_adjudications(
        (directory / "adjudications.json").read_text(encoding="utf-8")
    )
    assert (decisions.run_id, decisions.decisions) == (record.run_id, ())


# Each answer is valid JSON with a value that no report can hold.
@pytest.mark.parametrize(
    ("summary", "usage"),
    [
        ('"\\ud800"', "null"),
        ('"s"', '{"tokens": 1, "cost_usd": 1' + "0" * 400 + "}"),
        ('"s"', '{"tokens": 1, "cost_usd": 1e308}'),
        ('"s"', '{"tokens": ' + "9" * 4300 + ', "cost_usd": 1}'),
    ],
    ids=["surrogate", "huge-integer-cost", "huge-cost", "huge-tokens"],
)
def test_an_answer_that_cannot_be_stored_costs_one_session(
    tmp_path: Path, holdout: Path, without_bwrap: Path, summary: str, usage: str
) -> None:
    finding = (
        '{"file": "pagination.py", "symbol": null, "line_start": 12, "line_end": 12, '
        f'"invariant_id": "page-count-minimal", "summary": {summary}, "repro": null}}'
    )
    answer = f'{{"findings": [{finding}], "usage": {usage}}}'
    script = f"import os; open(os.environ['REVIEW_FINDINGS_PATH'], 'w').write({answer!r})"
    config = write_config(tmp_path / "agent", script)

    assert cli.main(["run", "--reviewer-config", str(config), "--holdout-dir", str(holdout)]) == 0

    (directory,) = without_bwrap.iterdir()
    report = parse_report((directory / "report.json").read_text(encoding="utf-8"))
    assert report["incomplete_runs"] == 6
    details = report["incomplete_details"]
    assert isinstance(details, list)
    assert {item["reason"] for item in details} == {"answer-invalid"}


def test_advice_that_cannot_be_stored_is_dropped(
    tmp_path: Path, holdout: Path, without_bwrap: Path
) -> None:
    shorten_the_oracle(holdout)
    config = write_config(tmp_path / "agent", REVIEWER)
    spoiled = ADJUDICATOR.replace('"rationale": "wrong"', '"rationale": chr(0xD800)')
    judge = write_config(tmp_path / "judge", spoiled, model="model-b")

    arguments = ["--reviewer-config", str(config), "--adjudicator-config", str(judge)]
    assert cli.main(["run", *arguments, "--holdout-dir", str(holdout)]) == 0

    (directory,) = without_bwrap.iterdir()
    report = parse_report((directory / "report.json").read_text(encoding="utf-8"))
    layers = report["layers"]
    assert isinstance(layers, dict)
    assert layers["advisory"]["missing"] == 6


def test_the_adjudicator_must_use_another_model(
    tmp_path: Path, without_bwrap: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = str(write_config(tmp_path / "agent", REVIEWER))
    judge = str(write_config(tmp_path / "judge", ADJUDICATOR, model="Model-A"))

    arguments = ["--reviewer-config", config, "--adjudicator-config", judge]
    assert cli.main(["run", *arguments, "--language", "python"]) == 2
    assert "same model" in capsys.readouterr().err


@pytest.mark.parametrize("role", ["reviewer", "adjudicator"])
def test_a_covered_writable_path_is_refused_before_the_first_session(
    tmp_path: Path,
    without_bwrap: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    role: str,
) -> None:
    def started(*_: object) -> None:
        pytest.fail("a session started")

    monkeypatch.setattr(cli, "bwrap_agent", lambda hidden: BwrapAgent("bwrap", tuple(hidden)))
    monkeypatch.setattr(cli, "execute_run", started)
    covered = [ROOT / "benchmarks" / "README.md"]
    arguments = []
    for name, model in (("reviewer", "model-a"), ("adjudicator", "model-b")):
        writable = covered if name == role else []
        config = write_config(tmp_path / name, "pass", model=model, writable=writable)
        arguments += [f"--{name}-config", str(config)]

    assert cli.main(["run", *arguments, "--language", "python"]) == 2
    assert f"writable path {covered[0]}" in capsys.readouterr().err
    assert not without_bwrap.exists()


def test_real_bubblewrap_run_hides_both_corpora(
    tmp_path: Path, holdout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        bwrap_repro_sandbox(detect_toolchains())
    except SandboxUnavailable as problem:
        if os.environ.get("HARNESS_REQUIRE_TEST_SANDBOX") == "1":
            pytest.fail(f"HARNESS_REQUIRE_TEST_SANDBOX=1, but {problem.message}")
        pytest.skip(f"real bubblewrap is unavailable: {problem.message}")
    reports = tmp_path / "reports"

    def storage(_: Path, *parts: str) -> Path:
        return reports.joinpath(*parts)

    monkeypatch.setattr(cli, "storage_path", storage)
    monkeypatch.setattr(cli, "repository_roots", lambda: (ROOT / "benchmarks",))
    shorten_the_oracle(holdout)
    secret = [str(PUBLIC_CORPUS / "manifest.v1.json"), str(holdout / "manifest.v1.json")]
    look = f"import os\nassert not any(map(os.path.exists, {secret!r}))\n"
    config = write_config(tmp_path / "agent", look + REVIEWER)

    assert cli.main(["run", "--reviewer-config", str(config), "--holdout-dir", str(holdout)]) == 0

    (directory,) = (reports / "reports" / "review-benchmark").iterdir()
    report = parse_report((directory / "report.json").read_text(encoding="utf-8"))
    assert report["incomplete_details"] == []
    findings = report["findings"]
    assert isinstance(findings, dict)
    assert (findings["confirmed_tp"], findings["disputed"]) == (3, 6)


def reseal(root: Path) -> None:
    """Recompute the hash of the only case after an edit."""
    path = root / "manifest.v1.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["cases"][0]["sha256"] = case_sha256(root / "holdout" / "py-001")
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_a_run_refuses_a_defective_holdout(
    tmp_path: Path, holdout: Path, without_bwrap: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (holdout / "holdout" / "py-001" / "brief.md").write_text("Changed.\n", encoding="utf-8")
    config = write_config(tmp_path / "agent", REVIEWER)

    assert cli.main(["run", "--reviewer-config", str(config), "--holdout-dir", str(holdout)]) == 1
    assert "case-hash-mismatch" in capsys.readouterr().out
    assert not without_bwrap.exists()


def unavailable(_: object) -> None:
    raise SandboxUnavailable("no bubblewrap", remedy="install it")


def no_sdk() -> Toolchains:
    return Toolchains(sys.executable, None)


@pytest.mark.parametrize(
    ("name", "replacement", "arguments", "message"),
    [
        ("bwrap_agent", unavailable, ["--language", "python"], "sandbox-unavailable"),
        ("bwrap_repro_sandbox", unavailable, ["--language", "python"], "sandbox-unavailable"),
        ("detect_toolchains", no_sdk, [], "dotnet-sdk-missing"),
    ],
)
def test_a_run_never_starts_without_its_environment(
    tmp_path: Path,
    without_bwrap: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    replacement: Callable[[object], object] | Callable[[], object],
    arguments: list[str],
    message: str,
) -> None:
    monkeypatch.setattr(cli, name, replacement)
    config = write_config(tmp_path / "agent", REVIEWER)

    assert cli.main(["run", "--reviewer-config", str(config), *arguments]) == 3
    assert message in capsys.readouterr().out
    assert not without_bwrap.exists()
