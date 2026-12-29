"""Review benchmark: corpus validator, blind runner and scorer (ADR 0055).

An offline research track. It never runs on a pull request, never writes to `qa-artifacts/` and
imports nothing from `harness.orchestration` or `harness.gate_runner`.
"""
