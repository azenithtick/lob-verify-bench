"""Sampling policies shared by the two finite-trace audits."""
from __future__ import annotations

import random
from typing import Optional, Sequence

from lob_verify.types import QueueState


def positions(size: int, budget: Optional[int], seed: int) -> Sequence[int]:
    """All positions by default, otherwise a uniform subset without replacement."""
    if budget is not None and budget < 1:
        raise ValueError("audit budgets must be positive or None (all)")
    if budget is None or budget >= size:
        return range(size)
    return sorted(random.Random(seed).sample(range(size), budget))


def coverage(size: int, selected: Sequence[int]) -> dict:
    """Include sampled positions so audits remain reproducible across Python releases."""
    return {
        "eligible": size,
        "checked": len(selected),
        "mode": "all" if len(selected) == size else "sampled",
        "positions": None if len(selected) == size else list(selected),
    }


def first_queue_difference(expected: QueueState, actual: QueueState) -> dict:
    """Bound telemetry to the first different FIFO slot, even for long queues."""
    for key in sorted(expected.keys() | actual.keys()):
        left, right = expected.get(key, ()), actual.get(key, ())
        if left == right:
            continue
        for index in range(max(len(left), len(right))):
            a = left[index] if index < len(left) else None
            b = right[index] if index < len(right) else None
            if a != b:
                return {
                    "side": key[0].value,
                    "price_ticks": key[1],
                    "slot": index,
                    "expected": a,
                    "actual": b,
                }
    return {}
