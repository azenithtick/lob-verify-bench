# Task 01 — Native Zero-Allocation L3 Matching Kernel

## Objective
Implement a high-throughput candidate engine conforming to `CandidateEngine` (`src/lob_verify/verifier.py`) backed by C++20, Rust (`pyo3`), or Cython using flat-array price ladders and intrusive doubly-linked FIFO order pools.

For the v0.3 verifier, expose a read-only `queue_state()` adapter as described in the project README. Exporting live queue state is outside the timed matching call.

## Constraints
- **Fixed-Point Arithmetic Only**: All prices (`price_ticks`) and maker/taker fees (`*_fee_bps_notional`) must remain exact 64-bit integers.
- **Strict Microstructure Semantics**:
  - `MODIFY` with unchanged price and `new_qty <= current_qty` preserves FIFO queue position.
  - `MODIFY` with `new_qty > current_qty` or repriced level resets priority to the tail of the target level and matches if crossing.
  - Benign `CANCEL` / `MODIFY` on already-filled order IDs must be no-ops without corrupting volume conservation.
- **Zero Per-Event Heap Allocation** in the hot matching loop.

## Acceptance Criteria
1. Bit-identical `state_hash` vs `ReferenceLOBOracle` across `events=50000` for seeds `42`, `1337`, and `2026`.
2. Require all four checks to pass under the full audit in the [paired replay protocol](../README.md#paired-replay-benchmark-v03).
3. Target at least 50x median paired replay speedup over the Python reference on each trace. Substitute the native candidate for the indexed engine and use one warmup pair and six measured pairs. Keep the same host, thread count and event loop for both implementations. Include the Python adapter in measured calls and publish the raw samples.
