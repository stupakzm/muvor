#!/usr/bin/env python3
"""webtest — drive muvor through a page of tasks, on the real desktop, with no human.

    python3 tools/webtest.py              every task
    python3 tools/webtest.py b-save cv-3  only the tasks named (by target)
    python3 tools/webtest.py --list       the task names

WHAT IT DOES. Serves `tools/webtest.html` on 127.0.0.1, opens it in a NEW
LibreWolf instance (throwaway profile, --kiosk, its own process group),
and for each task presses muvor's hotkey, reads the labels off the `Show`
call, types the label of the task's target and whatever gesture follows,
and asserts what the page saw. Everything it opened is closed on success,
failure, an exception, Ctrl-C or SIGTERM.

WHY THE REAL DESKTOP. The nested-shell harness could not see where a click
lands: its pointer went through relative motion and pointer acceleration
(the old playtest.sh header, 2026-08-26). Here muvor clicks through the
real uictld onto the real seat, and the page reports which element got the
click, so a click that lands one row off FAILS. The cost: the desktop is
this harness's for the length of the run. Do not touch it.

WHAT IT IS NOT. Keys go in over org.gnome.Mutter.RemoteDesktop, the D-Bus
interface remote-desktop tools use. No /dev/input, no /dev/uinput, no uictl
key policy: muvor's rule that it never opens an input device is untouched,
because this is a test driver and not muvor.

A CLICK ON THE WRONG ELEMENT FAILS THE TASK (§4.5). A refused click (no
event at all) also fails it, but says so differently: refusing is a
feature, and the message tells the two apart.
"""

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "webtest.html")
HOTKEY = "alt+semicolon"
HOLD_MS = 220  # 40 ms past the extension's HOLD_MS, which is what a hand does

NAMED = {
    "alt": 0xFFE9, "shift": 0xFFE1, "ctrl": 0xFFE3, "tab": 0xFF09,
    "escape": 0xFF1B, "return": 0xFF0D, "semicolon": 0x003B,
}


def combo(spec):
    """`alt+semicolon` -> keysyms in press order."""
    return [NAMED[p.lower()] if p.lower() in NAMED else ord(p) for p in spec.split("+")]


# --------------------------------------------------------------- the page --

class Page:
    """The HTTP side: serves the page, collects what it reports."""

    def __init__(self):
        self.events = queue.Queue()
        self.rects = {}
        self.meta = {}
        self.ready = threading.Event()
        self.task = "starting"
        page = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, body, ctype):
                self.send_response(200)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/task":
                    self._send(page.task.encode(), "text/plain; charset=utf-8")
                else:
                    with open(PAGE, "rb") as f:
                        self._send(f.read(), "text/html; charset=utf-8")

            def do_POST(self):
                n = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/layout":
                    page.rects = body["rects"]
                    page.meta = body
                elif self.path == "/ready":
                    page.ready.set()
                elif self.path == "/event":
                    page.events.put(body)
                self._send(b"", "text/plain")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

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
        self.server.shutdown()


# ---------------------------------------------------------------- browser --

PREFS = """
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("browser.tabs.warnOnClose", false);
user_pref("layout.css.devPixelsPerPx", "1.0");
user_pref("privacy.resistFingerprinting", false);
user_pref("privacy.fingerprintingProtection", false);
user_pref("accessibility.force_disabled", 0);
user_pref("ui.key.menuAccessKeyFocuses", false);
"""


class Browser:
    """A LibreWolf that shares nothing with any window already open."""

    def __init__(self, url):
        self.profile = tempfile.mkdtemp(prefix="muvor-webtest-")
        with open(os.path.join(self.profile, "user.js"), "w") as f:
            f.write(PREFS)
        env = dict(os.environ, MOZ_ENABLE_WAYLAND="1")
        self.proc = subprocess.Popen(
            ["librewolf", "--new-instance", "--no-remote", "--profile", self.profile, "--kiosk", url],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,  # its own group, so every child dies with it
        )

    def close(self):
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
        shutil.rmtree(self.profile, ignore_errors=True)


# ------------------------------------------------------------------- keys --

def session_bus():
    return Gio.DBusConnection.new_for_address_sync(
        Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)


