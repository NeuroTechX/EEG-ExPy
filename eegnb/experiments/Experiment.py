""" 
Initial run of the Experiment Class Refactor base class

Specific experiments are implemented as sub classes that overload a load_stimulus and present_stimulus method

Running each experiment:
obj = VisualP300({parameters})
obj.run()
"""

from contextlib import ExitStack
from pathlib import Path
from abc import abstractmethod, ABC
from typing import Callable
from eegnb.devices.eeg import EEG
from eegnb.devices.vr import VR
from psychopy import prefs, visual, event
from time import time

from eegnb.experiments.realtime import high_priority_section
import random
import json

import numpy as np
from pandas import DataFrame

from eegnb import generate_save_fn


class BaseExperiment(ABC):

    def __init__(self, exp_name, duration, eeg, save_fn, n_trials: int, iti: float, soa: float, jitter: float,
                 use_vr=False, use_fullscr = True, screen_num=0, stereoscopic = False, devices = list):
        """ Initializer for the Base Experiment Class

        Args:
            exp_name (str): Name of the experiment
            duration (float): Duration of the experiment in seconds
            eeg: EEG device object for recording
            save_fn (str): Save filename function for data
            n_trials (int): Number of trials/stimulus
            iti (float): Inter-trial interval
            soa (float): Stimulus on arrival
            jitter (float): Random delay between stimulus
            use_vr (bool): Use VR for displaying stimulus
            use_fullscr (bool): Use fullscreen mode
            screen_num (int): Screen number (if multiple monitors present)
            stereoscopic (bool): Use stereoscopic rendering for VR
        """

        self.exp_name = exp_name
        self.instruction_text = """\nWelcome to the {} experiment!\nStay still, focus on the centre of the screen, and try not to blink. \nThis block will run for %s seconds.\n
        Press spacebar to continue. \n""".format(self.exp_name)
        self.duration = duration
        self.eeg: EEG = eeg
        self.devices = []
        for device in (() if devices is list else devices or ()):
            if device is not eeg and all(device is not other for other in self.devices):
                self.devices.append(device)
        self.save_fn = save_fn
        self.n_trials = n_trials
        self.iti = iti
        self.soa = soa
        self.jitter = jitter
        self.use_vr = use_vr
        self.screen_num = screen_num
        self.stereoscopic = stereoscopic
        if use_vr:
            # VR interface accessible by specific experiment classes for customizing and using controllers.
            self.vr: VR = VR(monoscopic=not stereoscopic, headLocked=True)

        # Shift the display so it aligns perfectly with the center of each eye.
        if use_vr and stereoscopic:
            self.left_eye_x_pos, self.right_eye_x_pos = self.vr.compute_optical_axis_offsets()
        else:
            self.left_eye_x_pos = 0
            self.right_eye_x_pos = 0

        self.use_fullscr = use_fullscr
        self.window_size = [1600,800]

        # Initializing the marker names
        self.markernames = [1, 2]

        # Setting up the trial and parameter list
        self.parameter = np.random.binomial(1, 0.5, self.n_trials)
        self.trials = DataFrame(dict(parameter=self.parameter, timestamp=np.zeros(self.n_trials)))

    @abstractmethod
    def load_stimulus(self):
        """ 
        Method that loads the stimulus for the specific experiment, overwritten by the specific experiment
        Returns the stimulus object in the form of [{stim1},{stim2},...]
        Throws error if not overwritten in the specific experiment
        """
        raise NotImplementedError

    @abstractmethod
    def present_stimulus(self, idx : int):
        """
        Method that presents the stimulus for the specific experiment, overwritten by the specific experiment
        Displays the stimulus on the screen
        Pushes EEG Sample if EEG is enabled
        Throws error if not overwritten in the specific experiment

        idx : Trial index for the current trial
        """
        raise NotImplementedError

    def present_iti(self):
        """
        Method that presents the inter-trial interval display for the specific experiment.

        This method defines what is shown on the screen during the period between stimuli.
        It could be a blank screen, a fixation cross, or any other appropriate display.

        This is an optional method - the default implementation simply flips the window with no additional content.
        Subclasses can override this method to provide custom ITI graphics.
        """
        self.window.flip()

    def present_soa(self, idx: int):
        """
        Method called each frame during the SOA wait (stimulus-on period between trial transitions).

        Recommended for VR: override this to redraw the stimulus for trial `idx`. VR compositors
        prefer a freshly drawn frame each submission; submitting only a flip leads
        the compositor to treat frames as stale, which can drop to half-rate
        reprojection and increase dropped/late frames. Overriding gives smoother
        presentation and more accurate frame timing.

        idx : Trial index of the most recently presented stimulus — same value that was
              passed to the preceding present_stimulus call.
        """
        raise NotImplementedError

    def setup(self, instructions=True):
        # Setting up Graphics
        self.window = (
            self.vr if self.use_vr
            else visual.Window(self.window_size, monitor="testMonitor", units="deg", 
                               screen = self.screen_num, fullscr=self.use_fullscr))
        
        # Loading the stimulus from the specific experiment, throws an error if not overwritten in the specific experiment
        self.stim = self.load_stimulus()
        
        # Show Instruction Screen if not skipped by the user
        if instructions:
            if not self.show_instructions():
                return False

        # Checking for EEG to setup the EEG stream
        if self.eeg:
            # If no save_fn passed, and data is being streamed, generate a new unnamed save file
            if self.save_fn is None and self.eeg.backend not in ['serialport', 'kernelflow']:
                # Generating a random int for the filename
                random_id = random.randint(1000,10000)
                # Generating save function
                experiment_directory = self.name.replace(' ', '_')
                self.save_fn = generate_save_fn(self.eeg.device_name, experiment_directory, random_id, random_id, data_dir="unnamed")

                print(
                    f"No path for a save file was passed to the experiment. Saving data to {self.save_fn}"
                )
        return True

    def show_instructions(self):
        """ 
        Method that shows the instructions for the specific Experiment
        In the usual case it is not overwritten, the instruction text can be overwritten by the specific experiment
        No parameters accepted, can be skipped through passing a False while running the Experiment
        """

        # Splitting instruction text into lines
        if '%s' in self.instruction_text:
            self.instruction_text = self.instruction_text % self.duration

        # Disabling the cursor during display of instructions
        self.window.mouseVisible = False

        # clear/reset any old key/controller events
        self._clear_user_input()

        # Waiting for the user to press the spacebar or controller button or trigger to start the experiment
        while not self._user_input('start'):
            # Displaying the instructions on the screen
            text = visual.TextStim(win=self.window, text=self.instruction_text, color=[-1, -1, -1])
            self._draw(lambda: self.__draw_instructions(text))

            # Enabling the cursor again
            self.window.mouseVisible = True

            if self._user_input('cancel'):
                return False
        return True

    def _user_input(self, input_type):
        if input_type == 'start':
            key_input = ['space']
            vr_inputs = [
                ('RightTouch', 'A', True),
                ('LeftTouch', 'X', True),
                ('Xbox', 'A', None)
            ]

        elif input_type == 'cancel':
            key_input = ['escape']
            vr_inputs = [
                ('RightTouch', 'B', False),
                ('LeftTouch', 'Y', False),
                ('Xbox', 'B', None)
            ]

        else:
            raise Exception(f'Invalid input_type: {input_type}')

        if len(event.getKeys(keyList=key_input)) > 0:
            return True

        if self.use_vr:
            for controller, button, trigger in vr_inputs:
                if self.get_vr_input(controller, button, trigger):
                    return True

        return False

    def get_vr_input(self, vr_controller, button=None, trigger=False):
        """
        Method that returns True if the user presses the corresponding vr controller button or trigger
        Args:
            vr_controller: 'Xbox', 'LeftTouch' or 'RightTouch'
            button: None, 'A', 'B', 'X' or 'Y'
            trigger (bool): Set to True for trigger

        Returns:

        """
        trigger_squeezed = False
        if trigger:
            for x in self.vr.getIndexTriggerValues(vr_controller):
                if x > 0.0:
                    trigger_squeezed = True

        button_pressed = False
        if button is not None:
            button_pressed, tsec = self.vr.getButtons([button], vr_controller, 'released')

        if trigger_squeezed or button_pressed:
            return True

        return False

    def __draw_instructions(self, text):
        if self.use_vr and self.stereoscopic:
            for eye, x_pos in [("left", self.left_eye_x_pos), ("right", self.right_eye_x_pos)]:
                self.window.setBuffer(eye)
                text.pos = (x_pos, 0)
                text.draw()
        else:
            text.draw()
        self.window.flip()

    def _draw(self, present_stimulus: Callable):
        """
        Set the current eye position and projection for all given stimulus,
        then draw all stimulus and flip the window/buffer
         """
        if self.use_vr:
            tracking_state = self.window.getTrackingState()
            self.window.calcEyePoses(tracking_state.headPose.thePose)
            self.window.setDefaultView()
        present_stimulus()

    def _clear_user_input(self):
        event.getKeys()
        self.clear_vr_input()

    def clear_vr_input(self):
        """
        Clears/resets input events from vr controllers
        """
        if self.use_vr:
            self.vr.updateInputState()
        
    def _run_trial_loop(self, start_time, duration):
        """
        Run the trial presentation loop
        
        This method handles the common trial presentation logic.
        
        Args:
            start_time (float): Time when the trial loop started
            duration (float): Maximum duration of the trial loop in seconds

        """

        def iti_with_jitter():
            return self.iti + np.random.rand() * self.jitter

        with high_priority_section():
            if self.use_vr:
                self.vr.sync_vr_clock()

            # Initialize trial variables
            current_trial = trial_end_time = -1
            trial_start_time = None
            rendering_trial = -1
            has_soa_override = type(self).present_soa is not BaseExperiment.present_soa

            # Clear/reset user input buffer
            self._clear_user_input()

            # Run the trial loop
            while (time() - start_time) < duration:
                elapsed_time = time() - start_time

                # Do not present stimulus until current trial begins(Adhere to inter-trial interval).
                if elapsed_time > trial_end_time:
                    current_trial += 1

                    # Calculate timing for this trial
                    trial_start_time = elapsed_time + iti_with_jitter()
                    trial_end_time = trial_start_time + self.soa

                # Do not present stimulus after trial has ended(stimulus on arrival interval).
                if elapsed_time >= trial_start_time:
                    # if current trial number changed present new stimulus.
                    if current_trial > rendering_trial:
                        # Stimulus presentation overwritten by specific experiment
                        self._draw(lambda: self.present_stimulus(current_trial))
                        rendering_trial = current_trial
                    elif has_soa_override:
                        # Keep submitting frames during SOA wait — VR compositor
                        # drops to lower framerate if we stall between reversals.
                        self._draw(lambda: self.present_soa(current_trial))
                else:
                    self._draw(lambda: self.present_iti())

                if self._user_input('cancel'):
                    return False

            return True

    def recording_targets(self):
        """Pair each recording device with its output, in caller order."""
        recorders = [dev for dev in self.devices
                     if getattr(dev, "backend", None) in ("brainflow", "eegnb_dummy")]
        if self.eeg is not None:
            recorders.insert(0, self.eeg)
        if recorders and self.save_fn is None:
            session = random.randint(1000, 10000)
            self.save_fn = generate_save_fn(recorders[0].device_name, self.name.replace(" ", "_"),
                                            session, session, data_dir="unnamed")
        targets = []
        multi_device = len(recorders) > 1
        for index, device in enumerate(recorders, start=1):
            channel_names = device.ch_names or device.channels
            device.recording_channel_names = (
                [f"D{index}__{'_'.join(str(name).split())}" for name in channel_names]
                if multi_device else list(channel_names)
            )
            path = self.save_fn
            if index > 1:
                base = Path(path)
                path = base.with_name(f"{base.stem}_{index}_{device.device_name}{base.suffix}")
            targets.append((device, path))
        return targets

    def run(self, instructions=True):
        """Start all recorders before presenting the shared stimulus sequence."""
        with ExitStack() as cleanup:
            try:
                ready = self.setup(instructions)
            finally:
                if hasattr(self, "window"):
                    cleanup.callback(self.window.close)
            if ready is False:
                return False
            if self.use_vr:
                cleanup.callback(self.vr.save_telemetry, self.save_fn)
            for device, path in self.recording_targets():
                if device.backend not in ("serialport", "xidport"):
                    device.start(path, duration=self.duration + 5)
                cleanup.callback(device.stop)

            completed = self._run_trial_loop(time(), self.duration)
            event.clearEvents()
            return completed

    def send_triggers(self, marker):
        """Send timing triggers to recording device[s]"""
        for dev in self.devices:
            timestamp = time()
            dev.push_sample(marker=marker, timestamp=timestamp)

    @property
    def name(self) -> str:
        """ This experiment's name """
        return self.exp_name
