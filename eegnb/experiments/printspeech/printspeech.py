"""Passive reading and listening in the English PrintSpeech task."""

from contextlib import ExitStack
from pathlib import Path
from random import Random
from secrets import randbits
from time import time

from psychopy import event, visual
from pyglet import font

from eegnb import generate_save_fn
from eegnb.experiments.Experiment import BaseExperiment
from eegnb.experiments.realtime import high_priority_section
from .protocol import STIMULI, VARIANTS, build_trials


class PrintSpeech(BaseExperiment):
    """Run EPS1, EPS2, EPS1b, EPS2b or Practice.

    Pass the same list_seed to EPS1 and EPS2 (or EPS1b and EPS2b).
    A fresh block order is drawn each time. save_fn names the EEG recording
    and the adjacent *_trials.csv records presented stimuli and Unix times.
    """

    def __init__(self, variant="EPS1", eeg=None, devices=None, save_fn=None,
                 list_seed=None, use_fullscr=True, screen_num=0, test=False):
        if variant not in VARIANTS:
            raise ValueError(f"Unknown PrintSpeech variant {variant!r}. Choose from {VARIANTS}.")
        if list_seed is None and variant in ("EPS2", "EPS2b"):
            raise ValueError("Pass the list_seed from the corresponding EPS1 or EPS1b run.")
        self.variant = variant
        self.practice = variant == "Practice"
        self.list_seed = list_seed if list_seed is not None else randbits(32)
        trials = build_trials(variant, self.list_seed, Random())
        if test:
            trials = trials.drop_duplicates("condition").reset_index(drop=True)
            trials["block"] = 1
        self.test = test
        self.baseline = 0 if self.practice or test else 30
        self.ending = 1 if self.practice or test else 5
        self.rest = 0 if test else 15
        duration = self.baseline + 2 * len(trials) + self.rest * trials.block.max() + self.ending
        super().__init__(f"PrintSpeech {variant}", int(duration), eeg, save_fn,
                         len(trials), iti=1, soa=1, jitter=0, devices=devices,
                         use_fullscr=use_fullscr, screen_num=screen_num)
        self.trials = trials.assign(variant=variant, list_seed=self.list_seed,
                                    onset=float("nan"), offset=float("nan"))
        self.instruction_text = (
            ("This is a practice round!\n\n" if self.practice else "")
            + "Please read the words that appear on the screen in your head and listen "
            "to the words pronounced.\n\nSome of the words will be a little strange, "
            "and even look like or sound like an alien language.\n\nLook at the '+' "
            "in the middle of the screen. During the test, do not move or cross your "
            "arms or legs.\n\nPress space to begin."
        )

    def load_stimulus(self):
        from psychopy import sound

        false_font = self._false_font()
        self.window.mouseVisible = False
        self.fixation = self._text("+")
        self.words = {}
        self.audio = {}
        for trial in self.trials.itertuples():
            if trial.condition.startswith("aud"):
                if trial.stimulus not in self.audio:
                    clip = sound.Sound(str(STIMULI / "audio" / trial.stimulus),
                                       secs=1, stereo=True, hamming=True)
                    clip.setVolume(1.0 if self.practice else 0.6)
                    self.audio[trial.stimulus] = clip
            else:
                face = false_font if trial.condition.startswith("visff") else "Open Sans"
                self.words[trial.condition, trial.stimulus] = self._text(trial.stimulus, face)
        message = ("End of practice. Let the experimenter know you are done." if self.practice
                   else "You will now move on to the next section. Please let the "
                        "experimenter know so they can set it up.")
        self.end_message = self._text(message, height=0.06)

    @staticmethod
    def _false_font():
        if font.have_font("BACS2"):
            return "BACS2"
        name = "BACS2sans"
        path = STIMULI / "fonts" / (name + ".otf")
        if not font.have_font(name) and path.is_file():
            font.add_file(str(path))
        if not font.have_font(name):
            raise RuntimeError(f"Install {name} or place its OTF file at {path}.")
        return name

    def _text(self, text, face="Open Sans", height=0.1, color="white"):
        return visual.TextStim(self.window, text=text, font=face, height=height,
                               units="height", color=color)

    def show_instructions(self):
        if not self.practice:
            visual.Rect(self.window, width=2, height=2, units="height",
                        fillColor="white", lineColor="white").draw()
        color = "white" if self.practice else "black"
        self._text(self.instruction_text, height=0.06, color=color).draw()
        self.window.flip()
        return "space" in event.waitKeys(keyList=["space", "escape"])

    def _onset(self, idx, marker):
        timestamp = time()
        self.trials.at[idx, "onset"] = timestamp
        if marker is not None:
            if self.eeg:
                if self.eeg.backend == "kernelflow":
                    # Kortex takes the trial duration from end_trial, sent in _offset.
                    self.eeg.push_sample(marker=marker, timestamp=timestamp, defer_trial_end=True)
                else:
                    value = [marker] if self.eeg.backend == "muselsl" else marker
                    self.eeg.push_sample(marker=value, timestamp=timestamp)
            if self.devices:
                self.send_triggers(marker)

    def _hold(self, stimulus, seconds):
        """Display through the last refresh preceding the requested transition."""
        stimulus.draw()
        deadline = self.window.flip() + seconds
        while self.window.getFutureFlipTime() < deadline - 0.001:
            if self._user_input("cancel"):
                return False
            stimulus.draw()
            self.window.flip()
        return True

    def present_stimulus(self, idx):
        trial = self.trials.iloc[idx]
        clip = self.audio.get(trial.stimulus)
        marker = None if self.practice else int(trial.marker)
        self.window.callOnFlip(self._onset, idx, marker)
        if clip is None:
            return self._hold(self.words[trial.condition, trial.stimulus], self.soa)
        clip.play(when=self.window)
        try:
            return self._hold(self.fixation, self.soa)
        finally:
            clip.stop()

    def _offset(self, idx):
        timestamp = time()
        self.trials.at[idx, "offset"] = timestamp
        if self.eeg and self.eeg.backend == "kernelflow" and not self.practice:
            self.eeg.push_trial_end(timestamp)

    def _present_blocks(self):
        if self.baseline and not self._hold(self.fixation, self.baseline):
            return False
        for _, block in self.trials.groupby("block", sort=False):
            for idx in block.index:
                if not self.present_stimulus(idx):
                    return False
                self.window.callOnFlip(self._offset, idx)
                if not self._hold(self.fixation, self.iti):
                    return False
            if self.rest and not self._hold(self.fixation, self.rest):
                return False
        return self._hold(self.end_message, self.ending)

    def _save_trials(self):
        self.trials.dropna(subset=["onset"]).to_csv(self.trials_fn, index=False)

    def run(self, instructions=True):
        if self.save_fn is None:
            device = self.eeg.device_name if self.eeg else "behavioral"
            name = f"{self.variant}_test" if self.test else self.variant
            self.save_fn = generate_save_fn(device, name, 0, 0)
        path = Path(self.save_fn)
        self.trials_fn = path.with_name(path.stem + "_trials.csv")
        self.trials[["onset", "offset"]] = float("nan")
        with ExitStack() as cleanup:
            # BaseExperiment.setup creates the window before loading the stimuli.
            try:
                ready = self.setup(instructions)
            finally:
                if hasattr(self, "window"):
                    cleanup.callback(self.window.close)
            if not ready:
                return False
            cleanup.callback(self._save_trials)
            if self.eeg:
                self.eeg.start(self.save_fn, duration=self.duration + 5)
                cleanup.callback(self.eeg.stop)
            with high_priority_section():
                return self._present_blocks()