class Keys:
    """One RemoteDesktop session; mutter ends it when this connection drops."""

    IFACE = "org.gnome.Mutter.RemoteDesktop"

    def __init__(self):
        self.conn = session_bus()
        self.path = self._call("/org/gnome/Mutter/RemoteDesktop", self.IFACE, "CreateSession", None, "(o)")[0]
        self._call(self.path, f"{self.IFACE}.Session", "Start", None, "()")

    def _call(self, path, iface, method, args, reply):
        return self.conn.call_sync(self.IFACE, path, iface, method, args,
                                   GLib.VariantType(reply), 0, -1, None).unpack()

    def key(self, sym, down):
        self._call(self.path, f"{self.IFACE}.Session", "NotifyKeyboardKeysym",
                   GLib.Variant("(ub)", (sym, down)), "()")

    def run(self, script):
        """`tap:K down:K up:K hold:K:MS wait:MS`, space-separated."""
        for token in script.split():
            verb, *a = token.split(":")
            if verb == "wait":
                time.sleep(int(a[0]) / 1000)
            elif verb in ("tap", "hold"):
                syms = combo(a[0])
                for s in syms:
                    self.key(s, True)
                time.sleep(int(a[1]) / 1000 if verb == "hold" else 0.03)
                for s in reversed(syms):
                    self.key(s, False)
            elif verb in ("down", "up"):
                self.key(combo(a[0])[0], verb == "down")
            else:
                raise ValueError(f"unknown token {token!r}")

    def close(self):
        try:
            self._call(self.path, f"{self.IFACE}.Session", "Stop", None, "()")
        except GLib.Error:
            pass
        self.conn.close_sync(None)


