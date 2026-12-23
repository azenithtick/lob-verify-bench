"""Paired standalone L3 replay with a separate, mandatory correctness audit."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
from time import perf_counter_ns
from typing import Optional, Sequence

from lob_verify import __version__
from lob_verify.baselines import ReferenceBaselineEngine, causal_imbalance_strategy
from lob_verify.generator import generate_order_flow
from lob_verify.indexed_engine import IndexedHeapLOBEngine
from lob_verify.types import OrderEvent, VerificationReport
from lob_verify.verifier import CandidateEngine, SUITE_VERSION, verify_engine


def _trace_sha256(events: Sequence[OrderEvent]) -> str:
    digest = hashlib.sha256()
    for event in events:
        line = json.dumps(asdict(event), sort_keys=True, separators=(",", ":"))
        digest.update((line + "\n").encode("utf-8"))
    return digest.hexdigest()


def _git_head(root: Path) -> Optional[str]:
    if not (root / ".git").exists():
        return None
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL, text=True, timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _environment() -> dict:
    package = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(package.glob("*.py")):
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "version": __version__,
        "git_head": _git_head(package.parent.parent),
        "package_sha256": digest.hexdigest(),
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "logical_cpus": os.cpu_count(),
        "clock": "time.perf_counter_ns",
    }


def _complete(report: VerificationReport, size: int, stride: int) -> bool:
    expected = {"no_crossed_book", "volume_conservation", "fill_queue_parity", "prefix_causality"}
    if not report.passed or report.invariants != dict.fromkeys(expected, "PASS"):
        return False
    if not report.audit["final_hash_match"] or report.events != size:
        return False
    for kind, count in (("queue", size), ("prefix", (size - 1) // stride)):
        audit = report.audit[kind]
        if audit["mode"] != "all" or audit["checked"] != count or audit["eligible"] != count:
            return False
    return True


def _replay(engine: CandidateEngine, events: Sequence[OrderEvent]) -> dict:
    # Deliberately exclude construction, validation and statistics from this clock.
    start = perf_counter_ns()
    for event in events:
        engine.process_event(event)
    duration = perf_counter_ns() - start
    return {
        "elapsed_ns": duration,
        "events_per_sec": len(events) * 1e9 / duration if duration > 0 else None,
        "state_hash": engine.state_hash(),
    }


def run_benchmark(
    *, seed: int = 42, num_events: int = 5000, warmup: int = 1, repeats: int = 6,
    snapshot_stride: int = 5,
) -> dict:
    """Return the two full audits and order-balanced pairs on one generated trace.

    A failed audit, unusable clock or inconsistent replay yields passed=False and
    no summary. A measured pair is always one replay of each engine.
    """
    if snapshot_stride < 1 or num_events <= snapshot_stride:
        raise ValueError("events must exceed snapshot-stride to check at least one prefix")
    if warmup < 0 or repeats < 2 or repeats % 2:
        raise ValueError("warmup must be nonnegative and repeats must be even and at least 2")

    factories = {"reference": ReferenceBaselineEngine, "indexed": IndexedHeapLOBEngine}
    environment = _environment()
    events = generate_order_flow(num_events=num_events, seed=seed)
    result = {
        "suite": SUITE_VERSION,
        "passed": False,
        "environment": environment,
        "input": {
            "seed": seed, "events": num_events, "trace_sha256": _trace_sha256(events),
            "snapshot_stride": snapshot_stride, "strategy": causal_imbalance_strategy.__name__,
            "warmup": warmup, "repeats": repeats,
        },
        "verification": {},
        "warmups": [],
        "samples": [],
    }
    audits = {
        key: verify_engine(
            factory(), events, seed=seed, strategy_fn=causal_imbalance_strategy,
            snapshot_stride=snapshot_stride,
        )
        for key, factory in factories.items()
    }
    result["verification"] = {key: audit.to_dict() for key, audit in audits.items()}
    if not all(_complete(a, num_events, snapshot_stride) for a in audits.values()):
        return {**result, "error": "Each engine requires four PASS results and full coverage."}
    expected_hash = audits["reference"].state_hash
    if audits["indexed"].state_hash != expected_hash:
        return {**result, "error": "Audited final states differ."}

    for phase, count in (("warmups", warmup), ("samples", repeats)):
        for index in range(count):
            order = list(factories)
            if index % 2:
                order.reverse()
            pair = {"order": order}
            result[phase].append(pair)
            for key in order:
                sample = _replay(factories[key](), events)
                pair[key] = sample
                if sample["elapsed_ns"] <= 0 or sample["state_hash"] != expected_hash:
                    return {**result, "error": f"Invalid {key} replay in {phase} pair {index + 1}."}
            pair["indexed_over_reference"] = (
                pair["reference"]["elapsed_ns"] / pair["indexed"]["elapsed_ns"]
            )

    samples = result["samples"]
    result["summary"] = {
        "median_events_per_sec": {
            key: median(pair[key]["events_per_sec"] for pair in samples) for key in factories
        },
        "median_paired_speedup": median(pair["indexed_over_reference"] for pair in samples),
    }
    result["passed"] = True
    return result
