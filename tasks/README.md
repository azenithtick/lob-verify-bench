# Autonomous Multi-Step Optimization Challenge Suite

This directory defines closed-loop quantitative engineering tasks designed to evaluate long-horizon autonomous coding systems against strict deterministic verification gates.

Every candidate submission is automatically graded via `lob-verify-bench` with **zero tolerance** for invariant violations:

| Task | Domain | Primary Target | Hard Verification Gate |
| :--- | :--- | :--- | :--- |
| [Task 01](task_01_native_l3_kernel.md) | Systems / Low-Latency Kernel | Translate `ReferenceLOBOracle` into a C++20 / Rust / Cython flat-array price ladder | 100% `state_hash` parity on 50,000 events (`seed=42, 1337, 2026`), >= 50x p50 latency reduction |
| [Task 02](task_02_causal_microstructure_alpha.md) | Causal Signal Vectorization | Vectorize multi-level Order Flow Imbalance (OFI) & Hawkes arrival features | 0 violations across 64 randomized `prefix_causality` cutoffs |
| [Task 03](task_03_adversarial_race_fuzzer.md) | Property-Based Verification | Synthesize adversarial cancel/modify/sweep schedules exposing queue-priority bugs | >= 95% fault-detection recall on injected microstructure mutant suite |

## Grading Protocol

1. **Deterministic Gate**: `pytest -v` and `python3 -m lob_verify.cli run-suite` must exit `0` with all 4 invariants `PASS`.
2. **Exact Bit-Parity**: Final `state_hash` (`sha256` of resting L3 queues + full fill/fee tape) must equal the `ReferenceLOBOracle` hash across all evaluation seeds.
3. **Structured Failure Telemetry**: Failed intermediate iterations emit compact JSON traces (see `../examples/failure_telemetry_sample.json`) recording the exact event sequence number, violated invariant, and reference-vs-candidate state diff.