class Overlay:
    """Watches the session bus for what muvor asks the shell to draw."""

    def __init__(self):
        self.shows = queue.Queue()
        self.conn = session_bus()
        self.conn.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.Monitoring",
            "BecomeMonitor", GLib.Variant("(asu)", ([
                "type='method_call',interface='org.muvor.Shell',member='Show'",
                "type='method_call',interface='org.muvor.Shell',member='ShowMarked'",
            ], 0)), GLib.VariantType("()"), 0, -1, None)
        self.conn.add_filter(self._on_message)  # runs on GDBus's worker thread

    def _on_message(self, _conn, msg, _incoming):
        if msg.get_member() in ("Show", "ShowMarked") and msg.get_body():
            labels = []
            for t in msg.get_body().unpack()[0]:
                if len(t) == 7:   # ShowMarked: x y w h click_x click_y label
                    labels.append((t[6], t[4], t[5]))
                else:             # Show: x y w h label — the badge's centre
                    labels.append((t[4], t[0] + t[2] // 2, t[1] + t[3] // 2))
            self.shows.put(labels)
        # Consume everything. A message passed on is dispatched, and GDBus
        # answers a method call nobody exports with an error; a monitor that
        # sends anything is disconnected by the bus, so only the first Show
        # was ever seen.
        return None

    def wait(self, seconds):
        try:
            return self.shows.get(timeout=seconds)
        except queue.Empty:
            return None

    def drain(self):
        while not self.shows.empty():
            self.shows.get_nowait()

    def close(self):
        if not self.conn.is_closed():
            self.conn.close_sync(None)


# ------------------------------------------------------------------ tasks --
#
# Each task: the target, the gesture after its label, and a check over the
# events the page reported. `{L}` is the target's label, `{c0}`/`{c1}` its
# characters. A hold enters movement mode at the target (§12); Tab leaves.

ENTER = "tap:{c0} hold:{c1}:" + str(HOLD_MS) + " wait:150"
LEAVE = "wait:200 tap:Tab"


def clicks(evs):
    return [e for e in evs if e["type"] in ("click", "auxclick", "contextmenu")]


def only_on(target, evs):
    """Every click-like event landed on `target`. None at all is a refusal."""
    cs = clicks(evs)
    if not cs:
        return "no click reached the page (refused, or missed the window)"
    wrong = sorted({e["id"] for e in cs if e["id"] != target})
    return f"clicked {', '.join(wrong)} instead" if wrong else None


def expect(target, *more):
    def check(evs):
        bad = only_on(target, evs)
        if bad:
            return bad
        for pred, why in more:
            if not any(pred(e) for e in evs):
                return why
        return None
    return check


def n_clicks(target, n):
    def check(evs):
        bad = only_on(target, evs)
        if bad:
            return bad
        got = len([e for e in evs if e["type"] == "click"])
        return None if got == n else f"{got} click events, wanted {n}"
    return check


def no_click(evs):
    cs = clicks(evs)
    return f"clicked {cs[0]['id']} — a hold must not click" if cs else None


TASKS = [
    # tap: the label alone is a left click
    ("b-save", "tap:{c0} tap:{c1}", expect("b-save")),
    ("b-delete", "tap:{c0} tap:{c1}", expect("b-delete")),
    ("ib-star", "tap:{c0} tap:{c1}", expect("ib-star")),
    ("tiny-x", "tap:{c0} tap:{c1}", expect("tiny-x")),
    ("a-help", "tap:{c0} tap:{c1}", expect("a-help")),
    ("cb-wifi", "tap:{c0} tap:{c1}",
     expect("cb-wifi", (lambda e: e["type"] == "change" and e.get("checked"), "checkbox not checked"))),
    ("r-medium", "tap:{c0} tap:{c1}",
     expect("r-medium", (lambda e: e["type"] == "change", "radio not selected"))),
    ("tab-billing", "tap:{c0} tap:{c1}",
     expect("tab-billing", (lambda e: e["type"] == "state", "tab not selected"))),
    ("in-search", "tap:{c0} tap:{c1}",
     expect("in-search", (lambda e: e["type"] == "focusin" and e["id"] == "in-search", "field not focused"))),
    # two steps: the menu opens, then a second hint picks from it
    ("menu-file", "tap:{c0} tap:{c1}", expect("menu-file")),
    ("menu-export", "tap:{c0} tap:{c1}", expect("menu-export")),
    # v12: the label's last key pressed again inside the double-click time
    ("dbl-tap", "tap:{c0} tap:{c1} wait:120 tap:{c1}",
     expect("dbl-tap", (lambda e: e["type"] == "dblclick", "no dblclick"))),
    ("tri-tap", "tap:{c0} tap:{c1} wait:120 tap:{c1} wait:120 tap:{c1}",
     expect("tri-tap", (lambda e: e["type"] == "click" and e["detail"] == 3, "no triple click"))),
    # ...and any other key in that window still types into the application
    ("in-type", "tap:{c0} tap:{c1} wait:80 tap:7",
     expect("in-type", (lambda e: e["type"] == "input" and e.get("value") == "7", "the 7 never reached the field"))),
    # movement mode's action keys
    ("dbl-file", ENTER + " tap:d " + LEAVE,
     expect("dbl-file", (lambda e: e["type"] == "dblclick", "no dblclick"))),
    ("ctx-area", ENTER + " tap:r " + LEAVE,
     expect("ctx-area", (lambda e: e["type"] == "contextmenu", "no contextmenu"))),
    # a real context menu holds a ClutterGrab, and keys skip the key focus
    # under it: after `r` the mode must still move (k, off the menu) and
    # click (f dismisses the menu, the second f lands) — v15
    ("ctx-native", ENTER + " tap:r wait:400 hold:k:900 wait:200 tap:f wait:400 tap:f " + LEAVE,
     lambda evs: None if any(e["type"] == "contextmenu" and e["id"] == "ctx-native" for e in evs)
     and any(e["type"] == "click" and e["id"] == "ctx-above" for e in evs)
     else "no click reached ctx-above after the menu opened — the mode went deaf"),
    ("tri-para", ENTER + " tap:g " + LEAVE,
     expect("tri-para", (lambda e: e["type"] == "click" and e["detail"] == 3, "no triple click"))),
    ("list-scroll", ENTER + " down:a hold:j:700 up:a " + LEAVE,
     lambda evs: None if any(e["type"] == "scroll" for e in evs) else "the list did not scroll"),
    ("drag-knob", ENTER + " down:f hold:l:700 up:f " + LEAVE,
     lambda evs: None if any(e["type"] == "drag" and e["left"] > 30 for e in evs)
     else "the knob did not move right"),
    # the camera: drawn items with no accessibility node
    ("cv-3", "tap:{c0} tap:{c1}", expect("cv-3")),
    # key timing, ported from playtest.sh
    # rollover released inside HOLD_MS is a tap
    ("b-cancel", "down:{c0} down:{c1} wait:20 up:{c0} wait:40 up:{c1}", expect("b-cancel")),
    # rollover held past HOLD_MS is movement mode, and clicks nothing
    ("ib-bell", "down:{c0} down:{c1} wait:20 up:{c0} wait:230 up:{c1} wait:300 " + LEAVE, no_click),
    # §12.14: release the held key and reach for an action key at once;
    # the action key must not be eaten
    ("a-docs", "tap:{c0} hold:{c1}:" + str(HOLD_MS) + " wait:120 tap:f " + LEAVE, n_clicks("a-docs", 1)),
    # §12.16: a held `d` is one double click, however long autorepeat runs
    ("a-about", ENTER + " hold:d:700 " + LEAVE, n_clicks("a-about", 2)),
    # free mode has no hotkey: `muvor free` starts it, hjkl move, Escape ends
    ("free-mode", "wait:2000 hold:l:700 wait:300 hold:j:700 wait:300 tap:Escape", None),
]


def label_for(target, rect, labels):
    """The label whose click point lies inside the target, nearest its centre."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    inside = [(abs(lx - cx) + abs(ly - cy), lab) for lab, lx, ly in labels
              if x <= lx <= x + w and y <= ly <= y + h]
    return min(inside)[1] if inside else None


def warm_up(keys, overlay, page, seconds=30):
    """Hint and cancel until a label lands on a tree target; return the wait.

    Gecko builds its accessibility cache only once something asks, and
    until then every element answers zero-size extents — muvor rejects them
    all as degenerate and only the camera's labels appear (measured
    2026-11-30: 0 targets on the first `muvor dump`, 24 five seconds later).
    Without this the first tasks would test that, not the gesture.
    """
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        overlay.drain()
        keys.run(f"tap:{HOTKEY}")
        labels = overlay.wait(8)
        keys.run("wait:200 tap:Escape wait:400")
        if labels and label_for("b-save", page.rects["b-save"], labels):
            return time.monotonic() - start
        time.sleep(2)
    return None


def first_click(page, seconds=10):
    """Click the status line once, outside any task; return how long the page
    took to report it, or None if it never did.

    The first click into a fresh LibreWolf stalls its parent process ~2.5 s
    (measured 2026-12-01: the click fires in the page 80 ms after the keys,
    then every request the page makes, the 300 ms `/task` poll included,
    queues for 2.4 s and flushes at once). A bare `muvor click` does it with
    no hint and no overlay, and neither muvor nor the browser spends CPU in
    it, so it is Gecko waiting on something and not muvor. Paid here, it
    cannot outlast the first task's 1.5 s window and land on the next task.

    The stall is one per launch, but not always on the first click: with the
    tree ready in 0.8 s it has landed on the click after (measured
    2026-12-09: status 0.03 s, then b-save's click 2.5 s late, credited to
    b-delete), and a prompt first click does not mean it has passed. So
    settle() clicks until the page has answered promptly for STEADY seconds.
    """
    x, y, w, h = page.rects["status"]
    page.drain()
    start = time.monotonic()
    subprocess.run(["muvor", "click", str(round(x + w / 2)), str(round(y + h / 2))],
                   stdout=subprocess.DEVNULL, check=True)
    while (left := start + seconds - time.monotonic()) > 0:
        try:
            if page.events.get(timeout=left)["type"] == "click":
                return time.monotonic() - start
        except queue.Empty:
            break
    return None


PROMPT = 0.5  # s: a click the page reports within this is not stalled
STEADY = 3.0  # s of nothing but prompt clicks; the stall lasts ~2.5 s


def settle(page, seconds=30):
    """first_click until every click for STEADY seconds came back within
    PROMPT; return the time spent, or None if the page never got there."""
    start = steady = time.monotonic()
    while (now := time.monotonic()) - start < seconds:
        if now - steady >= STEADY:
            return now - start
        took = first_click(page)
        if took is None:
            return None
        if took >= PROMPT:
            steady = time.monotonic()
        time.sleep(0.3)
    return None


def run_free(keys, script):
    """`muvor free` over the page; it must report having moved the pointer,
    and the shell must have put its marker up and taken it down (v13)."""
    since = f"@{time.time():.3f}"
    proc = subprocess.Popen(["muvor", "free"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        keys.run(script)
        out, _ = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    m = re.search(r"left free mode .* after (\d+) move", out)
    if not m:
        return f"free mode did not end cleanly: {out.strip()[-200:]!r}"
    if int(m.group(1)) == 0:
        return "free mode moved the pointer 0 times"
    return marker_lines(since, ["on", "off"])


def marker_lines(since, want):
    """The shell's dot, as it logged going up and down since `since`."""
    journal = subprocess.run(["journalctl", "--user", "--since", since, "-o", "cat"],
                             capture_output=True, text=True, check=True).stdout
    marks = re.findall(r"muvor: marker (on|off)", journal)
    return None if marks == want else f"marker lines {marks}, wanted {want}"


# v14: movement mode's dot is up while the pointer is still, down while `l`
# moves it, back up when it stops, and gone with the mode.
MARKS = {"drag-knob": ["on", "off", "on", "off"]}


def run_task(keys, overlay, page, target, script, check):
    page.task = f"now: {target}"
    if target == "free-mode":
        return run_free(keys, script)
    page.drain()
    overlay.drain()
    keys.run(f"tap:{HOTKEY}")
    labels = overlay.wait(8)
    if labels is None:
        return "no overlay within 8 s — is the window focused, the hotkey bound?"
    rect = page.rects.get(target)
    if rect is None:
        keys.run("tap:Escape")
        return "the page reported no rectangle for it"
    lab = label_for(target, rect, labels)
    if lab is None:
        keys.run("tap:Escape")
        return (f"no label among {len(labels)} lands on it — detection missed it "
                f"(target {[round(v) for v in rect]}, labels at {[(l, x, y) for l, x, y in labels]})")
    since = f"@{time.time():.3f}"
    keys.run(script.format(L=lab, c0=lab[0], c1=lab[1] if len(lab) > 1 else ""))
    why = check(page.collect(1.5))
    if why is None and target in MARKS:
        why = marker_lines(since, MARKS[target])
    return why


def main(argv):
    if argv[:1] == ["--list"]:
        print("\n".join(t[0] for t in TASKS))
        return 0
    chosen = [t for t in TASKS if not argv or t[0] in argv]
    unknown = set(argv) - {t[0] for t in TASKS}
    if unknown:
        print(f"webtest: no task named {', '.join(sorted(unknown))} (--list)")
        return 2

    # SIGTERM takes the same exit as Ctrl-C, so `finally` closes the browser.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    page = Page()
    browser = keys = overlay = None
    failed = 0
    try:
        browser = Browser(page.url)
        if not page.ready.wait(30):
            print("webtest: the page did not load within 30 s")
            return 1
        keys, overlay = Keys(), Overlay()
        took = warm_up(keys, overlay, page)
        if took is None:
            print("webtest: the page's accessibility tree never reached muvor in 30 s")
            return 1
        print(f"webtest: tree ready after {took:.1f} s")
        took = settle(page)
        if took is None:
            print("webtest: plain `muvor click`s on the page never came back promptly in 30 s")
            return 1
        print(f"webtest: clicks answered promptly after {took:.1f} s")
        print(f"webtest: {len(chosen)} task(s), page {page.meta.get('w')}x{page.meta.get('h')} "
              f"dpr {page.meta.get('dpr')} — do not touch the desktop")
        for target, script, check in chosen:
            try:
                why = run_task(keys, overlay, page, target, script, check)
            except GLib.Error as e:
                why = f"D-Bus: {e.message}"
            print(f"{'ok   ' if why is None else 'FAIL '} {target}" + (f": {why}" if why else ""), flush=True)
            failed += why is not None
            keys.run("wait:400")
        print(f"webtest: {len(chosen) - failed}/{len(chosen)} passed")
        return 1 if failed else 0
    except KeyboardInterrupt:
        print("webtest: interrupted")
        return 130
    finally:
        # Browser first: it is the one thing a reader would see left behind.
        # Each part is closed on its own, so one that fails cannot keep the
        # rest open.
        for part in (browser, keys, overlay, page):
            if part is None:
                continue
            try:
                part.close()
            except Exception as e:  # noqa: BLE001 — reported, and the rest still close
                print(f"webtest: closing {type(part).__name__}: {e}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
