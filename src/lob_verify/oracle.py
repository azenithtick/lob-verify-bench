from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
from typing import Deque, Dict, List, Optional, Tuple

from lob_verify.types import BookSnapshot, EventType, Fill, OrderEvent, QueueState, Side


@dataclass
class _RestingOrder:
    order_id: int
    side: Side
    price_ticks: int
    qty: int
    participant_id: int
    seq_entered: int


class ReferenceLOBOracle:
    """Exact integer-tick L3 FIFO price-time-priority matching engine.

    Microstructure rules enforced:
    - Strict integer ticks (no IEEE-754 floating-point drift).
    - Price-time priority (FIFO queue per price level).
    - MODIFY (cancel-replace) preserves queue priority strictly when price is unchanged
      and new quantity <= current remaining quantity; increasing quantity or changing price
      resets time priority to the tail of the target price level.
    - Explicit volume conservation accounting across submitted, resting, filled, and cancelled shares.
    """

    def __init__(self, taker_fee_bps: int = 2, maker_fee_bps: int = -1) -> None:
        self.taker_fee_bps = taker_fee_bps
        self.maker_fee_bps = maker_fee_bps
        self._bids: Dict[int, Deque[_RestingOrder]] = {}
        self._asks: Dict[int, Deque[_RestingOrder]] = {}
        self._orders: Dict[int, _RestingOrder] = {}
        self.fills: List[Fill] = []

        # Volume conservation counters (all in integer shares)
        self.submitted_qty: int = 0
        self.filled_aggressor_qty: int = 0
        self.filled_resting_qty: int = 0
        self.cancelled_qty: int = 0
        self.unfilled_market_qty: int = 0
        self._last_seq: int = -1

    def best_bid(self) -> Optional[int]:
        return max(self._bids) if self._bids else None

    def best_ask(self) -> Optional[int]:
        return min(self._asks) if self._asks else None

    def total_resting_qty(self) -> int:
        return sum(o.qty for o in self._orders.values())

    def snapshot(self, depth: int = 5) -> BookSnapshot:
        bid_prices = sorted(self._bids.keys(), reverse=True)[:depth]
        ask_prices = sorted(self._asks.keys())[:depth]
        bid_levels = tuple((p, sum(o.qty for o in self._bids[p])) for p in bid_prices)
        ask_levels = tuple((p, sum(o.qty for o in self._asks[p])) for p in ask_prices)
        return BookSnapshot(
            seq=self._last_seq,
            best_bid=bid_prices[0] if bid_prices else None,
            best_ask=ask_prices[0] if ask_prices else None,
            bid_levels=bid_levels,
            ask_levels=ask_levels,
            total_resting_qty=self.total_resting_qty(),
        )

    def queue_state(self) -> QueueState:
        """Live orders at each side/price, in execution order. Exclude tombstones."""
        state = {}
        for side, book in ((Side.BID, self._bids), (Side.ASK, self._asks)):
            for price, level in book.items():
                live = tuple((order.order_id, order.qty) for order in level)
                if live:
                    state[side, price] = live
        return state

    def state_hash(self) -> str:
        """Deterministic SHA-256 digest of resting book state and fill tape."""
        bids_repr = [
            (p, [(o.order_id, o.qty) for o in self._bids[p]])
            for p in sorted(self._bids.keys(), reverse=True)
        ]
        asks_repr = [
            (p, [(o.order_id, o.qty) for o in self._asks[p]])
            for p in sorted(self._asks.keys())
        ]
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
        if event.event_type == EventType.ADD:
            return self._handle_add(event)
        if event.event_type == EventType.MARKET:
            return self._handle_market(event)
        if event.event_type == EventType.CANCEL:
            self._handle_cancel(event)
            return []
        if event.event_type == EventType.MODIFY:
            return self._handle_modify(event)
        raise ValueError(f"Unsupported event_type: {event.event_type}")

    def _book_for_side(self, side: Side) -> Dict[int, Deque[_RestingOrder]]:
        return self._bids if side == Side.BID else self._asks

    def _add_resting(self, order: _RestingOrder) -> None:
        book = self._book_for_side(order.side)
        if order.price_ticks not in book:
            book[order.price_ticks] = deque()
        book[order.price_ticks].append(order)
        self._orders[order.order_id] = order

    def _remove_resting(self, order_id: int) -> Optional[_RestingOrder]:
        order = self._orders.pop(order_id, None)
        if order is None:
            return None
        book = self._book_for_side(order.side)
        level = book.get(order.price_ticks)
        if level is not None:
            for idx, item in enumerate(level):
                if item.order_id == order_id:
                    del level[idx]
                    break
            if not level:
                del book[order.price_ticks]
        return order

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
        opp_book = self._asks if side == Side.BID else self._bids

        while remaining > 0 and opp_book:
            best_opp_price = min(opp_book) if side == Side.BID else max(opp_book)
            if limit_price is not None:
                if side == Side.BID and best_opp_price > limit_price:
                    break
                if side == Side.ASK and best_opp_price < limit_price:
                    break

            level = opp_book[best_opp_price]
            while remaining > 0 and level:
                resting = level[0]
                traded = min(remaining, resting.qty)
                remaining -= traded
                resting.qty -= traded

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
                    level.popleft()
                    self._orders.pop(resting.order_id, None)

            if not level:
                del opp_book[best_opp_price]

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
                _RestingOrder(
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
            # Benign cancel-after-fill race; no state mutation.
            return
        if event.qty <= 0 or event.qty >= existing.qty:
            removed = self._remove_resting(event.order_id)
            if removed is not None:
                self.cancelled_qty += removed.qty
        else:
            existing.qty -= event.qty
            self.cancelled_qty += event.qty

    def _handle_modify(self, event: OrderEvent) -> List[Fill]:
        existing = self._orders.get(event.order_id)
        if existing is None:
            # Benign modify-after-fill race.
            return []

        new_price = event.price_ticks if event.price_ticks is not None else existing.price_ticks
        new_qty = event.qty
        if new_qty <= 0:
            removed = self._remove_resting(event.order_id)
            if removed is not None:
                self.cancelled_qty += removed.qty
            return []

        # Rule: same price and non-increasing quantity preserves FIFO queue priority.
        if new_price == existing.price_ticks and new_qty <= existing.qty:
            delta_cancel = existing.qty - new_qty
            existing.qty = new_qty
            self.cancelled_qty += delta_cancel
            return []

        # Otherwise: lose queue priority (cancel old resting qty, re-enter as new order).
        old_qty = existing.qty
        side = existing.side
        participant_id = existing.participant_id
        self._remove_resting(event.order_id)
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
                _RestingOrder(
                    order_id=event.order_id,
                    side=side,
                    price_ticks=new_price,
                    qty=remaining,
                    participant_id=participant_id,
                    seq_entered=event.seq,
                )
            )
        return event_fills

    def conservation_balance(self) -> Tuple[int, int]:
        """Return (lhs_submitted, rhs_accounted) which must always be equal.

        Each resting order starts in `submitted_qty` and terminates in either
        `total_resting_qty`, `filled_resting_qty`, or `cancelled_qty`.
        Each aggressive fill consumes incoming `submitted_qty` via `filled_aggressor_qty`,
        and exhausted market orders account for `unfilled_market_qty`.
        """
        accounted = (
            self.total_resting_qty()
            + self.filled_resting_qty
            + self.filled_aggressor_qty
            + self.cancelled_qty
            + self.unfilled_market_qty
        )
        return self.submitted_qty, accounted
