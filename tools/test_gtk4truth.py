"""tools/gtk4truth.py's reading and matching, on text as the tools print it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import gtk4truth as g

DUMP = """bounds           0,0 360x616
  gk  button           12,512 64x44         1  drift 12,12
  ja  button           320,6 27x28          Close  drift -7,-6
  fa  push button      5,5 20x20            plain
"""
found = g.targets(DUMP)
assert [t[0] for t in found] == ["gk", "ja", "fa"], found
assert found[0][2:] == ((12, 512, 64, 44), (12, 12)), found[0]
assert found[2][1:] == ("push button", (5, 5, 20, 20), (0, 0)), found[2]

# A grid holding the button: both contain it, the button is the smaller.
rows = g.widgets("GtkGrid|12|368|336|236|24|380|336|236\nGtkButton|12|512|64|44|24|524|64|44\n")
kind, real, reported = g.widget_of(found[0][2], found[0][3], rows)
assert kind == "GtkButton"
assert g.off(reported, real) == 12 and g.off(found[0][2], real) == 0
assert g.holds(real, *g.centre(found[0][2]))
assert not g.holds((0, 0, 14, 14), *g.centre((12, 12, 14, 14)))
assert g.widget_of((900, 900, 5, 5), (0, 0), rows) is None
print("ok    gtk4truth: reads dump and probe, matches the widget")
