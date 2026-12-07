#!/usr/bin/env python3
"""gtktest — movement mode against a real GTK4 popup menu, real keys, no human.

    python3 tools/gtktest.py              every task
    python3 tools/gtktest.py menu-pick    only the tasks named
    python3 tools/gtktest.py --list       the task names

WHY. Extension v15 fixed movement mode going deaf after its own `r`: a
right click opens an xdg_popup, mutter backs it with a ClutterGrab, and
under a grab keys skip the stage key focus (2026-12-07). webtest's
`ctx-native` cannot show that — LibreWolf's menu passed on v14 too. This
opens a GtkPopoverMenu, the kind that went deaf in Nautilus, and asserts
that `hjkl`, `f` and Tab still reach movement mode while it is up.

WHAT IT OPENS. `tools/gtktest_app.py`: one fullscreen GTK4 window, NON_UNIQUE,
in its own process group, killed on success, failure, an exception, Ctrl-C
or SIGTERM. It reports what it saw as JSON lines on stdout. Keys go in over
mutter RemoteDesktop and clicks through the real uictld, as in webtest.py,
whose key and overlay plumbing this reuses. The desktop is the harness's for
about a minute: do not touch it.
"""

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from webtest import HOLD_MS, HOTKEY, Keys, Overlay, label_for  # noqa: E402

from gi.repository import GLib  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "gtktest_app.py")

# Movement mode's plain step: 1 px a tick at 90 Hz (muvor-core motion.rs,
# Params::default). Holds are sized from the distance the label left.
PX_PER_S = 90


