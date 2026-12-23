import json

import pytest

from lob_verify.baselines import ReferenceBaselineEngine, causal_imbalance_strategy
from lob_verify.cli import main
from lob_verify.generator import generate_order_flow
from lob_verify.types import BookSnapshot
from lob_verify.verifier import verify_engine, verify_strategy_causality


def snapshots(n, spike):
    return [BookSnapshot(i * 5, 100, 102 if i == spike else 101, (), (), 0) for i in range(n)]


def future_narrowing(xs):
    return [
        int(x.best_ask == 102 and i + 1 < len(xs) and xs[i + 1].best_ask == 101)
        for i, x in enumerate(xs)
    ]


@pytest.mark.parametrize("n,spike", [(2, 0), (3, 1), (100, 1), (2000, 1000)])
def test_exhaustive_finds_one_exposing_cutoff(n, spike):
    violations = verify_strategy_causality(snapshots(n, spike), future_narrowing)
    assert [(v.seq, v.details["cutoff"]) for v in violations] == [(5 * spike, spike)]


def test_budget_covers_distinct_prefixes_including_first_and_last():
    lengths = []

    def observe(xs):
        lengths.append(len(xs))
        return [0] * len(xs)

    for budget in (8, 99):
        lengths.clear()
        assert not verify_strategy_causality(snapshots(20, 1), observe, num_cutoffs=budget)
        assert lengths[0] == 20
        assert len(set(lengths[1:])) == len(lengths[1:]) == min(19, budget)
        if budget > 19:
            assert lengths[1:] == list(range(1, 20))


@pytest.mark.parametrize("option", ["num_checkpoints", "num_cutoffs", "snapshot_stride"])
def test_invalid_budget(option):
    with pytest.raises(ValueError):
        verify_engine(ReferenceBaselineEngine(), [], **{option: 0})


def test_insufficient_data_and_invalid_full_signal_length():
    events = generate_order_flow(10)
    short = verify_engine(
        ReferenceBaselineEngine(), events[:2], strategy_fn=causal_imbalance_strategy
    )
    assert short.invariants["prefix_causality"] == "SKIP"
    bad = verify_engine(ReferenceBaselineEngine(), events, strategy_fn=lambda xs: [])
    assert bad.invariants["prefix_causality"] == "FAIL"
    assert bad.audit["prefix"]["checked"] == 0
    assert bad.audit["prefix"]["replayed_snapshots"] == 0


def test_cli_audit_budget_and_timers(tmp_path):
    path = tmp_path / "audit.json"
    assert (
        main(
            [
                "run-suite",
                "--events",
                "20",
                "--audit-seed",
                "21",
                "--checkpoints",
                "4",
                "--cutoffs",
                "7",
                "--snapshot-stride",
                "1",
                "--out",
                str(path),
            ]
        )
        == 0
    )
    data = json.loads(path.read_text())
    audit = data["audit"]
    assert audit["seed"] == 21 and audit["queue"]["checked"] == 4
    prefix = audit["prefix"]
    assert prefix["checked"] == 7 and prefix["eligible"] == 19
    assert prefix["replayed_snapshots"] == sum(i + 1 for i in prefix["positions"])
    times = data["latency"]
    assert times["candidate_elapsed_s"] + times["overhead_s"] == pytest.approx(
        times["total_elapsed_s"], abs=1e-6
    )
    assert 0 <= times["prefix_elapsed_s"] <= times["overhead_s"]
