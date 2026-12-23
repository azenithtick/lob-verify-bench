from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import heapq
import json
from typing import Deque, Dict, List, Optional, Tuple

from lob_verify.types import EventType, Fill, OrderEvent, QueueState, Side


@dataclass
class _IndexedOrder:
    order_id: int
    side: Side
    price_ticks: int
    qty: int
    participant_id: int
    seq_entered: int
    active: bool = True


class IndexedHeapLOBEngine:
    """Optimized L3 FIFO matching engine using lazy-deleted price heaps and tombstoned queues.

    Optimizations over ReferenceLOBOracle:
    - O(1) incremental resting-volume tracking (avoids full-book summation per event).
    - Amortized O(log P) best-bid / best-ask discovery via lazy min/max heaps.
    - O(1) order cancellation via lazy queue tombstones instead of O(Q) deque linear scan.
    - Bit-exact fill, fee, conservation, and SHA-256 state-hash parity with ReferenceLOBOracle.
    """

    name = "indexed_heap_l3_fifo"

    def __init__(self, taker_fee_bps: int = 2, maker_fee_bps: int = -1) -> None:
        self.taker_fee_bps = taker_fee_bps
        self.maker_fee_bps = maker_fee_bps

        self._bids: Dict[int, Deque[_IndexedOrder]] = {}
        self._asks: Dict[int, Deque[_IndexedOrder]] = {}
        self._bid_live_counts: Dict[int, int] = {}
        self._ask_live_counts: Dict[int, int] = {}
        self._bid_heap: List[int] = []  # max-heap via negated price_ticks
        self._ask_heap: List[int] = []  # min-heap of price_ticks

        self._orders: Dict[int, _IndexedOrder] = {}
        self.fills: List[Fill] = []

        self._resting_qty: int = 0
        self.submitted_qty: int = 0
        self.filled_aggressor_qty: int = 0
        self.filled_resting_qty: int = 0
        self.cancelled_qty: int = 0
        self.unfilled_market_qty: int = 0
        self._last_seq: int = -1

    def _clean_bid_heap(self) -> None:
        while self._bid_heap:
            top = -self._bid_heap[0]
            if self._bid_live_counts.get(top, 0) > 0:
                return
            heapq.heappop(self._bid_heap)
            self._bids.pop(top, None)
            self._bid_live_counts.pop(top, None)

    def _clean_ask_heap(self) -> None:
        while self._ask_heap:
            top = self._ask_heap[0]
            if self._ask_live_counts.get(top, 0) > 0:
                return
            heapq.heappop(self._ask_heap)
            self._asks.pop(top, None)
            self._ask_live_counts.pop(top, None)

    def best_bid(self) -> Optional[int]:
        self._clean_bid_heap()
        return -self._bid_heap[0] if self._bid_heap else None

    def best_ask(self) -> Optional[int]:
        self._clean_ask_heap()
        return self._ask_heap[0] if self._ask_heap else None

    def total_resting_qty(self) -> int:
        return self._resting_qty

    def conservation_balance(self) -> Tuple[int, int]:
        accounted = (
            self._resting_qty
            + self.filled_resting_qty
            + self.filled_aggressor_qty
            + self.cancelled_qty
            + self.unfilled_market_qty
        )
        return self.submitted_qty, accounted

    def queue_state(self) -> QueueState:
        """Live orders at each side/price, in execution order. Exclude tombstones."""
        state = {}
        for side, book in ((Side.BID, self._bids), (Side.ASK, self._asks)):
            for price, level in book.items():
                live = tuple((order.order_id, order.qty) for order in level if order.active)
                if live:
                    state[side, price] = live
        return state

    def state_hash(self) -> str:
        """Exact state digest matching ReferenceLOBOracle.state_hash()."""
        bids_repr = []
        for p in sorted(self._bids.keys(), reverse=True):
            live = [(o.order_id, o.qty) for o in self._bids[p] if o.active and o.qty > 0]
            if live:
                bids_repr.append((p, live))

        asks_repr = []
        for p in sorted(self._asks.keys()):
            live = [(o.order_id, o.qty) for o in self._asks[p] if o.active and o.qty > 0]
            if live:
                asks_repr.append((p, live))

        fills_repr = [
            (
                f.seq,
                f.aggressor_order_id,
                f.resting_order_id,
                f.price_ticks,
                f.qty,
                f.taker_fee_bps_notional,
                f.maker_fee_bps_notional,
            )
            for f in self.fills
        ]
        payload = json.dumps(
            {"bids": bids_repr, "asks": asks_repr, "fills": fills_repr},
            separators=(",", ":"),
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(payload).hexdigest()

    def process_event(self, event: OrderEvent) -> List[Fill]:
        self._last_seq = event.seq
        etype = event.event_type
        if etype == EventType.ADD:
            return self._handle_add(event)
        if etype == EventType.MARKET:
            return self._handle_market(event)
        if etype == EventType.CANCEL:
            self._handle_cancel(event)
            return []
        if etype == EventType.MODIFY:
            return self._handle_modify(event)
        raise ValueError(f"Unsupported event_type: {etype}")

    def _add_resting(self, order: _IndexedOrder) -> None:
        p = order.price_ticks
        if order.side == Side.BID:
            level = self._bids.get(p)
            if level is None:
                level = deque()
                self._bids[p] = level
            if self._bid_live_counts.get(p, 0) == 0:
                heapq.heappush(self._bid_heap, -p)
            level.append(order)
            self._bid_live_counts[p] = self._bid_live_counts.get(p, 0) + 1
        else:
            level = self._asks.get(p)
            if level is None:
                level = deque()
                self._asks[p] = level
            if self._ask_live_counts.get(p, 0) == 0:
                heapq.heappush(self._ask_heap, p)
            level.append(order)
            self._ask_live_counts[p] = self._ask_live_counts.get(p, 0) + 1

        self._orders[order.order_id] = order
        self._resting_qty += order.qty

    def _deactivate_order(self, order: _IndexedOrder) -> None:
        order.active = False
        self._orders.pop(order.order_id, None)
        self._resting_qty -= order.qty
        p = order.price_ticks
        if order.side == Side.BID:
            self._bid_live_counts[p] -= 1
            if self._bid_live_counts[p] == 0:
                self._bids.pop(p, None)
                self._bid_live_counts.pop(p, None)
        else:
            self._ask_live_counts[p] -= 1
            if self._ask_live_counts[p] == 0:
                self._asks.pop(p, None)
                self._ask_live_counts.pop(p, None)

    def _match_incoming(
        self,
        seq: int,
        timestamp_ns: int,
        order_id: int,
        side: Side,
        qty: int,
        limit_price: Optional[int],
    ) -> Tuple[int, List[Fill]]:
        remaining = qty
        event_fills: List[Fill] = []
        is_bid = side == Side.BID

        while remaining > 0:
            best_opp_price = self.best_ask() if is_bid else self.best_bid()
            if best_opp_price is None:
                break
            if limit_price is not None:
                if is_bid and best_opp_price > limit_price:
                    break
                if (not is_bid) and best_opp_price < limit_price:
                    break

            opp_book = self._asks if is_bid else self._bids
            opp_counts = self._ask_live_counts if is_bid else self._bid_live_counts
            level = opp_book.get(best_opp_price)
            if not level:
                continue

            while remaining > 0 and level:
                resting = level[0]
                if not resting.active:
                    level.popleft()
                    continue

                traded = remaining if remaining < resting.qty else resting.qty
                remaining -= traded
                resting.qty -= traded
                self._resting_qty -= traded

                notional_ticks = best_opp_price * traded
                fill = Fill(
                    seq=seq,
                    timestamp_ns=timestamp_ns,
                    aggressor_order_id=order_id,
                    resting_order_id=resting.order_id,
                    aggressor_side=side,
                    price_ticks=best_opp_price,
                    qty=traded,
                    taker_fee_bps_notional=notional_ticks * self.taker_fee_bps,
                    maker_fee_bps_notional=notional_ticks * self.maker_fee_bps,
                )
                event_fills.append(fill)
                self.fills.append(fill)
                self.filled_aggressor_qty += traded
                self.filled_resting_qty += traded

                if resting.qty == 0:
                    resting.active = False
                    level.popleft()
                    self._orders.pop(resting.order_id, None)
                    opp_counts[best_opp_price] -= 1
                    if opp_counts[best_opp_price] == 0:
                        opp_book.pop(best_opp_price, None)
                        opp_counts.pop(best_opp_price, None)
                        break

        return remaining, event_fills

    def _handle_add(self, event: OrderEvent) -> List[Fill]:
        if event.side is None or event.price_ticks is None or event.qty <= 0:
            raise ValueError(f"Invalid ADD event: {event}")
        if event.order_id in self._orders:
            raise ValueError(f"Duplicate active order_id: {event.order_id}")

        self.submitted_qty += event.qty
        remaining, event_fills = self._match_incoming(
            seq=event.seq,
            timestamp_ns=event.timestamp_ns,
            order_id=event.order_id,
            side=event.side,
            qty=event.qty,
            limit_price=event.price_ticks,
        )
        if remaining > 0:
            self._add_resting(
                _IndexedOrder(
                    order_id=event.order_id,
                    side=event.side,
                    price_ticks=event.price_ticks,
                    qty=remaining,
                    participant_id=event.participant_id,
                    seq_entered=event.seq,
                )
            )
        return event_fills

    def _handle_market(self, event: OrderEvent) -> List[Fill]:
        if event.side is None or event.qty <= 0:
            raise ValueError(f"Invalid MARKET event: {event}")

        self.submitted_qty += event.qty
        remaining, event_fills = self._match_incoming(
            seq=event.seq,
            timestamp_ns=event.timestamp_ns,
            order_id=event.order_id,
            side=event.side,
            qty=event.qty,
            limit_price=None,
        )
        if remaining > 0:
            self.unfilled_market_qty += remaining
        return event_fills

    def _handle_cancel(self, event: OrderEvent) -> None:
        existing = self._orders.get(event.order_id)
        if existing is None:
            return
        if event.qty <= 0 or event.qty >= existing.qty:
            old_qty = existing.qty
            self._deactivate_order(existing)
            self.cancelled_qty += old_qty
        else:
            existing.qty -= event.qty
            self._resting_qty -= event.qty
            self.cancelled_qty += event.qty

    def _handle_modify(self, event: OrderEvent) -> List[Fill]:
        existing = self._orders.get(event.order_id)
        if existing is None:
            return []

        new_price = event.price_ticks if event.price_ticks is not None else existing.price_ticks
        new_qty = event.qty
        if new_qty <= 0:
            old_qty = existing.qty
            self._deactivate_order(existing)
            self.cancelled_qty += old_qty
            return []

        if new_price == existing.price_ticks and new_qty <= existing.qty:
            delta_cancel = existing.qty - new_qty
            existing.qty = new_qty
            self._resting_qty -= delta_cancel
            self.cancelled_qty += delta_cancel
            return []

        old_qty = existing.qty
        side = existing.side
        participant_id = existing.participant_id
        self._deactivate_order(existing)
        self.cancelled_qty += old_qty
        self.submitted_qty += new_qty

        remaining, event_fills = self._match_incoming(
            seq=event.seq,
            timestamp_ns=event.timestamp_ns,
            order_id=event.order_id,
            side=side,
            qty=new_qty,
            limit_price=new_price,
        )
        if remaining > 0:
            self._add_resting(
                _IndexedOrder(
                    order_id=event.order_id,
                    side=side,
                    price_ticks=new_price,
                    qty=remaining,
                    participant_id=participant_id,
                    seq_entered=event.seq,
                )
            )
        return event_fills
