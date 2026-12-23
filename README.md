# lob-verify-bench

**Deterministic L3 Limit Order Book & Microstructure Backtest Verification Harness**  
Maintained by [AzenithTick Research](https://azenithtick.dev) (`research@azenithtick.dev`)

`lob-verify-bench` is a zero-dependency, deterministic testbench for validating limit order book (LOB) matching engines, microstructure backtest rewrites, and autonomous multi-step quantitative engineering loops.

---

## Why This Benchmark Exists

Optimizing event-driven quantitative backtests and L3 matching kernels (e.g., rewriting reference logic into vectorized kernels, C++/Cython/Rust extensions, or custom memory layouts) routinely fails in subtle, silent ways during long-horizon coding loops:

1. **Look-Ahead Bias & Prefix Leakage**: Vectorized indicators, rolling-window alignments, or global normalizations leak future order-book state into earlier timestamps.
2. **FIFO Queue-Position Drift**: Real matching engines preserve queue priority on same-price size reductions (`MODIFY` down), while resetting time priority on size increases (`MODIFY` up) or repricing. In-place mutations corrupt queue order and fill attribution.
3. **Volume Conservation & Crossed-Book Violations**: Cancel-after-fill races, partial-fill boundary bugs, or stale price-level pointers produce ghost liquidity, negative depth, or `best_bid >= best_ask`.
4. **IEEE-754 Floating-Point PnL Drift**: Accumulating notional values and maker/taker rebates in `float64` diverges across multi-day tick replays.

`lob-verify-bench` enforces **fixed-point integer-tick arithmetic**, checks **four hard deterministic invariants**, profiles per-event latency, and emits **structured JSON failure telemetry** pinpointing the exact event sequence number and root-cause diff.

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

Requires Python 3.9+ (zero third-party runtime dependencies; `pytest` for running the test suite).

```bash
git clone https://github.com/azenithtick/lob-verify-bench.git
cd lob-verify-bench
pip install -e ".[dev]"

# 1. Run unit & invariant verification tests
pytest -v

# 2. Run the reproducible 5,000-event verification suite + export telemetry
python3 -m lob_verify.cli run-suite --seed 42 --events 5000 --out telemetry_report.json

# 3. Verify failure detection on intentionally buggy modify-priority & look-ahead baselines
python3 -m lob_verify.cli demo-failures --seed 42 --events 2000
```

---

## Verified Baseline Output (`seed=42`, `events=5000`)

Running `python3 -m lob_verify.cli run-suite --seed 42 --events 5000` on the deterministic pure-Python reference baseline produces:

```text
=== lob-verify-bench-v0.1 | engine=reference_l3_fifo | status=PASS ===
  seed=42  events=5000  fills=2315
  throughput=17,176.6 ev/s  p50=3.12us  p95=10.33us  p99=19.88us
  [ PASS ] no_crossed_book
  [ PASS ] volume_conservation
  [ PASS ] fill_queue_parity
  [ PASS ] prefix_causality
  state_hash=sha256:2c498cb1d4f86ffa5881ac89d44901510d373c2b19ade24ddf427a878915ffd9
```

Running `python3 -m lob_verify.cli demo-failures --seed 42 --events 2000` against `BuggyModifyPriorityEngine` + `leaky_zscore_strategy` deterministically catches all three injected failure classes (`volume_conservation`, `fill_queue_parity`, and `prefix_causality`) and records exact violation sequence numbers in JSON telemetry.

---

## Autonomous Optimization Challenge Tracks

Candidate engines implement the `CandidateEngine` protocol in `src/lob_verify/verifier.py` and are graded on:

| Track | Objective | Hard Gate |
| :--- | :--- | :--- |
| **Track A — Matching Kernel Optimization** | Maximize events/sec and reduce p99 latency (e.g., Cython / C++ / Rust / flat-array price ladders) | 100% bit-exact `state_hash` parity with `ReferenceLOBOracle` |
| **Track B — Causal Signal Vectorization** | Vectorize multi-level microstructure alphas without leaking future snapshots | 0 violations across randomized `prefix_causality` cutoffs |
| **Track C — Cancel/Modify Race Hardening** | Handle bursty Hawkes arrivals, partial cancels, and queue-resetting modifies | 0 `volume_conservation` or `no_crossed_book` violations |

---

## Structured Failure Telemetry

Passing `--out telemetry_report.json` emits a deterministic JSON report containing:
- `suite`, `engine_name`, `seed`, `events`, `passed`
- Per-invariant pass/fail status (`no_crossed_book`, `volume_conservation`, `fill_queue_parity`, `prefix_causality`)
- Exact `state_hash` (`sha256` over resting L3 book + fill tape)
- Latency distribution (`events_per_sec`, `p50_us`, `p95_us`, `p99_us`)
- Ordered `violations[]` array with exact `seq`, invariant name, and expected-vs-actual state diffs

---

## License

MIT License — see [LICENSE](LICENSE).
