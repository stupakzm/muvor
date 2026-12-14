#!/usr/bin/env python3
"""webtest_probe: how sure each detector is of each webtest target, with no desktop (plan.md PHASE 5).

    ~/.local/share/muvor/render/venv/bin/python tools/webtest_probe.py OUT MODEL.onnx... [--cut C] [--tiles]

Renders tools/webtest.html headless at the kiosk's 1920x1080, writes
OUT/webtest.png and OUT/webtest.targets (`id x y w h` per `[data-t]`
element), runs every MODEL through `muvor owndet` (the daemon's own Rust
preprocessing, on CUDA) and prints each target's best confidence per model:
the surest box whose click lands on the target. Below the cut, the live
webtest cannot hint it. Headless Chromium is not LibreWolf, so this is a
gate before the live webtest, never instead of it.

--tiles adds detpredict's native-resolution tile pass: each tile is its own
clipped screenshot, run through the same `muvor owndet`, and only its small
boxes join (plan.md "Tile pass").

A target inside a <label> is the label: a click on the text ticks the box.
"""

import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detpredict import dedupe, from_tile, tiles  # noqa: E402
from detscore import centre, holds, read_boxes  # noqa: E402

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webtest.html")
VIEWPORT = (1920, 1080)
OWNDET = os.path.expanduser("~/.local/share/muvor/owndet")
INPUT = (960, 960)  # the model's (h, w); every exported model so far is 960
TILES = tiles(*VIEWPORT, INPUT)

TARGETS_JS = """[...document.querySelectorAll('[data-t]')].map(e => {
  const r = (e.closest('label') || e).getBoundingClientRect();
  return [e.dataset.t, r.left, r.top, r.width, r.height];
})"""


def best(targets, boxes):
    """{id: the highest confidence of a box whose centre is on the target},
    0.0 where none is. A zero-size target (hidden until a menu opens) is
    None: no detector can be asked about it from one shot."""
    out = {}
    for tid, *rect in targets:
        if rect[2] <= 0 or rect[3] <= 0:
            out[tid] = None
            continue
        out[tid] = max((b[4] for b in boxes if holds(rect, centre(b))), default=0.0)
    return out


def tile_name(i):
    return f"tile{i}"


def render(out, with_tiles):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page(viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]})
        page.goto("file://" + PAGE, wait_until="load")
        page.wait_for_timeout(500)
        page.screenshot(path=os.path.join(out, "webtest.png"))
        if with_tiles:
            os.makedirs(os.path.join(out, "tiles"), exist_ok=True)
            for i, (x0, y0, x1, y1) in enumerate(TILES):
                page.screenshot(path=os.path.join(out, "tiles", tile_name(i) + ".png"),
                                clip={"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0})
        targets = page.evaluate(TARGETS_JS)
        browser.close()
    with open(os.path.join(out, "webtest.targets"), "w") as f:
        for tid, x, y, w, h in targets:
            f.write(f"{tid} {x:.0f} {y:.0f} {w:.0f} {h:.0f}\n")
    return [(t, round(x), round(y), round(w), round(h)) for t, x, y, w, h in targets]


def daemon_env():
    """The daemon unit's LD_LIBRARY_PATH: CUDA's libraries live in D-FINE's venv."""
    env = subprocess.run(["systemctl", "--user", "show", "-p", "Environment", "--value", "muvor-daemon"],
                         capture_output=True, text=True, check=True).stdout.split()
    lib = [e.split("=", 1)[1] for e in env if e.startswith("LD_LIBRARY_PATH=")]
    if not lib:
        raise SystemExit("webtest_probe: muvor-daemon sets no LD_LIBRARY_PATH; CUDA cannot load")
    return lib[0]


def owndet(model, src, dst, lib):
    """`muvor owndet` loads $HOME/.local/share/muvor/owndet/model.onnx, so give
    it a HOME where that is MODEL and the runtime is the real one."""
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, ".local/share/muvor/owndet")
        os.makedirs(d)
        os.symlink(os.path.abspath(model), os.path.join(d, "model.onnx"))
        os.symlink(os.path.join(OWNDET, "ort"), os.path.join(d, "ort"))
        env = dict(os.environ, HOME=home, LD_LIBRARY_PATH=lib)
        subprocess.run(["muvor", "owndet", src, dst], env=env, check=True, capture_output=True)


def predict(model, out, lib, with_tiles):
    stem = os.path.splitext(os.path.basename(model))[0]
    dst = os.path.join(out, stem)
    owndet(model, out, dst, lib)
    boxes = read_boxes(os.path.join(dst, "webtest.boxes"), 5)
    if with_tiles:
        owndet(model, os.path.join(out, "tiles"), os.path.join(dst, "tiles"), lib)
        for i, t in enumerate(TILES):
            part = read_boxes(os.path.join(dst, "tiles", tile_name(i) + ".boxes"), 5)
            boxes += from_tile(part, t, *VIEWPORT)
        boxes = dedupe(boxes)
    return stem, boxes


def main(argv):
    args = argv[1:]
    cut = 0.25
    with_tiles = "--tiles" in args
    if with_tiles:
        args.remove("--tiles")
    if "--cut" in args:
        i = args.index("--cut")
        cut = float(args[i + 1])
        del args[i : i + 2]
    if len(args) < 2:
        raise SystemExit(__doc__)
    out, models = args[0], args[1:]
    os.makedirs(out, exist_ok=True)
    targets = render(out, with_tiles)
    lib = daemon_env()
    results = [(stem, best(targets, boxes)) for stem, boxes in (predict(m, out, lib, with_tiles) for m in models)]
    print(f"best confidence per webtest target; * = below the cut {cut}")
    print(f"{'target':<14}" + "".join(f"{s:>18}" for s, _ in results))
    for tid, *_ in targets:
        cells = []
        for _, got in results:
            c = got[tid]
            cells.append(f"{'hidden':>18}" if c is None else f"{c:>17.2f}{'*' if c < cut else ' '}")
        print(f"{tid:<14}" + "".join(cells))
    for stem, got in results:
        below = [t for t, c in got.items() if c is not None and c < cut]
        print(f"{stem}: {len(below)} below {cut}" + (f": {' '.join(below)}" if below else ""))


if __name__ == "__main__":
    main(sys.argv)
