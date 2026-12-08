#!/usr/bin/env python3
"""owndetd: muvor's own detector behind omnid's socket (plan.md §13.3 phase 3.1).

    ~/.local/share/muvor/dfine/venv/bin/python tools/owndetd.py CHECKPOINT \\
        [--config C] [--size 640] [--socket PATH]

The same protocol and socket as omnid.py, so src/omni.rs is untouched and the
two are swapped by which one runs: never both, they bind the same path. The
weights are muvor's own (D-FINE-S from COCO-only weights, trained on
tools/webrender.py's corpus), so unlike omnid nothing here is AGPL.

Boxes go out as detpredict.py writes them for detscore — the same floor and
dedupe — so the held-out number is the number muvor gets. The frame is
decoded in memory and dropped after the answer: pixels are never retained.
"""

import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detpredict  # noqa: E402
import omnid  # noqa: E402


def detector(config, checkpoint, size):
    sys.path.insert(0, detpredict.DFINE)
    import torch
    import torchvision.transforms as T
    from PIL import Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, post = detpredict.load(config, checkpoint, device)
    tf = T.Compose([T.Resize((size, size)), T.ToTensor()])

    @torch.no_grad()
    def detect(png):
        im = Image.open(io.BytesIO(png)).convert("RGB")
        dims = torch.tensor([im.size], device=device)
        _, boxes, scores = post(model(tf(im).unsqueeze(0).to(device)), dims)
        return detpredict.to_boxes(boxes[0].tolist(), scores[0].tolist())

    # The first forward initialises CUDA and costs seconds: pay it at start,
    # not on the user's first hint.
    blank = io.BytesIO()
    Image.new("RGB", (64, 64)).save(blank, "PNG")
    detect(blank.getvalue())
    print(f"owndetd: {checkpoint} on {device} at {size}", flush=True)
    return detect


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("--config", default=os.path.join(detpredict.DFINE, "configs/dfine/custom/muvor_s.yml"))
    ap.add_argument("--size", type=int, default=640)
    ap.add_argument("--socket", default=None, help="default: omnid's, $XDG_RUNTIME_DIR/muvor-omni.sock")
    a = ap.parse_args(argv)
    omnid.serve(a.socket or omnid.sock_path(), detector(a.config, a.checkpoint, a.size))


if __name__ == "__main__":
    main(sys.argv[1:])
