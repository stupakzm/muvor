#!/usr/bin/env python3
"""detlabel: check and correct the labels of a held-out set by hand (plan.md §13).

    detlabel.py DIR          # DIR holds <name>.png + <name>.truth (detscore's format)

Every element a user could want to click gets a box. Drafted boxes are
coloured by where they came from — green the accessibility tree, orange
OmniParser, cyan your own — and are only a starting point: what is missing
from both matters more than what is there.

    drag            draw a new box
    right-click     delete the box under the pointer (the smallest one)
    u               undo the last add or delete
    n / →           mark this screen checked, save, next
    p / ←           save, previous (does not mark it checked)
    q / Escape      save and quit

A screen is `checked` only after `n` on it; detscore does not care, but the
title bar and the first line of the file say which screens are still drafts.
"""

import os
import sys

CHECKED = "# checked by hand"


def load(path):
    """(checked, [(x, y, w, h, comment)]) from a .truth file."""
    boxes, checked = [], False
    with open(path) as f:
        for n, line in enumerate(f, 1):
            body, _, note = line.partition("#")
            if not body.strip():
                checked = checked or line.startswith(CHECKED)
                continue
            try:
                x, y, w, h = (float(v) for v in body.split())
            except ValueError:
                raise ValueError(f"{path}:{n}: want `x y w h  # note`, got {line.strip()!r}") from None
            boxes.append((x, y, w, h, note.strip()))
    return checked, boxes


def save(path, checked, boxes):
    head = CHECKED if checked else "# DRAFT — not yet checked"
    lines = [f"{x:.0f} {y:.0f} {w:.0f} {h:.0f}" + (f"  # {n}" if n else "") for x, y, w, h, n in boxes]
    with open(path, "w") as f:
        f.write(head + "\n" + "".join(line + "\n" for line in lines))


def under(boxes, px, py):
    """Index of the smallest box holding the point, or None."""
    hits = [i for i, (x, y, w, h, _) in enumerate(boxes) if x <= px < x + w and y <= py < y + h]
    return min(hits, key=lambda i: boxes[i][2] * boxes[i][3]) if hits else None


def colour(note):
    return "#00c800" if note.startswith("tree") else "#ff7800" if note.startswith("omni") else "#00e0ff"


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    import tkinter as tk

    from PIL import Image, ImageTk

    d = argv[1]
    names = sorted(f[:-6] for f in os.listdir(d) if f.endswith(".truth"))
    if not names:
        raise SystemExit(f"detlabel: no .truth files in {d}")
    root = tk.Tk()
    fit = min(root.winfo_screenwidth() / 1920, (root.winfo_screenheight() - 80) / 1080)
    canvas = tk.Canvas(root, highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    st = {"i": 0}

    def path():
        return os.path.join(d, names[st["i"]] + ".truth")

    def show():
        st["checked"], st["boxes"] = load(path())
        st["undo"] = []
        img = Image.open(os.path.join(d, names[st["i"]] + ".png"))
        st["k"] = min(1.0, fit * 1920 / max(img.width, 1), fit * 1080 / max(img.height, 1))
        k = st["k"]
        st["photo"] = ImageTk.PhotoImage(img.resize((round(img.width * k), round(img.height * k))))
        canvas.config(width=st["photo"].width(), height=st["photo"].height())
        draw()

    def draw():
        k = st["k"]
        canvas.delete("all")
        canvas.create_image(0, 0, image=st["photo"], anchor="nw")
        for x, y, w, h, n in st["boxes"]:
            canvas.create_rectangle(x * k, y * k, (x + w) * k, (y + h) * k, outline=colour(n), width=2)
        left = sum(not load(os.path.join(d, n + ".truth"))[0] for n in names)
        root.title(
            f"{names[st['i']]}  {st['i'] + 1}/{len(names)}  {len(st['boxes'])} boxes  "
            f"{'CHECKED' if st['checked'] else 'draft'}  —  {left} drafts left"
        )

    def store(checked=None):
        if checked is not None:
            st["checked"] = checked
        save(path(), st["checked"], st["boxes"])

    def step(by, mark):
        store(True if mark else None)
        st["i"] = (st["i"] + by) % len(names)
        show()

    def press(e):
        st["from"] = (e.x, e.y)

    def drag(e):
        canvas.delete("rubber")
        x0, y0 = st["from"]
        canvas.create_rectangle(x0, y0, e.x, e.y, outline="#00e0ff", dash=(4, 2), tags="rubber")

    def release(e):
        canvas.delete("rubber")
        k, (x0, y0) = st["k"], st["from"]
        if abs(e.x - x0) < 4 or abs(e.y - y0) < 4:
            return
        box = (min(x0, e.x) / k, min(y0, e.y) / k, abs(e.x - x0) / k, abs(e.y - y0) / k, "hand")
        st["boxes"].append(box)
        st["undo"].append(("add", box))
        draw()

    def remove(e):
        i = under(st["boxes"], e.x / st["k"], e.y / st["k"])
        if i is not None:
            st["undo"].append(("del", st["boxes"].pop(i)))
            draw()

    def undo(_):
        if st["undo"]:
            what, box = st["undo"].pop()
            st["boxes"].remove(box) if what == "add" else st["boxes"].append(box)
            draw()

    def quit_(_):
        store()
        root.destroy()

    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    canvas.bind("<Button-3>", remove)
    root.bind("u", undo)
    for key, by, mark in (("n", 1, True), ("<Right>", 1, True), ("p", -1, False), ("<Left>", -1, False)):
        root.bind(key, lambda _e, by=by, mark=mark: step(by, mark))
    root.bind("q", quit_)
    root.bind("<Escape>", quit_)
    root.protocol("WM_DELETE_WINDOW", lambda: quit_(None))
    show()
    root.mainloop()


if __name__ == "__main__":
    main(sys.argv)
