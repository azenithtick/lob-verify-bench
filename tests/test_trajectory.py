"""Regression tests for differences invisible to fills and aggregate depth."""

import pytest

from lob_verify.baselines import ReferenceBaselineEngine
from lob_verify.generator import generate_order_flow
from lob_verify.indexed_engine import IndexedHeapLOBEngine
from lob_verify.types import EventType, Fill, OrderEvent, Side
from lob_verify.verifier import verify_engine


# Sparse sequence numbers distinguish event positions from reported event IDs.
TRACE = (
    OrderEvent(11, 100, EventType.ADD, 1, Side.BID, 100, 1),
    OrderEvent(14, 200, EventType.ADD, 2, Side.BID, 100, 1),
    OrderEvent(23, 300, EventType.MODIFY, 1, qty=2),
    OrderEvent(51, 400, EventType.CANCEL, 1),
)


class PriorityOnlyMutant(ReferenceBaselineEngine):
    """Keep the old queue position on increases, preserving all accounting."""

    def _handle_modify(self, event: OrderEvent) -> list[Fill]:
        old = self._orders.get(event.order_id)
        if old and event.price_ticks in (None, old.price_ticks) and event.qty > old.qty:
            self.cancelled_qty += old.qty
            self.submitted_qty += event.qty
            old.qty = event.qty
            return []
        return super()._handle_modify(event)


class FinalHashMutant(ReferenceBaselineEngine):
    def state_hash(self) -> str:
        digest = super().state_hash()
        if self._last_seq == TRACE[-1].seq:
            return digest[:-1] + ("0" if digest[-1] != "0" else "1")
        return digest


@pytest.mark.parametrize("budget", [None, len(TRACE), len(TRACE) + 1])
def test_increase_then_cancel_restores_book_but_fails_trajectory(budget) -> None:
    reference = verify_engine(ReferenceBaselineEngine(), TRACE)
    report = verify_engine(PriorityOnlyMutant(), TRACE, num_checkpoints=budget)

    assert reference.passed
    assert report.total_fills == reference.total_fills == 0
    assert report.state_hash == reference.state_hash
    assert report.invariants["volume_conservation"] == "PASS"
    assert report.invariants["fill_queue_parity"] == "FAIL"
    assert not report.passed
    assert [(v.invariant, v.seq) for v in report.violations] == [("fill_queue_parity", 23)]


def test_sampled_queue_checks_match_the_reported_positions() -> None:
    for seed in range(12):
        report = verify_engine(PriorityOnlyMutant(), TRACE, seed=seed, num_checkpoints=2)
        audit = report.audit["queue"]
        assert audit["mode"] == "sampled"
        assert audit["eligible"] == len(TRACE)
        assert audit["checked"] == len(audit["positions"]) == len(set(audit["positions"])) == 2
        assert set(audit["positions"]) <= set(range(len(TRACE)))
        # The transient mismatch only exists after the third event.
        assert report.passed == (2 not in audit["positions"])


def test_sampled_mode_still_checks_final_digest() -> None:
    for seed in range(12):
        report = verify_engine(FinalHashMutant(), TRACE, seed=seed, num_checkpoints=1)
        assert not report.passed
        assert report.invariants["fill_queue_parity"] == "FAIL"
        assert any(v.invariant == "fill_queue_parity" and v.seq == 51 for v in report.violations)


@pytest.mark.parametrize("budget", [None, 7])
def test_indexed_matches_seeded_reference_without_strategy(budget) -> None:
    seed = 2026
    events = generate_order_flow(num_events=300, seed=seed)
    reference = verify_engine(ReferenceBaselineEngine(), events, seed=seed)
    indexed = verify_engine(IndexedHeapLOBEngine(), events, seed=seed, num_checkpoints=budget)
    assert reference.passed and indexed.passed
    assert indexed.invariants["prefix_causality"] == "SKIP"
    assert indexed.total_fills == reference.total_fills > 0
    assert indexed.state_hash == reference.state_hash
