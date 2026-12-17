import numpy as np
import pandas as pd
import pytest
from brainflow.board_shim import BoardShim, BrainFlowPresets

from eegnb.devices.eeg import EEG

ATHENA_PRESETS = (BrainFlowPresets.DEFAULT_PRESET, BrainFlowPresets.AUXILIARY_PRESET,
                  BrainFlowPresets.ANCILLARY_PRESET)
ATHENA_RATES = {"default": 256, "auxiliary": 52, "ancillary": 64}


class _StubBoard:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.stopped = False
        self.released = False

    def get_board_data(self):
        return self._chunks.pop(0) if self._chunks else np.empty((4, 0))

    def get_current_board_data(self, count):
        return np.empty((4, 0))

    def stop_stream(self):
        self.stopped = True

    def release_session(self):
        self.released = True


def _eeg_with(chunks):
    eeg = EEG.__new__(EEG)
    eeg.backend = "brainflow"
    eeg.stream_started = True
    eeg.save_fn = None
    eeg._drained = []
    eeg._last_drained_timestamp = None
    eeg.timestamp_channel = 3
    eeg.markers = []
    eeg.board = _StubBoard(chunks)
    return eeg


def test_draining_preserves_every_sample_in_order():
    a = np.arange(12, dtype=float).reshape(4, 3)
    b = np.arange(12, 20, dtype=float).reshape(4, 2)
    eeg = _eeg_with([a, b])
    eeg.drain_brainflow()
    eeg.drain_brainflow()
    np.testing.assert_array_equal(eeg._drained_data(),
                                  np.concatenate([a, b], axis=1))


def test_empty_reads_do_not_create_phantom_columns():
    a = np.arange(8, dtype=float).reshape(4, 2)
    eeg = _eeg_with([a, np.empty((4, 0))])
    eeg.drain_brainflow()
    eeg.drain_brainflow()
    assert eeg._drained_data().shape == (4, 2)


def test_nothing_drained_yields_an_empty_frame_not_a_crash():
    eeg = _eeg_with([])
    assert eeg._drained_data().size == 0
    eeg._write_brainflow_csv(eeg._drained_data())


def test_drain_is_a_no_op_before_the_stream_starts():
    eeg = _eeg_with([np.ones((4, 3))])
    eeg.stream_started = False
    eeg.drain_brainflow()
    assert eeg._drained == []


def test_drain_ignores_non_brainflow_backends():
    eeg = _eeg_with([np.ones((4, 3))])
    eeg.backend = "muselsl"
    eeg.drain()
    assert eeg._drained == []


def test_a_marker_pushed_straight_after_a_drain_lands_on_the_last_drained_sample():
    a = np.arange(12, dtype=float).reshape(4, 3)
    eeg = _eeg_with([a, np.empty((4, 0))])
    eeg.drain()
    eeg.drain()
    eeg.push_sample(marker=7, timestamp=0)
    assert eeg.markers == [[7, a[3, -1]]]


class _AthenaBuffer:
    def __init__(self, board_id):
        self.board_id = board_id
        self.seconds = 0
        self.pending = {preset: [] for preset in ATHENA_PRESETS}

    def record(self, seconds):
        for preset in ATHENA_PRESETS:
            desc = BoardShim.get_board_descr(self.board_id, preset)
            data = np.zeros((desc["num_rows"], seconds * desc["sampling_rate"]))
            data[desc["timestamp_channel"]] = _timestamps(desc["sampling_rate"], seconds, self.seconds)
            self.pending[preset].append(data)
        self.seconds += seconds

    def _buffered(self, preset):
        rows = BoardShim.get_board_descr(self.board_id, preset)["num_rows"]
        return np.concatenate([np.empty((rows, 0))] + self.pending[preset], axis=1)

    def get_board_data(self, preset=BrainFlowPresets.DEFAULT_PRESET):
        data = self._buffered(preset)
        self.pending[preset] = []
        return data

    def get_current_board_data(self, count, preset=BrainFlowPresets.DEFAULT_PRESET):
        return self._buffered(preset)[:, -count:]


