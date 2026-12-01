"""Quick N170 test with two recorders
=====================================

Run four seconds of N170 stimuli while recording from a BrainFlow synthetic
board and an EEG-ExPy DummyEEG recorder. Both outputs are checked for samples,
timestamps, channel names and matching stimulus markers.

Run from the repository root with::

    python examples/visual_n170/00x__n170_multi_device_test.py
"""

from eegnb.devices.eeg import DummyEEG, EEG
from eegnb.experiments import VisualN170

"""
devices = [EEG(device="synthetic"), DummyEEG()]
recording_paths = VisualN170.quick_test(devices=devices)

for device, path in zip(devices, recording_paths):
    print(f"{device.device_name} recording saved and verified at {path}")
"""

eeg1 = EEG(device='muse2_bfn')
eeg2 = EEG('unicorn')
exp = VisualN170(devices=[eeg1, eeg2])
recpaths = exp.quick_test()
print(recpaths)



