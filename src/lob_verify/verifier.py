from __future__ import annotations

import time
from typing import Callable, List, Optional, Protocol, Sequence, Tuple

from lob_verify.audit import coverage, first_queue_difference, positions
from lob_verify.oracle import ReferenceLOBOracle
from lob_verify.types import (
    BookSnapshot,
    Fill,
    InvariantViolation,
    LatencyStats,
    OrderEvent,
    QueueState,
    VerificationReport,
)

SUITE_VERSION = "lob-verify-bench-v0.3"


class CandidateEngine(Protocol):
    """Interface that any candidate LOB matching engine under verification must satisfy."""

    name: str

    def process_event(self, event: OrderEvent) -> List[Fill]:
        ...

    def best_bid(self) -> Optional[int]:
        ...

    def best_ask(self) -> Optional[int]:
        ...

    def total_resting_qty(self) -> int:
        ...

    def conservation_balance(self) -> Tuple[int, int]:
        ...

    def queue_state(self) -> QueueState:
        ...

    def state_hash(self) -> str:
        ...


StrategyFn = Callable[[Sequence[BookSnapshot]], List[int]]


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(len(sorted_vals) * pct))
    return sorted_vals[idx]


def verify_strategy_causality(
    snapshots: Sequence[BookSnapshot],
    strategy_fn: StrategyFn,
    num_cutoffs: Optional[int] = None,
    seed: int = 42,
) -> List[InvariantViolation]:
    """Compare every nonempty proper prefix unless a sample budget is specified.

    Tests the supplied trace and deterministic, stateless callback only. Cutoff i
    includes snapshot i, so the eligible range is 0 through len(snapshots)-2.
    """
    cutoffs = positions(max(0, len(snapshots) - 1), num_cutoffs, seed)
    return _check_prefixes(snapshots, strategy_fn, cutoffs)


