""" Abstraction for the various supported EEG devices.

    1. Determine which backend to use for the board.
    2.

"""

import sys
import logging
from time import sleep, time
from datetime import datetime
from multiprocessing import Process
from pathlib import Path

import numpy as np
import pandas as pd

from brainflow.board_shim import BoardShim, BoardIds, BrainFlowInputParams, BrainFlowPresets
from muselsl import stream, list_muses, record, constants as mlsl_cnsts
from pylsl import StreamInfo, StreamOutlet, StreamInlet, resolve_byprop

from serial import Serial, EIGHTBITS, PARITY_NONE, STOPBITS_ONE

from eegnb.utils.missing import missing_module

try:
    import pyxid2
except (ImportError, OSError):
    pyxid2 = missing_module(
        "pyxid2",
        "The Cedrus XID backend (NIRSport2 and other Cedrus stimulus-marker devices)",
        "xid",
    )

from eegnb.devices.cyton import assert_ftdi_latency_1ms
from eegnb.devices.utils import (
    get_openbci_usb,
    create_stim_array,
    SAMPLE_FREQS,
    EEG_INDICES,
    EEG_CHANNELS,
)

import socket, json, struct


logger = logging.getLogger(__name__)

# list of brainflow devices
brainflow_devices = [
    "ganglion",
    "ganglion_wifi",
    "cyton",
    "cyton_wifi",
    "cyton_daisy",
    "cyton_daisy_wifi",
    "brainbit",
    "unicorn",
    "synthetic",
    "brainbit",
    "notion1",
    "notion2",
    "freeeeg32",
    "crown",
    "museS_bfn",  # bfn = brainflow with native bluetooth;
    "museS_athena_bfn",
    "museS_bfb",  # bfb = brainflow with BLED dongle bluetooth
    "muse2_bfn",
    "muse2_bfb",
    "muse2016_bfn",
    "muse2016_bfb",
]

xid_devices = [
   "nirsport2"
]

