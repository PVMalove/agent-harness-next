"""The bugfix stages after ``developer`` and the changelog stage (#1542, R9): an accepted review
moves the batch to ``changelog``, QA waits for the fragment, ``batch changelog`` commits the
``patch``/``Fixed`` fragment as a carried candidate of the reviewed one, and a developer retry
rewinds the stage."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from harness.orchestration import coordinator
from harness.orchestration.core import git_utils
from harness.orchestration.core.utils import CoordinatorError, JsonObject

from ._bugfix_harness import RED_BODY, TARGET, BugfixBatchBase
from ._coordinator_harness import _git

ENTRY = "- **[Парсер не теряет строку]:** Последняя строка файла снова читается. (#244)"
FRAGMENT = "changelog.d/244.md"


class ChangelogStageTests(BugfixBatchBase):
    def setUp(self) -> None:
        super().setUp()
        (self.repo / "VERSION").write_text("1.4.2\n", encoding="utf-8")
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
        _git(self.repo, "add", "VERSION", "CHANGELOG.md")
        _git(self.repo, "commit", "-m", "version")
        _git(self.repo, "push", "origin", "master")
        _git(self.repo, "push", "--force", "origin", f"master:{TARGET}")

    def _developer_report(
        self, brief: JsonObject, candidate: str, changed: list[str], **overrides: object
    ) -> JsonObject:
        """The developer report that maps the red-test commit too: both follow the batch base."""
        base = self._batch_record(self.batch_id)["base_commit"]
        commits = _git(
            self.worktree, "rev-list", "--reverse", f"{base}..{candidate}"
        ).split()
        entry = brief["commit_plan"][0]["id"]
        mapping = [{"commit_sha": sha, "plan_entry_id": entry} for sha in commits]
        fields: JsonObject = {
            "commit_map": mapping,
            "dod_coverage": [{"dod_item": 1, "commits": [candidate]}],
            "divergence_justification": "the red-test commit of the diagnostician precedes the fix",
        }
        return super()._developer_report(
            brief, candidate, changed, **{**fields, **overrides}
        )

    def _stage(self, batch_id: str) -> str:
        return cast(str, self._batch_record(batch_id)["bugfix_stage"])

    def _developer_accepted(self) -> tuple[str, str]:
        batch_id, _ = self._submitted_diagnosis(RED_BODY)
        self._red_test(batch_id)
        self._decide(batch_id, "accept")
        candidate = self._accepted_candidate(batch_id)
        return batch_id, candidate

    def _reviewed(self) -> tuple[str, str]:
        batch_id, candidate = self._developer_accepted()
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")
        return batch_id, candidate

    def _entry_file(self, text: str = ENTRY) -> str:
        path = Path(self.tmp) / "entry.md"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def _changelog(self, batch_id: str, entry_file: str | None) -> JsonObject:
        return coordinator.record_changelog(
            self._args(batch=batch_id, entry_file=entry_file)
        )

    def _changed(self, batch_id: str, candidate: str) -> list[str]:
        base = self._batch_record(batch_id)["base_commit"]
        return git_utils._changed_files_between(self.repo, base, candidate)

    def test_changelog_stage_follows_the_accepted_review_and_holds_qa_back(
        self,
    ) -> None:
        batch_id, candidate = self._developer_accepted()
        self.assertEqual(self._stage(batch_id), "code-review")
        with self.assertRaises(CoordinatorError):
            self._dispatch(batch_id, "qa", candidate=candidate)

        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")

        self.assertEqual(self._stage(batch_id), "changelog")
        with self.assertRaises(CoordinatorError) as refused:
            self._dispatch(batch_id, "qa", candidate=candidate)
        self.assertIn("batch changelog", refused.exception.remedy)

    def test_changelog_stage_commits_a_patch_fixed_fragment_before_qa(self) -> None:
        batch_id, reviewed = self._reviewed()

        result = self._changelog(batch_id, self._entry_file())

        candidate = cast(str, result["candidate"])
        self.assertTrue(result["committed"])
        self.assertNotEqual(candidate, reviewed)
        self.assertEqual(self._stage(batch_id), "qa")
        self.assertEqual(
            _git(self.worktree, "show", f"{candidate}:{FRAGMENT}"),
            f"---\nbump: patch\ncategory: Fixed\n---\n\n{ENTRY}",
        )
        self.assertEqual(
            _git(self.worktree, "diff", "--name-only", reviewed, candidate), FRAGMENT
        )
        changed = self._changed(batch_id, candidate)
        self.assertNotIn("CHANGELOG.md", changed)
        self.assertNotIn("VERSION", changed)
        link = self._batch_record(batch_id)["bugfix_changelogs"][-1]
        self.assertEqual(
            (link["reviewed_candidate"], link["candidate"]), (reviewed, candidate)
        )

        self._assess(batch_id, candidate, changed)
        brief = self._reported_qa(batch_id, candidate)
        self.assertEqual(brief["candidate_commit"], candidate)
        self._decide(batch_id, "accept")
        self.assertEqual(self._stage(batch_id), "publish")

    def test_changelog_stage_reuses_an_equal_fragment_without_a_second_commit(
        self,
    ) -> None:
        batch_id, _ = self._submitted_diagnosis(RED_BODY)
        self._red_test(batch_id)
        self._decide(batch_id, "accept")
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        fragment = self.worktree / FRAGMENT
        fragment.parent.mkdir(parents=True, exist_ok=True)
        fragment.write_text(
            f"---\nbump: patch\ncategory: Fixed\n---\n\n{ENTRY}\n", encoding="utf-8"
        )
        candidate, changed = self._developer_commit("x")
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, candidate, changed)
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")

        result = self._changelog(batch_id, None)

        self.assertFalse(result["committed"])
        self.assertEqual(result["candidate"], candidate)
        self.assertEqual(_git(self.worktree, "rev-parse", "HEAD"), candidate)
        self.assertEqual(self._stage(batch_id), "qa")

    def test_changelog_stage_refuses_an_entry_without_the_ticket(self) -> None:
        batch_id, _ = self._reviewed()

        with self.assertRaises(CoordinatorError):
            self._changelog(batch_id, self._entry_file("- **[Суть]:** Текст."))
        with self.assertRaises(CoordinatorError):
            self._changelog(batch_id, None)
        self.assertEqual(self._stage(batch_id), "changelog")

    def test_changelog_stage_refuses_a_candidate_that_edits_the_changelog(self) -> None:
        batch_id, _ = self._submitted_diagnosis(RED_BODY)
        self._red_test(batch_id)
        self._decide(batch_id, "accept")
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        (self.worktree / "CHANGELOG.md").write_text(
            "# Changelog\n\n- edit\n", encoding="utf-8"
        )
        candidate, changed = self._developer_commit("x")
        self._submit(
            brief["dispatch_id"], self._developer_report(brief, candidate, changed)
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, candidate, changed)
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")

        with self.assertRaises(CoordinatorError) as refused:
            self._changelog(batch_id, self._entry_file())

        self.assertIn("CHANGELOG.md", refused.exception.message)
        self.assertEqual(self._stage(batch_id), "changelog")

    def test_changelog_stage_is_rewound_by_a_developer_retry(self) -> None:
        batch_id, candidate = self._developer_accepted()
        self._reported_review(
            batch_id,
            candidate,
            standards=(
                "warning",
                [
                    {
                        "severity": "warning",
                        "summary": "wrong value",
                        "evidence": "services/x.py:1",
                    }
                ],
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")

        batch = self._batch_record(batch_id)
        self.assertEqual(batch["next_action"], "developer-retry")
        self.assertEqual(batch["bugfix_stage"], "developer")

    def test_an_accepted_verification_moves_the_developer_stage_to_code_review(
        self,
    ) -> None:
        """#1603: a failed check, a developer retry that changes nothing and a
        verification-infrastructure retry end at an accepted verification of the same writer
        candidate. Its accept must move the stage on, or no code-review dispatch is possible."""
        batch_id, _ = self._submitted_diagnosis(RED_BODY)
        self._red_test(batch_id)
        self._decide(batch_id, "accept")
        developer = self._dispatch(batch_id, "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        changed = self._changed(batch_id, candidate)
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="failed",
                checks_run=self._checks(developer, "fail"),
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        self._submit(
            retry["dispatch_id"],
            BugfixBatchBase._developer_report(
                self,
                retry,
                candidate,
                changed,
                outcome="blocked",
                commit_map=[],
                blockers={
                    "status": "present",
                    "details": "the checks pass on the candidate; no code change is needed",
                },
            ),
        )
        self._decide(batch_id, "retry", reason_category="verification-infrastructure")
        verification = self._dispatch(batch_id, "verification", candidate=candidate)[
            "brief"
        ]
        self._start(verification["dispatch_id"], checkout=self.worktree)
        self._submit(
            verification["dispatch_id"], self._base_report(verification, "verification")
        )

        self._decide(batch_id, "accept")

        self.assertEqual(self._stage(batch_id), "code-review")
        self._assess(batch_id, candidate, changed)
        review = self._reported_review(batch_id, candidate)
        self.assertEqual(review["candidate_commit"], candidate)

    def _push_target_upstream(self, name: str = "upstream") -> str:
        """Advance ``origin/<TARGET>`` past the pinned base while QA runs."""
        (self.repo / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        _git(self.repo, "add", f"{name}.txt")
        _git(self.repo, "commit", "-m", name)
        _git(self.repo, "push", "origin", f"HEAD:{TARGET}")
        return _git(self.repo, "rev-parse", "HEAD").strip()

    def _rebaser_multi_report(self, brief: JsonObject, head: str) -> JsonObject:
        target = cast(str, brief["rebase_target_commit"])
        originals = list(cast(list[str], brief["rebaser"]["previous_commits"]))
        rebased = _git(self.worktree, "rev-list", "--reverse", f"{target}..{head}").split()
        pairs: list[JsonObject] = []
        mismatches: list[JsonObject] = []
        for original, new in zip(originals, rebased, strict=True):
            match = git_utils._patch_id(self.repo, original) == git_utils._patch_id(
                self.repo, new
            )
            pairs.append(
                {"rebased_from": original, "commit_sha": new, "patch_id_match": match}
            )
            if not match:
                mismatches.append({"rebased_from": original, "commit_sha": new})
        return self._base_report(
            brief,
            "rebaser",
            commit_sha=head,
            changed_files=git_utils._changed_files_between(self.repo, target, head),
            rebase_check={
                "rebase_target_commit": target,
                "previous_base_commit": brief["rebaser"]["previous_base_commit"],
                "rebased": pairs,
                "dropped": [],
                "patch_id_mismatches": mismatches,
                "resolved_conflicts": [],
                "generated_files": [],
                "range_diff": None,
            },
        )

    def test_qa_accept_routed_to_rebase_completes_through_risk_assess_qa_and_publish(
        self,
    ) -> None:
        """#1661: qa accept -> rebase -> risk-assessment -> qa -> publish never deadlocks."""
        self._install_rebaser()
        _git(self.repo, "push", "--force", "origin", f"master:{TARGET}")
        batch_id, _ = self._reviewed()
        changelog_result = self._changelog(batch_id, self._entry_file())
        candidate = cast(str, changelog_result["candidate"])
        changed = self._changed(batch_id, candidate)

        self._assess(batch_id, candidate, changed)
        self._reported_qa(batch_id, candidate)
        self._push_target_upstream()
        self._decide(batch_id, "accept")

        after_qa = self._batch_record(batch_id)
        self.assertEqual(after_qa["next_action"], "rebase")
        self.assertEqual(after_qa["bugfix_stage"], "qa")

        rebaser_brief = self._dispatch(batch_id, "rebaser")["brief"]
        self._start(rebaser_brief["dispatch_id"])
        rebased = self._rebased(rebaser_brief, conflict=False)
        self._submit(
            rebaser_brief["dispatch_id"],
            self._rebaser_multi_report(rebaser_brief, rebased),
        )
        self._decide(batch_id, "accept")

        after_rebase = self._batch_record(batch_id)
        self.assertEqual(after_rebase["next_action"], "risk-assessment")
        self.assertEqual(after_rebase["bugfix_stage"], "qa")

        rebased_changed = git_utils._changed_files_between(
            self.repo, after_rebase["integration_base_commit"], rebased
        )
        self._assess(batch_id, rebased, rebased_changed)
        qa_brief = self._reported_qa(batch_id, rebased)
        self.assertEqual(qa_brief["candidate_commit"], rebased)
        self._decide(batch_id, "accept")

        after_second_qa = self._batch_record(batch_id)
        self.assertEqual(after_second_qa["next_action"], "publish")
        self.assertEqual(after_second_qa["bugfix_stage"], "publish")

        publish_brief = self._dispatch(
            batch_id, "developer", purpose="publish", candidate=rebased
        )["brief"]
        self.assertEqual(publish_brief["purpose"], "publish")
        self.assertEqual(publish_brief["candidate_commit"], rebased)
