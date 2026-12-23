# Task 03 — Adversarial Microstructure Race Fuzzer

## Objective
Build a deterministic, seed-reproducible adversarial order-flow generator that synthesizes minimal failing event sequences for buggy LOB engines (e.g., `BuggyModifyPriorityEngine`, broken sweep loops, off-by-one partial cancels, and locked-book edge cases).

## Requirements
- Support delta-debugging / sequence shrinking: reduce a 5,000-event failing stream to the shortest valid sequence (typically <= 12 events) that reproduces the exact invariant violation.
- Export shrunk counterexamples in the `lob-verify-bench` JSON telemetry schema.

## Acceptance Criteria
1. Detect and shrink counterexamples for at least 95% of an injected mutant suite covering queue priority, conservation, crossed-book, and fee-rounding faults.
2. Re-run each shrunk sequence against the clean oracle and verify all applicable engine invariants. Record skipped strategy checks explicitly.
3. Freeze a test corpus and clean controls before running the fuzzer. Report the number of distinct mutants caught and reduced, the total number evaluated and the number of clean controls incorrectly flagged.
