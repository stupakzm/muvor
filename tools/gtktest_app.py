#!/usr/bin/env python3
"""gtktest_app — the GTK4 window tools/gtktest.py drives. Not run by hand.

A fullscreen window, so its widget coordinates are screen coordinates on a
single scale-1 monitor (the harness checks that against `muvor shell
windows` before trusting them). A right click on the zone opens a real
GtkPopoverMenu: on Wayland an xdg_popup, which mutter backs with a
ClutterGrab — the thing that made movement mode deaf before extension v15.

Everything it sees goes to stdout as one JSON object per line:
    {"type": "layout", "rects": {id: [x, y, w, h]}}
    {"type": "click", "id": ...}            a button was activated
    {"type": "contextmenu", "id": "g-zone"}  a right click opened the menu
    {"type": "menu", "state": "open"|"closed", "size": [w, h]}
    {"type": "activate", "id": "menu-copy"} a menu item was chosen
"""

import json
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

MENU = [("Copy here", "menu-copy"), ("Move here", "menu-move"), ("Rename", "menu-rename")]


def emit(**obj):
    print(json.dumps(obj), flush=True)


def bounds(widget, window):
    ok, r = widget.compute_bounds(window)
    return [round(r.origin.x), round(r.origin.y), round(r.size.width), round(r.size.height)] if ok else None


class App(Gtk.Application):
    def __init__(self):
        # NON_UNIQUE: never hand off to, or become, another running instance.
        super().__init__(application_id="local.muvor.gtktest",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)

    def do_activate(self):
        win = Gtk.ApplicationWindow(application=self, title="muvor gtktest")
        self.win = win
        self.widgets = {}

        for _, name in MENU:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _p, n=name: emit(type="activate", id=n))
            self.add_action(act)

        grid = Gtk.Grid(row_spacing=40, column_spacing=40,
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        for name, col, row in [("g-above", 1, 0), ("g-left", 0, 1), ("g-right", 2, 1), ("g-below", 1, 2)]:
            b = Gtk.Button(label=name.replace("g-", "").capitalize())
            b.set_size_request(160, 60)
            b.connect("clicked", lambda _b, n=name: emit(type="click", id=n))
            grid.attach(b, col, row, 1, 1)
            self.widgets[name] = b

        # The zone is a button too, so detection labels it; its right click
        # is the test. Primary clicks on it are reported like any other.
        zone = Gtk.Button(label="Right-click for the menu")
        zone.set_size_request(320, 160)
        zone.connect("clicked", lambda _b: emit(type="click", id="g-zone"))
        grid.attach(zone, 1, 1, 1, 1)
        self.widgets["g-zone"] = zone

        model = Gio.Menu()
        for label, name in MENU:
            model.append(label, f"app.{name}")
        pop = Gtk.PopoverMenu.new_from_model(model)
        pop.set_parent(zone)
        pop.set_has_arrow(False)
        pop.connect("show", lambda p: GLib.timeout_add(150, self._report_menu, p))
        pop.connect("closed", lambda _p: emit(type="menu", state="closed"))

        right = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)

        def on_right(_g, _n, x, y):
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            pop.set_pointing_to(rect)
            pop.popup()
            emit(type="contextmenu", id="g-zone")
        right.connect("pressed", on_right)
        zone.add_controller(right)

        win.set_child(grid)
        win.connect("map", lambda _w: GLib.timeout_add(500, self._report_layout))
        win.fullscreen()
        win.present()

    def _report_layout(self):
        emit(type="layout", rects={n: bounds(w, self.win) for n, w in self.widgets.items()})
        return GLib.SOURCE_REMOVE

    def _report_menu(self, pop):
        # A popover is its own surface; where it sits on screen is the
        # parent's position plus the popover's offset, which GTK4 does not
        # expose. Its size is enough for the harness's sanity check.
        emit(type="menu", state="open", size=[pop.get_width(), pop.get_height()])
        return GLib.SOURCE_REMOVE



if __name__ == "__main__":
    sys.exit(App().run([]))
