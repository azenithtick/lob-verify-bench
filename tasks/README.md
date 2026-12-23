# Autonomous Multi-Step Optimization Challenge Suite

This directory defines closed-loop quantitative engineering tasks designed to evaluate long-horizon autonomous coding systems against strict deterministic verification gates.

These tasks describe research targets. The bundled CLI exercises the reference and indexed baselines. A native engine, a vectorized signal pipeline and a private mutation corpus each require their own integration before a candidate can be scored. The figures below are proposed acceptance thresholds.

| Task | Domain | Primary Target | Proposed Acceptance Gate |
| :--- | :--- | :--- | :--- |
| [Task 01](task_01_native_l3_kernel.md) | Systems / Low-Latency Kernel | Translate `ReferenceLOBOracle` into a C++20 / Rust / Cython flat-array price ladder | Full audit and >= 50x median paired replay speedup per 50,000-event trace for seeds 42, 1337 and 2026 |
| [Task 02](task_02_causal_microstructure_alpha.md) | Causal Signal Vectorization | Vectorize multi-level Order Flow Imbalance (OFI) & Hawkes arrival features | 64 sampled prefix checks, all short-trace prefixes, signal parity and >= 20x speedup |
| [Task 03](task_03_adversarial_race_fuzzer.md) | Property-Based Verification | Synthesize adversarial cancel/modify/sweep schedules exposing queue-priority bugs | >= 95% fault-detection recall on injected microstructure mutant suite |

## Proposed Grading Protocol

1. Run the repository tests. Wire the submitted implementation into the evaluator and record its source revision. Running the default CLI on the reference alone provides no evidence about a candidate.
2. Run the task-specific checks. For engine submissions require all four invariants to pass, with full coverage and exact final digest parity. For vectorized signal submissions compare decisions with the event-driven reference before measuring speed.
3. Retain the inputs, budgets, raw timings and failures for every attempt. Report the numerator and denominator for detection rates and false alarms on clean controls. The [failure report](../examples/failure_telemetry_sample.json) shows the verifier's diagnostics.
