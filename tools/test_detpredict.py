#!/usr/bin/env python3
"""detpredict's dedupe: one label per click, the surest box kept."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detpredict import dedupe  # noqa: E402

BUTTON = (100, 100, 40, 20, 0.9)

# A near-copy of a surer box goes, whichever order they arrive in.
assert dedupe([(102, 101, 40, 20, 0.6), BUTTON]) == [BUTTON]
# Low IoU, but each would click the other: still one label.
assert dedupe([BUTTON, (95, 95, 70, 30, 0.5)]) == [BUTTON]
# A big box holding the button's centre, whose own centre is off it, is
# another target (a card around a button), not a copy.
card = (60, 60, 400, 300, 0.5)
assert dedupe([BUTTON, card]) == [BUTTON, card]
# Two neighbours in a row both stay.
right = (150, 100, 40, 20, 0.8)
assert dedupe([BUTTON, right]) == [BUTTON, right]

print("detpredict: ok")
