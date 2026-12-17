"""  eeg-notebooks/eegnb/experiments/visual_n170/n170.py """

import os
from pathlib import Path
from tempfile import mkdtemp
import numpy as np
import pandas as pd
from time import time
from glob import glob
from random import choice
from psychopy import visual, core, event

from eegnb.devices.eeg import EEG
from eegnb.stimuli import FACE_HOUSE
from eegnb.experiments import Experiment
from typing import Optional



class VisualN170(Experiment.BaseExperiment):

    def quick_test(self):
        """Run four seconds of alternating stimuli and validate the BrainFlow CSV.

        Uses this experiment's configured recorders and save path. Returns one
        verified recording path per recorder, in recording order.
        """
        eeg = self.eeg
        devices = self.devices
        path = Path(self.save_fn) if self.save_fn else Path(mkdtemp(prefix="n170-")) / "recording.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        if eeg is None and devices is None:
            eeg = EEG(device="synthetic")
        if eeg is not None and eeg.backend != "brainflow":
            raise ValueError("The N170 recording check requires a BrainFlow EEG device.")
        if eeg is None and devices is None:
            self.eeg = eeg
        self.duration = 4
        # Leave a fixation interval after BrainFlow's five-second startup
        # settling window, which is removed from the saved recording.
        self.iti = 1
        self.soa = 0.3
        self.jitter = 0
        self.save_fn = path

        targets = self.recording_targets()
        if not targets:
            raise ValueError("Pass at least one BrainFlow recorder.")
        for _, output in targets:
            if Path(output).exists():
                raise FileExistsError(output)
        self.trials["parameter"] = np.arange(self.n_trials) % 2
        if not self.run(instructions=False):
            raise RuntimeError("N170 recording check interrupted.")

        presented = self.trials.loc[self.trials.timestamp > 0, "parameter"]
        expected = [self.markernames[label] for label in presented]
        for device, output in targets:
            self._check_recording(device, output, presented, expected)
        return [output for _, output in targets]

    @staticmethod
    def _check_recording(eeg, path, presented, expected):
        recording = pd.read_csv(path)
        markers = recording.loc[recording.stim != 0, "stim"].tolist()
        if set(presented) != {0, 1}:
            raise RuntimeError("The display did not present both N170 conditions.")
        if markers != expected:
            raise RuntimeError(f"Expected markers {expected} in {path}, found {markers}.")
        channel_names = getattr(eeg, "recording_channel_names", eeg.ch_names or eeg.channels)
        samples = recording[list(channel_names)]
        if (len(samples) < 2 or not np.isfinite(samples.to_numpy()).all()
                or not (samples.nunique() > 1).any()
                or not np.isfinite(recording.timestamps).all()
                or not (np.diff(recording.timestamps) > 0).all()):
            raise RuntimeError(f"Invalid EEG samples or timestamps in {path}")

    def __init__(self, duration=120, eeg: Optional[EEG]=None, devices: Optional[list]=None,save_fn=None,
            n_trials = 2010, iti = 0.4, soa = 0.3, jitter = 0.2, use_vr = False):

        # Set experiment name        
        exp_name = "Visual N170"
        # Calling the super class constructor to initialize the experiment variables
        super(VisualN170, self).__init__(exp_name, duration, eeg, save_fn, n_trials, iti, soa, jitter, use_vr, devices=devices)

    def load_stimulus(self):
        
        # Loading Images from the folder
        load_image = lambda fn: visual.ImageStim(win=self.window, image=fn)

        # Setting up images for the stimulus
        self.faces = list(map(load_image, glob(os.path.join(FACE_HOUSE, "faces", "*_3.jpg"))))
        self.houses = list(map(load_image, glob(os.path.join(FACE_HOUSE, "houses", "*.3.jpg"))))

        # Return the list of images as a stimulus object
        return [self.houses, self.faces]
        
    def present_stimulus(self, idx: int):
        
        # Get the label of the trial
        label = self.trials["parameter"].iloc[idx]
        # Get the image to be presented
        image = choice(self.faces if label == 1 else self.houses)
        # Draw the image
        image.draw()


        # Pushing the sample to the EEG
        if self.eeg:
            timestamp = time()

            if self.eeg.backend == "muselsl":
                marker = [self.markernames[label]]
            else:
                marker = self.markernames[label]
            
            self.eeg.push_sample(marker=marker, timestamp=timestamp)
      

        if self.devices:
            marker = self.markernames[label]
            self.send_triggers(marker)


        self.window.flip()
        self.trials.at[idx, "timestamp"] = time()