class EEG:
    device_name: str
    stream_started: bool = False

    def __init__(
        self,
        device=None,
        serial_port=None,
        serial_num=None,
        xid_num=None,
        mac_addr=None,
        other=None,
        ip_addr=None,
        ch_names=None,
        config=None,
        analog_mode=False,
        make_logfile=False,
        include_all_streams=False):
        """The initialization function takes the name of the EEG device and determines whether or not
        the device belongs to the Muse or Brainflow families and initializes the appropriate backend.

        Parameters:
            device (str): name of eeg device used for reading data.
            include_all_streams (bool): align all Athena sensor channels to EEG
                timestamps in the primary recording CSV.
        
            ch_names (array_like or None): array containing custom specified channel names. Useful for custom montagues 
        like when external electrodes are used.
        """
        # determine if board uses brainflow or muselsl backend
        self.device_name = device
        if include_all_streams and device != "museS_athena_bfn":
            raise ValueError("include_all_streams requires a Muse S Athena")
        self.include_all_streams = include_all_streams
        self.serial_num = serial_num
        self.serial_port = serial_port
        self.mac_address = mac_addr
        self.xid_num = xid_num
        self.ip_addr = ip_addr
        self.other = other
        self.config = config
        self.analog_mode = analog_mode
        self._drained = []
        self._last_drained_timestamp = None
        self.make_logfile = make_logfile # currently only used for kf
        self.backend = self._get_backend(self.device_name)
        self.initialize_backend()
        self.n_channels = len(EEG_INDICES[self.device_name])
        self.sfreq = SAMPLE_FREQS[self.device_name]
        self.channels = EEG_CHANNELS[self.device_name]
        self.ch_names = ch_names

    def initialize_backend(self):
        # run this at initialization to get some
        # stream metadata into the eeg class
        if self.backend == "brainflow":
            self._init_brainflow()
            self.timestamp_channel = BoardShim.get_timestamp_channel(self.brainflow_id)
        elif self.backend == "muselsl":
            self._init_muselsl()
            self._muse_get_recent()
        elif self.backend == "kernelflow":
            self._init_kf()
        elif self.backend == "serialport":
            self._init_serial()
        elif self.backend == "xidport":
            self._init_xid()

    def _get_backend(self, device_name):
        if device_name in brainflow_devices:
            return "brainflow"
        elif device_name in ["muse2016", "muse2", "museS"]:
            return "muselsl"
        elif device_name in ["kernelflow"]:
            return "kernelflow"
        elif device_name in ["biosemi"]:
            return "serialport"
        elif device_name in ["nirsport2"]:
            return "xidport"


    #####################
    #   MUSE functions  #
    #####################

    def _init_muselsl(self):
        # Currently there's nothing we need to do here. However keeping the
        # option open to add things with this init method.
        self._muse_recent_inlet = None

    def _start_muse(self, duration):
        if sys.platform in ["linux", "linux2", "darwin"]:
            # Look for muses
            self.muses = list_muses()
            # self.muse = muses[0]

            # Start streaming process
            self.stream_process = Process(
                target=stream, args=(self.muses[0]["address"],)
            )
            self.stream_process.start()

        # Create markers stream outlet
        self.muse_StreamInfo = StreamInfo(
            "Markers", "Markers", 1, 0, "int32", "myuidw43536"
        )
        self.muse_StreamOutlet = StreamOutlet(self.muse_StreamInfo)

        # Start a background process that will stream data from the first available Muse
        print("starting background recording process")
        if self.save_fn:
            print("will save to file: %s" % self.save_fn)
        self.recording = Process(target=record, args=(duration, self.save_fn))
        self.recording.start()

        sleep(5)
        self.stream_started = True
        self.push_sample([99], timestamp=time())

    def _stop_muse(self):
        pass

    def _muse_push_sample(self, marker, timestamp):
        self.muse_StreamOutlet.push_sample(marker, timestamp)

    def _muse_get_recent(self, n_samples: int = 256, restart_inlet: bool = False):
        if self._muse_recent_inlet and not restart_inlet:
            inlet = self._muse_recent_inlet
        else:
            # Initiate a new lsl stream
            streams = resolve_byprop("type", "EEG", timeout=mlsl_cnsts.LSL_SCAN_TIMEOUT)
            if not streams:
                raise Exception("Couldn't find any stream, is your device connected?")
            inlet = StreamInlet(streams[0], max_chunklen=mlsl_cnsts.LSL_EEG_CHUNK)
            self._muse_recent_inlet = inlet

        info = inlet.info()
        sfreq = info.nominal_srate()
        description = info.desc()
        n_chans = info.channel_count()

        self.sfreq = sfreq
        self.info = info
        self.n_chans = n_chans

        timeout = (n_samples / sfreq) + 0.5
        samples, timestamps = inlet.pull_chunk(timeout=timeout, max_samples=n_samples)

        samples = np.array(samples)
        timestamps = np.array(timestamps)

        ch = description.child("channels").first_child()
        ch_names = [ch.child_value("label")]
        for i in range(n_chans):
            ch = ch.next_sibling()
            lab = ch.child_value("label")
            if lab != "":
                ch_names.append(lab)

        df = pd.DataFrame(samples, index=timestamps, columns=ch_names)
        return df


    ##########################
    #   BrainFlow functions  #
    ##########################

    def _init_brainflow(self):
        """This function initializes the brainflow backend based on the input device name. It calls
        a utility function to determine the appropriate USB port to use based on the current operating system.
        Additionally, the system allows for passing a serial number in the case that they want to use either
        the BraintBit or the Unicorn EEG devices from the brainflow family.

        Parameters:
             serial_num (str or int): serial number for either the BrainBit or Unicorn devices.
        """
        # Initialize brainflow parameters
        self.brainflow_params = BrainFlowInputParams()

        if self.device_name == "ganglion":
            self.brainflow_id = BoardIds.GANGLION_BOARD.value
            if self.serial_port is None:
                self.brainflow_params.serial_port = get_openbci_usb()
            # set mac address parameter in case
            if self.mac_address is None:
                print("No MAC address provided, attempting to connect without one")
            else:
                self.brainflow_params.mac_address = self.mac_address

        elif self.device_name == "ganglion_wifi":
            self.brainflow_id = BoardIds.GANGLION_WIFI_BOARD.value
            if self.ip_addr is not None:
                self.brainflow_params.ip_address = self.ip_addr
                self.brainflow_params.ip_port = 6677

        elif self.device_name == "cyton":
            self.brainflow_id = BoardIds.CYTON_BOARD.value
            if self.serial_port is None:
                self.brainflow_params.serial_port = get_openbci_usb()

        elif self.device_name == "cyton_wifi":
            self.brainflow_id = BoardIds.CYTON_WIFI_BOARD.value
            if self.ip_addr is not None:
                self.brainflow_params.ip_address = self.ip_addr
                self.brainflow_params.ip_port = 6677

        elif self.device_name == "cyton_daisy":
            self.brainflow_id = BoardIds.CYTON_DAISY_BOARD.value
            if self.serial_port is None:
                self.brainflow_params.serial_port = get_openbci_usb()

        elif self.device_name == "cyton_daisy_wifi":
            self.brainflow_id = BoardIds.CYTON_DAISY_WIFI_BOARD.value
            if self.ip_addr is not None:
                self.brainflow_params.ip_address = self.ip_addr

        elif self.device_name == "brainbit":
            self.brainflow_id = BoardIds.BRAINBIT_BOARD.value

        elif self.device_name == "unicorn":
            self.brainflow_id = BoardIds.UNICORN_BOARD.value

        elif self.device_name == "callibri_eeg":
            self.brainflow_id = BoardIds.CALLIBRI_EEG_BOARD.value
            if self.other:
                self.brainflow_params.other_info = str(self.other)

        elif self.device_name == "notion1":
            self.brainflow_id = BoardIds.NOTION_1_BOARD.value

        elif self.device_name == "notion2":
            self.brainflow_id = BoardIds.NOTION_2_BOARD.value

        elif self.device_name == "crown":
            self.brainflow_id = BoardIds.CROWN_BOARD.value

        elif self.device_name == "freeeeg32":
            self.brainflow_id = BoardIds.FREEEEG32_BOARD.value
            if self.serial_port is None:
                self.brainflow_params.serial_port = get_openbci_usb()

        elif self.device_name == "museS_bfn":
            self.brainflow_id = BoardIds.MUSE_S_BOARD.value

        elif self.device_name == "museS_athena_bfn":
            self.brainflow_id = BoardIds.MUSE_S_ATHENA_BOARD.value
            if self.mac_address:
                self.brainflow_params.mac_address = self.mac_address
            options = str(self.other or "p1041").strip()
            if "=" not in options:
                options = f"preset={options}"
            keys = [item.partition("=")[0].strip() for item in options.split(";")]
            if "low_latency" not in keys:
                options = options.rstrip(";") + ";low_latency=true"
            self.brainflow_params.other_info = options

        elif self.device_name == "museS_bfb":
            self.brainflow_id = BoardIds.MUSE_S_BLED_BOARD.value

        elif self.device_name == "muse2_bfn":
            self.brainflow_id = BoardIds.MUSE_2_BOARD.value

        elif self.device_name == "muse2_bfb":
            self.brainflow_id = BoardIds.MUSE_2_BLED_BOARD.value

        elif self.device_name == "muse2016_bfn":
            self.brainflow_id = BoardIds.MUSE_2016_BOARD.value

        elif self.device_name == "muse2016_bfb":
            self.brainflow_id = BoardIds.MUSE_2016_BLED_BOARD.value

        elif self.device_name == "synthetic":
            self.brainflow_id = BoardIds.SYNTHETIC_BOARD.value

        # some devices allow for an optional serial number parameter for better connection
        if self.serial_num:
            serial_num = str(self.serial_num)
            self.brainflow_params.serial_number = serial_num

        if self.serial_port:
            serial_port = str(self.serial_port)
            self.brainflow_params.serial_port = serial_port

        if self.device_name in ('cyton', 'cyton_daisy'):
            assert_ftdi_latency_1ms(str(self.brainflow_params.serial_port))

        # Initialize board_shim
        self.sfreq = BoardShim.get_sampling_rate(self.brainflow_id)
        self.board = BoardShim(self.brainflow_id, self.brainflow_params)
        self.board.prepare_session()

        # Apply board configuration if provided
        if self.config:
            # For Cyton boards, split config string by 'X' delimiter and apply each setting
            if 'cyton' in self.device_name:
                config_settings = [s for s in self.config.split('X') if s]
                for setting in config_settings:
                    cmd = setting + 'X'
                    response = self.board.config_board(cmd)
                    attempt = 1
                    while not response.startswith('Success') and attempt < 3:
                        attempt += 1
                        response = self.board.config_board(cmd)
                    print(f"[cyton config] {cmd} -> {response!r}"
                          + (f" (attempt {attempt})" if attempt > 1 else ""))
                    if not response.startswith('Success'):
                        logger.warning(
                            "[cyton config] %s never confirmed after %d attempts "
                            "- channel gain may not be applied", cmd, attempt)
            else:
                self.board.config_board(self.config)

        if self.analog_mode and 'cyton' in (self.device_name or ''):
            response = self.board.config_board('/2')
            print(f"[cyton analog mode] /2 -> {response!r}")

    def _start_brainflow(self):
        # only start stream if non exists
        if not self.stream_started:
            self.board.start_stream()

        self.stream_started = True

        # wait for signal to settle
        if (self.device_name.find("cyton") != -1) or (
            self.device_name.find("ganglion") != -1
        ):
            # wait longer for openbci cyton / ganglion
            sleep(10)
        else:
            sleep(5)

    def drain_brainflow(self):
        if getattr(self, "backend", None) != "brainflow" or not self.stream_started:
            return
        if getattr(self, "device_name", None) == "museS_athena_bfn":
            self._drained.append(self._read_athena_streams())
            if len(self._drained[-1]["default"]):
                self._last_drained_timestamp = self._drained[-1]["default"].index[-1]
            if self.save_fn:
                try:
                    self._write_recording(*self._save_athena_streams())
                except Exception as exc:
                    logger.warning("could not flush partial recording: %s", exc)
            return
        chunk = self.board.get_board_data()
        if chunk is not None and getattr(chunk, "size", 0):
            self._drained.append(chunk)
            self._last_drained_timestamp = chunk[self.timestamp_channel][-1]
        if self.save_fn:
            try:
                self._write_brainflow_csv(self._drained_data())
            except Exception as exc:
                logger.warning("could not flush partial recording: %s", exc)

    def _drained_data(self):
        if not self._drained:
            return np.empty((0, 0))
        if len(self._drained) == 1:
            return self._drained[0]
        return np.concatenate(self._drained, axis=1)

    def _write_brainflow_csv(self, data):
        if data is None or getattr(data, "size", 0) == 0:
            return
        self._write_recording(*self._brainflow_extract(data))

    def _stop_brainflow(self):
        """This functions kills the brainflow backend and saves the data to a CSV file."""

        # Collect session data and kill session
        if self.device_name == "museS_athena_bfn":
            try:
                self.board.stop_stream()
                self._drained.append(self._read_athena_streams())
            finally:
                self.board.release_session()
                self.stream_started = False
            ch_names, eeg_data, timestamps = self._save_athena_streams()
        else:
            self._drained.append(self.board.get_board_data())  # will clear board buffer
            data = self._drained_data()
            self.board.stop_stream()
            self.board.release_session()
            ch_names, eeg_data, timestamps = self._brainflow_extract(data)

        self._write_recording(ch_names, eeg_data, timestamps)

    def _save_athena_streams(self):
        streams = {name: pd.concat([block[name] for block in self._drained])
                   for name in self._drained[-1]}
        recording = Path(self.save_fn)
        directory = recording.parent / (recording.stem + "_streams")
        directory.mkdir(exist_ok=True)
        for name, frame in streams.items():
            frame.to_csv(directory / (name + ".csv"))
        if self.include_all_streams:
            output = self._align_athena_streams(streams)
        else:
            names = self.channels if self.ch_names is None else self.ch_names
            output = streams["default"][list(names)]
        return list(output.columns), output.to_numpy(), output.index.to_numpy()

    def _write_recording(self, ch_names, eeg_data, timestamps):
        # Create a column for the stimuli to append to the EEG data
        stim_array = create_stim_array(timestamps, self.markers)
        timestamps = timestamps[..., None]

        # Add an additional dimension so that shapes match
        total_data = np.append(timestamps, eeg_data, 1)

        # Append the stim array to data.
        total_data = np.append(total_data, stim_array, 1)

        # Subtract five seconds of settling time from beginning
        total_data = total_data[5 * self.sfreq :]
        data_df = pd.DataFrame(total_data, columns=["timestamps"] + ch_names + ["stim"])
        data_df.to_csv(self.save_fn, index=False)

    def _brainflow_extract(self, data):
        """
        Formats the data returned from brainflow to get
        ch_names; list of channel names
        eeg_data: NDArray of eeg samples
        timestamps: NDArray of timestamps
        """

        # transform data for saving
        data = data.T  # transpose data

        # explicitly assign channel names for EEG data
        if self.ch_names is not None:
            ch_names = self.ch_names
        # automatically assign the channel names for EEG data
        elif (
            self.brainflow_id == BoardIds.GANGLION_BOARD.value
            or self.brainflow_id == BoardIds.GANGLION_WIFI_BOARD.value
        ):
            # if a ganglion is used, use recommended default EEG channel names
            ch_names = ["fp1", "fp2", "tp7", "tp8"]
        elif self.brainflow_id == BoardIds.FREEEEG32_BOARD.value:
            ch_names = [f"eeg_{i}" for i in range(0, 32)]
        else:
            # otherwise select eeg channel names via brainflow API
            ch_names = BoardShim.get_eeg_names(self.brainflow_id)

        # pull EEG channel data via brainflow API
        eeg_data = data[:, BoardShim.get_eeg_channels(self.brainflow_id)]
        timestamps = data[:, BoardShim.get_timestamp_channel(self.brainflow_id)]

        if self.analog_mode:
            try:
                analog_idx = BoardShim.get_analog_channels(self.brainflow_id)
                if len(analog_idx):
                    aux_data = data[:, analog_idx]
                    eeg_data = np.append(eeg_data, aux_data, axis=1)
                    ch_names = list(ch_names) + [f"AUX{i}" for i in range(len(analog_idx))]
            except Exception as e:
                logger.warning("could not read analog channels: %s", e)

        return ch_names, eeg_data, timestamps

    def _brainflow_push_sample(self, marker):
        newest = self.board.get_current_board_data(1)[self.timestamp_channel]
        self.markers.append([marker, newest[0] if len(newest) else self._last_drained_timestamp])

    def get_recent_streams(self, n_samples=256):
        """Return Athena's default, auxiliary and ancillary frames, indexed by
        native timestamps. n_samples sets the window length in EEG samples.
        Reading a snapshot leaves samples in the recording buffers.
        """
        if self.device_name != "museS_athena_bfn":
            raise ValueError("get_recent_streams requires a Muse S Athena")
        if not self.stream_started:
            self._start_brainflow()
        return self._read_athena_streams(n_samples)

    @staticmethod
    def _align_athena_streams(streams):
        metadata = ["package_num", "marker"]
        output = streams["default"].drop(columns=metadata).copy()
        target = output.index.to_numpy()
        for preset in ("auxiliary", "ancillary"):
            source = streams[preset].drop(columns=metadata)
            source = source.loc[np.isfinite(source.index)].sort_index(kind="stable")
            source = source.loc[~source.index.duplicated(keep="last")]
            times = source.index.to_numpy()
            for channel, values in source.items():
                if not len(times):
                    output[channel] = np.nan
                elif channel == "battery":
                    held = values.reindex(target, method="ffill")
                    output[channel] = held.where(target <= times[-1]).to_numpy()
                else:
                    output[channel] = np.interp(target, times, values, left=np.nan, right=np.nan)
        return output

    def _read_athena_streams(self, n_samples=None, for_alignment=False):
        streams = {}
        for preset in (BrainFlowPresets.DEFAULT_PRESET, BrainFlowPresets.AUXILIARY_PRESET,
                       BrainFlowPresets.ANCILLARY_PRESET):
            desc = BoardShim.get_board_descr(self.brainflow_id, preset)
            if n_samples is None:
                data = self.board.get_board_data(preset=preset)
            else:
                count = int(np.ceil(n_samples * desc["sampling_rate"] / self.sfreq))
                if for_alignment and preset != BrainFlowPresets.DEFAULT_PRESET:
                    count += 1  # Include a sample before the EEG window when available.
                data = self.board.get_current_board_data(count, preset)

            names = [f"row_{i}" for i in range(desc["num_rows"])]
            for key, rows in desc.items():
                if key.endswith("_channel"):
                    names[rows] = key[:-8]
                elif key.endswith("_channels"):
                    labels = [f"{key[:-9]}_{i + 1}" for i in range(len(rows))]
                    if key == "eeg_channels":
                        labels = self.channels if self.ch_names is None else self.ch_names
                        if len(labels) != len(rows):
                            raise ValueError("Expected one channel name per Athena EEG electrode")
                    elif key in ("accel_channels", "gyro_channels"):
                        labels = [f"{key[:-9]}_{axis}" for axis in "xyz"]
                    for row, label in zip(rows, labels):
                        names[row] = label
            names[desc["timestamp_channel"]] = "timestamps"
            frame = pd.DataFrame(data.T, columns=names).set_index("timestamps")
            streams[preset.name.split("_")[0].lower()] = frame
        return streams

    def _brainflow_get_recent(self, n_samples=256):

        # initialize brainflow if not set
        if self.board == None:
            self._init_brainflow()

        # start branflow stream
        self._start_brainflow()

        # get the latest data
        data = self.board.get_current_board_data(n_samples)

        ch_names, eeg_data, timestamps = self._brainflow_extract(data)

        eeg_data = np.array(eeg_data)
        timestamps = np.array(timestamps)

        df = pd.DataFrame(eeg_data, index=timestamps, columns=ch_names)
        # print (df)
        return df



    ###########################
    #   Kernel Flow functions #
    ###########################


    def _init_kf(self):
        
        self._notes = None #muse_recent_inlet = None

        # Grab the init time for tracking
        dtstr = str(datetime.now()).replace(' ', '_').split('.')[0].replace(':', '-') 

        # Initiate connection to trigger-recording port
        host = 'localhost'  # could be another computer on network with a visible IP address?
        port = 6767
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.connect((host, port))
        self.kf_host = host
        self.kf_port = port
        self.kf_socket = sock

        # Triggers history list
        self.kf_triggers_history = []
        self.kf_triggers_history.append('Initiated connection: %s' %dtstr)

        # Optionally maintain a logfile
        if self.make_logfile:
            self.kf_logfile_fname = 'eegexpy_kf_logfile__%s.txt' % dtstr
            self.kf_logfile_handle = open(self.kf_logfile_fname, 'a')
            self.kf_logfile_handle.write('KF TRIGGERS LOGFILE %s \n\n' %dtstr)
             

    def _start_kf(self): #:, duration):

        kf_start_timestamp = int(time()*1e6)

        self.kf_evnum = 0
        self.kf_trialnum = 0

        # Send first data packet 
        data_to_send = {"id": self.kf_evnum,
                        "timestamp": kf_start_timestamp,
                        "event": "start_experiment",
                        "value": "0"
                        }
        self._kf_sendeventinfo(data_to_send)
        
        # Update logfile text
        self.kf_triggers_history.append({'kf_evnum': '%s' %self.kf_evnum,
                                         'kf_start_timestamp': kf_start_timestamp,
                                         'packet_sent': data_to_send})

    
    def _kf_push_sample(self, timestamp, marker, marker_name):


        self.kf_trialnum += 1

        # 1/3: Send start trial trigger
        self.kf_evnum+=1
        kf_trigger_timestamp = int(time()*1e6)
        data_to_send = {
                         "id": self.kf_evnum, #event_id,
                         "timestamp": kf_trigger_timestamp, # timestamp
                         "event": 'start_trial', #marker_name, #event_name,
                         "value": str(self.kf_trialnum), #str(marker_name), 
                        }
        self._kf_sendeventinfo(data_to_send)
        self.kf_triggers_history.append({'kf_evnum': '%s' %self.kf_evnum,
                                         'kf_trigger_timestamp': kf_trigger_timestamp,
                                         'experiment_timestamp': timestamp,
                                         'packet_sent': data_to_send})
        # 2/3: Send trial_type trigger
        self.kf_evnum+=1
        kf_trigger_timestamp = int(time()*1e6)
        data_to_send = {
                         "id": self.kf_evnum, #event_id,
                         "timestamp": kf_trigger_timestamp, # timestamp
                         "event": 'trial_type', #marker_name, #event_name,
                         "value": str(marker), #str(marker_name), 
                        }
        self._kf_sendeventinfo(data_to_send)
        self.kf_triggers_history.append({'kf_evnum': '%s' %self.kf_evnum,
                                         'kf_trigger_timestamp': kf_trigger_timestamp,
                                         'experiment_timestamp': timestamp,
                                         'packet_sent': data_to_send})
        # 3/3: Send end trial trigger
        self.kf_evnum+=1
        kf_trigger_timestamp = int(time()*1e6)
        data_to_send = {
                         "id": self.kf_evnum, #event_id,
                         "timestamp": kf_trigger_timestamp, # timestamp
                         "event": 'end_trial', #marker_name, #event_name,
                         "value":  str(self.kf_trialnum), #str(marker_name), 
                        }
        self._kf_sendeventinfo(data_to_send)
        self.kf_triggers_history.append({'kf_evnum': '%s' %self.kf_evnum,
                                         'kf_trigger_timestamp': kf_trigger_timestamp,
                                         'experiment_timestamp': timestamp,
                                         'packet_sent': data_to_send})
   
    def _stop_kf(self):

        self.kf_evnum+=1
        kf_stop_timestamp = int(time()*1e6)

        # Send end experiment trigger
        data_to_send = {
                        "id": self.kf_evnum,
                        "timestamp": kf_stop_timestamp,
                        "event": "end_experiment",
                        "value": "1"
                        }
        self._kf_sendeventinfo(data_to_send)

        self.kf_triggers_history.append({'kf_evnum': '%s' % self.kf_evnum,
                                         'kf_stop_timestamp': kf_stop_timestamp,
                                         'packet_sent': data_to_send})
       
        if self.make_logfile:
            self.kf_logfile_handle.write(self.kf_triggers_history)
            self.kf_logfile_handle.close()


    def _kf_sendeventinfo(self, event_info):

        event_info_pack = json.dumps(event_info).encode("utf-8")
        msg = struct.pack("!I", len(event_info_pack)) + event_info_pack
        self.kf_socket.sendall(msg)
   


    ###########################
    #   Serial Port Function  #
    ###########################


    def _init_serial(self):
        if self.serial_port:      # if a port name is supplied, open a serial port.
          self.serial = self._serial_open_port(PORT_ID=self.serial_port)
                                 # (otherwise, don't open; assuming serial obj will be
                                 #  manually added)


    def _serial_push_sample(self, marker, clearandflush=True, pulse_ms=5):
   
        if not (0 <= marker <= 255):  raise ValueError("marker code must be 045255")
        self.serial.write(bytes([marker]))
        if clearandflush:
         self.serial.flush()  # push immediately
         sleep(pulse_ms / 1000.0)
         self.serial.write(b"\x00")  # clear back to zero
         self.serial.flush()


    def _serial_open_port(self,PORT_ID="COM4", BAUD=115200):
        """
        PORT_ID = "COM4"  # Example of a stimulus delivery computer USB out port name 
        # on windows it should be sth like  # PORT_ID = "COM4"
        # on linux it should be sth like    # PORT_ID = "/dev/ttyUSB0"  
        # on macOS it should be sth like    # PORT_ID = "/dev/tty.usbserial-XXXX"  
        BAUD = 115200          # -> This matches BioSemi ActiView's serial settings
        """
        my_serial = Serial(PORT_ID, BAUD, bytesize=EIGHTBITS, parity=PARITY_NONE,
                           stopbits=STOPBITS_ONE, timeout=0, write_timeout=0)

        print("\nOpened Serial Port %s\n" %PORT_ID)

        return my_serial





    ################################
    #   Cedrus XID port functions  #
    ################################


    def _init_xid(self):
        if self.xid_num is not None:      # if an xis device number is supplied, open and init that device
            xids_list = pyxid2.get_xid_devices()
            xid = xids_list[self.xid_num]
            xid.init_device()
                                    # (otherwise, don't open; assuming an xid attribute will be
                                    #  manually added later)

            xid.set_pulse_duration(1000) # [ is this needed / optimal in all cases ? ]
            
            print("\nOpened XID Device #%s:\n%s" %(self.xid_num, xid))
            
            self.xid = xid


    def _xid_push_sample(self, marker):
   
        if not (0 <= marker <= 255):  raise ValueError("marker code must be 045255")
        self.xid.activate_line(lines=[marker])



    
    #################################
    #   Highlevel device functions  #
    #################################
    
    def start(self, fn, duration=None):
        """Starts the EEG device based on the defined backend.

        Parameters:
            fn (str): name of the file to save the sessions data to.
        """
        if fn:
            self.save_fn = fn

        if self.backend == "brainflow":
            self._start_brainflow()
            self.markers = []
            self._drained = []
            self._last_drained_timestamp = None
        elif self.backend == "muselsl":
            self._start_muse(duration)
        elif self.backend == "kernelflow":
            self._start_kf()
        elif self.backend == "serialport": 
            pass
        elif self.backend == "xidport":
            pass



    def push_sample(self, marker, timestamp, marker_name=None):
        """
        Universal method for pushing a marker and its timestamp to store alongside the EEG data.

        Parameters:
            marker (int): marker number for the stimuli being presented.
            timestamp (float): timestamp of stimulus onset from time.time() function.
        """
        if self.backend == "brainflow":
            self._brainflow_push_sample(marker=marker)
        elif self.backend == "muselsl":
            self._muse_push_sample(marker=marker, timestamp=timestamp)
        elif self.backend == "kernelflow":
           self._kf_push_sample(marker=marker,timestamp=timestamp, marker_name=marker_name)
        elif self.backend == "serialport": 
           self._serial_push_sample(marker=marker) 
        elif self.backend == "xidport":
           self._xid_push_sample(marker=marker)

    def drain(self):
        if self.backend == "brainflow":
            self.drain_brainflow()

    def stop(self):
        if self.backend == "brainflow":
            self._stop_brainflow()
        elif self.backend == "muselsl":
            pass
        elif self.backend == "kernelflow":
          self._stop_kf()

    def get_recent(self, n_samples: int = 256):
        """Return recent samples. Athena includes all sensors aligned to EEG timestamps.

        Usage:
        -------
        from eegnb.devices.eeg import EEG
        this_eeg = EEG(device='museS')
        df_rec = this_eeg.get_recent()
        """

        if self.device_name == "museS_athena_bfn":
            if not self.stream_started:
                self._start_brainflow()
            return self._align_athena_streams(self._read_athena_streams(n_samples, for_alignment=True))
        if self.backend == "brainflow":
            df = self._brainflow_get_recent(n_samples)
        elif self.backend == "muselsl":
            df = self._muse_get_recent(n_samples)
        else:
            raise ValueError(f"Unknown backend {self.backend}")

        # Sort out the sensor coils
        sorted_cols = sorted(df.columns)
        df = df[sorted_cols]

        return df