def _check_prefixes(
    snapshots: Sequence[BookSnapshot], strategy_fn: StrategyFn, cutoffs: Sequence[int]
) -> List[InvariantViolation]:
    violations: List[InvariantViolation] = []
    n = len(snapshots)
    full_signals = strategy_fn(snapshots)
    if len(full_signals) != n:
        violations.append(
            InvariantViolation(
                invariant="prefix_causality",
                seq=snapshots[-1].seq if n else -1,
                details={"invalid_full_length": True},
                message=f"Strategy returned {len(full_signals)} signals for {n} snapshots.",
            )
        )
        return violations

    for cutoff in cutoffs:
        prefix_signals = strategy_fn(snapshots[: cutoff + 1])
        if len(prefix_signals) != cutoff + 1:
            violations.append(
                InvariantViolation(
                    invariant="prefix_causality",
                    seq=snapshots[cutoff].seq,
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
    *,
    num_checkpoints: Optional[int] = None,
    num_cutoffs: Optional[int] = None,
    snapshot_stride: int = 5,
    audit_seed: Optional[int] = None,
) -> VerificationReport:
    """Run all deterministic invariants against a candidate LOB engine."""
    if snapshot_stride < 1:
        raise ValueError("snapshot_stride must be positive")
    if max_recorded_violations < 0:
        raise ValueError("max_recorded_violations must be nonnegative")
    # Sample by position, never by exchange sequence numbers (which may have gaps).
    audit_seed = seed if audit_seed is None else audit_seed
    selected = positions(len(events), num_checkpoints, audit_seed)
    checkpoints = selected if isinstance(selected, range) else set(selected)
    oracle = ReferenceLOBOracle()
    violations: List[InvariantViolation] = []
    invariant_status = {
        "no_crossed_book": "PASS",
        "volume_conservation": "PASS",
        "fill_queue_parity": "PASS",
        "prefix_causality": "SKIP",
    }

    snapshots: List[BookSnapshot] = []
    latencies_us: List[float] = []
    total_fills = 0

    def record(v: InvariantViolation) -> None:
        first = invariant_status[v.invariant] != "FAIL"
        invariant_status[v.invariant] = "FAIL"
        if len(violations) < max_recorded_violations:
            violations.append(v)
        elif first:
            # Preserve the first witness of each failed property when space allows.
            for i in range(len(violations) - 1, 0, -1):
                if any(w.invariant == violations[i].invariant for w in violations[:i]):
                    violations.pop(i)
                    violations.append(v)
                    break

    t_start = time.perf_counter()
    for index, event in enumerate(events):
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
        if resting < 0 or lhs_sub != rhs_acc or resting != oracle.total_resting_qty():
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
                        "oracle_resting_qty": oracle.total_resting_qty(),
                    },
                )
            )

        # Invariant 3: Exact fill & FIFO queue parity against reference oracle
        if actual_fills != expected_fills:
            slot = next(
                (
                    i
                    for i, pair in enumerate(zip(expected_fills, actual_fills))
                    if pair[0] != pair[1]
                ),
                min(len(expected_fills), len(actual_fills)),
            )
            record(
                InvariantViolation(
                    invariant="fill_queue_parity",
                    seq=event.seq,
                    message=(
                        f"Fill mismatch against L3 reference oracle "
                        f"(expected {len(expected_fills)} fills, got {len(actual_fills)})."
                    ),
                    details={
                        "slot": slot,
                        "expected": str(expected_fills[slot])
                        if slot < len(expected_fills)
                        else None,
                        "actual": str(actual_fills[slot]) if slot < len(actual_fills) else None,
                    },
                )
            )

        if (bid, ask) != (oracle.best_bid(), oracle.best_ask()):
            record(
                InvariantViolation(
                    invariant="fill_queue_parity",
                    seq=event.seq,
                    message="Best prices differ from reference.",
                    details={
                        "expected": (oracle.best_bid(), oracle.best_ask()),
                        "actual": (bid, ask),
                    },
                )
            )

        if index in checkpoints:
            expected_queue = oracle.queue_state()
            actual_queue = engine.queue_state()
            if expected_queue != actual_queue:
                record(
                    InvariantViolation(
                        invariant="fill_queue_parity",
                        seq=event.seq,
                        message="Live FIFO queue differs at checkpoint.",
                        details=first_queue_difference(expected_queue, actual_queue),
                    )
                )

        if strategy_fn is not None and index % snapshot_stride == 0:
            snapshots.append(oracle.snapshot(depth=3))

    expected_hash, actual_hash = oracle.state_hash(), engine.state_hash()
    if expected_hash != actual_hash:
        record(
            InvariantViolation(
                invariant="fill_queue_parity",
                seq=events[-1].seq if events else -1,
                message="Final state digest differs from reference.",
                details={"expected": expected_hash, "actual": actual_hash},
            )
        )

    prefix_start = time.perf_counter()
    eligible = max(0, len(snapshots) - 1)
    cutoffs = positions(eligible, num_cutoffs, audit_seed ^ 0xC0FFEE)
    if strategy_fn is not None and snapshots:
        if cutoffs:
            invariant_status["prefix_causality"] = "PASS"
        for v in _check_prefixes(snapshots, strategy_fn, cutoffs):
            record(v)
            if v.details.get("invalid_full_length"):
                # The full result is malformed, so no prefix was replayed.
                cutoffs = ()
    finished = time.perf_counter()
    prefix_elapsed = finished - prefix_start if strategy_fn is not None else 0.0
    total_elapsed = max(finished - t_start, 1e-9)
    candidate_elapsed = sum(latencies_us) / 1_000_000
    audit = {
        "seed": audit_seed,
        "queue": coverage(len(events), selected),
        "final_hash_match": actual_hash == expected_hash,
        "prefix": {
            **coverage(eligible, cutoffs),
            "snapshot_stride": snapshot_stride,
            "snapshots": len(snapshots),
            "strategy_provided": strategy_fn is not None,
            "replayed_snapshots": sum(i + 1 for i in cutoffs),
        },
    }

    latencies_us.sort()
    latency_stats = LatencyStats(
        events_processed=len(events),
        total_elapsed_s=round(total_elapsed, 6),
        events_per_sec=round(len(events) / total_elapsed, 2),
        p50_us=round(_percentile(latencies_us, 0.50), 3),
        p95_us=round(_percentile(latencies_us, 0.95), 3),
        p99_us=round(_percentile(latencies_us, 0.99), 3),
        candidate_elapsed_s=round(candidate_elapsed, 9),
        candidate_events_per_sec=round(len(events) / candidate_elapsed, 2)
        if candidate_elapsed
        else 0.0,
        overhead_s=round(max(0.0, total_elapsed - candidate_elapsed), 9),
        prefix_elapsed_s=round(prefix_elapsed, 9),
    )

    passed = all(status != "FAIL" for status in invariant_status.values())
    return VerificationReport(
        suite=SUITE_VERSION,
        engine_name=engine.name,
        seed=seed,
        events=len(events),
        passed=passed,
        invariants=invariant_status,
        total_fills=total_fills,
        state_hash=actual_hash,
        audit=audit,
        latency=latency_stats,
        violations=violations,
    )
