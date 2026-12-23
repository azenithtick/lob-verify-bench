from lob_verify.oracle import ReferenceLOBOracle
from lob_verify.types import EventType, OrderEvent, Side


def test_fifo_price_time_priority_and_partial_fills() -> None:
    book = ReferenceLOBOracle(taker_fee_bps=2, maker_fee_bps=-1)

    book.process_event(OrderEvent(seq=1, timestamp_ns=100, event_type=EventType.ADD, order_id=1, side=Side.ASK, price_ticks=1000, qty=50))
    book.process_event(OrderEvent(seq=2, timestamp_ns=200, event_type=EventType.ADD, order_id=2, side=Side.ASK, price_ticks=1000, qty=70))
    book.process_event(OrderEvent(seq=3, timestamp_ns=300, event_type=EventType.ADD, order_id=3, side=Side.ASK, price_ticks=1001, qty=40))

    fills = book.process_event(OrderEvent(seq=4, timestamp_ns=400, event_type=EventType.ADD, order_id=10, side=Side.BID, price_ticks=1000, qty=80))

    assert len(fills) == 2
    assert fills[0].resting_order_id == 1 and fills[0].qty == 50 and fills[0].price_ticks == 1000
    assert fills[1].resting_order_id == 2 and fills[1].qty == 30 and fills[1].price_ticks == 1000
    assert fills[0].taker_fee_bps_notional == 1000 * 50 * 2
    assert fills[0].maker_fee_bps_notional == 1000 * 50 * -1

    assert book.best_ask() == 1000
    assert book.total_resting_qty() == 80
    lhs, rhs = book.conservation_balance()
    assert lhs == rhs


def test_modify_down_preserves_queue_priority_but_modify_up_resets_it() -> None:
    book = ReferenceLOBOracle()
    # Order 1 enters ahead of Order 2 at 500
    book.process_event(OrderEvent(seq=1, timestamp_ns=10, event_type=EventType.ADD, order_id=1, side=Side.ASK, price_ticks=500, qty=50))
    book.process_event(OrderEvent(seq=2, timestamp_ns=20, event_type=EventType.ADD, order_id=2, side=Side.ASK, price_ticks=500, qty=50))

    # Decreasing Order 1 from 50 -> 30 must KEEP priority ahead of Order 2
    book.process_event(OrderEvent(seq=3, timestamp_ns=30, event_type=EventType.MODIFY, order_id=1, price_ticks=500, qty=30))
    fills_down = book.process_event(OrderEvent(seq=4, timestamp_ns=40, event_type=EventType.MARKET, order_id=99, side=Side.BID, qty=20))
    assert len(fills_down) == 1
    assert fills_down[0].resting_order_id == 1

    # Now Order 1 has 10 left at front; increasing Order 1 to 40 must SEND it behind Order 2
    book.process_event(OrderEvent(seq=5, timestamp_ns=50, event_type=EventType.MODIFY, order_id=1, price_ticks=500, qty=40))
    fills_up = book.process_event(OrderEvent(seq=6, timestamp_ns=60, event_type=EventType.MARKET, order_id=100, side=Side.BID, qty=30))
    assert len(fills_up) == 1
    assert fills_up[0].resting_order_id == 2

    lhs, rhs = book.conservation_balance()
    assert lhs == rhs
