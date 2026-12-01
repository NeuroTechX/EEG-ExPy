"""Build the English PrintSpeech trial order from the original condition lists."""

import csv
from collections import defaultdict
from pathlib import Path
from random import Random

from pandas import DataFrame

STIMULI = Path(__file__).parent / "stimuli"
VARIANTS = ("EPS1", "EPS2", "EPS1b", "EPS2b", "Practice")
# The original Cedrus line numbers are one-based in this order.
CONDITIONS = ("viswordreg", "audwordreg", "viswordirreg", "audwordirreg",
              "vispsu", "audpsu", "visff", "audvc")
PRACTICE = ("audvc_practice", "visff_practice", "visword_practice", "audword_practice")


def build_trials(variant, list_seed, block_rng):
    """A paired run shares the list seed but draws its own block order."""
    pools = defaultdict(list)
    with (STIMULI / "conditions.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            pools[row["condition"]].append(row["stimulus"])

    if variant == "Practice":
        blocks = [(name, pools[name]) for name in PRACTICE]
    else:
        first_slice = variant in ("EPS1", "EPS2b")
        start = 0 if first_slice else 6
        extra = (8, 2, 3, 5) if first_slice else (4, 6, 1, 7)
        rng = Random(list_seed)
        # EPS1b/EPS2 block 8 reads a fixed workbook in the original task.
        fixed_vocoded = pools["audvc"][6:12]
        for name in CONDITIONS:
            rng.shuffle(pools[name])
        blocks = [(name, pools[name][start:start + 6]) for name in CONDITIONS]
        if not first_slice:
            blocks[7] = ("audvc", fixed_vocoded)
        for code in extra:
            name = CONDITIONS[code - 1]
            items = pools[name][12:18]
            if first_slice and name == "vispsu":
                block_rng.shuffle(items)  # Builder trial12 uses random order here
            blocks.append((name, items))

    block_rng.shuffle(blocks)
    rows = []
    for number, (name, items) in enumerate(blocks, start=1):
        marker = CONDITIONS.index(name) + 1 if variant != "Practice" else None
        rows.extend((number, name, item, marker) for item in items)
    return DataFrame(rows, columns=["block", "condition", "stimulus", "marker"])
