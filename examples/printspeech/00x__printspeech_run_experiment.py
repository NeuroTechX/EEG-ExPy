"""Run an English PrintSpeech session
=================================

Install the BACS2 false font on the presentation computer. The condition
lists and audio used by the five runs are included in the package.
From the repository root, run for example::

    python examples/printspeech/00x__printspeech_run_experiment.py EPS1 --subject 7
    python examples/printspeech/00x__printspeech_run_experiment.py EPS2 --subject 7 --board muse2

Use EPS1 followed by EPS2, or EPS1b followed by EPS2b. The example uses
the subject number as the shared list seed. Practice can be run on its own.
Use --xid 0 to send the original condition markers to the first Cedrus device.
"""

import argparse


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("variant", choices=("EPS1", "EPS2", "EPS1b", "EPS2b", "Practice"),
                        nargs="?", default="EPS1")
    parser.add_argument("--subject", type=int, default=0)
    parser.add_argument("--session", type=int, default=0)
    parser.add_argument("--board", help="EEG-ExPy recording device, e.g. muse2")
    parser.add_argument("--xid", type=int, help="Cedrus trigger device index")
    parser.add_argument("--test", action="store_true",
                        help="Show one trial per condition and save under a separate test folder")
    args = parser.parse_args()

    from eegnb import generate_save_fn
    from eegnb.devices.eeg import EEG
    from eegnb.experiments import PrintSpeech

    name = f"{args.variant}_test" if args.test else args.variant
    save_fn = generate_save_fn(args.board or "behavioral", name, args.subject, args.session)
    eeg = EEG(device=args.board) if args.board else None
    devices = [EEG(device="nirsport2", xid_num=args.xid)] if args.xid is not None else None
    experiment = PrintSpeech(args.variant, eeg=eeg, devices=devices, save_fn=save_fn,
                             list_seed=args.subject, test=args.test, use_fullscr=not args.test)
    completed = experiment.run()
    print("Completed" if completed else "Stopped", args.variant)
    if experiment.trials_fn.exists():
        print("Trial log:", experiment.trials_fn)


if __name__ == "__main__":
    main()
