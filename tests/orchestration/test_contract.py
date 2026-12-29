#!/usr/bin/env python3
"""Characterisation tests pinning the portable orchestration contract (issue #223)."""

from __future__ import annotations

import ast
import json
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from harness.errors import HarnessError
from harness.orchestration import contract
from harness.orchestration.core import config, constants
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.extensions import EXTENSION_KINDS


ROOT = Path(__file__).resolve().parents[2]


class HarnessEnvironmentContractTests(unittest.TestCase):
    def test_dev_manifest_and_execution_paths_share_the_harness_environment(
        self,
    ) -> None:
        # uv is the only installer: dev tools live in the `dev` dependency group (`uv add --dev`),
        # uv.lock pins their graph, and there is no pip requirements file or extra to drift.
        self.assertFalse((ROOT / "requirements-dev.txt").exists())
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertNotIn("optional-dependencies", project["project"])
        self.assertIs(project["tool"]["uv"]["package"], False)
        requirements = set(project["dependency-groups"]["dev"])
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        harness_package = next(
            package
            for package in lock["package"]
            if package["name"] == "claude-agent-harness"
        )
        locked_requirements = {
            f"{item['name']}{item['specifier']}"
            + (f"; {item['marker']}" if "marker" in item else "")
            for item in harness_package["metadata"]["requires-dev"]["dev"]
        }
        self.assertEqual(requirements, locked_requirements)

        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("HARNESS_VENV := .harness/.venv", makefile)
        self.assertIn("export UV_PROJECT_ENVIRONMENT := $(HARNESS_VENV)", makefile)
        # The stamp rule syncs through scripts/sync_dev_venv.py, which never re-syncs a venv
        # linked from the main checkout (#1188).
        self.assertIn(
            "\t$(PYTHON_BOOTSTRAP) scripts/sync_dev_venv.py $(HARNESS_VENV) $(PYTHON_BOOTSTRAP)",
            makefile,
        )
        self.assertIn(
            '["uv", "sync", "--locked", "--python", python]',
            (ROOT / "scripts/sync_dev_venv.py").read_text(encoding="utf-8"),
        )
        self.assertIn("$(HARNESS_PYTHON) -c", makefile)
        self.assertNotIn("\n\tpython -c", makefile)
        self.assertNotRegex(makefile, r"(?<!uv )\bpip install|-m pip\b")

        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        self.assertNotRegex(workflow, r"(?<!uv )\bpip install|-m pip\b")
        self.assertNotIn("run: python scripts/verify.py", workflow)
        self.assertEqual(workflow.count("uses: astral-sh/setup-uv@"), 11)
        # Each bootstrap runs in a folded group of the log.
        self.assertEqual(
            workflow.count(
                'echo "::group::make bootstrap"\n          make bootstrap\n'
            ),
            10,
        )
        self.assertEqual(workflow.count("make verify"), 2)

    @staticmethod
    def _jobs() -> tuple[str, dict[str, str]]:
        """The workflow text and the text of each of its jobs, by job name."""
        workflow = (ROOT / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        jobs = workflow.split("\njobs:\n", 1)[1]
        blocks = {
            block.strip().split(":", 1)[0]: block
            for block in re.split(r"\n(?=  [a-z][a-z0-9-]*:\n)", jobs)
        }
        return workflow, blocks

    def test_only_the_docker_smoke_job_selects_the_smoke_and_it_requires_the_engine(
        self,
    ) -> None:
        workflow, blocks = self._jobs()
        smoke = blocks["docker-smoke"]

        # pyproject.toml deselects the marker everywhere else; this job alone selects it.
        self.assertEqual(workflow.count("-m docker_smoke"), 1)
        self.assertIn("-m docker_smoke", smoke)
        self.assertIn("tests/orchestration/test_docker_smoke.py", smoke)
        self.assertIn('HARNESS_REQUIRE_DOCKER_SMOKE: "1"', smoke)
        self.assertIn('HARNESS_REQUIRE_RUNTIME: "1"', smoke)
        # The smoke runs the one debug build of the `runtime-build` job.
        self.assertIn("needs: [lint, runtime-build]", smoke)
        self.assertIn("name: harness-runtime-linux-debug", smoke)
        for dockerfile in ("Dockerfile.sandbox", "Dockerfile.proxy"):
            self.assertIn(f"-f harness/container/{dockerfile}", smoke)
        for tag in ("harness-worker:smoke", "harness-proxy:smoke"):
            self.assertIn(f"-t {tag}", smoke)
        self.assertIn("name: junit-docker-smoke", smoke)
        self.assertIn("docker-smoke", blocks["dashboard"].split("runs-on:", 1)[0])

    def test_console_ci_runs_playwright_without_comparing_screenshots(self) -> None:
        _, blocks = self._jobs()
        job = blocks["console-spa"]
        self.assertIn("npm run typecheck", job)
        self.assertIn("npm run build", job)
        self.assertIn("run: npm test", job)
        self.assertIn("npx playwright install --with-deps chromium", job)
        self.assertIn("run: npm run test:e2e", job)
        self.assertNotIn("__screenshots__", job)
        self.assertNotIn("update-snapshots", job)
        web = ROOT / "tests/web"
        self.assertFalse((web / "__screenshots__").exists())
        for spec in sorted(web.glob("*.spec.ts")):
            self.assertNotIn(
                "toHaveScreenshot", spec.read_text(encoding="utf-8"), spec.name
            )
        config = (web / "playwright.config.ts").read_text(encoding="utf-8")
        self.assertNotIn("toHaveScreenshot", config)
        self.assertNotIn("snapshotPathTemplate", config)

    def test_the_podman_smoke_runs_only_on_the_self_hosted_runner_outside_pull_requests(
        self,
    ) -> None:
        workflows = ROOT / ".github/workflows"
        smoke = (workflows / "podman-smoke.yml").read_text(encoding="utf-8")

        # The repository is public: no pull request event may reach the owner's machine.
        self.assertIn("workflow_dispatch:", smoke)
        self.assertIn("push:", smoke)
        self.assertNotIn("pull_request", smoke)
        self.assertIn(
            "runs-on: [self-hosted, linux, x64, fedora-selinux-podman]", smoke
        )
        self.assertIn("permissions:\n  contents: read", smoke)
        self.assertIn("cancel-in-progress: false", smoke)
        # pyproject.toml deselects the marker everywhere else; this workflow alone selects it.
        selections = {
            path.name: path.read_text(encoding="utf-8").count("-m podman_smoke")
            for path in workflows.glob("*.yml")
        }
        self.assertEqual(
            {name: count for name, count in selections.items() if count},
            {"podman-smoke.yml": 1},
        )
        self.assertIn("tests/orchestration/test_podman_smoke.py", smoke)
        self.assertIn('HARNESS_REQUIRE_PODMAN_SMOKE: "1"', smoke)
        self.assertIn('HARNESS_REQUIRE_RUNTIME: "1"', smoke)
        self.assertIn("cargo build --locked", smoke)
        for dockerfile in ("Dockerfile.sandbox", "Dockerfile.proxy"):
            self.assertIn(f"podman build -f harness/container/{dockerfile}", smoke)
        for tag in ("harness-worker:smoke", "harness-proxy:smoke"):
            self.assertIn(f"-t {tag}", smoke)
        self.assertIn("name: junit-podman-smoke", smoke)
        self.assertNotIn("docker build", smoke)

    def test_only_the_fault_injection_job_selects_the_suite_and_it_requires_the_runtime(
        self,
    ) -> None:
        workflow, blocks = self._jobs()
        job = blocks["fault-injection"]

        # Every default run keeps the marked tests; this job alone runs only them.
        self.assertEqual(workflow.count("-m fault_injection"), 1)
        self.assertIn("-m fault_injection", job)
        self.assertIn("tests/orchestration\n", job)
        self.assertIn('HARNESS_REQUIRE_RUNTIME: "1"', job)
        self.assertIn('HARNESS_REQUIRE_FAULT_INJECTION: "1"', job)
        # The test hooks of the runtime exist only in a debug build: `runtime-build` builds it.
        self.assertIn("needs: [lint, runtime-build]", job)
        self.assertIn("name: harness-runtime-linux-debug", job)
        self.assertIn(
            "run: cargo build --locked --bin harness-runtime\n", blocks["runtime-build"]
        )
        self.assertNotIn("--release", blocks["runtime-build"])
        self.assertIn("native/harness-runtime/target/debug/harness-runtime", job)
        self.assertNotIn("--release", job)
        self.assertIn(
            "--junitxml=.harness/.sandboxes/logs/junit-fault-injection.xml", job
        )
        self.assertIn("name: junit-fault-injection", job)
        self.assertIn("fault-injection", blocks["dashboard"].split("runs-on:", 1)[0])
        # A failing scenario fails the job: nothing reruns, reorders or tolerates it.
        for masking in (
            "continue-on-error",
            "--reruns",
            "--lf",
            "--last-failed",
            "--failed-first",
            "--fail-fast",
            "make verify",
        ):
            self.assertNotIn(masking, job)


class ContractErrorInvariantTests(unittest.TestCase):
    def test_contract_error_is_a_harness_error(self) -> None:
        self.assertTrue(issubclass(contract.ContractError, HarnessError))

    def test_every_raise_site_passes_a_non_empty_remedy(self) -> None:
        tree = ast.parse(Path(contract.__file__).read_text(encoding="utf-8"))
        sites = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Raise)
            and isinstance(node.exc, ast.Call)
            and isinstance(node.exc.func, ast.Name)
            and node.exc.func.id == "ContractError"
        ]
        self.assertEqual(len(sites), 54)
        for site in sites:
            assert isinstance(site.exc, ast.Call)
            remedies = [
                keyword.value
                for keyword in site.exc.keywords
                if keyword.arg == "remedy"
            ]
            self.assertEqual(len(remedies), 1, f"line {site.lineno} has no remedy")
            value = remedies[0]
            if isinstance(value, ast.Constant):
                self.assertTrue(
                    isinstance(value.value, str) and value.value.strip(),
                    f"line {site.lineno}",
                )


