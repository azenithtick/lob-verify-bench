import pytest

from lob_verify.baselines import ReferenceBaselineEngine, causal_imbalance_strategy
from lob_verify.cli import main as cli_main
from lob_verify.generator import generate_order_flow
from lob_verify.indexed_engine import IndexedHeapLOBEngine
from lob_verify.verifier import verify_engine


@pytest.mark.parametrize("seed", [42, 1337, 2026])
def test_indexed_heap_engine_exact_parity_with_reference(seed: int) -> None:
    events = generate_order_flow(num_events=3000, seed=seed)
    ref_report = verify_engine(
        engine=ReferenceBaselineEngine(),
        events=events,
        seed=seed,
        strategy_fn=causal_imbalance_strategy,
    )
    idx_report = verify_engine(
        engine=IndexedHeapLOBEngine(),
        events=events,
        seed=seed,
        strategy_fn=causal_imbalance_strategy,
    )

    assert ref_report.passed is True
    assert idx_report.passed is True
    assert idx_report.total_fills == ref_report.total_fills
    assert idx_report.state_hash == ref_report.state_hash


def test_cli_compare_command() -> None:
    assert cli_main(["compare", "--seed", "42", "--events", "2000"]) == 0
