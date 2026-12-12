#!/usr/bin/env python3
"""detreview: the sample holds exactly the boxes on-tgt counts against."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detreview import tally, wrong  # noqa: E402

link = (100, 100, 80, 20)
on, off, faint = (102, 101, 76, 18, 0.9), (300, 300, 50, 20, 0.8), (400, 400, 50, 20, 0.1)
# A box over the link is right; one off it is wrong; one under min_conf is
# not shown at all, wrong or not.
assert wrong([link], [on, off, faint], 0.5) == [off]
# The cut is inclusive, as in detscore.
assert wrong([link], [off], 0.8) == [off]

got = tally(["# header", "0 a.com-12345678-1920 1 2 3 4 0.9 text", "", "1 b 1 2 3 4 0.5 text"])
assert got == {"text": 2}, got
try:
    tally(["0 a 1 2 3 4 0.9"])
except ValueError:
    pass
else:
    raise AssertionError("an unjudged line must not be counted")

print("detreview: ok")
