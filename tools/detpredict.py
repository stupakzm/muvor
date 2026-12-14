#!/usr/bin/env python3
"""detpredict: run a trained D-FINE checkpoint over screens, write detscore's `.boxes`.

    ~/.local/share/muvor/dfine/venv/bin/python tools/detpredict.py \\
        CHECKPOINT IMG_DIR PRED_DIR [--config C] [--tiles [--gate G]]

One `<name>.boxes` per `<name>.png` in IMG_DIR: `x y w h conf`, image px, every
box the model returns above 0.01 after `dedupe` — the confidence cut belongs
to `detscore.py score --min-conf`, so one prediction run serves a whole sweep.
Runs in D-FINE's venv (tools/dettrain.sh makes it); the config defaults to the
copy dettrain.sh put in the checkout.

**--tiles** adds a second pass at the screen's own resolution: the model's input
halves a 1920 px screen, so a 14 px radio reaches it as 7 px (plan.md PHASE 5).
Overlapping tiles of the input size are run one by one, and only their small
boxes (longer side <= SMALL) join the whole-screen pass's. **--gate G** runs
only tiles that are busy but unclaimed: more than G of their pixels are edges
no whole-screen box already holds (`unclaimed`). G = 0 runs every tile.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detscore import clicks, iou  # noqa: E402

DFINE = os.environ.get("DFINE", os.path.expanduser("~/.local/share/muvor/dfine"))
FLOOR = 0.01
# D-FINE has no NMS, and a model this young answers one button with several
# queries: 65% of its wrong boxes on the held-out set were such duplicates.
OVERLAP = 0.5


def dedupe(boxes):
    """Keep the surest of boxes that would click the same thing.

    A box goes if a surer one overlaps it by IoU > OVERLAP, or if each would
    click the other (detscore's rule) — two boxes that land the same click are
    one label to the user however different their shapes.
    """
    keep = []
    for b in sorted(boxes, key=lambda b: -b[4]):
        if not any(iou(b, k) > OVERLAP or (clicks(b, k) and clicks(k, b)) for k in keep):
            keep.append(b)
    return keep


TEXT = 1  # the class of text no click is meant for (plan.md §13.7 A4)


def targets_only(xyxy, scores, labels):
    """The model's target boxes, each with its target score.

    The postprocessor ranks every (query, class) pair, so one query's box
    can come back once as a target and once as text, at identical corners.
    It is a target only if its target score beats its text score; a
    one-class model labels everything 0 and keeps everything.
    """
    text = {}
    for b, s, k in zip(xyxy, scores, labels):
        if k == TEXT:
            text[tuple(b)] = max(s, text.get(tuple(b), 0.0))
    return [(b, s) for b, s, k in zip(xyxy, scores, labels) if k != TEXT and s > text.get(tuple(b), 0.0)]


def to_boxes(xyxy, scores, labels):
    """Model corners, scores and labels -> deduped target `(x, y, w, h, conf)`
    in whole pixels."""
    out = []
    for (x0, y0, x1, y1), s in targets_only(xyxy, scores, labels):
        if s >= FLOOR:
            x, y = round(x0), round(y0)
            out.append((x, y, round(x1) - x, round(y1) - y, s))
    return dedupe(out)


SMALL = 32  # the tile pass answers for targets up to here; the whole-screen pass owns the rest
SEAM = 64  # tile overlap: wider than SMALL, so a small target cut by one tile is whole in the next
EDGE = 2  # a box this close to a tile's inner edge may be a cut-off part of a target


def tile_starts(length, size):
    """Starts of tiles of `size` covering 0..length, overlapping by at least SEAM."""
    if length <= size:
        return [0]
    n = -(-(length - SEAM) // (size - SEAM))
    last = length - size
    return [round(i * last / (n - 1)) for i in range(n)]


def tiles(w, h, size):
    """(x0, y0, x1, y1) tiles of a w x h screen at its own resolution; `size` is (h, w)."""
    th, tw = size
    return [(x, y, min(x + tw, w), min(y + th, h))
            for y in tile_starts(h, th) for x in tile_starts(w, tw)]


def from_tile(boxes, tile, w, h):
    """A tile's `(x, y, w, h, conf)` boxes in screen px: only the small ones, and
    none touching an edge the tile shares with a neighbour, whose target is cut."""
    x0, y0, x1, y1 = tile
    out = []
    for bx, by, bw, bh, c in boxes:
        if max(bw, bh) > SMALL:
            continue
        if (x0 > 0 and bx <= EDGE) or (y0 > 0 and by <= EDGE) \
                or (x1 < w and bx + bw >= x1 - x0 - EDGE) or (y1 < h and by + bh >= y1 - y0 - EDGE):
            continue
        out.append((bx + x0, by + y0, bw, bh, c))
    return out


CLAIM = 0.25  # a whole-screen box this sure has already answered for what is under it
CONTAINER = 100  # a box longer than this is a card or panel: what is inside it is still open
STEP = 24  # a grey step this large between neighbours is an edge


def edges(grey):
    """Boolean edge map of a 2-D grey array: a step of STEP to the right or below."""
    import numpy as np

    g = grey.astype(np.int16)
    e = np.zeros(g.shape, bool)
    e[:, :-1] |= abs(g[:, 1:] - g[:, :-1]) >= STEP
    e[:-1, :] |= abs(g[1:, :] - g[:-1, :]) >= STEP
    return e


def unclaimed(edge, boxes):
    """`edge` with every pixel under a sure, non-container box cleared."""
    e = edge.copy()
    for x, y, w, h, c in boxes:
        if c >= CLAIM and max(w, h) <= CONTAINER:
            e[max(y, 0):y + h, max(x, 0):x + w] = False
    return e


def busy(open_edges, tile, gate):
    """Whether a tile has more than `gate` of its pixels as unclaimed edges."""
    x0, y0, x1, y1 = tile
    return open_edges[y0:y1, x0:x1].mean() > gate


def input_size(yaml_cfg):
    """The (h, w) the model was trained at: a checkpoint fed any other size
    fails on its position embedding, so the size belongs to the config."""
    h, w = yaml_cfg["eval_spatial_size"]
    return h, w


def load(config, checkpoint, device):
    """The deployed model, its postprocessor, and the input size it needs."""
    import torch
    from src.core import YAMLConfig

    cfg = YAMLConfig(config)
    cfg.yaml_cfg["HGNetv2"]["pretrained"] = False
    state = torch.load(checkpoint, map_location="cpu")
    cfg.model.load_state_dict(state["ema"]["module"] if "ema" in state else state["model"])
    model = cfg.model.deploy().to(device)
    post = cfg.postprocessor.deploy().to(device)
    return model, post, input_size(cfg.yaml_cfg)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("img_dir")
    ap.add_argument("pred_dir")
    ap.add_argument("--config", default=os.path.join(DFINE, "configs/dfine/custom/muvor_s.yml"))
    ap.add_argument("--tiles", action="store_true", help="add the small boxes of a native-resolution tile pass")
    ap.add_argument("--gate", type=float, default=0.0, help="with --tiles: run a tile only above this unclaimed-edge share")
    a = ap.parse_args(argv)
    sys.path.insert(0, DFINE)
    import numpy as np
    import torch
    import torchvision.transforms as T
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, post, size = load(a.config, a.checkpoint, device)
    tf = T.Compose([T.Resize(size), T.ToTensor()])

    def detect(im):
        labels, boxes, scores = post(model(tf(im).unsqueeze(0).to(device)),
                                     torch.tensor([im.size], device=device))
        return to_boxes(boxes[0].tolist(), scores[0].tolist(), labels[0].tolist())

    os.makedirs(a.pred_dir, exist_ok=True)
    names = sorted(f[:-4] for f in os.listdir(a.img_dir) if f.endswith(".png"))
    # Model time is §13.2's acceptance number (<= 30 ms): resize to tensor on
    # the device, forward, postprocess; not the PNG decode, which the shell's
    # capture path owns (phase 4). The first call warms CUDA and is not kept.
    times = []
    ran = 0
    with torch.no_grad():
        for name in names:
            im = Image.open(os.path.join(a.img_dir, name + ".png")).convert("RGB")
            sync = torch.cuda.synchronize if device == "cuda" else (lambda: None)
            sync()
            t0 = time.perf_counter()
            found = detect(im)
            if a.tiles:
                w, h = im.size
                open_edges = unclaimed(edges(np.asarray(im.convert("L"))), found)
                run = [t for t in tiles(w, h, size) if busy(open_edges, t, a.gate)]
                ran += len(run)
                for t in run:
                    found += from_tile(detect(im.crop(t)), t, w, h)
                found = dedupe(found)
            sync()
            times.append(time.perf_counter() - t0)
            with open(os.path.join(a.pred_dir, name + ".boxes"), "w") as f:
                for b in found:
                    f.write("%d %d %d %d %.3f\n" % b)
    print(f"{len(names)} screens -> {a.pred_dir}" + (f", {ran / len(names):.2f} tiles a screen" if a.tiles else ""))
    kept = sorted(times[1:])
    if kept:
        print(f"model time on {device}: median {kept[len(kept) // 2] * 1000:.1f} ms, "
              f"worst {kept[-1] * 1000:.1f} ms over {len(kept)} screens")


if __name__ == "__main__":
    main(sys.argv[1:])
