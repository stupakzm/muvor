#!/usr/bin/env python3
"""gtkgen: desktop training screens from random GTK4 windows (plan.md §13.7 C).

    python3 tools/gtkgen.py OUT N [--seed S]   # OUT/gtk-<seed>.png + .truth + .text
    python3 tools/gtkgen.py --selftest

The web corpus cannot teach a desktop toolkit's look: 14 px radios (webtest
r-medium), header-bar buttons, switches, spin buttons. Each screen here is a
random window built from those widgets, and its labels come from the window's
own widget tree — exact, like webrender's DOM — in detscore's format, with
`.text` for labels no click is meant for (§13.7 A1).

It runs under gtk4-broadwayd, GTK's headless display server, on a private
display: no window ever reaches the desktop (CLAUDE.md), and the window
renders itself to PNG (Gtk.WidgetPaintable), so nothing is captured.
"""

import os
import random
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

WORDS = ("Open Save Cancel Apply Close Delete Rename Share Export Import Print Search Settings "
         "Account Network Display Sound Power Privacy Users Files Music Photos Videos Backup "
         "Update Install Remove Refresh Connect Advanced General Details Preview Edit View "
         "Help About Sync Download Upload Folder Name Size Modified Type Location Default").split()
ICONS = ("document-open-symbolic", "document-save-symbolic", "edit-delete-symbolic", "edit-copy-symbolic",
         "list-add-symbolic", "list-remove-symbolic", "go-previous-symbolic", "go-next-symbolic",
         "view-refresh-symbolic", "system-search-symbolic", "open-menu-symbolic", "view-grid-symbolic",
         "view-list-symbolic", "media-playback-start-symbolic", "starred-symbolic", "user-trash-symbolic")
SIZES = ((1920, 1048), (1366, 705), (1280, 960), (1600, 860), (1024, 700), (800, 600))
DISPLAY = ":7"


def text_kind(cls_names):
    """`target`, `text` or None for a widget, from its class and its ancestors'.

    `cls_names` is the widget's GType name first, then each ancestor's. A
    label inside a target is the target's own caption: neither.
    """
    TARGETS = {"GtkButton", "GtkToggleButton", "GtkCheckButton", "GtkSwitch", "GtkEntry",
               "GtkPasswordEntry", "GtkSearchEntry", "GtkSpinButton", "GtkDropDown", "GtkScale",
               "GtkLinkButton", "GtkMenuButton", "GtkListBoxRow", "GtkStackSwitcher", "GtkTextView"}
    own, ancestors = cls_names[0], cls_names[1:]
    if any(a in TARGETS for a in ancestors):
        return None
    if own in TARGETS:
        return "target"
    if own == "GtkLabel":
        return "text"
    return None


def build(rng, Gtk):
    """A random window's content: a header bar, then 2-4 random sections."""
    win = Gtk.Window()
    hb = Gtk.HeaderBar()
    hb.set_title_widget(Gtk.Label(label=" ".join(rng.sample(WORDS, rng.randint(1, 2)))))
    for _ in range(rng.randint(0, 3)):
        hb.pack_start(Gtk.Button.new_from_icon_name(rng.choice(ICONS)))
    for _ in range(rng.randint(0, 3)):
        hb.pack_end(Gtk.Button.new_from_icon_name(rng.choice(ICONS)) if rng.random() < 0.7
                    else Gtk.MenuButton(icon_name="open-menu-symbolic"))
    win.set_titlebar(hb)
    outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    if rng.random() < 0.5:
        side = Gtk.ListBox()
        side.set_size_request(rng.randint(160, 260), -1)
        for w in rng.sample(WORDS, rng.randint(3, 10)):
            side.append(Gtk.Label(label=w, xalign=0, margin_start=12, margin_top=8, margin_bottom=8))
        outer.append(side)
        outer.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
    main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=rng.choice((6, 12, 18)))
    for m in ("start", "end", "top", "bottom"):
        getattr(main, "set_margin_" + m)(rng.choice((12, 18, 24, 36)))
    for _ in range(rng.randint(2, 4)):
        main.append(rng.choice(SECTIONS)(rng, Gtk))
    outer.append(main)
    win.set_child(outer)
    return win


def heading(rng, Gtk):
    lb = Gtk.Label(label=" ".join(rng.sample(WORDS, rng.randint(1, 3))), xalign=0)
    lb.add_css_class(rng.choice(("title-1", "title-2", "title-4", "heading")))
    return lb


