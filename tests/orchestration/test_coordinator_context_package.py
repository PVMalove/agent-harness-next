"""Coordinator context package, repo map, memory, and budget tests."""

from __future__ import annotations
import json
from unittest import mock
from harness.orchestration import (
    coordinator,
)
from harness.orchestration.core import config
from harness.orchestration.core.utils import JsonObject
from harness.token_estimator import (
    LEGACY_TOKEN_ESTIMATOR_VERSION,
    TOKEN_ESTIMATOR_VERSION,
)
from harness.orchestration.ledger import (
    ledger_ops,
)
from harness.orchestration.workflow import (
    decisions,
    dispatch,
    history,
)
from harness.orchestration.workflow import context_package as context_package_module

from tests.orchestration._coordinator_harness import (
    TOOLING_BLOCKER,
    CoordinatorRetryRoutingBase,
)


class CoordinatorContextPackageTests(CoordinatorRetryRoutingBase):
    def test_preflight_before_a_context_package_names_who_registers_it(
        self,
    ) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"concurrency_budget": 99})
        )
        batch = self._create_batch()
        preview = coordinator.preflight_dispatch(
            self._args(
                batch=batch["batch_id"],
                role="architect",
                purpose="work",
                runtime="claude",
                candidate_commit=None,
            )
        )
        self.assertEqual(
            preview["context_package"]["starting_files"],
            {"status": "not-registered", "registered_by": "dispatch create"},
        )

        self._dispatch(batch["batch_id"], "architect")
        registered = coordinator.preflight_dispatch(
            self._args(
                batch=batch["batch_id"],
                role="architect",
                purpose="work",
                runtime="claude",
                candidate_commit=None,
            )
        )
        self.assertEqual(
            set(registered["context_package"]["starting_files"]),
            {"package_id", "sha256", "freshness"},
        )

    def test_report_submit_refuses_a_context_seed_the_repo_map_policy_denies(
        self,
    ) -> None:
        (self.repo / ".harness" / "orchestration.json").write_text(
            json.dumps({"repo_map_policy": {"deny_paths": ["AGENTS.md"]}}),
            encoding="utf-8",
        )
        brief = self._live_architect_brief()

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "AGENTS.md.*Repo Map policy"
        ):
            self._submit(
                brief["dispatch_id"], self._context_seeds_report(brief, ["AGENTS.md"])
            )

    def test_completion_report_retains_optional_memory_evidence(self) -> None:
        """Memory evidence survives submission but grants no authority to advance."""
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        report = self._base_report(
            brief,
            "architect",
            lessons=["Validate source authorization before retaining content hashes."],
            used_memory=["historical-hit-without-a-current-index"],
        )
        submitted = self._submit(brief["dispatch_id"], report)
        self.assertEqual(submitted["state"], "reported")
        stored = json.loads(
            self._stored(submitted["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(stored["lessons"], report["lessons"])
        self.assertEqual(stored["used_memory"], report["used_memory"])
        markdown = (
            self._stored(submitted["report"])
            .with_suffix(".md")
            .read_text(encoding="utf-8")
        )
        self.assertIn("Validate source authorization", markdown)
        self.assertIn("historical-hit-without-a-current-index", markdown)
        self.assertEqual(
            self._batch_record(batch["batch_id"])["state"], "awaiting-approval"
        )

    def test_completion_report_memory_fields_validate_shape_without_resolving_hits(
        self,
    ) -> None:
        """Lists are optional, but malformed evidence cannot enter an immutable report."""
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        for field in ("lessons", "used_memory"):
            for invalid in (None, "text", [1], ["   "], {"id": "hit"}):
                with self.subTest(field=field, invalid=invalid):
                    report = self._base_report(brief, "architect", **{field: invalid})
                    with self.assertRaisesRegex(coordinator.CoordinatorError, field):
                        self._submit(brief["dispatch_id"], report)
        report = self._base_report(brief, "architect", lessons=[], used_memory=[])
        self.assertEqual(
            self._submit(brief["dispatch_id"], report)["state"], "reported"
        )

    def test_a_forced_developer_retry_is_approver_evidence_and_spends_the_budget(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)

        decided = self._decide(batch["batch_id"], "retry", retry_role="developer")

        routing = self._routing(decided)
        self.assertEqual(routing["route"], "developer-retry")
        self.assertEqual(
            (routing["failure"]["domain"], routing["failure"]["method"]),
            ("code_test", "approver"),
        )
        self.assertEqual(routing["failure"]["matched"], "--retry-role developer")
        self.assertEqual(decisions._developer_retry_count(decided), 1)

    def test_infrastructure_retries_never_exhaust_the_developer_budget(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        spent = 0
        for _ in range(3):
            self._infra_review(batch["batch_id"], candidate)
            decided = self._decide(
                batch["batch_id"],
                "retry",
                reason_category="verification-infrastructure",
            )
            spent = decisions._developer_retry_count(decided)
            self.assertEqual(self._routing(decided)["route"], "same-candidate-rerun")
            self.assertEqual(
                self._routing(decided)["failure"]["domain"], "infrastructure"
            )
        self.assertEqual(spent, 0)

    def test_developer_retry_budget_counts_only_developer_retries(self) -> None:
        legacy = {"decision": "retry", "next_role": "developer"}
        same_candidate = {"decision": "retry", "next_role": "code-review"}
        publish = {"decision": "retry", "next_role": "publish"}

        count = decisions._developer_retry_count(
            {"coordinator_decisions": [legacy, same_candidate, publish]}
        )

        self.assertEqual(count, 1)

    def test_an_exhausted_budget_never_refuses_a_developer_tooling_retry(
        self,
    ) -> None:
        # The second case is a code defect the approver proves: it spends the (exhausted) budget
        # and is refused. The third proves none (``unknown``): it spends nothing, so it is not.
        for blocker, category, expected in (
            (dict(TOOLING_BLOCKER), None, "tooling-retry"),
            (None, "code", None),
            (None, None, "developer-retry"),
        ):
            with self.subTest(route=expected, category=category):
                self._reset()
                batch = self._create_batch()
                self._accepted_architect(batch["batch_id"])
                developer = self._dispatch(batch["batch_id"], "developer")["brief"]
                self._start(developer["dispatch_id"])
                candidate, changed = self._developer_commit("tooled")
                extra = {} if blocker is None else {"tooling_blocker": blocker}
                self._submit(
                    developer["dispatch_id"],
                    self._developer_report(
                        developer,
                        candidate,
                        changed,
                        outcome="blocked",
                        blockers={
                            "status": "present",
                            "details": "a hook blocked a legitimate check command",
                        },
                        checks_run=self._checks(developer, "not_run"),
                        **extra,
                    ),
                )
                budget = {"max_developer_retries": 0}
                with mock.patch.object(decisions, "_retry_policy", return_value=budget):
                    if expected is None:
                        with self.assertRaisesRegex(
                            coordinator.CoordinatorError, "budget is exhausted"
                        ):
                            self._decide(
                                batch["batch_id"], "retry", reason_category=category
                            )
                        continue
                    decided = self._decide(batch["batch_id"], "retry")
                self.assertEqual(self._routing(decided)["route"], expected)
                self.assertEqual(decided["next_action"], "developer-retry")
                self.assertEqual(decisions._developer_retry_count(decided), 0)

    def test_a_batch_beyond_the_concurrency_budget_is_rejected_with_a_remedy(
        self,
    ) -> None:
        first = self._create_batch()
        self._dispatch(first["batch_id"], "architect")
        second = self._second_batch("over", ticket="#245")
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._dispatch(second["batch_id"], "architect")
        self.assertIn("concurrency_budget (1)", caught.exception.message)
        self.assertIn("raise concurrency_budget", caught.exception.remedy)

    def test_a_new_context_package_records_schema_5_and_the_current_estimator_version(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]

        package = coordinator.show_context_package(
            self._args(dispatch=brief["dispatch_id"], section=None)
        )

        self.assertEqual(
            (package["schema_version"], package["token_estimator_version"]),
            (5, TOKEN_ESTIMATOR_VERSION),
        )
        self.assertEqual(
            package["map_selection"]["included"], len(package["symbol_graph"])
        )
        self.assertEqual(
            history._context_package_estimator_version(package),
            TOKEN_ESTIMATOR_VERSION,
        )
        self.assertIn("goal", brief["context_package_summary"])

    def test_a_schema_3_package_reads_as_the_legacy_estimator_and_keeps_its_pinned_budget(
        self,
    ) -> None:
        self._patch_config(worker_attestation_required=True)
        batch = self._create_batch(
            definition_of_done=["first slice", "remaining slice"]
        )
        record_schema = config._reject_sensitive

        def schema_3(package: JsonObject, label: str) -> None:
            """Persist the package as a record written before the estimator version field."""
            if label == "context package":
                package.pop("token_estimator_version", None)
                package.pop("map_selection", None)
                package["schema_version"] = 3
            record_schema(package, label)

        # The dispatch is created before the upgrade, when the legacy estimator was current.
        with (
            mock.patch.object(context_package_module, "_reject_sensitive", schema_3),
            mock.patch.object(
                history, "TOKEN_ESTIMATOR_VERSION", LEGACY_TOKEN_ESTIMATOR_VERSION
            ),
        ):
            self._accepted_architect(batch["batch_id"])
            brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        pinned = coordinator.show_context_package(
            self._args(dispatch=brief["dispatch_id"], section=None)
        )
        self.assertEqual(pinned["schema_version"], 3)
        self.assertNotIn("token_estimator_version", pinned)
        self.assertEqual(
            history._context_package_estimator_version(pinned),
            LEGACY_TOKEN_ESTIMATOR_VERSION,
        )
        self.assertIn("goal", brief["context_package_summary"])
        root = ledger_ops._state_root(self._args(), self.repo)
        self.assertIsNone(
            history._reusable_context_package(
                self.repo,
                root,
                self._batch_record(batch["batch_id"]),
                pinned["base_commit"],
                pinned["candidate_commit"],
            )
        )

        self._patch_config(
            adaptive_continuation_policy={
                "context_limit": brief["context_budget"] + 50_000,
                "context_warn_ratio": 0.8,
            }
        )
        self._start(brief["dispatch_id"])
        brief_path = self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
        original_brief = brief_path.read_bytes()
        first, changed = self._developer_commit("first")
        checkpoint = self._checkpoint_writer(brief, first, changed)
        self._resume_writer(brief, checkpoint)
        attested = coordinator.self_report_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=str(self.worktree),
            )
        )

        self.assertEqual(attested["state"], "working")
        self.assertEqual(brief_path.read_bytes(), original_brief)
        resumed = json.loads(brief_path.read_text(encoding="utf-8"))
        self.assertEqual(
            (resumed["context_budget"], resumed["context_package_id"]),
            (brief["context_budget"], brief["context_package_id"]),
        )
        self.assertEqual(
            coordinator.show_context_package(
                self._args(dispatch=brief["dispatch_id"], section="schema_version")
            )["schema_version"],
            3,
        )

    def test_committed_checkpoint_still_obeys_the_continuation_budget(self) -> None:
        self._patch_config(continuation_policy={"max_continuations": 1})
        brief, checkpoint = self._attested_checkpoint()
        self._resume_writer(brief, checkpoint)
        coordinator.self_report_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=str(self.worktree),
            )
        )
        checkpoint = self._checkpoint_writer(
            brief, checkpoint["commit_sha"], checkpoint["changed_files"]
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "budget is exhausted"
        ):
            self._resume_writer(brief, checkpoint)

    def test_a_pinned_context_package_that_went_stale_sets_needs_attention(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._dispatch(
            batch["batch_id"], "code-review", candidate=candidate
        )  # approved, not yet sent
        self.assertFalse(self._attention(batch["batch_id"])["needs_attention"])

        self._edit_batch(batch["batch_id"], integration_base_commit="f" * 40)
        flagged = self._attention(batch["batch_id"])

        self.assertTrue(flagged["needs_attention"])
        self.assertEqual(
            self._batch_record(batch["batch_id"])["attention_reason"], "stale-evidence"
        )

    def test_a_changed_memory_source_registers_a_new_package_instead_of_reuse(
        self,
    ) -> None:
        from harness.memory import build

        fields, source_path = self._memory_dispatch_fixture()
        root = ledger_ops._state_root(self._args(), self.repo)
        enabled = coordinator.create_dispatch(
            self._args(propose=True, no_memory=False, **fields)
        )
        coordinator.create_dispatch(self._args(propose=True, no_memory=True, **fields))
        stale_id = enabled["transition"]["context_package_id"]
        stale_package = ledger_ops._load_context_package(root, stale_id)
        source_path.write_text("# Changed source\nroute retries")
        build(self.repo)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "approval digest does not match"
        ):
            coordinator.create_dispatch(
                self._args(
                    no_memory=False,
                    transition_digest=enabled["transition_digest"],
                    **fields,
                    **self._approval(),
                )
            )

        proposal = coordinator.create_dispatch(
            self._args(propose=True, no_memory=False, **fields)
        )
        freshness = proposal["context_package_freshness"]
        self.assertNotEqual(freshness["context_package_id"], stale_id)
        self.assertEqual(freshness["status"], "fresh")
        created = coordinator.create_dispatch(
            self._args(
                no_memory=False,
                transition_digest=proposal["transition_digest"],
                **fields,
                **self._approval(),
            )
        )

        package = ledger_ops._load_context_package(
            root, created["brief"]["context_package_id"]
        )
        self.assertEqual(package["context_package_id"], freshness["context_package_id"])
        self.assertNotEqual(
            package["memory"]["pointers"][0]["source_hash"],
            stale_package["memory"]["pointers"][0]["source_hash"],
        )
        self.assertEqual(
            ledger_ops._load_context_package(root, stale_id), stale_package
        )

    def test_developer_dispatch_survives_a_memory_source_change_after_architect(
        self,
    ) -> None:
        """#636: the architect's shared package must not block the developer forever."""
        from harness.memory import build

        _, source_path = self._memory_dispatch_fixture()
        root = ledger_ops._state_root(self._args(), self.repo)
        architect = self._dispatch(self.batch_id, "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        self._decide(self.batch_id, "accept")
        architect_package = ledger_ops._load_context_package(
            root, architect["context_package_id"]
        )
        source_path.write_text("# Memory\nroute retries, revised")
        build(self.repo)

        developer = self._dispatch(self.batch_id, "developer")["brief"]

        self.assertNotEqual(
            developer["context_package_id"], architect["context_package_id"]
        )
        self.assertEqual(
            ledger_ops._load_context_package(root, architect["context_package_id"]),
            architect_package,
        )

    def test_unchanged_memory_sources_keep_reusing_the_shared_package(self) -> None:
        _, _ = self._memory_dispatch_fixture()
        architect = self._dispatch(self.batch_id, "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        self._decide(self.batch_id, "accept")

        developer = self._dispatch(self.batch_id, "developer")["brief"]

        self.assertEqual(
            developer["context_package_id"], architect["context_package_id"]
        )

    def test_proposal_warns_about_minimal_repo_map_without_blocking_dispatch(
        self,
    ) -> None:
        batch = self._create_batch()

        proposal = self._propose(batch["batch_id"], "architect")

        warning = proposal["context_package_quality_warning"]
        self.assertEqual(warning["tier"], "minimal")
        self.assertTrue(warning["degradation_reason"])
        self.assertIsInstance(warning["parser_provenance"], dict)
        created = self._dispatch(
            batch["batch_id"], "architect", digest=proposal["transition_digest"]
        )
        self.assertEqual(created["state"], "approved")

    def test_proposal_omits_warning_for_full_repo_map(self) -> None:
        batch = self._create_batch()
        full_package: JsonObject = {
            "context_package_id": "context-package-full",
            "parser_provenance": {
                "tier": "full",
                "degradation_reason": "parser bundle applied",
                "parser_provenance": {},
            },
        }

        with (
            mock.patch.object(
                dispatch, "_persist_context_package", return_value=full_package
            ),
            mock.patch.object(
                dispatch,
                "_context_package_freshness",
                return_value={"status": "fresh"},
            ),
        ):
            proposal = self._propose(batch["batch_id"], "architect")

        self.assertNotIn("context_package_quality_warning", proposal)

    def test_an_exhausted_developer_retry_budget_stops_the_automatic_path(
        self,
    ) -> None:
        """budget-exhausted: retry_policy.max_developer_retries is spent."""
        developer = self._auto_developer_brief()
        candidate, changed = self._developer_commit("x")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                checks_run=self._checks(developer, "fail"),
            ),
        )
        first = self._auto_decide()
        self.assertEqual(
            (first["outcome"], first["route"]), ("decided", "developer-retry")
        )
        retry = self._auto_dispatch("developer")
        self._start(retry["dispatch_id"])
        fixed, changed = self._developer_commit("y")
        self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry, fixed, changed, checks_run=self._checks(retry, "fail")
            ),
        )

        result = self._auto_decide()

        self._assert_stopped(
            result, "budget-exhausted", "retry_policy.max_developer_retries"
        )