def _timestamps(rate, seconds, start=0):
    return 1000 + start + np.arange(seconds * rate) / rate


def _athena(monkeypatch, tmp_path):
    monkeypatch.setattr(BoardShim, "prepare_session", lambda self: None)
    monkeypatch.setattr("eegnb.devices.eeg.sleep", lambda seconds: None)
    eeg = EEG(device="museS_athena_bfn")
    buffer = _AthenaBuffer(eeg.brainflow_id)
    for method in ("start_stream", "stop_stream", "release_session"):
        monkeypatch.setattr(eeg.board, method, lambda: None)
    monkeypatch.setattr(eeg.board, "get_board_data", buffer.get_board_data)
    monkeypatch.setattr(eeg.board, "get_current_board_data", buffer.get_current_board_data)
    eeg.start(tmp_path / "trial.csv")
    return eeg, buffer


def test_draining_an_athena_keeps_all_three_streams(monkeypatch, tmp_path):
    eeg, buffer = _athena(monkeypatch, tmp_path)
    buffer.record(2)
    eeg.drain()
    assert len(eeg._drained) == 1
    assert not any(buffer.pending.values())
    for name, rate in ATHENA_RATES.items():
        np.testing.assert_allclose(eeg._drained[0][name].index, _timestamps(rate, 2))
        saved = pd.read_csv(tmp_path / "trial_streams" / (name + ".csv"), index_col=0)
        np.testing.assert_allclose(saved.index, _timestamps(rate, 2))


def test_stop_saves_the_drained_athena_blocks_then_the_rest(monkeypatch, tmp_path):
    eeg, buffer = _athena(monkeypatch, tmp_path)
    for seconds in (6, 4):
        buffer.record(seconds)
        eeg.drain()
    buffer.record(2)
    eeg.stop()
    for name, rate in ATHENA_RATES.items():
        saved = pd.read_csv(tmp_path / "trial_streams" / (name + ".csv"), index_col=0)
        np.testing.assert_allclose(saved.index, _timestamps(rate, 12))
    trial = pd.read_csv(tmp_path / "trial.csv")
    np.testing.assert_allclose(trial["timestamps"], _timestamps(256, 12)[5 * 256:])


def test_a_live_athena_read_ignores_drained_blocks(monkeypatch, tmp_path):
    eeg, buffer = _athena(monkeypatch, tmp_path)
    buffer.record(6)
    eeg.drain()
    buffer.record(2)
    expected = _timestamps(256, 8)[-256:]
    np.testing.assert_allclose(eeg.get_recent_streams(256)["default"].index, expected)
    np.testing.assert_allclose(eeg.get_recent(256).index, expected)
    assert len(eeg._drained) == 1


def test_an_athena_marker_pushed_straight_after_a_drain_is_saved(monkeypatch, tmp_path):
    eeg, buffer = _athena(monkeypatch, tmp_path)
    buffer.record(6)
    eeg.drain()
    eeg.push_sample(marker=7, timestamp=0)
    buffer.record(2)
    eeg.stop()
    trial = pd.read_csv(tmp_path / "trial.csv")
    marked = trial.loc[trial["stim"] == 7, "timestamps"]
    np.testing.assert_allclose(marked, [_timestamps(256, 6)[-1]])


def test_draining_an_athena_writes_the_recording_with_its_markers(monkeypatch, tmp_path):
    eeg, buffer = _athena(monkeypatch, tmp_path)
    buffer.record(6)
    eeg.push_sample(marker=7, timestamp=0)
    eeg.drain()
    trial = pd.read_csv(tmp_path / "trial.csv")
    np.testing.assert_allclose(trial["timestamps"], _timestamps(256, 6)[5 * 256:])
    marked = trial.loc[trial["stim"] == 7, "timestamps"]
    np.testing.assert_allclose(marked, [_timestamps(256, 6)[-1]])