def paragraph(rng, Gtk):
    lb = Gtk.Label(label=" ".join(rng.choice(WORDS).lower() for _ in range(rng.randint(8, 30))),
                   xalign=0, wrap=True, max_width_chars=rng.randint(40, 90))
    if rng.random() < 0.3:
        lb.add_css_class("dim-label")
    return lb


def form(rng, Gtk):
    g = Gtk.Grid(column_spacing=12, row_spacing=rng.choice((4, 8, 12)))
    group = None
    for r in range(rng.randint(2, 6)):
        g.attach(Gtk.Label(label=rng.choice(WORDS), xalign=0), 0, r, 1, 1)
        k = rng.randrange(6)
        if k == 0:
            w = Gtk.Entry(placeholder_text=rng.choice(WORDS), width_chars=rng.randint(10, 30))
        elif k == 1:
            w = Gtk.Switch(halign=Gtk.Align.START, active=rng.random() < 0.5)
        elif k == 2:
            w = Gtk.SpinButton.new_with_range(0, 100, 1)
            w.set_halign(Gtk.Align.START)
        elif k == 3:
            w = Gtk.DropDown.new_from_strings(rng.sample(WORDS, 3))
            w.set_halign(Gtk.Align.START)
        elif k == 4:
            w = Gtk.CheckButton(label=rng.choice(WORDS), active=rng.random() < 0.5)
        else:
            # A radio: a check button in a group (webtest r-medium, 14 px).
            w = Gtk.CheckButton(label=rng.choice(WORDS))
            if group:
                w.set_group(group)
            group = group or w
        g.attach(w, 1, r, 1, 1)
    return g


def buttons(rng, Gtk):
    box = Gtk.Box(spacing=rng.choice((4, 6, 12)), halign=rng.choice((Gtk.Align.START, Gtk.Align.END)))
    for _ in range(rng.randint(1, 4)):
        b = Gtk.Button(label=rng.choice(WORDS)) if rng.random() < 0.7 else Gtk.Button.new_from_icon_name(rng.choice(ICONS))
        if rng.random() < 0.2:
            b.add_css_class(rng.choice(("suggested-action", "destructive-action", "flat", "pill")))
        box.append(b)
    if rng.random() < 0.3:
        box.append(Gtk.LinkButton(uri="https://example.invalid", label=rng.choice(WORDS)))
    return box


def scale(rng, Gtk):
    s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
    s.set_value(rng.randint(0, 100))
    s.set_size_request(rng.randint(150, 400), -1)
    s.set_halign(Gtk.Align.START)
    return s


SECTIONS = (heading, paragraph, form, form, buttons, buttons, scale)


def boxes(win, Gtk):
    """(x, y, w, h, kind) of every mapped target and free label, in window px."""
    out = []
    W, H = win.get_width(), win.get_height()

    def walk(w, chain):
        names = [w.__gtype__.name] + chain
        k = text_kind(names)
        if k and w.get_mapped():
            ok, r = w.compute_bounds(win)
            if ok:
                x, y, bw, bh = r.origin.x, r.origin.y, r.size.width, r.size.height
                if k == "text":
                    # A label is allocated its whole row; the text is where
                    # its layout sits in it, by its alignment.
                    _ink, logical = w.get_layout().get_pixel_extents()
                    x += (bw - logical.width) * w.get_xalign()
                    y += (bh - logical.height) * w.get_yalign()
                    bw, bh = min(bw, logical.width), min(bh, logical.height)
                x0, y0 = max(0, x), max(0, y)
                x1, y1 = min(W, x + bw), min(H, y + bh)
                if x1 - x0 >= 4 and y1 - y0 >= 4:
                    out.append((x0, y0, x1 - x0, y1 - y0, k))
        c = w.get_first_child()
        while c:
            walk(c, names)
            c = c.get_next_sibling()

    walk(win, [])
    return out


def render(win, Gtk, path):
    """The window's own pixels to PNG; nothing is captured from a screen."""
    w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
    tex = win.get_native().get_renderer().render_texture(snap.to_node(), None)
    tex.save_to_png(path)
    return tex.get_width(), tex.get_height()


