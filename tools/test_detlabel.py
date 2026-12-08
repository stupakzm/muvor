#!/usr/bin/env python3
"""detlabel's file side: a hand-checked .truth survives a save, and detscore reads it."""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detlabel  # noqa: E402
import detscore  # noqa: E402

p = os.path.join(tempfile.mkdtemp(), "a.truth")
with open(p, "w") as f:
    f.write("# DRAFT — not yet checked\n10 20 30 40  # tree button: OK\n5 5 8 8  # omni 0.31\n")

checked, boxes = detlabel.load(p)
assert not checked
assert boxes == [(10, 20, 30, 40, "tree button: OK"), (5, 5, 8, 8, "omni 0.31")], boxes

boxes.append((100.4, 200.6, 50, 25, "hand"))
detlabel.save(p, True, boxes)
checked, again = detlabel.load(p)
assert checked, "a screen marked checked read back as a draft"
assert [b[4] for b in again] == ["tree button: OK", "omni 0.31", "hand"], again
assert detscore.read_boxes(p, 4)[2] == (100, 201, 50, 25), "detscore reads what detlabel wrote"

# Deleting picks the smallest box under the pointer, not the layout around it.
nested = [(0, 0, 500, 500, "omni"), (10, 10, 20, 20, "tree")]
assert detlabel.under(nested, 15, 15) == 1
assert detlabel.under(nested, 400, 400) == 0
assert detlabel.under(nested, 600, 600) is None

# A broken line names its file and line, not a bare float() error.
with open(p, "w") as f:
    f.write("# DRAFT\n1 2 3 4  # tree button: 8 x 8\n10 mines\n")
try:
    detlabel.load(p)
    raise AssertionError("a broken line loaded")
except ValueError as e:
    assert f"{p}:3" in str(e), e

print("detlabel: ok")
