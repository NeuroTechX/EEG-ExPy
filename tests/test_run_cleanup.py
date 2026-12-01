import pytest
from types import SimpleNamespace

pytest.importorskip("psychopy")

from eegnb.experiments.Experiment import BaseExperiment
from eegnb.experiments.BlockExperiment import BlockExperiment
from eegnb.experiments.visual_n170.n170 import VisualN170


class _Recorder:
    backend = "brainflow"
    device_name = "synthetic"

    def __init__(self):
        self.started = False
        self.stopped = False

    def start(self, fn, duration=None):
        self.started = True

    def stop(self):
        self.stopped = True


def test_n170_single_and_multi_device_recording_targets(tmp_path):
    first, second = _Recorder(), _Recorder()
    output = tmp_path / "recording.csv"
    single = VisualN170(eeg=first, save_fn=output)
    assert single.eeg is first
    assert single.recording_targets() == [(first, output)]

    multi = VisualN170(devices=[first, second], save_fn=output)
    assert multi.eeg is None
    assert multi.devices == [first, second]
    assert multi.recording_targets() == [
        (first, output), (second, tmp_path / "recording_2_synthetic.csv")
    ]


def _experiment(base, fail, **kwargs):
    state = SimpleNamespace(draws=0, closed=False)

    class _Experiment(base):
        def load_stimulus(self):
            pass

        def present_stimulus(self, idx):
            pass

        def setup(self, instructions=True):
            self.window = SimpleNamespace(close=lambda: setattr(state, "closed", True))
            return True

        def _draw(self, present_stimulus):
            state.draws += 1
            if state.draws >= 3:
                raise fail

        def _clear_user_input(self):
            pass

        def _user_input(self, input_type):
            return False

        def _show_block_instructions(self, block_index):
            return True

    eeg = _Recorder()
    exp = _Experiment(eeg=eeg, save_fn="recording.csv",
                      iti=0.0, soa=0.01, jitter=0.0, **kwargs)
    return exp, eeg, state


CASES = [
    (BaseExperiment, dict(exp_name="t", duration=2, n_trials=5)),
    (BlockExperiment, dict(exp_name="t", block_duration=2, block_trial_size=5, n_blocks=1)),
]


@pytest.mark.parametrize("base, kwargs", CASES, ids=["BaseExperiment", "BlockExperiment"])
@pytest.mark.parametrize("fail", [
    RuntimeError("stimulus failed mid-run"),
    KeyboardInterrupt(),
], ids=["RuntimeError", "KeyboardInterrupt"])
def test_run_stops_the_recording_when_the_trial_loop_raises(base, kwargs, fail):
    exp, eeg, state = _experiment(base, fail, **kwargs)
    with pytest.raises(type(fail)):
        exp.run(instructions=False)
    assert eeg.started
    assert eeg.stopped
    assert state.closed
