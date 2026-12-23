from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import List, Optional

from lob_verify.baselines import (
    BuggyModifyPriorityEngine,
    ReferenceBaselineEngine,
    causal_imbalance_strategy,
    leaky_zscore_strategy,
)
from lob_verify.generator import generate_order_flow
from lob_verify.types import VerificationReport
from lob_verify.verifier import verify_engine


def _print_report(report: VerificationReport) -> None:
    status = "PASS" if report.passed else "FAIL"
    print(f"=== {report.suite} | engine={report.engine_name} | status={status} ===")
    print(f"  seed={report.seed}  events={report.events}  fills={report.total_fills}")
    print(
        f"  throughput={report.latency.events_per_sec:,.1f} ev/s  "
        f"p50={report.latency.p50_us:.2f}us  "
        f"p95={report.latency.p95_us:.2f}us  "
        f"p99={report.latency.p99_us:.2f}us"
    )
    for inv, res in report.invariants.items():
        print(f"  [ {res:4s} ] {inv}")
    print(f"  state_hash={report.state_hash}")
    if report.violations:
        print(f"  recorded_violations={len(report.violations)} (first: seq={report.violations[0].seq} — {report.violations[0].message})")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lob-verify",
        description="AzenithTick Research — Deterministic L3 LOB & Causality Verification Harness",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run-suite", help="Run the full deterministic verification suite on the reference engine.")
    run_cmd.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42)")
    run_cmd.add_argument("--events", type=int, default=5000, help="Number of L3 order-flow events (default: 5000)")
    run_cmd.add_argument("--out", type=str, default="", help="Optional JSON path to write structured telemetry report")

    demo_cmd = sub.add_parser(
        "demo-failures",
        help="Run the harness against intentionally buggy candidates to verify failure telemetry detection.",
    )
    demo_cmd.add_argument("--seed", type=int, default=42)
    demo_cmd.add_argument("--events", type=int, default=2000)
    demo_cmd.add_argument("--out", type=str, default="")

    args = parser.parse_args(argv)
    events = generate_order_flow(num_events=args.events, seed=args.seed)

    if args.command == "run-suite":
        report = verify_engine(
            engine=ReferenceBaselineEngine(),
            events=events,
            seed=args.seed,
            strategy_fn=causal_imbalance_strategy,
        )
        _print_report(report)
        if args.out:
            Path(args.out).write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
            print(f"Wrote structured telemetry to {args.out}")
        return 0 if report.passed else 1

    if args.command == "demo-failures":
        report = verify_engine(
            engine=BuggyModifyPriorityEngine(),
            events=events,
            seed=args.seed,
            strategy_fn=leaky_zscore_strategy,
        )
        _print_report(report)
        if args.out:
            Path(args.out).write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
            print(f"Wrote failure telemetry to {args.out}")
        # Expected to detect failures
        return 0 if not report.passed else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
