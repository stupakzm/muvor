#!/usr/bin/env python3
"""Do muvor's clicks land on GTK4 widgets? (crates/muvor-atspi/src/drift.rs)

    python3 tools/gtk4truth.py [-v] [PROGRAM ...]

GTK4 tells AT-SPI wrong positions and its hit-test agrees with them, so the
accessibility bus cannot answer this. Each PROGRAM is started with
tools/gtk4truth.c preloaded, which writes down where every widget really is;
`muvor dump` then says where muvor would click.

It OPENS WINDOWS, so run it in a virtual machine or with the desktop free, with
none of the programs already running. Needs a C compiler and GTK4's headers
(Debian: libgtk-4-dev). Moves no pointer and presses no key; each program is
killed when measured.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROGRAMS = """gnome-calculator gnome-calendar gnome-characters gnome-clocks
gnome-contacts gnome-control-center gnome-system-monitor gnome-text-editor
gnome-weather nautilus""".split()
MUVOR = os.environ.get("MUVOR", "muvor")
LINE = re.compile(
    r"^  ([a-z;]+)  (.{16,}?) +(-?\d+),(-?\d+) (\d+)x(\d+) .*?(?:  drift (-?\d+),(-?\d+))?$"
)


def targets(dump):
    """[(label, role, (x, y, w, h), (drift x, drift y))] from `muvor dump`."""
    found = []
    for m in filter(None, map(LINE.match, dump.splitlines())):
        x, y, w, h, dx, dy = (int(g or 0) for g in m.groups()[2:])
        found.append((m[1], m[2].strip(), (x, y, w, h), (dx, dy)))
    return found


def widgets(truth):
    """[(type, real rect, reported rect)] from the probe's file."""
    rows = (line.split("|") for line in truth.splitlines())
    return [(r[0], tuple(map(int, r[1:5])), tuple(map(int, r[5:9]))) for r in rows]


def centre(r):
    return r[0] + r[2] // 2, r[1] + r[3] // 2


def holds(r, x, y):
    return r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]


def widget_of(rect, drift, rows):
    """The widget a target came from: muvor keeps part of what was reported,
    so it is the smallest one whose reported rectangle has that part in it."""
    x, y = rect[0] + drift[0], rect[1] + drift[1]
    around = [
        row
        for row in rows
        if row[2][0] <= x
        and row[2][1] <= y
        and row[2][0] + row[2][2] >= x + rect[2]
        and row[2][1] + row[2][3] >= y + rect[3]
    ]
    return min(around, key=lambda row: row[2][2] * row[2][3], default=None)


def off(a, b):
    (ax, ay), (bx, by) = centre(a), centre(b)
    return max(abs(ax - bx), abs(ay - by))


def build(into):
    flags = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "gtk4"], check=True, capture_output=True, text=True
    ).stdout.split()
    so = into / "gtk4truth.so"
    source = Path(__file__).with_name("gtk4truth.c")
    subprocess.run(["cc", "-shared", "-fPIC", "-o", so, source, *flags, "-lm"], check=True)
    return so


def measure(program, so, into):
    env = dict(os.environ, LD_PRELOAD=str(so), GTK4TRUTH_DIR=str(into))
    with open(os.devnull, "w") as null:
        try:
            app = subprocess.Popen([program], env=env, stdout=null, stderr=null)
        except FileNotFoundError:
            return None
    try:
        time.sleep(8)
        truth = into / str(app.pid)
        if not truth.exists():
            return None
        window = [MUVOR, "dump", "--pid", str(app.pid)]
        found = targets(subprocess.run(window, capture_output=True, text=True).stdout)
        refused = {
            label
            for label, *_ in found
            if "REFUSED"
            in subprocess.run([*window, "--type", label], capture_output=True, text=True).stdout
        }
        return found, widgets(truth.read_text()), refused
    finally:
        app.kill()
        app.wait()


def main():
    verbose = "-v" in sys.argv[1:]
    programs = [a for a in sys.argv[1:] if a != "-v"] or PROGRAMS
    total = [0] * 6
    heads = ("targets", "GTK lands", "muvor lands", "GTK >=6px", "muvor >=6px", "refused")
    print(f"{'program':24}" + "".join(f"{h:>13}" for h in heads))
    with tempfile.TemporaryDirectory() as tmp:
        so = build(Path(tmp))
        for program in programs:
            got = measure(program, so, Path(tmp))
            if got is None or not got[0]:
                print(f"{program:24}  NOT MEASURED ({'not installed, or no truth file' if got is None else 'no targets'})")
                continue
            found, rows, refused = got
            n = [0] * 6
            for label, role, rect, drift in found:
                widget = widget_of(rect, drift, rows)
                if widget is None:
                    print(f"  {program}: no widget for {label} {role} {rect}")
                    continue
                kind, real, reported = widget
                lands = holds(real, *centre(rect))
                n[0] += 1
                n[1] += holds(real, *centre(reported))
                n[2] += lands
                n[3] += off(reported, real) >= 6
                n[4] += off(rect, real) >= 6
                n[5] += label in refused
                if verbose and (not lands or off(rect, real) >= 6 or label in refused):
                    print(f"  {label} {role} {kind} real {real} reported {reported} muvor {rect}")
            print(f"{program:24}" + "".join(f"{v:13}" for v in n))
            total = [a + b for a, b in zip(total, n)]
    print(f"{'total':24}" + "".join(f"{v:13}" for v in total))


if __name__ == "__main__":
    main()
