English PrintSpeech
===================

Participants silently read printed stimuli and listen to recorded sounds.
Each main run has a 30-second fixation baseline, then 12 randomly ordered
blocks of six trials. Each stimulus lasts one second and is followed by one
second of fixation. Every block ends with 15 seconds of fixation. The final
message lasts five seconds. Practice has four blocks, nine trials, no baseline
and a one-second final message.

Install BACS2sans on the presentation computer or place BACS2sans.otf in
``eegnb/experiments/printspeech/stimuli/fonts/`` in the experiment checkout. The
false-font condition displays ordinary letter strings using its pseudoletters.
The font authors distribute their files in the `BACS project <https://osf.io/dj8qm/>`_.
The included CSV combines the English PrintSpeech condition lists and the
four practice worksheets. The WAV files are the original recordings.

Use the same subject number for paired runs in the example runner. The shared
list seed recreates the source task's shuffled lists across separate processes.
EPS1b and EPS2 retain the original fixed six-item vocoded-speech selection.
Block order is randomized separately for each run.

The trial CSV includes the condition, displayed text or WAV filename, block,
list seed, and timestamps in Unix seconds at stimulus onset and at the switch
to fixation. Onsets mark the display flip used to schedule playback. Main-run
markers 1 through 8 are visual regular words, auditory regular words, visual
irregular words, auditory irregular words, visual pseudowords, auditory
pseudowords, false font and vocoded speech, respectively. Practice sends no
markers. Escape during a run saves the trials presented so far.
