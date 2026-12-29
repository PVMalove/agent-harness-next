"""Isolation of the Review benchmark (ADR 0055, issue #1632): the repro guard, the bubblewrap
command lines and the independence from Release Gate and Publisher.

The guard runs as a real process without bubblewrap, so a hang and a network attempt are proven on
every Linux host. The tests that need real bubblewrap skip with the reason, or fail when
`HARNESS_REQUIRE_TEST_SANDBOX=1` (the Linux jobs of CI).
"""

from __future__ import annotations

import ast
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from benchmarks.review_benchmark.corpus import Case, load_corpus
from benchmarks.review_benchmark.programs import (
    Direct,
    ProgramRunner,
    Toolchains,
    detect_toolchains,
)
from benchmarks.review_benchmark.sandbox import (
    INNER_CHECKOUT,
    AgentMounts,
    BwrapAgent,
    GuardedReproSandbox,
    SandboxUnavailable,
    agent_argv,
    bwrap_agent,
    bwrap_repro_sandbox,
    repro_argv,
)
from harness.gate_runner import stage_evidence
from harness.package_snapshot import CAPABILITIES_FILE, package_files
from scripts.build_release import ARCHIVE_ROOTS

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="the repro sandbox exists only on Linux"
)

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_CORPUS = ROOT / "benchmarks" / "review-corpus"

GOOD_REPRO = """\
from invariant import violated
from pagination import page_count

if page_count(20, 10) != 2:
    violated("page-count-minimal", "20 items need 2 pages")
"""


def public_case(case_id: str) -> Case:
    corpus, _ = load_corpus(PUBLIC_CORPUS)
    assert corpus is not None
    return next(case for case in corpus.cases if case.case_id == case_id)


def short_timeout(case: Case) -> Case:
    return replace(case, timeout_seconds=1)


@pytest.fixture
def guarded() -> GuardedReproSandbox:
    """The guard as a real process, without bubblewrap around it."""
    toolchains = Toolchains(python=os.path.realpath(sys.executable), dotnet=None)
    return GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))


def test_a_repro_separates_the_two_versions(guarded: GuardedReproSandbox) -> None:
    case = public_case("py-001")

    faulty = guarded.run(case, "faulty", GOOD_REPRO)
    correct = guarded.run(case, "correct", GOOD_REPRO)

    assert (faulty.outcome, faulty.invariant_id) == ("violated", "page-count-minimal")
    assert correct.outcome == "holds"


@pytest.mark.parametrize(
    "source",
    [
        "import socket\nsocket.socket(socket.AF_INET, socket.SOCK_STREAM)\n",
        "import socket\nsocket.socket(socket.AF_INET6, socket.SOCK_DGRAM)\n",
        "import socket\ntry:\n    socket.create_connection(('127.0.0.1', 9), 1)\n"
        "except BaseException:\n    pass\n",
        "import urllib.request\nurllib.request.urlopen('http://127.0.0.1:9/', timeout=1)\n",
    ],
)
def test_a_network_attempt_kills_the_repro(guarded: GuardedReproSandbox, source: str) -> None:
    assert guarded.run(public_case("py-001"), "faulty", source).outcome == "network"


# The first process of each program ends with code 0 or 10, whatever happens to its descendants.
CHILD_ATTEMPTS = {
    "ignored-exit-code": "import subprocess, sys\n"
    "subprocess.run([sys.executable, '-c', 'import socket; socket.socket()'])\n",
    "fork": "import os, socket\nif os.fork() == 0:\n    socket.socket(socket.AF_INET6)\nos.wait()\n",
    "grandchild": "import subprocess, sys\n"
    "inner = \"import socket; socket.socket()\"\n"
    "outer = f\"import subprocess, sys; subprocess.run([sys.executable, '-c', {inner!r}])\"\n"
    "subprocess.run([sys.executable, '-c', outer], start_new_session=True)\n",
    "violated-anyway": "import subprocess, sys\nfrom invariant import violated\n"
    "subprocess.run([sys.executable, '-c', 'import socket; socket.socket()'])\n"
    "violated('page-count-minimal', 'claimed')\n",
    # The call ends while the guard is stopped, so nothing waits for the guard when it goes on.
    "killed-behind-a-stopped-guard": "import os, signal, socket, time\n"
    "os.kill(os.getppid(), signal.SIGSTOP)\n"
    "child = os.fork()\nif child == 0:\n    socket.socket()\n"
    "time.sleep(0.3)\nos.kill(child, signal.SIGKILL)\nos.wait()\n"
    "os.kill(os.getppid(), signal.SIGCONT)\n",
    "interrupted-behind-a-stopped-guard": "import os, signal, socket\n"
    "def give_up(*_):\n    raise TimeoutError\n"
    "signal.signal(signal.SIGALRM, give_up)\n"
    "os.kill(os.getppid(), signal.SIGSTOP)\nsignal.setitimer(signal.ITIMER_REAL, 0.3)\n"
    "try:\n    socket.socket()\nexcept TimeoutError:\n    pass\n"
    "os.kill(os.getppid(), signal.SIGCONT)\n",
}