class RejectSensitiveTests(unittest.TestCase):
    def test_accepts_nested_plain_data(self) -> None:
        contract.reject_sensitive({"a": [{"b": 1}, "x"], "input_tokens": 5}, "config")

    def test_rejects_non_string_key(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.reject_sensitive({1: "x"}, "config")
        self.assertEqual(ctx.exception.message, "config contains a non-string key")
        self.assertEqual(ctx.exception.remedy, "use only string keys in config")

    def test_rejects_secret_shaped_key_with_nested_location(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.reject_sensitive({"outer": {"password": "x"}}, "config")
        self.assertEqual(
            ctx.exception.message,
            "config.outer contains secret-shaped field 'password'",
        )
        self.assertIn("remove the secret-shaped field 'password'", ctx.exception.remedy)

    def test_rejects_secret_key_inside_list_with_index_location(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.reject_sensitive({"items": [{}, {"api_key": "x"}]}, "config")
        self.assertEqual(
            ctx.exception.message,
            "config.items[1] contains secret-shaped field 'api_key'",
        )


class LoadRoleManifestTests(unittest.TestCase):
    def _load(self, text: str | None) -> Path:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        path = directory / "role.md"
        if text is not None:
            path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def test_parses_scalar_and_list_keys(self) -> None:
        path = self._load(
            "---\nname: developer\nmode: write\nrequired_capabilities:\n  - a\n  - b\n---\nbody\n"
        )
        self.assertEqual(
            contract.load_role_manifest(path),
            {"name": "developer", "mode": "write", "required_capabilities": ["a", "b"]},
        )

    def test_unreadable_manifest(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.load_role_manifest(self._load(None))
        self.assertEqual(
            ctx.exception.message, "role manifest 'role.md' cannot be read"
        )
        self.assertIn("fix the file-system error above", ctx.exception.remedy)

    def test_missing_frontmatter(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.load_role_manifest(self._load("no frontmatter\n"))
        self.assertEqual(
            ctx.exception.message, "role manifest 'role.md' has no valid frontmatter"
        )
        self.assertIn("start role.md with a '---'-delimited", ctx.exception.remedy)

    def test_orphan_list_item(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.load_role_manifest(self._load("---\n  - item\n---\n"))
        self.assertEqual(
            ctx.exception.message, "role manifest 'role.md' has an orphan list item"
        )
        self.assertIn(
            "put each '- item' line under a preceding 'key:' line", ctx.exception.remedy
        )

    def test_invalid_frontmatter_line(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.load_role_manifest(self._load("---\nBad Line\n---\n"))
        self.assertEqual(
            ctx.exception.message, "role manifest 'role.md' has invalid frontmatter"
        )
        self.assertIn("use only 'key: value' or '  - item' lines", ctx.exception.remedy)


class ResolveRuntimeNameTests(unittest.TestCase):
    def test_no_runtimes(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.resolve_runtime_name({}, None)
        self.assertEqual(
            ctx.exception.message, "assignment plan has no runtime assignments"
        )

    def test_single_runtime_needs_no_request(self) -> None:
        self.assertEqual(
            contract.resolve_runtime_name({"runtimes": {"claude": {}}}, None), "claude"
        )

    def test_explicit_request_is_stripped(self) -> None:
        plan: contract.JsonObject = {"runtimes": {"claude": {}, "codex": {}}}
        self.assertEqual(contract.resolve_runtime_name(plan, " codex "), "codex")

    def test_unknown_explicit_request(self) -> None:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.resolve_runtime_name({"runtimes": {"claude": {}}}, "other")
        self.assertEqual(
            ctx.exception.message, "role is not assigned to runtime 'other'"
        )
        self.assertIn("claude", ctx.exception.remedy)

    def test_multiple_runtimes_use_stripped_default(self) -> None:
        plan = {"runtimes": {"claude": {}, "codex": {}}, "default_runtime": " codex "}
        self.assertEqual(contract.resolve_runtime_name(plan, None), "codex")

    def test_multiple_runtimes_without_or_with_invalid_default(self) -> None:
        for extra in ({}, {"default_runtime": "nope"}, {"default_runtime": 3}):
            plan = {"runtimes": {"claude": {}, "codex": {}}, **extra}
            with self.assertRaises(contract.ContractError) as ctx:
                contract.resolve_runtime_name(plan, None)
            self.assertIn("multiple runtimes", ctx.exception.message)
            self.assertIn("claude, codex", ctx.exception.remedy)


def _config() -> contract.JsonObject:
    return {
        "provider_profiles": {"p": {"capabilities": ["backend-development"]}},
        "backend_zones": {"z": {"paths": ["src/**"]}},
        "assignment_plans": {
            "developer": {
                "zone": "z",
                "runtimes": {
                    "claude": {"profiles": ["p"], "model": "claude-x", "effort": "high"}
                },
            },
        },
    }


def _role() -> dict[str, object]:
    return {
        "name": "developer",
        "mode": "write",
        "required_capabilities": ["backend-development"],
    }


class ResolveAssignmentTests(unittest.TestCase):
    def _fail(
        self,
        config: dict[str, object],
        role: dict[str, object],
        runtime: object = "claude",
    ) -> contract.ContractError:
        with self.assertRaises(contract.ContractError) as ctx:
            contract.resolve_assignment(config, role, "developer", runtime)
        return ctx.exception

    def test_happy_path(self) -> None:
        result = contract.resolve_assignment(_config(), _role(), "developer", "claude")
        self.assertEqual(result["profile_id"], "p")
        self.assertEqual(result["model"], "claude-x")
        self.assertEqual(result["effort"], "high")
        self.assertEqual(result["transport"], "in-process")
        self.assertEqual(result["write_ceiling"], ["src/**"])

    def test_read_only_role_gets_no_paths(self) -> None:
        role = {**_role(), "mode": "read-only"}
        result = contract.resolve_assignment(_config(), role, "developer", None)
        self.assertEqual(result["write_ceiling"], [])

    def test_zone_free_plan_ceiling_is_the_whole_repository_or_its_write_paths(
        self,
    ) -> None:
        config = _config()
        plan = config["assignment_plans"]["developer"]
        del plan["zone"]
        del config["backend_zones"]
        result = contract.resolve_assignment(config, _role(), "developer", "claude")
        self.assertEqual(result["write_ceiling"], ["**"])
        plan["write_paths"] = ["src/orders/**"]
        result = contract.resolve_assignment(config, _role(), "developer", "claude")
        self.assertEqual(result["write_ceiling"], ["src/orders/**"])

    def test_invalid_transport(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["transport"] = "smoke"
        error = self._fail(config, _role())
        self.assertEqual(
            error.message,
            "role 'developer' transport must be one of: external, in-process "
            "(got 'smoke'; write one listed value exactly: case-sensitive, "
            "no surrounding spaces, no synonyms)",
        )
        self.assertEqual(
            error.remedy,
            "set assignment_plans['developer'].transport to exactly one of: "
            "external, in-process (case-sensitive, no surrounding spaces, no synonyms)",
        )

    def test_external_transport_resolves_for_project_adapter(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["transport"] = "external"
        result = contract.resolve_assignment(config, _role(), "developer", "claude")
        self.assertEqual(result["transport"], "external")

    def test_write_paths_outside_zone(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["write_paths"] = ["docs/x"]
        error = self._fail(config, _role())
        self.assertEqual(
            error.message,
            "role 'developer' write_paths must remain inside backend zone 'z'",
        )

    def test_no_runtimes_object(self) -> None:
        config = _config()
        del config["assignment_plans"]["developer"]["runtimes"]
        error = self._fail(config, _role())
        self.assertEqual(error.message, "role 'developer' has no runtime assignments")

    def test_runtime_entry_not_an_object(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["runtimes"]["claude"] = "x"
        error = self._fail(config, _role())
        self.assertEqual(
            error.message, "role 'developer' is not assigned to runtime 'claude'"
        )

    def test_incompatible_profile(self) -> None:
        config = _config()
        config["provider_profiles"]["p"]["capabilities"] = ["other"]
        error = self._fail(config, _role())
        self.assertEqual(
            error.message, "provider profile 'p' is incompatible with role 'developer'"
        )

    def test_missing_profile_list(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["runtimes"]["claude"]["profiles"] = []
        error = self._fail(config, _role())
        self.assertEqual(error.message, "role 'developer' has no provider profile")

    def test_invalid_role_manifest_name(self) -> None:
        error = self._fail(_config(), {**_role(), "name": "other"})
        self.assertEqual(
            error.message, "role manifest 'developer' has invalid name or mode"
        )

    def test_invalid_model_and_effort(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["runtimes"]["claude"]["model"] = "a b"
        self.assertEqual(
            self._fail(config, _role()).message,
            "assignment model must be a CLI model ID or alias without spaces",
        )
        config = _config()
        config["assignment_plans"]["developer"]["runtimes"]["claude"]["effort"] = (
            "turbo"
        )
        self.assertTrue(
            self._fail(config, _role()).message.startswith(
                "assignment effort must be one of:"
            )
        )


class PolicyProblemTests(unittest.TestCase):
    FIELDS: ClassVar[set[str]] = {"a", "b"}

    def test_absent_key_is_valid(self) -> None:
        self.assertEqual(contract._policy_problem({}, "p", self.FIELDS), [])

    def test_non_object(self) -> None:
        self.assertEqual(
            contract._policy_problem({"p": 1}, "p", self.FIELDS),
            ["orchestration p must be an object"],
        )

    def test_unknown_field(self) -> None:
        self.assertEqual(
            contract._policy_problem({"p": {"zz": 1}}, "p", self.FIELDS),
            ["orchestration p has unknown field(s): zz"],
        )

    def test_bool_and_low_values_are_not_positive_integers(self) -> None:
        problems = contract._policy_problem(
            {"p": {"a": True, "b": 0}}, "p", self.FIELDS
        )
        self.assertEqual(
            sorted(problems),
            [
                "orchestration p.a must be a positive integer",
                "orchestration p.b must be a positive integer",
            ],
        )

    def test_minimum_zero_allows_zero(self) -> None:
        self.assertEqual(
            contract._policy_problem({"p": {"a": 0}}, "p", self.FIELDS, minimum=0), []
        )
        self.assertEqual(
            contract._policy_problem({"p": {"a": -1}}, "p", self.FIELDS, minimum=0),
            ["orchestration p.a must be a non-negative integer"],
        )

    def test_boolean_fields(self) -> None:
        self.assertEqual(
            contract._policy_problem(
                {"p": {"flag": True}}, "p", self.FIELDS, booleans={"flag"}
            ),
            [],
        )
        self.assertEqual(
            contract._policy_problem(
                {"p": {"flag": 1}}, "p", self.FIELDS, booleans={"flag"}
            ),
            ["orchestration p.flag must be a boolean"],
        )


class RepoMapPolicyProblemTests(unittest.TestCase):
    def test_valid_policy_and_invalid_values(self) -> None:
        self.assertEqual(
            contract._repo_map_policy_problems(
                {
                    "repo_map_policy": {
                        "allow_paths": ["src/**"],
                        "max_files": 10,
                        "max_file_bytes": 1024,
                        "timeout_seconds": 5,
                    }
                }
            ),
            [],
        )
        self.assertEqual(
            sorted(
                contract._repo_map_policy_problems(
                    {
                        "repo_map_policy": {
                            "allow_paths": [""],
                            "max_files": False,
                            "unknown": 1,
                        }
                    }
                )
            ),
            [
                "orchestration repo_map_policy has unknown field(s): unknown",
                "orchestration repo_map_policy.allow_paths must be a list of non-empty path globs",
                "orchestration repo_map_policy.max_files must be a positive integer",
            ],
        )

    def test_extended_policy_redaction_limits_and_tier_are_valid(self) -> None:
        self.assertEqual(
            contract._repo_map_policy_problems(
                {
                    "repo_map_policy": {
                        "allow_paths": ["src/**"],
                        "deny_paths": ["src/legacy/**"],
                        "redact_paths": ["src/private/**"],
                        "redact_symbols": ["customer_*"],
                        "python_source_roots": ["api_gateway", "libs/*/src"],
                        "max_path_length": 4096,
                        "max_symbol_length": 256,
                        "max_signature_length": 2048,
                        "tier": "minimal",
                    }
                }
            ),
            [],
        )

    def test_extended_policy_rejects_invalid_values_with_field_diagnostics(
        self,
    ) -> None:
        problems = contract._repo_map_policy_problems(
            {
                "repo_map_policy": {
                    "redact_symbols": [""],
                    "max_path_length": 0,
                    "max_symbol_length": False,
                    "max_signature_length": -1,
                    "tier": "reduced",
                }
            }
        )
        self.assertEqual(
            sorted(problems),
            [
                "orchestration repo_map_policy.max_path_length must be a positive integer",
                "orchestration repo_map_policy.max_signature_length must be a positive integer",
                "orchestration repo_map_policy.max_symbol_length must be a positive integer",
                "orchestration repo_map_policy.redact_symbols must be a list of non-empty path globs",
                "orchestration repo_map_policy.tier must be one of: full, minimal "
                "(got 'reduced'; write one listed value exactly: case-sensitive, "
                "no surrounding spaces, no synonyms)",
            ],
        )

    def test_malformed_tier_type_has_actionable_diagnostic(self) -> None:
        problems = contract._repo_map_policy_problems(
            {"repo_map_policy": {"tier": ["minimal"]}}
        )
        self.assertEqual(
            problems,
            [
                "orchestration repo_map_policy.tier must be one of: full, minimal "
                "(got a list; write one listed value exactly: case-sensitive, "
                "no surrounding spaces, no synonyms)"
            ],
        )

    def test_full_tier_and_parser_bundle_fields_are_valid(self) -> None:
        self.assertEqual(
            contract._repo_map_policy_problems(
                {
                    "repo_map_policy": {
                        "tier": "full",
                        "parser_bundle_registry_paths": ["/opt/parser-bundle"],
                        "parser_bundle_timeout_seconds": 30,
                        "parser_bundle_max_output_bytes": 1000,
                    }
                }
            ),
            [],
        )

    def test_parser_bundle_fields_reject_invalid_values(self) -> None:
        problems = contract._repo_map_policy_problems(
            {
                "repo_map_policy": {
                    "parser_bundle_registry_paths": [""],
                    "parser_bundle_timeout_seconds": 0,
                }
            }
        )
        self.assertEqual(
            sorted(problems),
            [
                "orchestration repo_map_policy.parser_bundle_registry_paths must be a list of non-empty path globs",
                "orchestration repo_map_policy.parser_bundle_timeout_seconds must be a positive integer",
            ],
        )

    def test_min_tier_and_min_tier_by_role_are_valid(self) -> None:
        self.assertEqual(
            contract._repo_map_policy_problems(
                {
                    "repo_map_policy": {
                        "min_tier": "full",
                        "min_tier_by_role": {
                            "architect": "minimal",
                            "developer": "full",
                            "code-review": "minimal",
                        },
                    }
                }
            ),
            [],
        )

    def test_repo_map_policy_problems_rejects_invalid_min_tier_and_unknown_roles(
        self,
    ) -> None:
        problems = contract._repo_map_policy_problems(
            {
                "repo_map_policy": {
                    "min_tier": "reduced",
                    "min_tier_by_role": {
                        "developer": "reduced",
                        "qa": "full",
                    },
                }
            }
        )
        self.assertEqual(
            sorted(problems),
            [
                "orchestration repo_map_policy.min_tier must be one of: full, minimal "
                "(got 'reduced'; write one listed value exactly: case-sensitive, "
                "no surrounding spaces, no synonyms)",
                "orchestration repo_map_policy.min_tier_by_role names unknown role 'qa' "
                "(allowed: architect, code-review, developer, review-spec, review-standards, review-unslop)",
                "orchestration repo_map_policy.min_tier_by_role.developer must be one of: "
                "full, minimal (got 'reduced'; write one listed value exactly: "
                "case-sensitive, no surrounding spaces, no synonyms)",
            ],
        )

    def test_min_tier_by_role_must_be_an_object(self) -> None:
        self.assertEqual(
            contract._repo_map_policy_problems(
                {"repo_map_policy": {"min_tier_by_role": ["developer"]}}
            ),
            ["orchestration repo_map_policy.min_tier_by_role must be an object"],
        )


class ResolveMinRepoMapTierTests(unittest.TestCase):
    def test_resolve_min_repo_map_tier_prefers_role_then_default_then_none(
        self,
    ) -> None:
        config_with_role_override = {
            "repo_map_policy": {
                "min_tier": "minimal",
                "min_tier_by_role": {"developer": "full"},
            }
        }
        self.assertEqual(
            contract.resolve_min_repo_map_tier(config_with_role_override, "developer"),
            "full",
        )
        self.assertEqual(
            contract.resolve_min_repo_map_tier(config_with_role_override, "architect"),
            "minimal",
        )
        self.assertIsNone(contract.resolve_min_repo_map_tier({}, "developer"))
        self.assertIsNone(
            contract.resolve_min_repo_map_tier({"repo_map_policy": {}}, "developer")
        )


class ContextWindowPolicyTests(unittest.TestCase):
    def _problems(self, policy: dict[str, object]) -> list[str]:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        config = {
            **_config(),
            "concurrency_budget": 1,
            "verification_commands": ["x"],
            "context_package_policy": policy,
        }
        path = directory / "orchestration.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        return contract.health_problems(path, directory / "missing-roles")

    def test_max_tokens_must_fit_window_minus_reserve(self) -> None:
        message = "orchestration context_package_policy.max_tokens must fit inside context_window_tokens minus reserved_prompt_tokens"
        self.assertIn(
            message,
            self._problems(
                {
                    "max_tokens": 900,
                    "context_window_tokens": 1000,
                    "reserved_prompt_tokens": 200,
                }
            ),
        )
        self.assertNotIn(
            message,
            self._problems(
                {
                    "max_tokens": 800,
                    "context_window_tokens": 1000,
                    "reserved_prompt_tokens": 200,
                }
            ),
        )

    def test_bool_is_not_an_integer_for_the_window_check(self) -> None:
        message = "orchestration context_package_policy.max_tokens must fit inside context_window_tokens minus reserved_prompt_tokens"
        self.assertNotIn(
            message,
            self._problems(
                {
                    "max_tokens": True,
                    "context_window_tokens": 1,
                    "reserved_prompt_tokens": 5,
                }
            ),
        )

    def test_partial_max_tokens_is_checked_against_default_window_headroom(
        self,
    ) -> None:
        message = "orchestration context_package_policy.max_tokens must fit inside context_window_tokens minus reserved_prompt_tokens"
        self.assertIn(message, self._problems({"max_tokens": 240_000}))
        self.assertNotIn(message, self._problems({"max_tokens": 230_000}))
        self.assertIn(
            "orchestration context_package_policy.reserved_prompt_tokens must be below context_window_tokens",
            self._problems({"reserved_prompt_tokens": 250_000}),
        )

    def test_context_limit_warning_fires_when_explicit_limit_is_below_explicit_max_tokens(
        self,
    ) -> None:
        warnings = contract.context_limit_warnings(
            {
                "context_package_policy": {
                    "max_tokens": 260_000,
                    "context_window_tokens": 300_000,
                    "reserved_prompt_tokens": 20_000,
                },
                "adaptive_continuation_policy": {"context_limit": 240_000},
            }
        )
        self.assertEqual(len(warnings), 1)
        self.assertIn("240000", warnings[0])
        self.assertIn("260000", warnings[0])
        self.assertEqual(
            contract.context_limit_warnings(
                {
                    "context_package_policy": {"max_tokens": 230_000},
                    "adaptive_continuation_policy": {"context_limit": 240_000},
                }
            ),
            [],
        )
        self.assertEqual(
            contract.context_limit_warnings(
                {
                    "context_package_policy": {
                        "max_tokens": 290_000,
                        "context_window_tokens": 300_000,
                        "reserved_prompt_tokens": 20_000,
                    },
                    "adaptive_continuation_policy": {"context_limit": 240_000},
                }
            ),
            [],
        )


class LowRiskEligibilityTests(unittest.TestCase):
    def test_nothing_is_eligible_until_the_project_names_low_risk_paths(self) -> None:
        self.assertFalse(
            contract.low_risk_eligible({}, {"allowed_paths": ["src/a.py"]})
        )

    def test_the_whole_scope_must_lie_inside_the_low_risk_paths(self) -> None:
        config = {"low_risk_paths": ["docs/**", "src/orders/**"]}
        for allowed, expected in (
            (["docs/guide.md"], True),
            (["docs/**", "src/orders/api/**"], True),
            (["docs/guide.md", "src/billing/x.py"], False),
            (["**"], False),
            ([], False),
        ):
            with self.subTest(allowed=allowed):
                self.assertIs(
                    contract.low_risk_eligible(config, {"allowed_paths": allowed}),
                    expected,
                )

    def test_a_boundary_matches_whole_path_segments_only(self) -> None:
        for paths, boundaries, expected in (
            (["docsecret/**"], ["docs/**"], False),
            (["docs/guide.md"], ["docs/**"], True),
            (["docs/**"], ["docs/**"], True),
            (["README.md.d/**"], ["README.md"], False),
            (["README.md"], ["README.md"], True),
            (["src/a.py"], ["**"], True),
            (["src/a.py"], ["src"], False),
            (["docs"], ["docs/**"], False),
        ):
            with self.subTest(paths=paths, boundaries=boundaries):
                self.assertIs(contract.paths_inside(paths, boundaries), expected)

    def test_malformed_path_forms_are_never_inside_or_eligible(self) -> None:
        for bad in ("./src/**", "src//x", "src/./x", "src/../x", "/src/x", "src\\x"):
            with self.subTest(bad=bad):
                self.assertFalse(contract.is_clean_path_pattern(bad))
                self.assertFalse(contract.paths_inside([bad], ["**"]))
                self.assertFalse(
                    contract.low_risk_eligible(
                        {"low_risk_paths": ["**"]}, {"allowed_paths": [bad]}
                    )
                )
        self.assertFalse(contract.paths_inside(["src/a.py"], ["./src/**"]))
        self.assertTrue(contract.is_clean_path_pattern("src/orders/**"))

    def test_a_sibling_directory_is_not_low_risk(self) -> None:
        config = {"low_risk_paths": ["docs/**", "README.md"]}
        for allowed in (["docsecret/**"], ["README.md.d/**"]):
            with self.subTest(allowed=allowed):
                self.assertFalse(
                    contract.low_risk_eligible(config, {"allowed_paths": allowed})
                )

    def test_legacy_low_risk_zones_map_to_their_paths(self) -> None:
        config = {
            "backend_zones": {
                "docs": {"paths": ["docs/**"]},
                "core": {"paths": ["src/**"]},
            },
            "low_risk_zones": ["docs"],
        }
        self.assertTrue(
            contract.low_risk_eligible(config, {"allowed_paths": ["docs/a.md"]})
        )
        self.assertFalse(
            contract.low_risk_eligible(config, {"allowed_paths": ["src/a.py"]})
        )

    def test_a_scope_free_batch_keeps_its_zone_rule_and_is_not_widened(self) -> None:
        config = {
            "backend_zones": {"docs": {"paths": ["docs/**"]}},
            "low_risk_zones": ["docs"],
            "low_risk_paths": ["**"],
        }
        self.assertTrue(contract.low_risk_eligible(config, {"zone": "docs"}))
        self.assertFalse(contract.low_risk_eligible(config, {"zone": "core"}))
        self.assertFalse(contract.low_risk_eligible(config, {"zone": None}))


class ZoneFreeConfigHealthTests(unittest.TestCase):
    def test_access_only_invalid_values_match_the_schema(self) -> None:
        import re

        schema = json.loads(
            (Path(contract.__file__).parent / "orchestration.schema.json").read_text(
                encoding="utf-8"
            )
        )
        invalid: list[object] = [
            None,
            {"unknown": {}},
            {"defaults": None},
            {"defaults": {"mode": "external"}},
            {"roles": {"unknown": {}}},
            {"operations": {"deploy": {}}},
            *(
                {"defaults": {"network": {"hosts": [host]}}}
                for host in (
                    "https://github.com",
                    "github.com:443",
                    "*.github.com",
                    "a..b",
                    "a.-b",
                    "a.b-",
                )
            ),
            *(
                {
                    "defaults": {
                        "filesystem": [
                            {"resource": "cache", "access": "write", "path": path}
                        ]
                    }
                }
                for path in (None, "", " ", "cache\x00bad")
            ),
        ]
        for policy in invalid:
            value: dict[str, object] = {"access_policy": policy}
            with self.subTest(policy=policy):
                self.assertTrue(self._problems(value))
        path_schema = schema["definitions"]["accessComponent"]["properties"][
            "filesystem"
        ]["items"]["properties"]["path"]
        for path in ("", " ", "cache\x00bad"):
            self.assertIsNone(re.search(path_schema["pattern"], path))

    def test_a_cache_variable_is_a_free_name_on_a_cache_item_only(self) -> None:
        import re

        def policy(*items: dict[str, object]) -> dict[str, object]:
            return {"defaults": {"filesystem": list(items)}}

        def cache(path: str, variable: object) -> dict[str, object]:
            return {
                "resource": "cache",
                "access": "write",
                "path": path,
                "variable": variable,
            }

        self.assertEqual(
            contract.access_policy_problems(policy(cache("/c", "CARGO_HOME")), set()),
            [],
        )
        invalid = [
            policy({"resource": "checkout", "access": "read", "variable": "SRC"}),
            policy(cache("/a", "X"), cache("/b", "X")),
            *(
                policy(cache("/c", name))
                for name in (
                    None,
                    "",
                    "1X",
                    "A=B",
                    "HOME",
                    "TMPDIR",
                    "CARGO_TARGET_DIR",
                    "HTTPS_PROXY",
                    "HARNESS_VERIFY_COLD",
                )
            ),
        ]
        for value in invalid:
            with self.subTest(policy=value):
                self.assertTrue(contract.access_policy_problems(value, set()))
        schema = json.loads(
            (Path(contract.__file__).parent / "orchestration.schema.json").read_text(
                encoding="utf-8"
            )
        )
        variable = schema["definitions"]["accessComponent"]["properties"]["filesystem"][
            "items"
        ]["properties"]["variable"]
        self.assertIsNotNone(re.fullmatch(variable["pattern"][1:-1], "CARGO_HOME"))
        self.assertIsNone(re.fullmatch(variable["pattern"][1:-1], "A=B"))

    def _problems(self, config: dict[str, object]) -> list[str]:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(directory, ignore_errors=True))
        path = directory / "orchestration.json"
        path.write_text(
            json.dumps(
                {"concurrency_budget": 1, "verification_commands": ["x"], **config}
            ),
            encoding="utf-8",
        )
        return contract.health_problems(path, Path(contract.__file__).parent / "roles")

    def _zone_problems(self, config: dict[str, object]) -> list[str]:
        return [
            item
            for item in self._problems(config)
            if "zone" in item or "low_risk" in item
        ]

    def test_a_config_without_zones_is_valid(self) -> None:
        config = _config()
        del config["backend_zones"]
        del config["assignment_plans"]["developer"]["zone"]
        self.assertEqual(
            self._zone_problems({**config, "low_risk_paths": ["docs/**"]}), []
        )

    def test_a_legacy_zone_config_stays_valid(self) -> None:
        self.assertEqual(
            self._zone_problems({**_config(), "low_risk_zones": ["z"]}), []
        )

    def test_a_plan_zone_must_still_name_a_declared_zone_when_stated(self) -> None:
        config = _config()
        config["assignment_plans"]["developer"]["zone"] = "missing"
        self.assertIn(
            "unknown backend zone 'missing' for role 'developer'",
            self._problems(config),
        )

    def test_low_risk_paths_must_be_a_non_empty_list_of_patterns(self) -> None:
        for bad in ([], [""], "docs/**"):
            with self.subTest(bad=bad):
                self.assertIn(
                    "orchestration low_risk_paths must be a non-empty list of path patterns when provided",
                    self._problems({**_config(), "low_risk_paths": bad}),
                )

    def test_low_risk_paths_must_be_clean_repo_relative_patterns(self) -> None:
        for bad in ("./src/**", "src//x/**", "../x/**", "/abs/**"):
            with self.subTest(bad=bad):
                self.assertIn(
                    "orchestration low_risk_paths entries must be repo-relative patterns such as 'src/**' without './', '//' or '..' segments",
                    self._problems({**_config(), "low_risk_paths": [bad]}),
                )


class AutoApprovalPolicyHealthTests(unittest.TestCase):
    """``approval_policy: auto`` takes every path decision by policy (issue #643)."""

    def _problems(self, policy: dict[str, object]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "orchestration.json"
            path.write_text(
                json.dumps(
                    {"access_policy": {"defaults": {"mode": "sandbox"}}, **policy}
                )
            )
            return contract.health_problems(path, ROOT / "harness/orchestration/roles")

    def test_auto_needs_a_trusted_gate_and_worker_attestation(self) -> None:
        cases: tuple[tuple[dict[str, object], list[str]], ...] = (
            ({"approval_policy": "auto"}, [contract.AUTO_ATTESTATION_PROBLEM]),
            (
                {"approval_policy": "auto", "worker_attestation_required": False},
                [contract.AUTO_ATTESTATION_PROBLEM],
            ),
            (
                {
                    "approval_policy": "auto",
                    "worker_attestation_required": True,
                    "human_approval_gate": "tty",
                },
                [contract.AUTO_TTY_PROBLEM],
            ),
            (
                {"approval_policy": "auto", "human_approval_gate": "tty"},
                [contract.AUTO_TTY_PROBLEM, contract.AUTO_ATTESTATION_PROBLEM],
            ),
            (
                {
                    "approval_policy": "auto",
                    "worker_attestation_required": True,
                    "human_approval_gate": "trusted",
                },
                [],
            ),
            (
                {"approval_policy": "auto_pilot"},
                [contract.AUTO_PILOT_ATTESTATION_PROBLEM],
            ),
            (
                {"approval_policy": "auto_pilot", "worker_attestation_required": False},
                [contract.AUTO_PILOT_ATTESTATION_PROBLEM],
            ),
            (
                {
                    "approval_policy": "auto_pilot",
                    "worker_attestation_required": True,
                    "human_approval_gate": "tty",
                },
                [contract.AUTO_PILOT_TTY_PROBLEM],
            ),
            (
                {"approval_policy": "auto_pilot", "human_approval_gate": "tty"},
                [
                    contract.AUTO_PILOT_TTY_PROBLEM,
                    contract.AUTO_PILOT_ATTESTATION_PROBLEM,
                ],
            ),
            (
                {
                    "approval_policy": "auto_pilot",
                    "worker_attestation_required": True,
                    "human_approval_gate": "trusted",
                },
                [],
            ),
        )
        for policy, expected in cases:
            with self.subTest(policy=policy):
                self.assertEqual(self._problems(policy), expected)

    def test_other_policies_keep_their_gate_and_attestation_choice(self) -> None:
        for policy in ("manual_all", "milestone", "low_risk"):
            with self.subTest(policy=policy):
                self.assertEqual(
                    self._problems(
                        {
                            "approval_policy": policy,
                            "human_approval_gate": "tty",
                            "worker_attestation_required": False,
                        }
                    ),
                    [],
                )

    def test_the_schema_documents_the_auto_contract(self) -> None:
        schema = json.loads(
            (Path(contract.__file__).parent / "orchestration.schema.json").read_text(
                encoding="utf-8"
            )
        )
        [rule] = [
            rule
            for rule in schema["allOf"]
            if "approval_policy" in rule["if"]["properties"]
        ]
        self.assertEqual(
            rule["if"]["properties"]["approval_policy"],
            {"anyOf": [{"const": "auto"}, {"const": "auto_pilot"}]},
        )
        self.assertEqual(
            rule["then"]["properties"],
            {
                "human_approval_gate": {"const": "trusted"},
                "worker_attestation_required": {"const": True},
            },
        )
        self.assertEqual(rule["then"]["required"], ["worker_attestation_required"])
        description = schema["properties"]["approval_policy"]["description"]
        for term in (
            "policy:auto",
            "auto_stop",
            "auto_report",
            "batch auto-report",
            "auto_pilot",
        ):
            with self.subTest(term=term):
                self.assertIn(term, description)


class AccessPolicyContractTests(unittest.TestCase):
    def test_modes_are_independent_of_transport(self) -> None:
        for mode in ("inherit", "sandbox", "unsandboxed"):
            problems = contract.access_policy_problems(
                {"defaults": {"mode": mode}}, {"developer"}
            )
            self.assertEqual(problems, [])
        for bad in (
            None,
            "external",
            {"defaults": {"mode": "external"}},
            {"defaults": {"network": {"hosts": ["https://github.com"]}}},
        ):
            with self.subTest(bad=bad):
                self.assertTrue(contract.access_policy_problems(bad, {"developer"}))


def _schema() -> JsonObject:
    schema: JsonObject = json.loads(
        (Path(contract.__file__).parent / "orchestration.schema.json").read_text(
            encoding="utf-8"
        )
    )
    return schema


class ContainerComponentContractTests(unittest.TestCase):
    """The validator and the schema give one verdict on the container component (issue #704)."""

    VALID: tuple[dict[str, object], ...] = (
        {"worker_image": "harness-worker:local"},
        {"engine": "docker", "worker_image": "registry.example/team/worker@sha256:ab"},
        {"engine": "podman", "worker_image": "w", "proxy_image": "harness-proxy:1.0"},
    )
    INVALID_REFS = ("", "-worker", "worker image", "worker\nimage", "w" * 256)
    INVALID: tuple[object, ...] = (
        None,
        "harness-worker:local",
        {},
        {"engine": "docker"},
        {"worker_image": "w", "engine": "kubernetes"},
        {"worker_image": "w", "environment": ["TOKEN"]},
        {"worker_image": 1},
        {"worker_image": "w", "proxy_image": None},
        *({"worker_image": ref} for ref in INVALID_REFS),
        *({"worker_image": "w", "proxy_image": ref} for ref in INVALID_REFS),
    )

    def test_defaults_roles_and_operations_accept_the_same_valid_component(
        self,
    ) -> None:
        for container in self.VALID:
            policy = {
                "defaults": {"mode": "sandbox", "container": container},
                "roles": {"developer": {"container": container}},
                "operations": {"qa": {"container": container}},
            }
            with self.subTest(container=container):
                self.assertEqual(
                    contract.access_policy_problems(policy, {"developer"}), []
                )

    def test_an_invalid_component_is_refused_in_every_layer(self) -> None:
        for container in self.INVALID:
            for policy in (
                {"defaults": {"container": container}},
                {"roles": {"developer": {"container": container}}},
                {"operations": {"git": {"container": container}}},
            ):
                with self.subTest(policy=policy):
                    problems = contract.access_policy_problems(policy, {"developer"})
                    self.assertEqual(len(problems), 1)
                    self.assertIn(".container must name a worker_image", problems[0])

    def test_the_schema_states_the_validator_contract(self) -> None:
        import re

        component = _schema()["definitions"]["accessComponent"]["properties"][
            "container"
        ]
        self.assertFalse(component["additionalProperties"])
        self.assertEqual(component["required"], ["worker_image"])
        self.assertEqual(
            set(component["properties"]), {"engine", "worker_image", "proxy_image"}
        )
        self.assertEqual(
            tuple(component["properties"]["engine"]["enum"]),
            constants.CONTAINER_ENGINES,
        )
        for key in ("worker_image", "proxy_image"):
            pattern = component["properties"][key]["pattern"]
            self.assertEqual(
                pattern, f"^{contract.CONTAINER_IMAGE_REF.pattern}$", msg=key
            )
            for ref in self.INVALID_REFS:
                with self.subTest(key=key, ref=ref):
                    self.assertIsNone(re.search(pattern, ref))
            for container in self.VALID:
                if key in container:
                    self.assertIsNotNone(re.search(pattern, str(container[key])))

    def test_docker_runtime_access_requires_a_default_container(self) -> None:
        cases: tuple[tuple[dict[str, object], list[str]], ...] = (
            ({"defaults": {"mode": "sandbox"}}, [contract.DOCKER_CONTAINER_PROBLEM]),
            (
                {
                    "defaults": {"mode": "sandbox"},
                    "roles": {"developer": {"container": {"worker_image": "w"}}},
                },
                [contract.DOCKER_CONTAINER_PROBLEM],
            ),
            (
                {"defaults": {"mode": "sandbox", "container": {"worker_image": "w"}}},
                [],
            ),
            # #1014: without defaults, a container QA alone satisfies the executor.
            (
                {"operations": {"qa": {"container": {"worker_image": "w"}}}},
                [],
            ),
            (
                {"operations": {"qa": {"mode": "sandbox"}}},
                [contract.DOCKER_CONTAINER_PROBLEM],
            ),
        )
        for policy, expected in cases:
            with (
                self.subTest(policy=policy),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "orchestration.json"
                path.write_text(
                    json.dumps(
                        {
                            "access_policy": policy,
                            "extensions": {"runtime_access": "docker"},
                        }
                    ),
                    encoding="utf-8",
                )
                self.assertEqual(
                    contract.health_problems(
                        path, ROOT / "harness/orchestration/roles"
                    ),
                    expected,
                )

    def _docker_problems(
        self, policy: dict[str, object], transports: dict[str, str]
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "orchestration.json"
            path.write_text(
                json.dumps(
                    {
                        "access_policy": policy,
                        "extensions": {"runtime_access": "docker"},
                        "assignment_plans": {
                            role: {"transport": transport}
                            for role, transport in transports.items()
                        },
                    }
                ),
                encoding="utf-8",
            )
            # The minimal config omits unrelated required fields; only the executor verdicts count.
            return [
                problem
                for problem in contract.health_problems(
                    path, ROOT / "harness/orchestration/roles"
                )
                if problem.startswith(contract.DOCKER_PROBLEM_PREFIX)
            ]

    def test_a_container_qa_alone_keeps_in_process_roles_valid(self) -> None:
        """#1014: container QA no longer forces every role to the external transport."""
        problems = self._docker_problems(
            {"operations": {"qa": {"container": {"worker_image": "w"}}}},
            {
                "developer": "in-process",
                "code-review": "in-process",
                "qa": "in-process",
            },
        )

        self.assertEqual(problems, [])

    def test_an_in_process_role_with_an_authored_plan_is_named_at_load(self) -> None:
        """#1014: the docker executor cannot prove an in-process launch, so a role that defaults
        or its own override puts under it is named when the config loads, before any preflight.
        It stays a warning: the config still serves its external roles and container QA."""
        from harness.orchestration.config_boundary import inspect_configuration

        container = {"worker_image": "w"}
        transports = {
            "developer": "in-process",
            "code-review": "in-process",
            "architect": "external",
            "qa": "in-process",
        }
        cases: tuple[tuple[dict[str, object], list[str]], ...] = (
            ({"defaults": {"container": container}}, ["code-review", "developer"]),
            (
                {
                    "operations": {"qa": {"container": container}},
                    "roles": {"developer": {"container": container}},
                },
                ["developer"],
            ),
            ({"operations": {"qa": {"container": container}}}, []),
        )
        for policy, named in cases:
            with self.subTest(policy=policy):
                document = {
                    "access_policy": policy,
                    "extensions": {"runtime_access": "docker"},
                    "assignment_plans": {
                        role: {"transport": transport}
                        for role, transport in transports.items()
                    },
                }

                result = inspect_configuration(
                    ROOT,
                    json.dumps(document).encode(),
                    roles_root=ROOT / "harness/orchestration/roles",
                )

                warnings = [
                    item.message
                    for item in result.diagnostics
                    if item.severity == "warning"
                ]
                self.assertEqual(
                    warnings,
                    [contract.docker_in_process_warning(role) for role in named],
                )
                self.assertEqual(self._docker_problems(policy, transports), [])
                for role, message in zip(named, warnings):
                    self.assertIn(f"role {role!r}", message)
                    self.assertIn("transport to external", message)
                    self.assertIn(f"access_policy.roles.{role}", message)

    def test_a_role_override_without_a_container_and_without_defaults_is_named_at_load(
        self,
    ) -> None:
        """#1014: without defaults, a roles.<role> override puts the role under the executor
        with no container to run; config load names it instead of dispatch preflight only."""
        from harness.orchestration.config_boundary import inspect_configuration

        document = {
            "access_policy": {
                "operations": {"qa": {"container": {"worker_image": "w"}}},
                "roles": {
                    "developer": {"mode": "sandbox"},
                    "architect": {"container": {"worker_image": "w"}},
                },
            },
            "extensions": {"runtime_access": "docker"},
            "assignment_plans": {
                "developer": {"transport": "external"},
                "architect": {"transport": "external"},
            },
        }

        result = inspect_configuration(
            ROOT,
            json.dumps(document).encode(),
            roles_root=ROOT / "harness/orchestration/roles",
        )

        warnings = [
            item.message for item in result.diagnostics if item.severity == "warning"
        ]
        self.assertEqual(
            warnings, [contract.docker_role_container_warning("developer")]
        )
        self.assertIn("access_policy.roles.developer.container", warnings[0])

    def test_the_schema_requires_the_default_container_for_docker(self) -> None:
        schema = _schema()
        self.assertEqual(
            set(schema["properties"]["extensions"]["propertyNames"]["enum"]),
            set(EXTENSION_KINDS),
        )
        [rule] = [
            rule for rule in schema["allOf"] if "extensions" in rule["if"]["properties"]
        ]
        self.assertEqual(
            rule["if"]["properties"]["extensions"]["properties"],
            {"runtime_access": {"const": "docker"}},
        )
        self.assertEqual(rule["then"]["required"], ["access_policy"])
        policy = rule["then"]["properties"]["access_policy"]
        # #1014: defaults name the container, or, without defaults, operations.qa names it.
        self.assertEqual(
            policy["anyOf"],
            [
                {
                    "required": ["defaults"],
                    "properties": {"defaults": {"required": ["container"]}},
                },
                {
                    "not": {"required": ["defaults"]},
                    "required": ["operations"],
                    "properties": {
                        "operations": {
                            "required": ["qa"],
                            "properties": {"qa": {"required": ["container"]}},
                        }
                    },
                },
            ],
        )


class EnvironmentComponentContractTests(unittest.TestCase):
    """The validator, the schema and health give one verdict on environment names (issue #705)."""

    VALID: tuple[list[str], ...] = (
        [],
        ["LLM_API_KEY"],
        ["_TOKEN", "HTTPS_PROXY", "a1"],
    )
    INVALID_NAMES = ("", "1TOKEN", "LLM-KEY", "KEY=value", "A B", "KEY\nNEXT")
    INVALID: tuple[object, ...] = (
        None,
        "LLM_API_KEY",
        # Python's ``$`` matches before a final line break; the validator must not.
        ["KEY\n"],
        {"names": ["LLM_API_KEY"]},
        {"LLM_API_KEY": "secret"},
        [1],
        ["KEY", "KEY"],
        *([name] for name in INVALID_NAMES),
    )

    def test_defaults_roles_and_operations_accept_the_same_names(self) -> None:
        for environment in self.VALID:
            policy = {
                "defaults": {"mode": "sandbox", "environment": environment},
                "roles": {"developer": {"environment": environment}},
                "operations": {"qa": {"environment": environment}},
            }
            with self.subTest(environment=environment):
                self.assertEqual(
                    contract.access_policy_problems(policy, {"developer"}), []
                )

    def test_anything_but_unique_variable_names_is_refused_in_every_layer(
        self,
    ) -> None:
        for environment in self.INVALID:
            for policy in (
                {"defaults": {"environment": environment}},
                {"roles": {"developer": {"environment": environment}}},
                {"operations": {"git": {"environment": environment}}},
            ):
                with self.subTest(policy=policy):
                    problems = contract.access_policy_problems(policy, {"developer"})
                    self.assertEqual(len(problems), 1)
                    self.assertIn(
                        ".environment must list unique variable names", problems[0]
                    )

    def test_the_schema_states_the_validator_contract(self) -> None:
        import re

        component = _schema()["definitions"]["accessComponent"]["properties"][
            "environment"
        ]
        self.assertEqual(component["type"], "array")
        self.assertIs(component["uniqueItems"], True)
        self.assertEqual(component["items"]["type"], "string")
        pattern = component["items"]["pattern"]
        self.assertEqual(pattern, f"^{contract.ENVIRONMENT_NAME.pattern}$")
        for name in self.INVALID_NAMES:
            with self.subTest(name=name):
                self.assertIsNone(re.search(pattern, name))
        for environment in self.VALID:
            for name in environment:
                self.assertIsNotNone(re.search(pattern, name))

    def test_health_reports_an_invalid_environment_component(self) -> None:
        value = "synthetic-secret-3c8e"
        cases: tuple[tuple[object, int], ...] = (
            (["LLM_API_KEY"], 0),
            ([f"KEY={value}"], 1),
        )
        for environment, count in cases:
            with (
                self.subTest(environment=environment),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "orchestration.json"
                path.write_text(
                    json.dumps(
                        {"access_policy": {"defaults": {"environment": environment}}}
                    ),
                    encoding="utf-8",
                )

                problems = contract.health_problems(
                    path, ROOT / "harness/orchestration/roles"
                )

                self.assertEqual(len(problems), count, problems)
                for problem in problems:
                    self.assertIn("access_policy.defaults.environment", problem)
                    self.assertNotIn(value, problem)


class AccessOnlyConfigTests(unittest.TestCase):
    def test_access_only_configuration_validates_without_assignment_fields(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "orchestration.json"
            path.write_text(
                json.dumps({"access_policy": {"defaults": {"mode": "sandbox"}}})
            )
            self.assertEqual(
                contract.health_problems(path, ROOT / "harness/orchestration/roles"), []
            )


class ConfigLoadingTests(unittest.TestCase):
    def _repo(self, orchestration: dict[str, object], qa_gate: list[str]) -> Path:
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        (repo / ".harness").mkdir()
        (repo / ".harness/project.json").write_text(
            json.dumps({"qa_gate_commands": qa_gate}), encoding="utf-8"
        )
        (repo / ".harness/orchestration.json").write_text(
            json.dumps(orchestration), encoding="utf-8"
        )
        roles = mock.patch.object(
            config, "_roles_dir", return_value=ROOT / "harness/orchestration/roles"
        )
        roles.start()
        self.addCleanup(roles.stop)
        return repo

    def test_an_assigned_config_without_developer_commands_keeps_its_own_fallback(
        self,
    ) -> None:
        example = json.loads(
            (ROOT / "harness/orchestration.example.json").read_text(encoding="utf-8")
        )
        del example["developer_verification_commands"]
        example["verification_commands"] = ["pytest -q"]
        repo = self._repo(example, qa_gate=[])

        loaded = config._config(repo)

        self.assertNotIn("developer_verification_commands", loaded)
        self.assertEqual(config._developer_verification_commands(loaded), ["pytest -q"])

    def test_an_access_only_config_takes_zero_config_defaults_beneath_its_keys(
        self,
    ) -> None:
        policy = {"defaults": {"mode": "sandbox"}}
        repo = self._repo({"access_policy": policy}, qa_gate=["make qa"])

        loaded = config._config(repo)

        self.assertEqual(loaded["access_policy"], policy)
        self.assertEqual(loaded["assignment_plans"], {})
        self.assertEqual(config._developer_verification_commands(loaded), ["make qa"])

    def test_an_access_only_config_keeps_its_own_verification_commands_for_developers(
        self,
    ) -> None:
        repo = self._repo(
            {
                "access_policy": {"defaults": {"mode": "sandbox"}},
                "verification_commands": ["pytest -q"],
            },
            qa_gate=["make qa"],
        )

        loaded = config._config(repo)

        self.assertEqual(config._developer_verification_commands(loaded), ["pytest -q"])


def _diff_stage(
    stage_id: str,
    kind: str,
    argv: list[str],
    selection: str = "full",
    nodeids: list[str] | None = None,
) -> JsonObject:
    return {
        "stage_id": stage_id,
        "kind": kind,
        "argv": argv,
        "timeout_seconds": 60,
        "selection": selection,
        "nodeids": nodeids or [],
        "environment_fingerprint": "0" * 64,
    }


def _diff_plan(python: list[str]) -> JsonObject:
    pytest_argv = ["python", "-m", "pytest", "-q"]
    return {
        "role": "qa",
        "ticket_diff": {"python_tests": python, "cargo_targets": []},
        "stages": [
            _diff_stage("lint", "lint", ["make", "lint"]),
            _diff_stage("tests", "pytest", pytest_argv + python, "ticket-diff", python),
            _diff_stage("cargo-fmt", "custom", ["cargo", "fmt", "--check"]),
            _diff_stage(
                "cargo-test-state-lib",
                "custom",
                ["cargo", "test", "-p", "state", "--lib"],
                "ticket-diff",
                ["state::lib"],
            ),
        ],
    }


class TicketDiffVerificationCommandsTests(unittest.TestCase):
    CONFIG: ClassVar[JsonObject] = {
        "verification_commands": ["make verify"],
        "review_verification_commands": ["make review"],
        "developer_verification_commands": ["make dev"],
    }
    DERIVED: ClassVar[list[str]] = [
        "make lint",
        "python -m pytest -q 'tests/a b.py'",
        "cargo fmt --check",
        "cargo test -p state --lib",
    ]

    def _accepted(self, role: str, brief: JsonObject) -> list[object]:
        return contract.accepted_verification_commands(
            self.CONFIG, role, "work", brief=brief
        )

    def test_the_commands_are_the_plan_stages_in_order(self) -> None:
        commands = contract.ticket_diff_plan_commands(_diff_plan(["tests/a b.py"]))

        self.assertEqual(commands, self.DERIVED)

    def test_a_stage_without_a_selected_test_adds_no_command(self) -> None:
        commands = contract.ticket_diff_plan_commands(_diff_plan([]))

        self.assertEqual(
            commands, ["make lint", "cargo fmt --check", "cargo test -p state --lib"]
        )

    def test_review_qa_and_developer_retry_accept_exactly_the_derived_list(
        self,
    ) -> None:
        plan = _diff_plan(["tests/a b.py"])
        retry: JsonObject = {
            "transition": {"next_action": "developer-retry"},
            "verification_plan": plan,
        }

        for role, brief in (
            ("code-review", {"verification_plan": plan}),
            ("qa", {"verification_plan": plan}),
            ("developer", retry),
        ):
            with self.subTest(role=role):
                accepted = self._accepted(role, brief)
                self.assertIn(self.DERIVED, accepted)
                self.assertNotIn(self.DERIVED[:-1], accepted)
                self.assertNotIn([*self.DERIVED, "make verify"], accepted)

    def test_a_plan_without_the_ticket_diff_section_accepts_only_the_role_lists(
        self,
    ) -> None:
        plan = {
            k: v for k, v in _diff_plan(["tests/a.py"]).items() if k != "ticket_diff"
        }

        accepted = self._accepted("qa", {"verification_plan": plan})

        self.assertEqual(accepted, [["make verify"]])
        self.assertEqual(self._accepted("code-review", {}), [["make review"]])

    def test_a_first_developer_brief_accepts_only_its_expected_diff_plan(
        self,
    ) -> None:
        """Issue #1292: a first developer derives its list only from a plan over its expected
        diff; any other plan in its brief adds nothing."""
        plan = _diff_plan(["tests/a b.py"])
        expected = {
            **plan,
            "diff_source": {
                "kind": "expected_files",
                "expected_files": ["tests/a b.py"],
            },
        }

        accepted = self._accepted(
            "developer",
            {"transition": {"next_action": "developer"}, "verification_plan": expected},
        )
        refused = self._accepted(
            "developer",
            {"transition": {"next_action": "developer"}, "verification_plan": plan},
        )

        self.assertIn(self.DERIVED, accepted)
        self.assertNotIn(self.DERIVED, refused)


class ProjectRolesContractTest(unittest.TestCase):
    def test_load_role_manifest_supports_inline_empty_list_without_adding_missing_keys(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.md"
            path.write_text(
                "---\nname: legacy\nmode: read-only\nrequired_capabilities:\n  - code-review\nrequired_resources: []\n---\n",
                encoding="utf-8",
            )
            loaded = contract.load_role_manifest(path)
            self.assertEqual(loaded["required_resources"], [])
            self.assertNotIn("tools", loaded)

            plain = Path(tmp) / "plain.md"
            plain.write_text(
                "---\nname: plain\nmode: read-only\nrequired_capabilities:\n  - code-review\n---\n",
                encoding="utf-8",
            )
            plain_loaded = contract.load_role_manifest(plain)
            self.assertNotIn("required_resources", plain_loaded)
            self.assertEqual(contract.role_required_resources(plain_loaded), ())

    def test_project_role_requires_mode_and_tools_and_forbids_write_tools_when_read_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builtin = root / ".harness/orchestration/roles"
            project = root / ".harness/roles"
            builtin.mkdir(parents=True)
            project.mkdir(parents=True)
            (builtin / "developer.md").write_text(
                "---\nname: developer\nmode: write\nrequired_capabilities:\n  - backend-development\n---\n",
                encoding="utf-8",
            )
            (builtin / "code-review.md").write_text(
                "---\nname: code-review\nmode: read-only\nrequired_capabilities:\n  - code-review\nrisk_triggers:\n"
                + "".join(
                    f"  - {trigger}\n"
                    for trigger in sorted(contract.CODE_REVIEW_REQUIRED_RISK_TRIGGERS)
                )
                + "---\n",
                encoding="utf-8",
            )
            (project / "auditor.md").write_text(
                "---\nname: auditor\nmode: read-only\ntools:\n  - Read\n  - Write\n---\n",
                encoding="utf-8",
            )
            config = {
                "provider_profiles": {
                    "p": {
                        "capabilities": ["backend-development", "code-review"],
                        "fallback": [],
                        "known_limitations": [],
                    }
                },
                "assignment_plans": {
                    "code-review": {
                        "runtimes": {"claude": {"profiles": ["p"], "model": "m", "effort": "high"}},
                    },
                    "auditor": {
                        "runtimes": {"claude": {"profiles": ["p"], "model": "m", "effort": "high"}},
                    },
                },
                "concurrency_budget": 1,
                "verification_commands": ["make lint"],
            }
            problems = contract.configuration_problems(
                config, builtin, project_roles_root=project
            )
            self.assertTrue(any("write tool" in p for p in problems), problems)

            # Fix auditor to valid read-only with Read+Bash; widening tool_policy.roles must fail
            (project / "auditor.md").write_text(
                "---\nname: auditor\nmode: read-only\ntools:\n  - Read\n  - Bash\n---\n",
                encoding="utf-8",
            )
            config["tool_policy"] = {"roles": {"auditor": ["Read", "Bash", "Edit"]}}
            problems = contract.configuration_problems(
                config, builtin, project_roles_root=project
            )
            self.assertTrue(any("exceeds manifest tools" in p for p in problems), problems)

            # Valid narrowing succeeds
            config["tool_policy"] = {"roles": {"auditor": ["Read"]}}
            problems = contract.configuration_problems(
                config, builtin, project_roles_root=project
            )
            self.assertEqual(problems, [])

    def test_resolve_allowed_tools_respects_manifest_tools_ceiling(self) -> None:
        manifest = {"name": "auditor", "mode": "read-only", "tools": ["Read", "Bash"]}
        # Absent role policy uses manifest tools, never tool_policy.modes or DEFAULT_ALLOWED_TOOLS
        self.assertEqual(
            contract.resolve_allowed_tools(
                {"tool_policy": {"modes": {"read-only": ["Read", "Grep", "Glob", "Bash"]}}},
                "auditor",
                "read-only",
                role_manifest=manifest,
            ),
            ["Read", "Bash"],
        )
        # Narrowing succeeds
        self.assertEqual(
            contract.resolve_allowed_tools(
                {"tool_policy": {"roles": {"auditor": ["Read"]}}},
                "auditor",
                "read-only",
                role_manifest=manifest,
            ),
            ["Read"],
        )
        # Widening raises ContractError
        with self.assertRaises(contract.ContractError):
            contract.resolve_allowed_tools(
                {"tool_policy": {"roles": {"auditor": ["Read", "Edit"]}}},
                "auditor",
                "read-only",
                role_manifest=manifest,
            )

    def test_project_role_helpers_match_skill_profiles_mirror(self) -> None:
        from harness import skill_profiles

        self.assertEqual(contract.ROLE_FIELDS, skill_profiles.PROJECT_ROLE_FIELDS)
        self.assertEqual(contract.ROLE_NAME_PATTERN.pattern, skill_profiles.NAME_PATTERN.pattern)
        self.assertEqual(contract.RESOURCE_KINDS, skill_profiles.RESOURCE_KINDS)
        self.assertEqual(
            contract.PROJECT_ROLE_WRITE_TOOLS, skill_profiles.PROJECT_ROLE_WRITE_TOOLS
        )
        self.assertEqual(contract.ROLE_CONTRACT_STEMS, skill_profiles.ROLE_CONTRACT_STEMS)
        self.assertEqual(contract.ROLE_MODES, skill_profiles.ROLE_MODES)

        for spec in ("sec-scan", "skill:sec-scan", "rule:tech-ru", "agent:reviewer_1"):
            self.assertEqual(
                contract.parse_resource_dependency(spec),
                skill_profiles.parse_resource_dependency(spec),
                msg=spec,
            )
        for bad_spec in ("", " ", "unknown:foo", "skill:", ":foo", "BadName", "skill:BadName"):
            with self.assertRaises(contract.ContractError, msg=bad_spec):
                contract.parse_resource_dependency(bad_spec)
            with self.assertRaises(ValueError, msg=bad_spec):
                skill_profiles.parse_resource_dependency(bad_spec)

        valid_texts = [
            "---\nname: auditor\nmode: read-only\ntools:\n  - Read\n  - Bash\n---\nBody\n",
            "---\nname: auditor\nmode: read-only\ntools:\n  - Read\nrequired_resources: []\n---\n",
            "---\nname: auditor\nmode: write\ntools:\n  - Read\n  - Write\nrequired_resources:\n  - skill:s1\n---\n",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, text in enumerate(valid_texts):
                path = Path(tmp) / f"valid_{index}.md"
                path.write_text(text, encoding="utf-8")
                self.assertEqual(
                    contract.load_role_manifest(path),
                    skill_profiles.parse_role_frontmatter_text(text, path.name),
                )
            invalid_texts = [
                "no frontmatter\n",
                "---\n  - orphan\n---\n",
                "---\ninvalid line\n---\n",
                "---\nname: a\n  - stray\n---\n",
            ]
            for index, text in enumerate(invalid_texts):
                path = Path(tmp) / f"invalid_{index}.md"
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(contract.ContractError, msg=text):
                    contract.load_role_manifest(path)
                with self.assertRaises(ValueError, msg=text):
                    skill_profiles.parse_role_frontmatter_text(text, path.name)

        cases: list[tuple[dict[str, object], str, bool]] = [
            ({"name": "auditor", "mode": "read-only", "tools": ["Read"]}, "auditor", True),
            (
                {
                    "name": "auditor",
                    "mode": "write",
                    "tools": ["Read", "Edit"],
                    "required_capabilities": ["backend-development"],
                    "risk_triggers": ["api-public-contract"],
                    "required_resources": ["skill:sec-scan", "plain-res"],
                },
                "auditor",
                True,
            ),
            ({"name": "auditor", "mode": "read-only", "tools": ["Read"], "extra": "x"}, "auditor", False),
            ({"name": "other", "mode": "read-only", "tools": ["Read"]}, "auditor", False),
            ({"name": "common", "mode": "read-only", "tools": ["Read"]}, "common", False),
            ({"name": "_common", "mode": "read-only", "tools": ["Read"]}, "_common", False),
            ({"name": "BadName", "mode": "read-only", "tools": ["Read"]}, "BadName", False),
            ({"name": "auditor", "mode": "admin", "tools": ["Read"]}, "auditor", False),
            ({"name": "auditor", "mode": "read-only"}, "auditor", False),
            ({"name": "auditor", "mode": "read-only", "tools": []}, "auditor", False),
            ({"name": "auditor", "mode": "read-only", "tools": ["Read", "Read"]}, "auditor", False),
            ({"name": "auditor", "mode": "read-only", "tools": ["Read", "Write"]}, "auditor", False),
            ({"name": "auditor", "mode": "read-only", "tools": ["Read", "Edit(src/**)"]}, "auditor", False),
            (
                {"name": "auditor", "mode": "read-only", "tools": ["Read"], "required_capabilities": []},
                "auditor",
                False,
            ),
            (
                {"name": "auditor", "mode": "read-only", "tools": ["Read"], "risk_triggers": []},
                "auditor",
                False,
            ),
            (
                {"name": "auditor", "mode": "read-only", "tools": ["Read"], "required_resources": "s1"},
                "auditor",
                False,
            ),
            (
                {"name": "auditor", "mode": "read-only", "tools": ["Read"], "required_resources": ["bad:x"]},
                "auditor",
                False,
            ),
            (
                {
                    "name": "auditor",
                    "mode": "read-only",
                    "tools": ["Read"],
                    "required_resources": ["s1", "s1"],
                },
                "auditor",
                False,
            ),
        ]
        for manifest, stem, expected_ok in cases:
            contract_problems = contract.validate_role_manifest_data(
                manifest, stem, f"{stem}.md", source="project"
            )
            profile_problems = skill_profiles.validate_project_role_manifest(
                manifest, stem, f"{stem}.md"
            )
            self.assertEqual(
                not contract_problems,
                expected_ok,
                msg=f"contract({stem}, {manifest}) -> {contract_problems}",
            )
            self.assertEqual(
                not profile_problems,
                expected_ok,
                msg=f"skill_profiles({stem}, {manifest}) -> {profile_problems}",
            )


if __name__ == "__main__":
    unittest.main()
