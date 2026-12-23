import json

import pytest

from lob_verify.baselines import ReferenceBaselineEngine, causal_imbalance_strategy
from lob_verify.challenge import audit_witnesses, main, score
from lob_verify.generator import generate_order_flow
from lob_verify.verifier import verify_engine

LABEL = {"invariant": "prefix_causality", "seq": 12}
KEY = {"trial-one": LABEL, "trial-two": LABEL, "trial-three": None, "trial-four": None}


def test_detection_is_distinct_from_localization_and_false_alarms():
    metrics = score(KEY, {**KEY, "trial-one": dict(LABEL, seq=13), "trial-four": LABEL})
    assert metrics["detected"] == 2 and metrics["missed"] == 0
    assert metrics["recall"] == 1 and metrics["localization_rate"] == .5
    assert metrics["correct_rejections"] == 1 and metrics["false_positive_rate"] == .5
    assert score(KEY, dict.fromkeys(KEY))["missed"] == 2
    assert "trial" not in json.dumps(metrics)


@pytest.mark.parametrize("bad", [
    {}, [], {"x": LABEL}, {**KEY, "extra": None}, {**KEY, "trial-two": {}},
    {**KEY, "trial-two": dict(LABEL, seq=True)},
    {**KEY, "trial-two": dict(LABEL, invariant="other")},
    {**KEY, "trial-two": dict(LABEL, confidence=1)},
])
def test_invalid_predictions_fail_closed(bad):
    with pytest.raises(ValueError):
        score(KEY, bad)


@pytest.mark.parametrize("entry", [None, LABEL])
def test_both_classes_required(entry):
    with pytest.raises(ValueError):
        score({"x": entry}, {"x": entry})


def test_cli_and_duplicates(tmp_path, capsys):
    key, pred = tmp_path / "key", tmp_path / "pred"
    key.write_text(json.dumps(KEY))
    pred.write_text(json.dumps(KEY))
    assert main([str(key), str(pred)]) == 0
    assert json.loads(capsys.readouterr().out)["localized"] == 2
    pred.write_text('{"x":null,"x":null}')
    with pytest.raises(SystemExit):
        main([str(key), str(pred)])
    assert "duplicate" in capsys.readouterr().err


def test_only_complete_reports_yield_witnesses():
    events = generate_order_flow(15, seed=4)

    def run(fn=causal_imbalance_strategy, **opts):
        return verify_engine(ReferenceBaselineEngine(), events, strategy_fn=fn,
                             snapshot_stride=1, **opts)

    assert audit_witnesses(run()) == []
    # This malformed strategy explicitly changes every past signal with length.
    def leak(xs):
        return [len(xs)] * len(xs)

    assert audit_witnesses(run(leak)) == [{"invariant": "prefix_causality",
                                           "seq": events[0].seq}]
    for bad in (run(None), run(num_cutoffs=1), run(num_checkpoints=1), run(lambda _: []),
                run(leak, max_recorded_violations=0)):
        with pytest.raises(ValueError):
            audit_witnesses(bad)


def test_simultaneous_diagnoses_in_key_allow_one_guess_only():
    other = {"invariant": "fill_queue_parity", "seq": 12}
    key = {**KEY, "trial-one": [LABEL, other]}
    assert score(key, KEY)["localized"] == 2
    assert score(key, {**KEY, "trial-one": other})["localized"] == 2
    assert score(key, {**KEY, "trial-one": dict(other, seq=13)})["localized"] == 1
    with pytest.raises(ValueError):
        score(key, key)
    for invalid in ([], [LABEL, None], [other, dict(LABEL, seq=13)]):
        with pytest.raises(ValueError):
            score({**KEY, "trial-one": invalid}, KEY)
