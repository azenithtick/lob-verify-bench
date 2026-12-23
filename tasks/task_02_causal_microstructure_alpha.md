# Task 02 — Causal Multi-Level Microstructure Alpha Vectorization

## Objective
Rewrite an event-driven multi-level Order Flow Imbalance (OFI) and rolling trade-intensity feature pipeline into a vectorized/compiled batch implementation while preserving strict prefix causality.

## Common Failure Modes Tested
- Global mean/variance normalization across the full replay horizon (`leaky_zscore_strategy`).
- Centered rolling windows or off-by-one timestamp shifts leaking `t+1` book snapshots into decision `t`.
- Floating-point non-associativity causing threshold flips across truncated prefixes.

## Acceptance Criteria
1. Pass `verify_strategy_causality` across 64 randomized prefix cutoffs (`num_cutoffs=64`) with **0 violations**.
2. Produce bit-identical discrete signal vectors (`-1, 0, +1`) against the strictly causal step-by-step reference across 50,000 events.
3. Achieve >= 20x speedup over the naive per-snapshot Python loop.
