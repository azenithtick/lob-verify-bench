import json

import pytest

from lob_verify import benchmark
from lob_verify.cli import main
from lob_verify.verifier import verify_engine


def test_cli_full_audits_and_repeatable_trace(tmp_path):
    path = tmp_path / "runs" / "trial.json"
    assert main([
        "benchmark", "--seed", "21", "--events", "81", "--snapshot-stride", "2",
        "--warmup", "1", "--repeats", "4", "--out", str(path),
    ]) == 0
    run = json.loads(path.read_text())
    assert run["passed"] and run["suite"] == "lob-verify-bench-v0.3"
    assert len(run["environment"]["package_sha256"]) == 64
    assert run["environment"]["python"]
    assert run["input"]["seed"] == 21
    assert run["input"]["events"] == 81
    trace_id = run["input"]["trace_sha256"]
    for seed in (21, 23):
        repeat = benchmark.run_benchmark(seed=seed, num_events=81, warmup=0, repeats=2)
        assert (repeat["input"]["trace_sha256"] == trace_id) == (seed == 21)
        assert repeat["warmups"] == []
    expected = run["verification"]["reference"]["state_hash"]
    for report in run["verification"].values():
        assert report["state_hash"] == expected
        assert report["audit"]["queue"]["checked"] == 81
        assert report["audit"]["prefix"]["checked"] == 40
        assert report["latency"]["total_elapsed_s"] > 0
    assert len(run["warmups"]) == 1
    for pair in run["samples"] + run["warmups"]:
        assert pair["reference"]["state_hash"] == pair["indexed"]["state_hash"] == expected
    assert [pair["order"] for pair in run["samples"]] == [
        ["reference", "indexed"], ["indexed", "reference"],
    ] * 2


def test_pair_median_excludes_warmup_and_uses_ratios(monkeypatch):
    # A very slow warmup, then (reference, indexed), (indexed, reference).
    times = iter([0, 500, 500, 600, 600, 640, 640, 650, 650, 680, 680, 710])
    monkeypatch.setattr(benchmark, "perf_counter_ns", lambda: next(times))
    run = benchmark.run_benchmark(num_events=6, repeats=2, warmup=1)
    assert run["summary"]["median_paired_speedup"] == 2.5
    assert run["summary"]["median_events_per_sec"] == {"reference": 175e6, "indexed": 400e6}
    assert [pair["indexed_over_reference"] for pair in run["samples"]] == [4.0, 1.0]


@pytest.mark.parametrize("field", ["skip", "partial", "digest", "fail"])
def test_incomplete_audit_stops_before_warmup(monkeypatch, field):
    def altered(*args, **kwargs):
        report = verify_engine(*args, **kwargs)
        if field == "skip":
            report.invariants["prefix_causality"] = "SKIP"
        elif field == "partial":
            report.audit["queue"]["checked"] -= 1
        elif field == "digest":
            report.audit["final_hash_match"] = False
        else:
            report.passed = False
        return report

    monkeypatch.setattr(benchmark, "verify_engine", altered)
    run = benchmark.run_benchmark(num_events=50)
    assert not run["passed"] and "summary" not in run
    assert run["samples"] == run["warmups"] == []


@pytest.mark.parametrize("warmup", [0, 1])
def test_bad_standalone_digest_has_no_score(monkeypatch, tmp_path, warmup):
    class DivergesAfterAudit(benchmark.IndexedHeapLOBEngine):
        instances = 0

        def __init__(self):
            super().__init__()
            DivergesAfterAudit.instances += 1

        def state_hash(self):
            return super().state_hash() if self.instances == 1 else "different"

    monkeypatch.setattr(benchmark, "IndexedHeapLOBEngine", DivergesAfterAudit)
    path = tmp_path / "failed.json"
    assert main([
        "benchmark", "--events", "50", "--warmup", str(warmup), "--out", str(path),
    ]) == 1
    run = json.loads(path.read_text())
    assert not run["passed"] and "summary" not in run
    assert "indexed" in run["error"]
    assert ("warmups" if warmup else "samples") in run["error"]


@pytest.mark.parametrize("option,value", [
    ("--warmup", "-1"), ("--repeats", "1"), ("--repeats", "3"),
    ("--events", "5"), ("--snapshot-stride", "0"), ("--checkpoints", "1"),
    ("--cutoffs", "1"),
])
def test_reject_bad_trials_and_sampled_audits(option, value):
    with pytest.raises(SystemExit) as exc:
        main(["benchmark", option, value])
    assert exc.value.code == 2
