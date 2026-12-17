import csv
from contextlib import nullcontext
from random import Random
from unittest.mock import Mock

import pytest

from eegnb.experiments.printspeech.protocol import CONDITIONS, STIMULI, build_trials


@pytest.mark.parametrize("first,second", [("EPS1", "EPS2"), ("EPS2b", "EPS1b")])
def test_complementary_lists(first, second):
    a, b = [build_trials(v, 17, Random(18)) for v in (first, second)]
    assert all(list(plan.groupby("block").size()) == [6] * 12 for plan in (a, b))
    for marker, condition in enumerate(CONDITIONS, 1):
        left, right = [plan[plan.condition == condition] for plan in (a, b)]
        assert set(left.marker) == set(right.marker) == {marker}
        if condition == "audvc":
            assert list(right.stimulus) == [
                "large.wav", "leaf.wav", "long.wav", "mind.wav", "mirror.wav", "modern.wav"
            ]
        else:
            assert len(set(left.stimulus) | set(right.stimulus)) == 18
    assert not a.equals(build_trials(first, 17, Random(19)))


def test_practice_and_audio_materials():
    practice = build_trials("Practice", None, Random(12))
    assert sorted(practice.groupby("block").size()) == [2, 2, 2, 3]
    assert practice.marker.isna().all()
    with (STIMULI / "conditions.csv").open() as f:
        for row in csv.DictReader(f):
            if row["condition"].startswith("aud"):
                assert (STIMULI / "audio" / row["stimulus"]).is_file()


def _simulated_run(exp, monkeypatch, interrupt=False):
    flips = []
    exp.window = Mock()
    exp.window.callOnFlip.side_effect = lambda fn, *args: flips.append((fn, args))
    def flip():
        for callback, args in flips:
            callback(*args)
        flips.clear()
        return 0.0

    exp.window.flip.side_effect = flip
    # Escape during the first stimulus, after its onset flip.
    if interrupt:
        exp.window.getFutureFlipTime.side_effect = [60, 0.1]
        monkeypatch.setattr(exp, "_user_input", lambda key: key == "cancel")
    else:
        exp.window.getFutureFlipTime.return_value = 60
    exp.fixation = Mock()
    exp.end_message = Mock()
    exp.words = {(r.condition, r.stimulus): Mock() for r in exp.trials.itertuples()}
    exp.audio = {r.stimulus: Mock() for r in exp.trials.itertuples()
                 if r.condition.startswith("aud")}
    monkeypatch.setattr(exp, "setup", lambda instructions: True)
    monkeypatch.setattr("eegnb.experiments.printspeech.printspeech.high_priority_section", nullcontext)
    return exp.run()


@pytest.mark.parametrize("variant", ["EPS1", "Practice"])
def test_kernelflow_trials_end_at_offset(variant, tmp_path, monkeypatch):
    pytest.importorskip("psychopy")
    from eegnb.experiments.printspeech.printspeech import PrintSpeech

    eeg = Mock(backend="kernelflow")
    exp = PrintSpeech(variant, eeg=eeg, save_fn=tmp_path / "eeg.csv", test=True)
    assert _simulated_run(exp, monkeypatch)
    if exp.practice:
        eeg.push_sample.assert_not_called()
        eeg.push_trial_end.assert_not_called()
        return
    assert [c.kwargs for c in eeg.push_sample.call_args_list] == [
        dict(marker=m, timestamp=on, defer_trial_end=True)
        for m, on in zip(exp.trials.marker, exp.trials.onset)
    ]
    assert [c.args for c in eeg.push_trial_end.call_args_list] == [
        (off,) for off in exp.trials.offset
    ]


@pytest.mark.parametrize("variant,interrupt", [("EPS1", False), ("Practice", False), ("EPS1", True)])
def test_run_with_simulated_display(variant, interrupt, tmp_path, monkeypatch):
    pytest.importorskip("psychopy")
    from eegnb.experiments.printspeech.printspeech import PrintSpeech

    eeg = Mock(backend="muselsl")
    trigger = Mock()
    exp = PrintSpeech(variant, eeg=eeg, devices=[trigger], save_fn=tmp_path / "eeg.csv")
    assert _simulated_run(exp, monkeypatch, interrupt) is (not interrupt)
    eeg.push_trial_end.assert_not_called()
    expected = 1 if interrupt else exp.n_trials
    assert eeg.push_sample.call_count == trigger.push_sample.call_count == (0 if exp.practice else expected)
    if not exp.practice:
        assert [c.kwargs["marker"] for c in eeg.push_sample.call_args_list] == [
            [m] for m in exp.trials.marker[:expected]
        ]
    eeg.start.assert_called_once_with(exp.save_fn, duration=exp.duration + 5)
    eeg.stop.assert_called_once()
    exp.window.close.assert_called_once()
    with exp.trials_fn.open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == expected
    if interrupt:
        assert rows[0]["onset"] and not rows[0]["offset"]
    else:
        assert all(float(row["onset"]) <= float(row["offset"]) for row in rows)
