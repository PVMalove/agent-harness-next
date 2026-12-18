---
id: DO01
title: Build Provenance and Artifact Promotion
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A69
---
# Build Provenance and Artifact Promotion

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [DO02 · Canary Analysis and Release Decisions](DO02-canary-analysis-and-release-decisions.md)
- [DO03 · Kubernetes Rolling Capacity and Rollback](DO03-kubernetes-rolling-capacity-and-rollback.md)

Several environments release a container built by CI.
Make the production decision depend on the verified
artifact and the build that produced it, even if a
registry tag later changes.

See [A69 · GitOps Deployment and CI/CD](../A69-gitops-deployment-and-ci-cd.md).

## Normative Rules

- The build must publish an immutable artifact digest
  and verifiable provenance.
- Release policy must identify the expected
  repository, revision, builder and permitted build
  configuration.
- The verifier must obtain its trust policy
  independently of the artifact under review.

## Boundary Constraints

A valid signature establishes a relationship to a
signer.
Check that the signer may attest for this builder and
that the statement names the candidate digest.
Evaluate source identity and external parameters
against release policy.
Keep runtime secrets outside build evidence.

## Example

```text
reviewed revision R -> trusted build -> digest D
provenance subject D -> identity and source checks
staging tests for D -> production manifest pins D
```

Resolve the digest once and record it with the test
report.
Promote that digest across environments.
Keep deployment configuration under its own revision.
For multi-platform images verify that the evidence
covers the index or platform manifest selected by the
deployment.

### Failure exercise

Retag a test image after staging and submit the
original evidence with the new digest.
Repeat with a correctly signed statement for an
unauthorized repository.
Exercise the policy when the evidence store is
unavailable.

### Recovery and acceptance

Block the candidate and retain the last verified
release.
Restore access to the original verification material
and rerun the checks against the exact digest.
Rebuilding creates another candidate that requires
its own evidence.

## Trade-offs

An independent verifier reduces reliance on a single
pipeline.
Trust policy and key rotation require maintenance.
Offline verification needs retained public material
and a defined freshness policy.

## Verification Signals

- Inspect the digest actually running, its source
  revision and the policy decision.
- Check rollback access to the previous image.
- Confirm that a missing statement, wrong subject and
  untrusted builder each fail independently.

### Technical reference

[Build Provenance and Artifact Promotion — source documentation](https://slsa.dev/spec/v1.2/verifying-artifacts)

## Anti-Patterns

- Promoting a mutable tag after testing a different
  digest.
- Trusting a builder allowlist supplied by the same
  unreviewed change that it approves.
