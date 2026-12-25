"""Automated architectural acyclicity and layer-boundary checks for harness/orchestration/."""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

from harness.orchestration.workflow.models import (
    ContextPackageSummaryView,
    DispatchHistoryEntry,
    PlanCheckRow,
    ReportSubmissionSummary,
    RiskAssessmentSummary,
)
from harness.orchestration.workflow.toolchain_heuristics import (
    QA_ENVIRONMENT_REMEDY,
    is_pytest_usage_error_row,
    qa_environment_remedy,
)

ORCHESTRATION_ROOT = Path(__file__).resolve().parents[2] / "harness" / "orchestration"


def _module_map(root: Path) -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root.parent).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules["harness." + ".".join(parts)] = path
    return modules


def _is_type_checking_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _collect_import_nodes(tree: ast.Module, *, include_lazy: bool) -> list[ast.AST]:
    if not include_lazy:
        result: list[ast.AST] = []
        for stmt in tree.body:
            if isinstance(stmt, ast.If) and _is_type_checking_guard(stmt):
                continue
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                result.append(stmt)
        return result

    found: list[ast.AST] = []

    def _walk(node: ast.AST) -> None:
        if isinstance(node, ast.If) and _is_type_checking_guard(node):
            for stmt in node.orelse:
                _walk(stmt)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.append(node)
        for child in ast.iter_child_nodes(node):
            _walk(child)

    _walk(tree)
    return found


def _build_import_graph(
    modules: dict[str, Path], *, include_lazy: bool
) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for mod, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in _collect_import_nodes(tree, include_lazy=include_lazy):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in modules and alias.name != mod:
                        graph[mod].add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    pkg = (
                        mod.split(".")[:-1]
                        if path.name != "__init__.py"
                        else mod.split(".")
                    )
                    base = ".".join(pkg[: len(pkg) - node.level + 1])
                    if node.module:
                        base = f"{base}.{node.module}" if base else node.module
                else:
                    base = node.module or ""
                if base in modules and base != mod:
                    graph[mod].add(base)
                for alias in node.names:
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    if candidate in modules and candidate != mod:
                        graph[mod].add(candidate)
    return graph


def _find_sccs(nodes: set[str], graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: list[list[str]] = []

    def strongconnect(vertex: str) -> None:
        nonlocal index
        indices[vertex] = lowlink[vertex] = index
        index += 1
        stack.append(vertex)
        on_stack.add(vertex)
        for neighbor in sorted(graph.get(vertex, ())):
            if neighbor not in nodes:
                continue
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[vertex] = min(lowlink[vertex], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[vertex] = min(lowlink[vertex], indices[neighbor])
        if lowlink[vertex] == indices[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            if len(component) > 1:
                cycles.append(sorted(component))

    for vertex in sorted(nodes):
        if vertex not in indices:
            strongconnect(vertex)
    return cycles


def test_orchestration_has_zero_top_level_import_cycles() -> None:
    """No top-level import cycle may exist anywhere under harness/orchestration/."""
    modules = _module_map(ORCHESTRATION_ROOT)
    graph = _build_import_graph(modules, include_lazy=False)
    sccs = _find_sccs(set(modules), graph)
    assert sccs == [], f"Top-level import cycles found: {sccs}"


def test_core_ledger_recovery_status_and_workflow_leaves_are_fully_acyclic() -> None:
    """Core, ledger, recovery_status, and workflow leaf modules have zero cycles even with lazy imports."""
    modules = _module_map(ORCHESTRATION_ROOT)
    graph = _build_import_graph(modules, include_lazy=True)

    for layer_prefix in (
        "harness.orchestration.core.",
        "harness.orchestration.ledger.",
        "harness.orchestration.recovery_status.",
    ):
        layer_nodes = {m for m in modules if m.startswith(layer_prefix)}
        assert _find_sccs(layer_nodes, graph) == [], f"Cycle in {layer_prefix}"

    workflow_leaves = {
        f"harness.orchestration.workflow.{name}"
        for name in (
            "models",
            "toolchain_heuristics",
            "integration_pairs",
            "approval",
            "commit_plan",
            "failure_domains",
            "failure_classifier",
            "rebase",
            "rebaser",
            "carried_items",
        )
    }
    assert _find_sccs(workflow_leaves, graph) == []
    # Core layer must never import ledger or workflow at top level.
    top_graph = _build_import_graph(modules, include_lazy=False)
    for mod in sorted(
        m for m in modules if m.startswith("harness.orchestration.core.")
    ):
        illegal = [
            target
            for target in top_graph.get(mod, ())
            if target.startswith(
                ("harness.orchestration.ledger.", "harness.orchestration.workflow.")
            )
        ]
        assert illegal == [], f"{mod} illegally imports higher layer(s): {illegal}"


def test_toolchain_heuristics_and_workflow_models_round_trip() -> None:
    assert is_pytest_usage_error_row(
        {"kind": "pytest", "result": "fail", "evidence": "pytest exited with code 4"}
    )
    assert not is_pytest_usage_error_row(
        {"kind": "pytest", "result": "fail", "evidence": "pytest exited with code 1"}
    )
    assert "cargo" in qa_environment_remedy("missing-linker")
    assert qa_environment_remedy("unknown-cat") == QA_ENVIRONMENT_REMEDY

    row = PlanCheckRow.from_dict(
        {
            "stage_id": "s1",
            "kind": "pytest",
            "command": "pytest",
            "result": "fail",
            "evidence": "exit 4",
        }
    )
    assert row.to_dict()["result"] == "fail"
    assert set(row.to_evidence_dict()) == {"stage_id", "kind", "command", "evidence"}

    pkg_summary = ContextPackageSummaryView.from_package(
        {
            "context_package_id": "context-package-1",
            "role": "developer",
            "base_commit": "a" * 40,
            "candidate_commit": "b" * 40,
            "estimated_tokens": 120,
            "starting_files": [{"path": "app.py"}],
            "related_tests": ["tests/test_app.py"],
        }
    )
    assert pkg_summary.to_dict()["starting_files"] == ["app.py"]

    risk = RiskAssessmentSummary.from_dict(
        {
            "risk_assessment_id": "risk-1",
            "batch_id": "batch-1",
            "base_commit": "a" * 40,
            "candidate_commit": "b" * 40,
            "risk_level": "medium",
            "review_scope": ["app.py"],
            "triggers": ["auth"],
        }
    )
    assert risk.to_dict()["review_scope"] == ["app.py"]

    entry = DispatchHistoryEntry.from_dict(
        {
            "dispatch_id": "dispatch-1",
            "role": "developer",
            "purpose": "work",
            "state": "reported",
            "outcome": "completed",
        }
    )
    assert entry.outcome == "completed"

    submission = ReportSubmissionSummary(
        batch_id="batch-1",
        dispatch_id="dispatch-1",
        role="developer",
        outcome="completed",
        report_path="reports/dispatch-1.json",
        report_sha256="c" * 64,
        warnings=("scope-warn",),
    )
    assert submission.to_dict()["warnings"] == ["scope-warn"]