@pytest.mark.parametrize("source", CHILD_ATTEMPTS.values(), ids=CHILD_ATTEMPTS.keys())
def test_a_network_attempt_of_a_descendant_is_not_hidden(
    guarded: GuardedReproSandbox, source: str
) -> None:
    assert guarded.run(public_case("py-001"), "faulty", source).outcome == "network"


@pytest.mark.parametrize(
    ("source", "outcome"),
    [
        ("import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n", "error"),
        ("import os, signal\nos.kill(os.getppid(), signal.SIGKILL)\n", "error"),
        ("import os, signal\nos.kill(os.getpid(), signal.SIGXCPU)\n", "timeout"),
    ],
    ids=["program", "guard", "cpu"],
)
def test_the_guard_passes_on_how_the_program_ended(
    guarded: GuardedReproSandbox, source: str, outcome: str
) -> None:
    assert guarded.run(public_case("py-001"), "faulty", source).outcome == outcome


@pytest.mark.parametrize(
    "source", ["import time\ntime.sleep(60)\n", "while True:\n    pass\n"]
)
def test_a_hung_repro_is_stopped(guarded: GuardedReproSandbox, source: str) -> None:
    assert guarded.run(short_timeout(public_case("py-001")), "faulty", source).outcome == "timeout"


@pytest.mark.parametrize(
    "source",
    [
        "import absent_module\n",
        "def broken(\n",
        "raise SystemExit(10)\n",
        "open('/dev/full', 'w').write('x' * 100000)\n",
    ],
)
def test_any_other_end_is_an_error(guarded: GuardedReproSandbox, source: str) -> None:
    assert guarded.run(public_case("py-001"), "faulty", source).outcome == "error"


# Every program stops by itself at 512 MiB: a missing limit fails the test, not the host.
@pytest.mark.parametrize(
    "source",
    [
        "import time\nkept = [b'x' * 2**20 for _ in range(512)]\ntime.sleep(5)\n",
        "import mmap, time\nshared = mmap.mmap(-1, 2**29)\n"
        "for _ in range(512):\n    shared.write(b'x' * 2**20)\ntime.sleep(5)\n",
        "import os, time\nfor _ in range(8):\n    if os.fork() == 0:\n"
        "        kept = b'x' * 2**26\n        time.sleep(5)\n        os._exit(0)\ntime.sleep(5)\n",
        "import os, time\nfor index in range(16):\n"
        "    os.write(os.memfd_create(str(index)), b'x' * 2**25)\ntime.sleep(5)\n",
    ],
    ids=["private", "shared", "children", "unmapped-files"],
)
def test_a_repro_that_takes_too_much_memory_is_stopped(
    guarded: GuardedReproSandbox, source: str
) -> None:
    limited = GuardedReproSandbox(replace(guarded.runner, memory_bytes=2**27))

    result = limited.run(public_case("py-001"), "faulty", source)

    assert result.outcome == "error"
    assert "more than 134217728 bytes of memory" in result.output


def test_local_sockets_and_children_still_work(guarded: GuardedReproSandbox) -> None:
    source = (
        "import socket, subprocess, sys\n"
        "socket.socketpair()\n"
        "subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
    )

    assert guarded.run(public_case("py-001"), "correct", source).outcome == "holds"