def fixture(_rng, Gtk):
    """The selftest's window: one of each kind, at known places."""
    win = Gtk.Window(title="Fixture")
    hb = Gtk.HeaderBar()
    hb.pack_start(Gtk.Button.new_from_icon_name("list-add-symbolic"))
    win.set_titlebar(hb)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=20, margin_top=20)
    box.append(Gtk.Label(label="Heading", xalign=0))
    box.append(Gtk.Button(label="Go", halign=Gtk.Align.START))
    a = Gtk.CheckButton(label="small")
    b = Gtk.CheckButton(label="medium")
    b.set_group(a)
    box.append(a)
    box.append(b)
    win.set_child(box)
    return win


def one(out, seed, builder=None):
    """Build, show, label and render one window (runs inside broadway)."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    rng = random.Random(seed)
    Gtk.init()
    Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", rng.random() < 0.4)
    win = (builder or build)(rng, Gtk)
    size = rng.choice(SIZES)
    win.set_default_size(*size)
    win.present()
    loop = GLib.MainLoop()
    GLib.timeout_add(400, loop.quit)
    loop.run()
    name = os.path.join(out, f"gtk-{seed}")
    render(win, Gtk, name + ".png")
    found = boxes(win, Gtk)
    for kind, ext in (("target", ".truth"), ("text", ".text")):
        with open(name + ext, "w") as f:
            f.write(f"# gtk seed {seed}\n")
            for x, y, w, h, k in found:
                if k == kind:
                    f.write(f"{x:.0f} {y:.0f} {w:.0f} {h:.0f}  # gtk\n")
    win.destroy()
    return found


def broadway():
    """A private headless display, and the environment to reach it."""
    proc = subprocess.Popen(["gtk4-broadwayd", DISPLAY], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    env = dict(os.environ, GDK_BACKEND="broadway", BROADWAY_DISPLAY=DISPLAY)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    return proc, env


def main(argv):
    if argv[1:2] == ["--one"]:
        one(argv[2], int(argv[3]), fixture if argv[4:] == ["--fixture"] else None)
        return
    if argv[1:] == ["--selftest"]:
        return selftest()
    if len(argv) < 3:
        raise SystemExit(__doc__)
    out, n = argv[1], int(argv[2])
    seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 0
    os.makedirs(out, exist_ok=True)
    proc, env = broadway()
    try:
        for s in range(seed, seed + n):
            # One process a window: a fresh GTK, and one bad window costs one screen.
            subprocess.run([sys.executable, __file__, "--one", out, str(s)], env=env, check=True, timeout=60)
    finally:
        proc.terminate()


def selftest():
    # The kind rule, without a display.
    assert text_kind(["GtkButton", "GtkBox", "GtkWindow"]) == "target"
    assert text_kind(["GtkLabel", "GtkButton", "GtkBox"]) is None  # a button's caption
    assert text_kind(["GtkLabel", "GtkGrid", "GtkWindow"]) == "text"
    assert text_kind(["GtkBox", "GtkWindow"]) is None

    # A real window, rendered headless: every target and free label boxed,
    # inside the image, and a button's caption never boxed as text.
    import struct
    import tempfile

    from detscore import read_boxes

    with tempfile.TemporaryDirectory() as d:
        proc, env = broadway()
        try:
            subprocess.run([sys.executable, __file__, "--one", d, "1", "--fixture"], env=env, check=True, timeout=60)
        finally:
            proc.terminate()
        with open(os.path.join(d, "gtk-1.png"), "rb") as f:
            w, h = struct.unpack(">II", f.read(24)[16:24])
        tgt = read_boxes(os.path.join(d, "gtk-1.truth"), 4)
        txt = read_boxes(os.path.join(d, "gtk-1.text"), 4)
    for x, y, bw, bh in tgt + txt:
        assert 0 <= x and 0 <= y and x + bw <= w and y + bh <= h, ((x, y, bw, bh), (w, h))
    # Header add button, three window controls, Go, two radios.
    assert len(tgt) == 7, tgt
    radios = sorted(b for b in tgt if b[1] > 100)[-2:]
    assert radios[0][1] < radios[1][1] and all(b[3] >= 14 for b in radios), radios
    # "Heading" and the window title: "Go", "small" and "medium" are their
    # widgets' captions. A label's box is its text, not the row it is given.
    assert len(txt) == 2, txt
    heading = min(txt, key=lambda t: -t[1])
    assert heading[0] == 20 and heading[2] < 120, heading
    assert not any(t[1] <= tb[1] + tb[3] / 2 < t[1] + t[3] and t[0] <= tb[0] + tb[2] / 2 < t[0] + t[2]
                   for t in txt for tb in tgt), (txt, tgt)
    print("gtkgen selftest: ok")


if __name__ == "__main__":
    main(sys.argv)