class App:
    """The GTK4 window, and the events it reports."""

    def __init__(self):
        self.events = queue.Queue()
        self.rects = None
        self.proc = subprocess.Popen([sys.executable, "-I", APP], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            ev = json.loads(line)
            if ev["type"] == "layout":
                self.rects = ev["rects"]
            else:
                self.events.put(ev)

    def wait_layout(self, seconds):
        end = time.monotonic() + seconds
        while self.rects is None and time.monotonic() < end:
            time.sleep(0.1)
        return self.rects

    def drain(self):
        while not self.events.empty():
            self.events.get_nowait()

    def collect(self, seconds):
        out, end = [], time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                out.append(self.events.get(timeout=left))
            except queue.Empty:
                break
        return out

    def close(self):
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()


def fullscreen_at_origin():
    """The window covers the screen from 0,0, so widget coords are screen
    coords. Read from the compositor rather than assumed."""
    out = subprocess.run(["muvor", "shell", "windows"], capture_output=True, text=True, check=True).stdout
    m = re.search(r"local\.muvor\.gtktest\s+(-?\d+),(-?\d+)\s+(\d+)x(\d+)", out)
    if not m:
        return "the compositor lists no gtktest window"
    x, y, w, h = map(int, m.groups())
    return None if (x, y) == (0, 0) else f"gtktest window at {x},{y} {w}x{h}, not fullscreen at 0,0"


# ------------------------------------------------------------------ tasks --
#
# Every task enters movement mode on the zone and opens its menu with `r`.
# `{up}` is a hold of `k` sized to carry the pointer from where the label put
# it to the middle of g-above.

ENTER = "tap:{c0} hold:{c1}:" + str(HOLD_MS) + " wait:150"
MENU = ENTER + " tap:r wait:500"


def dot_ended(since):
    """Tab reached the mode: its dot is down. Only the last word counts, since
    the dot may go down and up again while the pointer moves."""
    journal = subprocess.run(["journalctl", "--user", "--since", since, "-o", "cat"],
                             capture_output=True, text=True, check=True).stdout
    marks = re.findall(r"muvor: marker (on|off)", journal)
    return None if marks[-1:] == ["off"] else f"the dot is still up after Tab (marker lines {marks}) — Tab never reached the mode"


def opened(evs):
    if not any(e["type"] == "contextmenu" for e in evs):
        return "`r` did not right-click the zone"
    if not any(e["type"] == "menu" and e["state"] == "open" for e in evs):
        return "the zone's popover never opened"
    return None


def pick_first(evs):
    return opened(evs) or (None if any(e["type"] == "activate" for e in evs)
                           else "no menu item was activated — `j` or `f` never reached the mode")


def leave_menu(evs):
    bad = opened(evs)
    if bad:
        return bad
    clicked = [e["id"] for e in evs if e["type"] == "click"]
    if "g-above" not in clicked:
        return f"no click on g-above after the menu opened (clicks: {clicked}) — the mode went deaf"
    wrong = sorted(set(clicked) - {"g-above"})
    return f"also clicked {', '.join(wrong)}" if wrong else None


TASKS = [
    # j onto the first item (the popover opens just below the pointer), f picks it
    ("menu-pick", MENU + " hold:j:450 wait:150 tap:f wait:300 tap:Tab", pick_first, None),
    # k off the menu to g-above; the first f dismisses the popover, the second lands
    ("menu-leave", MENU + " hold:k:{up} wait:200 tap:f wait:400 tap:f wait:200 tap:Tab", leave_menu, None),
    # Tab ends the mode with the menu still up: the dot comes down
    ("menu-tab", MENU + " tap:Tab wait:300 tap:Escape", opened, "tab"),
]


def run_task(keys, overlay, app, script, check, marks):
    app.drain()
    overlay.drain()
    keys.run(f"tap:{HOTKEY}")
    labels = overlay.wait(8)
    if labels is None:
        return "no overlay within 8 s — is the window focused, the hotkey bound?"
    lab = label_for("g-zone", app.rects["g-zone"], labels)
    if lab is None:
        keys.run("tap:Escape")
        return f"no label among {len(labels)} lands on g-zone — detection missed it"
    ly = next(y for name, _x, y in labels if name == lab)
    _ax, ay, _aw, ah = app.rects["g-above"]
    up = round((ly - (ay + ah / 2)) / PX_PER_S * 1000)
    since = f"@{time.time():.3f}"
    keys.run(script.format(c0=lab[0], c1=lab[1] if len(lab) > 1 else "", up=up))
    why = check(app.collect(1.5))
    if why is None and marks == "tab":
        why = dot_ended(since)
    return why


def main(argv):
    if argv[:1] == ["--list"]:
        print("\n".join(t[0] for t in TASKS))
        return 0
    chosen = [t for t in TASKS if not argv or t[0] in argv]
    unknown = set(argv) - {t[0] for t in TASKS}
    if unknown:
        print(f"gtktest: no task named {', '.join(sorted(unknown))} (--list)")
        return 2

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    app = keys = overlay = None
    failed = 0
    try:
        app = App()
        if app.wait_layout(15) is None:
            print("gtktest: the GTK4 window reported no layout within 15 s")
            return 1
        bad = fullscreen_at_origin()
        if bad:
            print(f"gtktest: {bad}")
            return 1
        keys, overlay = Keys(), Overlay()
        print(f"gtktest: {len(chosen)} task(s) — do not touch the desktop")
        for name, script, check, marks in chosen:
            try:
                why = run_task(keys, overlay, app, script, check, marks)
            except GLib.Error as e:
                why = f"D-Bus: {e.message}"
            print(f"{'ok   ' if why is None else 'FAIL '} {name}" + (f": {why}" if why else ""), flush=True)
            failed += why is not None
            keys.run("wait:300 tap:Escape wait:400")  # no menu left open into the next task
        print(f"gtktest: {len(chosen) - failed}/{len(chosen)} passed")
        return 1 if failed else 0
    except KeyboardInterrupt:
        print("gtktest: interrupted")
        return 130
    finally:
        for part in (app, keys, overlay):
            if part is None:
                continue
            try:
                part.close()
            except Exception as e:  # noqa: BLE001 — reported, and the rest still close
                print(f"gtktest: closing {type(part).__name__}: {e}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
