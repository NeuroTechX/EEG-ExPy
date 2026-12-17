import json

import pytest

from eegnb.devices.eeg import EEG


@pytest.fixture
def kf(tmp_path, monkeypatch):
    """A kernelflow EEG whose packets are captured instead of sent to Kortex."""
    eeg = EEG.__new__(EEG)
    eeg.backend = "kernelflow"
    eeg.make_logfile = True
    eeg.kf_triggers_history = []
    eeg.kf_logfile_handle = (tmp_path / "kf_log.txt").open("w")
    eeg.sent = []
    monkeypatch.setattr(eeg, "_kf_sendeventinfo", eeg.sent.append, raising=False)
    eeg.start(None)
    return eeg


def events(eeg):
    return [(p["event"], p["value"], p["timestamp"]) for p in eeg.sent]


def test_trial_end_follows_onset_by_default(kf):
    kf.push_sample(marker=3, timestamp=100.0)
    kf.stop()
    assert events(kf)[1:4] == [("start_trial", "1", 100_000_000),
                               ("trial_type", "3", 100_000_000),
                               ("end_trial", "1", 100_000_000)]
    assert events(kf)[-1][0] == "end_experiment"
    assert [p["id"] for p in kf.sent] == list(range(5))


def test_deferred_trial_end_carries_offset_time(kf):
    kf.push_sample(marker=5, timestamp=100.0, defer_trial_end=True)
    kf.push_trial_end(101.0)
    kf.push_trial_end(102.0)  # no open trial: ignored
    kf.stop()
    assert events(kf)[1:4] == [("start_trial", "1", 100_000_000),
                               ("trial_type", "5", 100_000_000),
                               ("end_trial", "1", 101_000_000)]
    assert [e[0] for e in events(kf)] == ["start_experiment", "start_trial", "trial_type",
                                          "end_trial", "end_experiment"]


def test_open_trial_is_closed_before_the_next_trial_and_at_stop(kf):
    kf.push_sample(marker=1, timestamp=100.0, defer_trial_end=True)
    kf.push_sample(marker=2, timestamp=102.0, defer_trial_end=True)
    kf.stop()
    names = [e[0] for e in events(kf)]
    assert names == ["start_experiment",
                     "start_trial", "trial_type", "end_trial",
                     "start_trial", "trial_type", "end_trial",
                     "end_experiment"]
    assert events(kf)[3][2] == 102_000_000


def test_logfile_records_every_packet(kf):
    kf.push_sample(marker=4, timestamp=100.0)
    kf.stop()
    lines = kf.kf_logfile_handle.name
    with open(lines) as f:
        rows = [json.loads(line) for line in f]
    assert [r["packet_sent"]["event"] for r in rows] == [p["event"] for p in kf.sent]
