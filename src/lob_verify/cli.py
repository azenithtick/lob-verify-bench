from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import List, Optional

from lob_verify.baselines import (
    BuggyModifyPriorityEngine,
    ReferenceBaselineEngine,
    causal_imbalance_strategy,
    leaky_zscore_strategy,
)
from lob_verify.benchmark import run_benchmark
from lob_verify.generator import generate_order_flow
from lob_verify.indexed_engine import IndexedHeapLOBEngine
from lob_verify.types import VerificationReport
from lob_verify.verifier import verify_engine


def _positive(value: str) -> int:
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return result


def _print_report(report: VerificationReport) -> None:
    status = "PASS" if report.passed else "FAIL"
    print(f"=== {report.suite} | engine={report.engine_name} | status={status} ===")
    print(f"  seed={report.seed}  events={report.events}  fills={report.total_fills}")
    print(
        f"  harness={report.latency.events_per_sec:,.1f} ev/s  "
        f"candidate={report.latency.candidate_events_per_sec:,.1f} ev/s  "
        f"p50={report.latency.p50_us:.2f}us  "
        f"p95={report.latency.p95_us:.2f}us  "
        f"p99={report.latency.p99_us:.2f}us"
    )
    for kind in ("queue", "prefix"):
        audit = report.audit[kind]
        print(f"  {kind} checks={audit['checked']}/{audit['eligible']} ({audit['mode']})")
    print(
        f"  overhead={report.latency.overhead_s:.6f}s  prefix={report.latency.prefix_elapsed_s:.6f}s"
    )
    for inv, res in report.invariants.items():
        print(f"  [ {res:4s} ] {inv}")
    print(f"  state_hash={report.state_hash}")
    if report.violations:
        print(
            f"  recorded_violations={len(report.violations)} "
            f"(first: seq={report.violations[0].seq} — {report.violations[0].message})"
        )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lob-verify",
        description="AzenithTick Research — Deterministic L3 LOB & Causality Verification Harness",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser(
        "run-suite", help="Run the full deterministic verification suite on a selected engine.",
    )
    run_cmd.add_argument(
        "--seed", type=int, default=42, help="Deterministic RNG seed (default: 42)"
    )
    run_cmd.add_argument(
        "--events",
        type=_positive,
        default=5000,
        help="Number of L3 order-flow events (default: 5000)",
    )
    run_cmd.add_argument(
        "--engine",
        choices=["reference", "indexed"],
        default="reference",
        help="Candidate engine to verify (default: reference)",
    )
    run_cmd.add_argument(
        "--out",
        type=str,
        default="",
        help="Optional JSON path to write structured telemetry report",
    )

    cmp_cmd = sub.add_parser(
        "compare",
        help="Verify and benchmark ReferenceBaselineEngine vs IndexedHeapLOBEngine head-to-head.",
    )
    cmp_cmd.add_argument("--seed", type=int, default=42)
    cmp_cmd.add_argument("--events", type=_positive, default=10000)

    bench_cmd = sub.add_parser(
        "benchmark", help="Run full audits and order-balanced standalone replay pairs.",
    )
    bench_cmd.add_argument("--seed", type=int, default=42)
    bench_cmd.add_argument("--events", type=_positive, default=5000)
    bench_cmd.add_argument("--snapshot-stride", type=_positive, default=5)
    bench_cmd.add_argument("--warmup", type=int, default=1, help="Untallied pairs (default: 1)")
    bench_cmd.add_argument("--repeats", type=_positive, default=6, help="Even pair count (default: 6)")
    bench_cmd.add_argument("--out", type=Path, help="Optional path for the complete benchmark JSON")

    demo_cmd = sub.add_parser(
        "demo-failures",
        help="Run the harness against intentionally buggy candidates to verify failure telemetry detection.",
    )
    demo_cmd.add_argument("--seed", type=int, default=42)
    demo_cmd.add_argument("--events", type=_positive, default=2000)
    demo_cmd.add_argument("--out", type=str, default="")

    for command in (run_cmd, cmp_cmd, demo_cmd):
        command.add_argument(
            "--checkpoints", type=_positive, help="FIFO checkpoints (default: all)"
        )
        command.add_argument("--cutoffs", type=_positive, help="Prefix cutoffs (default: all)")
        command.add_argument(
            "--snapshot-stride",
            type=_positive,
            default=5,
            help="Observe every Nth event starting at position zero",
        )
        command.add_argument(
            "--audit-seed", type=int, help="Vary sampling independently of order flow"
        )

    args = parser.parse_args(argv)
    if args.command == "benchmark":
        try:
            result = run_benchmark(
                seed=args.seed, num_events=args.events, snapshot_stride=args.snapshot_stride,
                warmup=args.warmup, repeats=args.repeats,
            )
        except ValueError as error:
            bench_cmd.error(str(error))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            print(f"Wrote benchmark to {args.out}")
        if not result["passed"]:
            print(result["error"], file=sys.stderr)
            return 1
        summary = result["summary"]
        print(f"PASS | seed={args.seed} events={args.events} measured pairs={args.repeats}")
        for key, rate in summary["median_events_per_sec"].items():
            audit_s = result["verification"][key]["latency"]["total_elapsed_s"]
            print(f"  {key}: audit={audit_s:.6f}s standalone median={rate:,.1f} ev/s")
        print(f"  Median paired speedup (indexed/reference): {summary['median_paired_speedup']:.3f}x")
        return 0

    audit_options = dict(
        num_checkpoints=args.checkpoints,
        num_cutoffs=args.cutoffs,
        snapshot_stride=args.snapshot_stride,
        audit_seed=args.audit_seed,
    )
    events = generate_order_flow(num_events=args.events, seed=args.seed)

    if args.command == "run-suite":
        engine = ReferenceBaselineEngine() if args.engine == "reference" else IndexedHeapLOBEngine()
        report = verify_engine(
            engine=engine,
            events=events,
            seed=args.seed,
            **audit_options,
            strategy_fn=causal_imbalance_strategy,
        )
        _print_report(report)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(
                json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
            )
            print(f"Wrote structured telemetry to {args.out}")
        return 0 if report.passed else 1

    if args.command == "compare":
        ref_report = verify_engine(
            engine=ReferenceBaselineEngine(),
            events=events,
            seed=args.seed,
            **audit_options,
            strategy_fn=causal_imbalance_strategy,
        )
        idx_report = verify_engine(
            engine=IndexedHeapLOBEngine(),
            events=events,
            seed=args.seed,
            **audit_options,
            strategy_fn=causal_imbalance_strategy,
        )
        _print_report(ref_report)
        _print_report(idx_report)
        hash_match = ref_report.state_hash == idx_report.state_hash
        speedup = idx_report.latency.events_per_sec / max(ref_report.latency.events_per_sec, 1e-9)
        print(
            f"\nParity Check: state_hash_exact_match={hash_match} | "
            f"p50_ratio={ref_report.latency.p50_us / max(idx_report.latency.p50_us, 1e-9):.2f}x | "
            f"harness_throughput_ratio={speedup:.2f}x"
        )
        if not (ref_report.passed and idx_report.passed and hash_match):
            return 1
        # Separate replay on fresh engines. Exclude instantiation, verification,
        # per-call instrumentation and digest construction from this timer.
        for factory, report in (
            (ReferenceBaselineEngine, ref_report),
            (IndexedHeapLOBEngine, idx_report),
        ):
            fresh = factory()
            start = time.perf_counter()
            for event in events:
                fresh.process_event(event)
            elapsed = time.perf_counter() - start
            if fresh.state_hash() != report.state_hash:
                print(f"Standalone replay differs from audited run: {fresh.name}", file=sys.stderr)
                return 1
            print(f"  standalone {fresh.name}: {len(events) / max(elapsed, 1e-9):,.1f} ev/s")
        return 0

    if args.command == "demo-failures":
        report = verify_engine(
            engine=BuggyModifyPriorityEngine(),
            events=events,
            seed=args.seed,
            **audit_options,
            strategy_fn=leaky_zscore_strategy,
        )
        _print_report(report)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(
                json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
            )
            print(f"Wrote failure telemetry to {args.out}")
        return 0 if not report.passed else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
