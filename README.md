# lob-verify-bench

[![Verification CI](https://github.com/azenithtick/lob-verify-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/azenithtick/lob-verify-bench/actions/workflows/ci.yml)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-black)
![License: MIT](https://img.shields.io/badge/license-MIT-black)

**Deterministic L3 Limit Order Book & Microstructure Backtest Verification Harness**  
Maintained by [AzenithTick Research](https://azenithtick.dev) (`research@azenithtick.dev`)

`lob-verify-bench` is a zero-dependency, deterministic testbench for validating limit order book (LOB) matching engines, microstructure backtest rewrites, and autonomous multi-step quantitative engineering loops.

---

## Why This Benchmark Exists

Optimizing event-driven quantitative backtests and L3 matching kernels (e.g., translating reference oracles into indexed data structures, vectorized kernels, or C++/Rust/Cython extensions) routinely fails silently during long-horizon optimization loops:

1. **Look-Ahead Bias & Prefix Leakage**: Vectorized indicators, rolling-window alignments, or global normalizations leak future order-book state into earlier timestamps.
2. **FIFO Queue-Position Drift**: The FIFO policy in this benchmark preserves queue priority on same-price size reductions (`MODIFY` down), while resetting time priority on size increases (`MODIFY` up) or repricing. In-place mutations corrupt queue order and fill attribution.
3. **Volume Conservation & Crossed-Book Violations**: Cancel-after-fill races, partial-fill boundary bugs, or stale price-level pointers produce ghost liquidity, negative depth, or `best_bid >= best_ask`.
4. **IEEE-754 Floating-Point PnL Drift**: Accumulating notional values and maker/taker rebates in `float64` diverges across multi-day tick replays.

`lob-verify-bench` enforces **fixed-point integer-tick arithmetic**, checks **four named properties**, profiles per-event latency, and emits **structured JSON failure telemetry** with the observed sequence number and diagnostic details.

---

## Architecture

```text
Seeded Hawkes-Style        ┌────────────────────────────┐
L3 Order Flow Stream ─────▶│ Exact L3 FIFO Oracle       │───┐
(ADD/CANCEL/MODIFY/MKT)    │ (Integer Ticks & Fees)     │   │
         │                 └────────────────────────────┘   ▼
         │                 ┌────────────────────────────┐  ┌──────────────────────────┐
         └────────────────▶│ Candidate Engine Under Test│──▶│ Deterministic Verifier   │
                           └────────────────────────────┘  │ - no_crossed_book        │
                                                           │ - volume_conservation    │
                           ┌────────────────────────────┐  │ - fill_queue_parity      │
                           │ Strategy / Signal Callback │──▶│ - prefix_causality       │
                           └────────────────────────────┘  └────────────┬─────────────┘
                                                                        ▼
                                                           telemetry_report.json
```

---

## Quickstart

Requires Python 3.9+ (zero third-party runtime dependencies; `pytest` for tests).

```bash
git clone https://github.com/azenithtick/lob-verify-bench.git
cd lob-verify-bench
pip install -e ".[dev]"

# 1. Run all deterministic unit & parity tests
pytest -v

# 2. Head-to-head verification & throughput benchmark (Reference vs Indexed Heap Engine)
python3 -m lob_verify.cli compare --seed 42 --events 10000

# 3. Export structured JSON telemetry for a single run
python3 -m lob_verify.cli run-suite --engine indexed --seed 42 --events 5000 --out telemetry_report.json

# 4. Verify failure detection on intentionally buggy modify-priority & look-ahead baselines
python3 -m lob_verify.cli demo-failures --seed 42 --events 2000 --out examples/failure_telemetry_sample.json
```

---

## Audit contract (suite v0.2)

- The default compares every fill, best prices, resting volume and every live FIFO queue after each event. Candidates implement `queue_state()` as a mapping from `(Side, price_ticks)` to ordered tuples of `(order_id, remaining_qty)`. Exclude inactive tombstones and empty levels. Inspections must be read-only. All runs independently compare the final digest to the oracle, including `run-suite`.
- The strategy receives top-three-level **oracle** snapshots at positions 0, 5, 10, ... by default. Set `--snapshot-stride 1` for event resolution. The default checks every nonempty proper prefix of that snapshot stream, including the first. A missing callback or fewer than two snapshots yields `SKIP` for causality unless an output shape is invalid. `passed` means no failed checks. Require all four statuses to be `PASS` for a complete run.
- These are differential tests on one trace under a deterministic, stateless strategy and an honest state exporter. They cannot certify all possible inputs, data availability outside the callback, other venues' priority rules, or unobserved internal state.
- Checking the entire live book is proportional to its size per event. For a linear-time strategy, checking all prefixes costs quadratic time in snapshot count. For a bounded run use positive budgets, e.g.

```bash
python3 -m lob_verify.cli run-suite --engine indexed --seed 42 --events 10000 \
  --checkpoints 128 --cutoffs 64 --audit-seed 17 --out telemetry_report.json
```

Budgets draw uniform positions **without replacement** and saturate at the eligible count. `--audit-seed` defaults to the trace seed. Choose separate seeds for repeated audits of a fixed trace. The prefix stream uses the audit seed XOR `0xC0FFEE`. JSON `audit` gives mode, coverage, zero-based sampled positions (null for complete coverage), prefix-only replay volume and the final digest comparison. A sampled pass can miss short deviations. Use the full default for regression tests.

### Timing

`latency.events_per_sec` includes the oracle, the candidate, all enabled checks, snapshots, final digest and prefix runs. It excludes data generation and report formatting. `candidate_events_per_sec` divides event count by the sum of individually timed candidate calls. `overhead_s` is the remaining elapsed time, including `prefix_elapsed_s`. The per-call percentiles include timer and Python-call effects. After successful verification, `compare` also times one fresh standalone replay per engine, validating the digest outside that timer. Use repeated, order-balanced trials for performance claims.

## Historical v0.1 benchmark (`seed=42`, `events=10,000`, `fills=4,767`)

These historical harness rates exclude prefix testing and digest construction and used no intermediate FIFO comparisons. They do not measure standalone kernel speed. Comparing the baseline `ReferenceLOBOracle` against `IndexedHeapLOBEngine` (lazy-deleted min/max price heaps, O(1) incremental volume tracking, tombstoned O(1) cancellations):

| Engine | Harness Throughput | Speedup | Invariants (4/4) | `state_hash` Parity |
| :--- | ---: | ---: | :---: | :---: |
| `reference_l3_fifo` | 9,984.4 ev/s | 1.00x | PASS | `sha256:e1d0e3ae...b0434` |
| `indexed_heap_l3_fifo` | **46,413.0 ev/s** | **4.65x** | **PASS** | **Exact Match (`True`)** |

Running `demo-failures` against `BuggyModifyPriorityEngine` + `leaky_zscore_strategy` deterministically flags `volume_conservation`, `fill_queue_parity`, and `prefix_causality` and exports exact sequence-level diffs (see [`examples/failure_telemetry_sample.json`](examples/failure_telemetry_sample.json)).

---

## Autonomous Optimization Challenge Tasks

See [`tasks/README.md`](tasks/README.md) for full closed-loop task specifications designed for long-horizon coding agents:

- **[Task 01 — Native Zero-Allocation L3 Kernel](tasks/task_01_native_l3_kernel.md)**: Translate the fixed-point oracle into C++20/Rust/Cython flat-array ladders targeting >= 50x speedup with 100% `state_hash` parity.
- **[Task 02 — Causal Microstructure Alpha Vectorization](tasks/task_02_causal_microstructure_alpha.md)**: Vectorize multi-level OFI & arrival features with 0 violations across 64 randomized `prefix_causality` cutoffs.
- **[Task 03 — Adversarial Race Fuzzer](tasks/task_03_adversarial_race_fuzzer.md)**: Synthesize and delta-shrink minimal failing event sequences exposing subtle queue-priority and conservation faults.

---

## Structured Failure Telemetry

See [`examples/failure_telemetry_sample.json`](examples/failure_telemetry_sample.json) for an actual exported telemetry trace containing:
- `suite`, `engine_name`, `seed`, `events`, `passed`
- Per-invariant PASS/FAIL/SKIP matrix (`no_crossed_book`, `volume_conservation`, `fill_queue_parity`, `prefix_causality`)
- Exact `state_hash` (`sha256` over resting L3 queues + fill/fee tape)
- Latency percentiles (`events_per_sec`, `p50_us`, `p95_us`, `p99_us`)
- Bounded `violations[]` list with `seq`, invariant name and diagnostics, plus `audit` coverage

---

## License

MIT License — see [LICENSE](LICENSE).
