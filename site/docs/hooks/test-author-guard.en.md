# test-author-guard.py — scoped guard of the test-author subagent

## 1. Name and localization

- **Source script:** [`harness/project/hooks/test-author-guard.py`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/test-author-guard.py)
- **Translation:** the guard hook of the test-author subagent.

## 2. Full description

`test-author-guard.py` is a `PreToolUse` event hook for `Write`, `Edit`, and `Bash`, but it is not in
`settings.local.json`: the installation copies it to `.claude/hooks/`, and only the
frontmatter of the agent `.claude/agents/test-author.md` connects it. Therefore the guard acts on the calls of the
test-author subagent, while the project-wide hooks (`block-scratch-outside-docs-tasks`, `require-bounded-check`,
and the others) remain in force and fire in the same way as for any agent.

The guard allows exactly three kinds of calls:

- `Write` and `Edit` — the path after normalization lies inside [`test_paths`](../getting-started/settings/test-author.md); a symlink that leads outside
  the zone, and paths under `.git`, `.harness`, `.agents`, `.claude`, `.codex`, `.cursor`, `.gemini`, `.grok` are rejected;
- `apply_patch` in Codex — each path of the patch from the headers `*** Add File:`,
  `*** Update File:`, `*** Delete File:`, and `*** Move to:` (absolute from the payload `cwd`, parsed by the
  `apply_patch_payload.py` adapter) passes the same check as a `Write`/`Edit` path; a patch with at least
  one path outside `test_paths` gets `write_outside_test_paths`, and an unparseable patch gets
  `patch_unparseable` with a hint about which patch format to send;
- `Bash` — one call of [`.claude/hooks/run-test.sh <test-id>`](run-test.md) or
  `.claude/hooks/run-test.sh <test-id> --mutant-ref <finding_ref>` (an equivalent call through the
  trusted system `bash` is allowed); shell metacharacters, `--probe`, other arguments, and other
  commands are rejected, and a reference in a wrong format gets `mutant_ref_invalid`.

Other tools get the refusal `tool_not_allowed`. If the payload comes from another agent
(`agent_type` differs from `test-author`), the guard passes the call silently: the route of the developer and
of other agents does not change.

**Diff-guard of Python and C# tests.** The guard compares an edit of an existing `.py` file by its
syntax tree and an edit of an existing `.cs` file by the strict lexer and structural parser in
`.harness/health/isolated_runner_csharp.py`, refusing edits that weaken the tests:

- `test_function_removed` — a test function, a `test*` method or a `Test*` class (Python), or a C#
  test method/type marked with xUnit, NUnit, or MSTest attributes (`[Fact]`, `[Theory]`, `[Test]`,
  `[TestCase]`, `[TestMethod]`, `[DataTestMethod]`, `[TestFixture]`, `[TestClass]`, etc.) is gone,
  also when a patch deletes or moves the file;
- `assertion_removed` — a function or method has fewer checks. In Python, `assert`, `assert*` calls,
  `raises`, `warns`, and `fail` count (an `assert` of a constant does not). In C#, `Assert.*`,
  `ClassicAssert.*`, `StringAssert.*`, `CollectionAssert.*`, `FileAssert.*`, `DirectoryAssert.*`,
  `Debug`/`Trace`/`Contract.Assert`, `Assert*` helpers, FluentAssertions/AwesomeAssertions
  `.Should()...` chains, Shouldly, mock verifications (`.Verify*`, `.Received`, `.DidNotReceive`),
  and `[ExpectedException]` count; trivial `Assert.True(true)`, `Assert.IsTrue(true)`,
  `Assert.False(false)`, `Assert.IsFalse(false)`, and `Assert.Pass` do not;
- `parameter_case_removed` — a case of `parametrize` or `fixture(params=…)` (Python), or of C#
  `[InlineData]`, `[TestCase]`, `[DataRow]`, `[MemberData]`, `[TestCaseSource]`, `[DynamicData]`,
  `[ClassData]`, `[Values]`, or `[Range]` (including literal source elements in the same class) is
  gone or changed;
- `test_file_unparsable` — one of the versions does not parse (edits are never skipped silently);
- `edit_unresolvable` — the result of the edit cannot be computed from the call.

The guard allows a new test, a new case, and a more precise assertion. When a name is defined twice
in Python, the last definition counts, so a test cannot be shadowed by a weaker one either. The guard
does not see a weaker assertion that keeps the number of checks, `skip`, `xfail`, or an early
`return`: the review checks them. In Python, the guard also finds a list of cases by a name set in
the module or in the class body, and it resolves a shared decorator `both = pytest.mark.parametrize(…)`.
A non-literal list counts as one case, and the guard does not see later code that changes the list,
such as `del CASES[1:]`. Files of other languages are not compared.
`quality_metrics.mutation.hardening.diff_guard: false` turns the comparison off; by default it is on,
also with `mode: off`. The guard loads the comparison from
`.harness/health/isolated_runner_test_diff.py` (with its sibling `isolated_runner_csharp.py`) and
refuses with `diff_guard_unavailable` without it.

**Soft refusal.** The hook prints one `PreToolUse` JSON with `permissionDecision: deny` and the reason
`test-author: <reason>` and exits with code 0. It writes no files, changes neither the dispatch nor the ledger,
and returns no user input. Before the check of the call, the guard checks the activation again:
whether the agent is installed with the hook enabled, whether it inherits model and effort, whether `test_paths`, `test_runner`, and the write zones are valid; on
a failure, the refusal gets the reason of this check or `guard_unavailable`.

**Internal mode.** `test-author-guard.py --validate-config` prints `{"status":"ok"}` or
`{"status":"disabled","reason":"<reason>"}`. Only
[`test-author-preflight.sh`](test-author-preflight.md) calls it.

## 3. Contracts

- **Input:** The `PreToolUse` JSON in stdin with `agent_type`, `tool_name`, `tool_input`; the project root
  is taken from `CLAUDE_PROJECT_DIR`, not from the path in the call.
- **Refusal reasons (closed set):** `malformed_payload`, `write_outside_test_paths`,
  `write_path_invalid`, `patch_unparseable`, `runner_only`, `test_id_invalid`, `mutant_ref_invalid`, `tool_not_allowed`,
  `guard_unavailable`, `test_function_removed`, `assertion_removed`, `parameter_case_removed`,
  `test_file_unparsable`, `edit_unresolvable`, `diff_guard_unavailable`
  and the reasons of the activation check: `agent_missing`, `scoped_hook_unsupported`, `config_invalid`,
  `test_author_config_invalid`, `test_paths_missing`, `test_runner_missing`, `write_zone_rejected`.
- **Exit code:** always `0`.

## Source

[test-author-guard.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/test-author-guard.py),
[test_guard.py](https://github.com/PVMalove/agent-harness-next/blob/master/tests/test_author/test_guard.py),
[test_compatibility.py](https://github.com/PVMalove/agent-harness-next/blob/master/tests/test_author/test_compatibility.py),
[.harness/instructions/test-author.md](../agents/test-author.md)

## See also {#see-also}

- [Test-author settings](../getting-started/settings/test-author.md): how to enable the test author and set the test zone.
- [The test-author agent](../agents/test-author.md): the role and the limits of the subagent.
- [run-test](run-test.md): the only command available to the subagent.
- [test-author-preflight](test-author-preflight.md): the check that the guard is wired.
- [/fast-implement](../guides/fast-implement.md): where the subagent writes tests.
- [Mutation QA](../guides/mutation-qa.md): the diff-guard settings and the work with mutants.
