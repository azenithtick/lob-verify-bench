from __future__ import annotations

import math
import random
from typing import List

from lob_verify.types import EventType, OrderEvent, Side


def generate_order_flow(
    num_events: int = 5000,
    seed: int = 42,
    initial_mid_ticks: int = 100_000,
) -> List[OrderEvent]:
    """Generate a reproducible Hawkes-style bursty L3 order flow stream.

    Designed specifically to exercise edge cases that break naive or LLM-optimized engines:
    - Bursty clustered arrivals (self-exciting inter-arrival times)
    - Aggressive limit sweeps crossing multiple resting levels
    - Modify-down (priority preserving) vs modify-up / reprice (priority resetting)
    - Cancel-after-fill and modify-after-fill races
    - Occasional market sweeps against thin books
    """
    rng = random.Random(seed)
    events: List[OrderEvent] = []

    mid = initial_mid_ticks
    timestamp_ns = 1_700_000_000_000_000_000
    intensity = 1.0
    next_order_id = 1
    active_ids: List[int] = []
    # Keep track of recent order IDs (including possibly filled ones) to induce race conditions
    recent_ids: List[int] = []

    for seq in range(num_events):
        # Self-exciting bursty inter-arrival time (simplified exponential Hawkes decay)
        dt_us = max(1, int(rng.expovariate(intensity) * 250.0))
        timestamp_ns += dt_us * 1_000
        intensity = 1.0 + (intensity - 1.0) * math.exp(-dt_us / 500.0) + 0.15

        # Occasional mild mid-price random walk
        if seq % 25 == 0:
            mid += rng.choice([-2, -1, 0, 1, 2])

        # Seed initial depth before mixing cancels/modifies/sweeps
        if seq < 40:
            side = Side.BID if seq % 2 == 0 else Side.ASK
            offset = rng.randint(1, 10)
            price = mid - offset if side == Side.BID else mid + offset
            qty = rng.choice([10, 25, 50, 100, 200])
            oid = next_order_id
            next_order_id += 1
            active_ids.append(oid)
            recent_ids.append(oid)
            events.append(
                OrderEvent(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    event_type=EventType.ADD,
                    order_id=oid,
                    side=side,
                    price_ticks=price,
                    qty=qty,
                    participant_id=rng.randint(1, 16),
                )
            )
            continue

        roll = rng.random()
        if roll < 0.56 or not active_ids:
            # Limit ADD: 75% passive, 25% marketable / aggressive sweep
            side = Side.BID if rng.random() < 0.5 else Side.ASK
            if rng.random() < 0.75:
                offset = rng.randint(1, 12)
                price = mid - offset if side == Side.BID else mid + offset
            else:
                offset = rng.randint(-4, 1)
                price = mid - offset if side == Side.BID else mid + offset
            qty = rng.choice([5, 10, 20, 50, 75, 100, 150])
            oid = next_order_id
            next_order_id += 1
            active_ids.append(oid)
            recent_ids.append(oid)
            if len(recent_ids) > 256:
                recent_ids.pop(0)
            events.append(
                OrderEvent(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    event_type=EventType.ADD,
                    order_id=oid,
                    side=side,
                    price_ticks=price,
                    qty=qty,
                    participant_id=rng.randint(1, 16),
                )
            )
        elif roll < 0.74:
            # CANCEL (full or partial; 15% chance picks from recent_ids to trigger cancel-after-fill race)
            pool = recent_ids if (recent_ids and rng.random() < 0.15) else active_ids
            oid = rng.choice(pool)
            partial_qty = 0 if rng.random() < 0.7 else rng.choice([5, 10, 25])
            events.append(
                OrderEvent(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    event_type=EventType.CANCEL,
                    order_id=oid,
                    qty=partial_qty,
                )
            )
        elif roll < 0.90:
            # MODIFY (mix of size decrease, size increase, and repricing)
            oid = rng.choice(recent_ids if recent_ids else active_ids)
            mode = rng.random()
            if mode < 0.45:
                # Same price (None keeps existing price), smaller qty -> preserves FIFO priority
                new_price = None
                new_qty = rng.choice([5, 10, 15])
            elif mode < 0.75:
                # Same price, larger qty -> loses FIFO priority
                new_price = None
                new_qty = rng.choice([120, 180, 250])
            else:
                # Reprice near mid -> loses FIFO priority and may cross book
                new_price = mid + rng.randint(-4, 4)
                new_qty = rng.choice([10, 30, 80])
            events.append(
                OrderEvent(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    event_type=EventType.MODIFY,
                    order_id=oid,
                    price_ticks=new_price,
                    qty=new_qty,
                )
            )
        else:
            # MARKET order
            side = Side.BID if rng.random() < 0.5 else Side.ASK
            oid = next_order_id
            next_order_id += 1
            qty = rng.choice([10, 30, 60, 150, 300])
            events.append(
                OrderEvent(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    event_type=EventType.MARKET,
                    order_id=oid,
                    side=side,
                    qty=qty,
                    participant_id=rng.randint(1, 16),
                )
            )

    return events