def test_the_guard_refuses_an_unknown_architecture(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Imported here: the module needs `resource`, which Windows does not have.
    from benchmarks.review_benchmark.support import guard

    monkeypatch.setattr("resource.setrlimit", lambda *_: None)
    monkeypatch.setattr("platform.machine", lambda: "riscv64")

    assert guard.main(["1", "/bin/true"]) == guard.EXIT_GUARD_FAILED
    assert "riscv64" in capsys.readouterr().err


def test_the_repro_sandbox_shows_only_the_system_and_the_work_directory(tmp_path: Path) -> None:
    argv = repro_argv("bwrap", tmp_path, [Path("/opt/python")], 7)

    sources = [
        argv[index + 1] for index, word in enumerate(argv) if word in ("--bind", "--ro-bind")
    ]
    assert set(sources) - {"/bin", "/sbin", "/lib", "/lib64"} == {
        "/usr", "/opt/python", str(tmp_path)
    }
    assert {"--unshare-all", "--die-with-parent", "--new-session"} <= set(argv)
    assert "--share-net" not in argv
    assert argv[argv.index("--cap-drop") + 1] == "ALL"


def mounts(tmp_path: Path) -> AgentMounts:
    for name in ("checkout", "output", "instructions"):
        (tmp_path / name).mkdir()
    return AgentMounts(tmp_path / "checkout", tmp_path / "output", tmp_path / "instructions")


def test_the_reviewer_sandbox_hides_the_corpus_after_every_writable_bind(tmp_path: Path) -> None:
    home, copy = Path.home(), tmp_path / "copy"
    argv = agent_argv("bwrap", mounts(tmp_path), [(copy, home)], [ROOT, PUBLIC_CORPUS], 7)

    hidden = argv.index(str(ROOT))
    assert argv[hidden - 1] == "--tmpfs"
    # The session writes to its own copy, which it sees at the path of the original.
    assert argv.index(str(home)) < hidden
    bound = argv.index(str(copy))
    assert argv[bound - 1 : bound + 2] == ["--bind", str(copy), str(home)]
    # The corpus lies below an already hidden root: a mount point there would only show its name.
    assert str(PUBLIC_CORPUS) not in argv
    checkout = argv.index(str(tmp_path / "checkout"))
    assert argv[checkout - 1 : checkout + 2] == [
        "--bind", str(tmp_path / "checkout"), INNER_CHECKOUT
    ]
    assert argv.index("/run") < checkout


@pytest.mark.parametrize("path", ["/tmp/cache", "/run/user/1/cache", str(ROOT / "cache")])
def test_a_writable_path_that_the_sandbox_covers_is_refused(path: str) -> None:
    agent = BwrapAgent("bwrap", (ROOT,))

    with pytest.raises(SandboxUnavailable, match="writable path"):
        agent.check([Path(path)])


def real_bwrap_or_skip(problem: SandboxUnavailable) -> None:
    if os.environ.get("HARNESS_REQUIRE_TEST_SANDBOX") == "1":
        pytest.fail(f"HARNESS_REQUIRE_TEST_SANDBOX=1, but {problem.message}")
    pytest.skip(f"real bubblewrap is unavailable: {problem.message}")


def test_real_bubblewrap_repro_has_no_host_files_and_no_network() -> None:
    try:
        sandbox = bwrap_repro_sandbox(detect_toolchains())
    except SandboxUnavailable as problem:
        real_bwrap_or_skip(problem)
        return
    case = public_case("py-001")
    look = (
        "import os\n"
        f"paths = {[str(ROOT / 'pyproject.toml'), str(PUBLIC_CORPUS), '/etc/passwd']!r}\n"
        "raise SystemExit(1 if any(map(os.path.exists, paths)) else 0)\n"
    )

    assert sandbox.run(case, "faulty", GOOD_REPRO).outcome == "violated"
    assert sandbox.run(case, "correct", GOOD_REPRO).outcome == "holds"
    assert sandbox.run(case, "faulty", look).outcome == "holds"
    network = "import socket\nsocket.create_connection(('1.1.1.1', 53), 2)\n"
    assert sandbox.run(case, "faulty", network).outcome == "network"
    for attempt in CHILD_ATTEMPTS.values():
        assert sandbox.run(case, "faulty", attempt).outcome == "network"
    hang = "import time\ntime.sleep(60)\n"
    assert sandbox.run(short_timeout(case), "faulty", hang).outcome == "timeout"
    limited = GuardedReproSandbox(replace(sandbox.runner, memory_bytes=2**27))
    greedy = "import time\nkept = [b'x' * 2**20 for _ in range(512)]\ntime.sleep(5)\n"
    stopped = limited.run(case, "faulty", greedy)
    assert (stopped.outcome, "bytes of memory" in stopped.output) == ("error", True)


def test_real_bubblewrap_repro_runs_csharp() -> None:
    toolchains = detect_toolchains()
    if toolchains.dotnet is None:
        pytest.skip("dotnet-sdk-missing: a C# repro needs a real .NET SDK")
    try:
        sandbox = bwrap_repro_sandbox(toolchains)
    except SandboxUnavailable as problem:
        real_bwrap_or_skip(problem)
        return
    case = public_case("cs-002")
    source = case.oracle.read_text(encoding="utf-8")

    assert sandbox.run(case, "faulty", source).outcome == "violated"
    assert sandbox.run(case, "correct", source).outcome == "holds"
    network = (
        "using System.Net.Sockets;\n"
        "new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp).Dispose();\n"
    )
    assert sandbox.run(case, "faulty", network).outcome == "network"


@pytest.fixture
def csharp_guarded() -> GuardedReproSandbox:
    """The guard as a real process for C#, without bubblewrap around it."""
    toolchains = detect_toolchains()
    if toolchains.dotnet is None:
        pytest.skip("dotnet-sdk-missing: C# isolation tests need a real .NET SDK")
    return GuardedReproSandbox(ProgramRunner(toolchains, Direct(), guarded=True))


def test_csharp_child_network_attempt_is_not_hidden(csharp_guarded: GuardedReproSandbox) -> None:
    source = """\
using System;
using System.Diagnostics;
using System.Net.Sockets;
using System.Reflection;

if (args.Length > 0 && args[0] == "child")
{
    new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp).Dispose();
    return;
}

var info = new ProcessStartInfo(Environment.ProcessPath!);
info.ArgumentList.Add(Assembly.GetExecutingAssembly().Location);
info.ArgumentList.Add("child");
using var child = Process.Start(info)!;
child.WaitForExit();
"""

    assert csharp_guarded.run(public_case("cs-002"), "faulty", source).outcome == "network"


@pytest.mark.parametrize(
    "source",
    ["System.Threading.Thread.Sleep(60_000);\n", "while (true) { }\n"],
    ids=["sleep", "infinite-loop"],
)
def test_csharp_hung_repro_is_stopped(csharp_guarded: GuardedReproSandbox, source: str) -> None:
    case = replace(public_case("cs-002"), timeout_seconds=2)

    assert csharp_guarded.run(case, "faulty", source).outcome == "timeout"


def test_csharp_repro_that_takes_too_much_memory_is_stopped(
    csharp_guarded: GuardedReproSandbox,
) -> None:
    source = """\
var kept = new System.Collections.Generic.List<byte[]>();
for (var i = 0; i < 512; i++)
{
    var block = new byte[1024 * 1024];
    System.Array.Fill<byte>(block, 1);
    kept.Add(block);
}
System.Threading.Thread.Sleep(5000);
"""
    limited = GuardedReproSandbox(replace(csharp_guarded.runner, memory_bytes=2**27))

    result = limited.run(public_case("cs-002"), "faulty", source)

    assert result.outcome == "error"
    assert "more than 134217728 bytes of memory" in result.output


def test_csharp_post_build_working_directory_has_no_candidate_sources_or_pdb(
    csharp_guarded: GuardedReproSandbox,
) -> None:
    source = """\
using System;
using System.IO;

var work = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, ".."));
if (!File.Exists(Path.Combine(work, "Case.csproj")))
{
    Console.Error.WriteLine($"unexpected work directory: {work}");
    Environment.Exit(1);
}
foreach (var path in Directory.EnumerateFiles(work, "*", SearchOption.AllDirectories))
{
    var name = Path.GetFileName(path);
    var isCandidate = name.EndsWith(".cs", StringComparison.OrdinalIgnoreCase)
        && !string.Equals(name, "Repro.cs", StringComparison.OrdinalIgnoreCase)
        && !string.Equals(name, "Invariant.cs", StringComparison.OrdinalIgnoreCase);
    if (isCandidate || name.EndsWith(".pdb", StringComparison.OrdinalIgnoreCase))
    {
        Console.Error.WriteLine($"found forbidden file: {path}");
        Environment.Exit(1);
    }
}
"""

    assert csharp_guarded.run(public_case("cs-002"), "faulty", source).outcome == "holds"


def test_real_bubblewrap_hides_the_repository_from_the_reviewer(tmp_path: Path) -> None:
    try:
        # The factory proves by a probe that every hidden root is empty inside the sandbox.
        assert bwrap_agent([ROOT, PUBLIC_CORPUS]) is not None
    except SandboxUnavailable as problem:
        real_bwrap_or_skip(problem)


def test_the_stage_evidence_parser_refuses_a_benchmark_report() -> None:
    report = json.dumps({"schema": "review-benchmark-report.v1", "run_id": "run-1"})

    with pytest.raises(stage_evidence.StageEvidenceError):
        stage_evidence.parse(report)


def test_the_gates_and_the_publisher_do_not_know_the_benchmark() -> None:
    sources = [
        *(ROOT / "harness" / "orchestration").rglob("*.py"),
        *(ROOT / "harness" / "gate_runner").rglob("*.py"),
        *(ROOT / "native" / "harness-runtime" / "crates").rglob("*.rs"),
    ]

    assert len(sources) > 100
    assert [
        path.name
        for path in sources
        if "review-benchmark" in (text := path.read_text(encoding="utf-8"))
        or "review_benchmark" in text
    ] == []


def test_the_benchmark_imports_only_the_shared_harness_modules() -> None:
    imported = set()
    for path in (ROOT / "benchmarks" / "review_benchmark").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}

    assert {name for name in imported if name.split(".")[0] not in sys.stdlib_module_names} == {
        "harness.errors",
        "harness.storage",
        "harness.health.isolated_runner",
    }


def test_the_corpus_is_never_delivered_to_a_target_project() -> None:
    assert not any(root.startswith("benchmarks") for root in ARCHIVE_ROOTS)
    for capability in json.loads(CAPABILITIES_FILE.read_text(encoding="utf-8")):
        delivered = package_files([capability])
        assert not [name for name in delivered if "review-corpus" in name or "benchmark" in name]
