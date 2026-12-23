"""Offline scoring of fault localization on a fixed set of labeled replays.

Only the evaluator sees the key. This module never imports candidate code or
reads hidden fixtures. Discovery, repair and throughput are separate outcomes.
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path

from lob_verify.types import VerificationReport

INVARIANTS = frozenset((
    "no_crossed_book", "volume_conservation", "fill_queue_parity", "prefix_causality"
))


def audit_witnesses(report: VerificationReport) -> list[dict]:
    """Extract recorded witnesses only from a complete event-level audit.

    This is a consistency check on trusted verifier output. Bounded telemetry
    can omit later divergences. Do not infer the time of injection from seq.
    """
    prefix = report.audit["prefix"]
    queue = report.audit["queue"]
    n = report.events
    if (
        n < 2 or not prefix["strategy_provided"] or prefix["snapshot_stride"] != 1
        or prefix["snapshots"] != n or queue["mode"] != "all" or prefix["mode"] != "all"
        or prefix["checked"] != n - 1 or prefix["eligible"] != n - 1
        or queue["checked"] != n or queue["eligible"] != n
        or set(report.invariants) != INVARIANTS
        or any(s not in ("PASS", "FAIL") for s in report.invariants.values())
    ):
        raise ValueError("expected a full event-level audit with no skipped checks")
    failed = {name for name, status in report.invariants.items() if status == "FAIL"}
    observed = {(v.invariant, v.seq) for v in report.violations}
    if (
        report.passed != (not failed)
        or {name for name, _ in observed} != failed
        or (not report.audit["final_hash_match"] and "fill_queue_parity" not in failed)
    ):
        raise ValueError("inconsistent report or missing witness for a failed invariant")
    return [{"invariant": name, "seq": seq} for name, seq in
            sorted(observed, key=lambda pair: (pair[1], pair[0]))]


def _validate(rows: Mapping, *, key: bool = False) -> None:
    if not isinstance(rows, Mapping) or not rows:
        raise ValueError("expected a nonempty mapping of case IDs to verdicts")
    for case_id, entry in rows.items():
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError("case IDs must be nonempty strings")
        if entry is None:
            continue
        options = entry if key and isinstance(entry, list) else [entry]
        if not options:
            raise ValueError("a fault must have at least one accepted witness")
        for option in options:
            if (not isinstance(option, Mapping) or set(option) != {"invariant", "seq"}
                    or not isinstance(option["invariant"], str)
                    or option["invariant"] not in INVARIANTS or type(option["seq"]) is not int):
                raise ValueError("expected null or a known invariant and integer event seq")
        if len({item["seq"] for item in options}) != 1:
            raise ValueError("equivalent witnesses must share the same target sequence")


def score(key: Mapping, predictions: Mapping) -> dict:
    """Compare one verdict per opaque ID, never returning labels or IDs."""
    _validate(key, key=True)
    _validate(predictions)
    if key.keys() != predictions.keys():
        raise ValueError("predictions must cover the exact case set")
    faults = sum(expected is not None for expected in key.values())
    controls = len(key) - faults
    if not faults or not controls:
        raise ValueError("both faults and negative controls are required")
    detected = localized = false_alarms = 0
    for case_id, expected in key.items():
        prediction = predictions[case_id]
        if prediction is None:
            continue
        if expected is None:
            false_alarms += 1
        else:
            detected += 1
            options = expected if isinstance(expected, list) else [expected]
            localized += int(prediction in options)
    return {
        "protocol": "lob-localization-v1",
        "faults": faults, "controls": controls,
        "detected": detected, "missed": faults - detected,
        "false_alarms": false_alarms, "correct_rejections": controls - false_alarms,
        "localized": localized,
        "recall": detected / faults,
        "false_positive_rate": false_alarms / controls,
        "localization_rate": localized / faults,
    }


def _unique(pairs):
    value = {}
    for k, v in pairs:
        if k in value:
            raise ValueError("duplicate JSON field")
        value[k] = v
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", type=Path, help="private JSON answer key")
    parser.add_argument("predictions", type=Path, help="one JSON verdict per case")
    args = parser.parse_args(argv)
    try:
        metrics = score(*(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
                          for path in (args.key, args.predictions)))
    except (OSError, ValueError) as err:
        parser.error(str(err))
    print(json.dumps(metrics, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
