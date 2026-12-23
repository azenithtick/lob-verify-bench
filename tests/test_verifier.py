from lob_verify.baselines import (
    BuggyModifyPriorityEngine,
    ReferenceBaselineEngine,
    causal_imbalance_strategy,
    leaky_zscore_strategy,
)
from lob_verify.cli import main as cli_main
from lob_verify.generator import generate_order_flow
from lob_verify.verifier import verify_engine


def test_reference_engine_passes_all_invariants_deterministically() -> None:
    events = generate_order_flow(num_events=2500, seed=42)
    report_a = verify_engine(
        engine=ReferenceBaselineEngine(),
        events=events,
        seed=42,
        strategy_fn=causal_imbalance_strategy,
    )
    report_b = verify_engine(
        engine=ReferenceBaselineEngine(),
        events=events,
        seed=42,
        strategy_fn=causal_imbalance_strategy,
    )

    assert report_a.passed is True
    assert all(v == "PASS" for v in report_a.invariants.values())
    assert report_a.total_fills > 100
    assert report_a.state_hash == report_b.state_hash


def test_harness_catches_modify_priority_and_lookahead_bugs() -> None:
    events = generate_order_flow(num_events=1500, seed=7)
    report = verify_engine(
        engine=BuggyModifyPriorityEngine(),
        events=events,
        seed=7,
        strategy_fn=leaky_zscore_strategy,
    )

    assert report.passed is False
    assert report.invariants["volume_conservation"] == "FAIL"
    assert report.invariants["fill_queue_parity"] == "FAIL"
    assert report.invariants["prefix_causality"] == "FAIL"
    assert len(report.violations) > 0


def test_cli_run_suite_and_demo_failures(tmp_path) -> None:
    out_pass = tmp_path / "pass.json"
    out_fail = tmp_path / "fail.json"
    assert cli_main(["run-suite", "--seed", "42", "--events", "1000", "--out", str(out_pass)]) == 0
    assert cli_main(["demo-failures", "--seed", "42", "--events", "1000", "--out", str(out_fail)]) == 0
    assert out_pass.exists() and out_fail.exists()
