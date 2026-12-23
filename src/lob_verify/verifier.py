from __future__ import annotations

import random
import time
from typing import Callable, List, Optional, Protocol, Sequence, Tuple

from lob_verify.oracle import ReferenceLOBOracle
from lob_verify.types import (
    BookSnapshot,
    Fill,
    InvariantViolation,
    LatencyStats,
    OrderEvent,
    VerificationReport,
)

SUITE_VERSION = "lob-verify-bench-v0.1"


class CandidateEngine(Protocol):
    """Interface that any candidate LOB matching engine under verification must satisfy."""

    name: str

    def process_event(self, event: OrderEvent) -> List[Fill]: ...

    def best_bid(self) -> Optional[int]: ...

    def best_ask(self) -> Optional[int]: ...

    def total_resting_qty(self) -> int: ...

    def conservation_balance(self) -> Tuple[int, int]: ...

    def state_hash(self) -> str: ...


StrategyFn = Callable[[Sequence[BookSnapshot]], List[int]]


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(len(sorted_vals) * pct))
    return sorted_vals[idx]


def verify_strategy_causality(
    snapshots: Sequence[BookSnapshot],
    strategy_fn: StrategyFn,
    num_cutoffs: int = 8,
    seed: int = 42,
) -> List[InvariantViolation]:
    """Detect look-ahead bias via randomized prefix-truncation replay.

    A strictly causal strategy must produce bit-identical trading signals at every
    index i <= t_k regardless of whether the input stream is truncated at t_k or
    extends to the full horizon N.
    """
    violations: List[InvariantViolation] = []
    n = len(snapshots)
    if n < 4:
        return violations

    full_signals = strategy_fn(snapshots)
    if len(full_signals) != n:
        violations.append(
            InvariantViolation(
                invariant="prefix_causality",
                seq=n - 1,
                message=f"Strategy returned {len(full_signals)} signals for {n} snapshots.",
            )
        )
        return violations

    rng = random.Random(seed)
    cutoffs = sorted(
        {rng.randint(max(2, n // 10), n - 2) for _ in range(num_cutoffs)}
    )

    for cutoff in cutoffs:
        prefix_signals = strategy_fn(snapshots[: cutoff + 1])
        if len(prefix_signals) != cutoff + 1:
            violations.append(
                InvariantViolation(
                    invariant="prefix_causality",
                    seq=cutoff,
                    message="Strategy output length mismatch on truncated prefix.",
                    details={"cutoff": cutoff, "returned_len": len(prefix_signals)},
                )
            )
            continue

        for idx in range(cutoff + 1):
            if prefix_signals[idx] != full_signals[idx]:
                violations.append(
                    InvariantViolation(
                        invariant="prefix_causality",
                        seq=snapshots[idx].seq,
                        message=(
                            f"Look-ahead bias detected: decision at index {idx} changed "
                            f"when stream was truncated at cutoff {cutoff}."
                        ),
                        details={
                            "index": idx,
                            "cutoff": cutoff,
                            "full_signal": full_signals[idx],
                            "prefix_signal": prefix_signals[idx],
                        },
                    )
                )
                break

    return violations


def verify_engine(
    engine: CandidateEngine,
    events: Sequence[OrderEvent],
    seed: int = 42,
    strategy_fn: Optional[StrategyFn] = None,
    max_recorded_violations: int = 25,
) -> VerificationReport:
    """Run all deterministic invariants against a candidate LOB engine."""
    oracle = ReferenceLOBOracle()
    violations: List[InvariantViolation] = []
    invariant_status = {
        "no_crossed_book": "PASS",
        "volume_conservation": "PASS",
        "fill_queue_parity": "PASS",
        "prefix_causality": "PASS",
    }

    snapshots: List[BookSnapshot] = []
    latencies_us: List[float] = []
    total_fills = 0

    def record(v: InvariantViolation) -> None:
        invariant_status[v.invariant] = "FAIL"
        if len(violations) < max_recorded_violations:
            violations.append(v)

    t_start = time.perf_counter()
    for event in events:
        expected_fills = oracle.process_event(event)

        ev_t0 = time.perf_counter()
        actual_fills = engine.process_event(event)
        ev_t1 = time.perf_counter()
        latencies_us.append((ev_t1 - ev_t0) * 1_000_000.0)
        total_fills += len(actual_fills)

        # Invariant 1: No crossed book
        bid = engine.best_bid()
        ask = engine.best_ask()
        if bid is not None and ask is not None and bid >= ask:
            record(
                InvariantViolation(
                    invariant="no_crossed_book",
                    seq=event.seq,
                    message=f"Crossed or locked book detected: best_bid={bid} >= best_ask={ask}",
                    details={"best_bid": bid, "best_ask": ask},
                )
            )

        # Invariant 2: Volume conservation & non-negative depth
        lhs_sub, rhs_acc = engine.conservation_balance()
        resting = engine.total_resting_qty()
        if resting < 0 or lhs_sub != rhs_acc:
            record(
                InvariantViolation(
                    invariant="volume_conservation",
                    seq=event.seq,
                    message=(
                        f"Conservation mismatch: submitted={lhs_sub}, accounted={rhs_acc}, "
                        f"resting={resting}"
                    ),
                    details={
                        "submitted_qty": lhs_sub,
                        "accounted_qty": rhs_acc,
                        "resting_qty": resting,
                    },
                )
            )

        # Invariant 3: Exact fill & FIFO queue parity against reference oracle
        if actual_fills != expected_fills:
            record(
                InvariantViolation(
                    invariant="fill_queue_parity",
                    seq=event.seq,
                    message=(
                        f"Fill mismatch against L3 reference oracle "
                        f"(expected {len(expected_fills)} fills, got {len(actual_fills)})."
                    ),
                    details={
                        "expected_first": str(expected_fills[0]) if expected_fills else None,
                        "actual_first": str(actual_fills[0]) if actual_fills else None,
                    },
                )
            )

        if event.seq % 5 == 0:
            snapshots.append(oracle.snapshot(depth=3))

    total_elapsed = max(time.perf_counter() - t_start, 1e-9)

    # Invariant 4: Prefix-causality audit (if strategy callback is provided)
    if strategy_fn is not None:
        causal_violations = verify_strategy_causality(snapshots, strategy_fn, seed=seed)
        for v in causal_violations:
            record(v)

    latencies_us.sort()
    latency_stats = LatencyStats(
        events_processed=len(events),
        total_elapsed_s=round(total_elapsed, 6),
        events_per_sec=round(len(events) / total_elapsed, 2),
        p50_us=round(_percentile(latencies_us, 0.50), 3),
        p95_us=round(_percentile(latencies_us, 0.95), 3),
        p99_us=round(_percentile(latencies_us, 0.99), 3),
    )

    passed = all(status == "PASS" for status in invariant_status.values())
    return VerificationReport(
        suite=SUITE_VERSION,
        engine_name=engine.name,
        seed=seed,
        events=len(events),
        passed=passed,
        invariants=invariant_status,
        total_fills=total_fills,
        state_hash=engine.state_hash(),
        latency=latency_stats,
        violations=violations,
    )
