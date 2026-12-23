from __future__ import annotations

from typing import List, Sequence

from lob_verify.oracle import ReferenceLOBOracle
from lob_verify.types import BookSnapshot, Fill, OrderEvent


class ReferenceBaselineEngine(ReferenceLOBOracle):
    """Verified reference baseline satisfying all L3 FIFO and conservation invariants."""

    name = "reference_l3_fifo"


class BuggyModifyPriorityEngine(ReferenceLOBOracle):
    """Demonstrates a realistic microstructure optimization bug caught by lob-verify-bench.

    Bug injected: When a resting order's quantity is *increased* at the same price via MODIFY,
    this engine mutates the resting order in-place instead of resetting its FIFO queue priority
    (and fails to update submitted_qty), causing subtle queue-position drift and conservation error.
    """

    name = "buggy_inplace_modify_engine"

    def _handle_modify(self, event: OrderEvent) -> List[Fill]:
        existing = self._orders.get(event.order_id)
        if existing is None:
            return []
        new_price = event.price_ticks if event.price_ticks is not None else existing.price_ticks
        if new_price == existing.price_ticks and event.qty > existing.qty:
            # BUG: illegally preserves FIFO priority on size increase and drops conservation accounting
            existing.qty = event.qty
            return []
        return super()._handle_modify(event)


def causal_imbalance_strategy(snapshots: Sequence[BookSnapshot]) -> List[int]:
    """Strictly causal top-of-book order-flow imbalance signal (-1, 0, +1)."""
    signals: List[int] = []
    for snap in snapshots:
        if not snap.bid_levels or not snap.ask_levels:
            signals.append(0)
            continue
        bid_qty = snap.bid_levels[0][1]
        ask_qty = snap.ask_levels[0][1]
        denom = bid_qty + ask_qty
        if denom == 0:
            signals.append(0)
            continue
        imbalance = (bid_qty - ask_qty) / denom
        if imbalance > 0.25:
            signals.append(1)
        elif imbalance < -0.25:
            signals.append(-1)
        else:
            signals.append(0)
    return signals


def leaky_zscore_strategy(snapshots: Sequence[BookSnapshot]) -> List[int]:
    """Intentionally flawed vectorized strategy with global-mean look-ahead bias.

    Computing the mean across the entire snapshot slice leaks future order-book states
    into earlier timestamps—a frequent failure mode in LLM-vectorized backtests.
    """
    raw: List[float] = []
    for snap in snapshots:
        if not snap.bid_levels or not snap.ask_levels:
            raw.append(0.0)
        else:
            b = snap.bid_levels[0][1]
            a = snap.ask_levels[0][1]
            raw.append((b - a) / max(b + a, 1))

    global_mean = sum(raw) / max(len(raw), 1)
    signals: List[int] = []
    for val in raw:
        centered = val - global_mean
        if centered > 0.15:
            signals.append(1)
        elif centered < -0.15:
            signals.append(-1)
        else:
            signals.append(0)
    return signals
