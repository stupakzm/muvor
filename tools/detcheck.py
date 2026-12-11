#!/usr/bin/env python3
"""detcheck: the full-resolution checker behind the detector (plan.md §13.7 B).

The detector proposes at 960; this sees each box's crop at native resolution
(detcrops.py) and says whether its click lands on a target. Trained from
scratch — no ImageNet weights (§13.5).

    PY=~/.local/share/muvor/dfine/venv/bin/python
    $PY tools/detcheck.py train TRAIN.npz VAL.npz MODEL.pt [--epochs 12]
    $PY tools/detcheck.py filter MODEL.pt SCREEN_DIR PRED_DIR OUT_DIR --keep P
    $PY tools/detcheck.py export MODEL.pt OUT.onnx

`filter` writes OUT_DIR/<name>.boxes without the boxes the checker scores
under P, for `detscore.py score` to compare with PRED_DIR. P is chosen on
val, never on held-out (§13.3).
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detscore import read_boxes  # noqa: E402


def kept(boxes, probs, keep):
    """The boxes whose checker probability is at least `keep`, in order."""
    return [b for b, p in zip(boxes, probs) if p >= keep]


def net():
    import torch.nn as nn

    def block(i, o):
        return nn.Sequential(nn.Conv2d(i, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU(),
                             nn.Conv2d(o, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU(),
                             nn.MaxPool2d(2))

    class Checker(nn.Module):
        """Crop [N,3,40,128] in 0..1 and detector conf [N,1] -> logit [N]."""

        def __init__(self):
            super().__init__()
            self.f = nn.Sequential(block(3, 24), block(24, 48), block(48, 96), block(96, 128),
                                   nn.AdaptiveAvgPool2d(1), nn.Flatten())
            self.h = nn.Sequential(nn.Linear(129, 64), nn.ReLU(), nn.Linear(64, 1))

        def forward(self, x, conf):
            import torch

            return self.h(torch.cat([self.f(x), conf], 1)).squeeze(1)

    return Checker()


def tensors(npz, device):
    import numpy as np
    import torch

    d = np.load(npz)
    x = torch.from_numpy(d["x"]).permute(0, 3, 1, 2).contiguous()  # uint8, to device per batch
    return x, torch.from_numpy(d["conf"]).unsqueeze(1), torch.from_numpy(d["y"]).float()


def predict(model, x, conf, device, batch=512):
    import torch

    model.eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(x), batch):
            xb = x[i:i + batch].to(device).float() / 255
            out.append(torch.sigmoid(model(xb, conf[i:i + batch].to(device))).cpu())
    return torch.cat(out)


def train(a):
    import time

    import torch

    torch.manual_seed(0)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    x, c, y = tensors(a.train, device)
    vx, vc, vy = tensors(a.val, device)
    model = net().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=1e-4)
    steps = a.epochs * ((len(x) + 255) // 256)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=steps)
    loss_fn = torch.nn.BCEWithLogitsLoss()
    best = None
    for ep in range(a.epochs):
        model.train()
        t0 = time.time()
        perm = torch.randperm(len(x))
        for i in range(0, len(x), 256):
            idx = perm[i:i + 256]
            xb = x[idx].to(device).float() / 255
            # Light photometric jitter: dark and light schemes, other palettes.
            xb = (xb * (0.8 + 0.4 * torch.rand(len(xb), 1, 1, 1, device=device))).clamp(0, 1)
            loss = loss_fn(model(xb, c[idx].to(device)), y[idx].to(device))
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
        p = predict(model, vx, vc, device)
        acc = ((p >= 0.5).float() == vy).float().mean().item()
        print(f"epoch {ep}: loss {loss.item():.3f}, val acc {acc:.3f}, {time.time() - t0:.0f} s", flush=True)
        if best is None or acc > best:
            best = acc
            torch.save(model.state_dict(), a.model)
    print(f"best val acc {best:.3f} -> {a.model}")


def filter_dir(a):
    import torch
    from PIL import Image

    from detcrops import crop

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = net().to(device)
    model.load_state_dict(torch.load(a.model, map_location=device))
    os.makedirs(a.out, exist_ok=True)
    for fn in sorted(os.listdir(a.screens)):
        if not fn.endswith(".png"):
            continue
        name = fn[:-4]
        boxes = read_boxes(os.path.join(a.preds, name + ".boxes"), 5)
        probs = []
        if boxes:
            im = Image.open(os.path.join(a.screens, fn)).convert("RGB")
            x = torch.stack([torch.from_numpy(crop(im, b).copy()).permute(2, 0, 1) for b in boxes])
            conf = torch.tensor([[b[4]] for b in boxes], dtype=torch.float32)
            probs = predict(model, x, conf, device).tolist()
        with open(os.path.join(a.out, name + ".boxes"), "w") as f:
            for b in kept(boxes, probs, a.keep):
                f.write("%d %d %d %d %.3f\n" % b)


def export(a):
    import torch

    model = net()
    model.load_state_dict(torch.load(a.model, map_location="cpu"))
    model.eval()
    torch.onnx.export(model, (torch.zeros(1, 3, 40, 128), torch.zeros(1, 1)), a.out,
                      input_names=["crops", "conf"], output_names=["logit"],
                      dynamic_axes={"crops": {0: "n"}, "conf": {0: "n"}, "logit": {0: "n"}}, opset_version=17)


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    t.add_argument("train")
    t.add_argument("val")
    t.add_argument("model")
    t.add_argument("--epochs", type=int, default=12)
    f = sub.add_parser("filter")
    f.add_argument("model")
    f.add_argument("screens")
    f.add_argument("preds")
    f.add_argument("out")
    f.add_argument("--keep", type=float, required=True)
    e = sub.add_parser("export")
    e.add_argument("model")
    e.add_argument("out")
    a = ap.parse_args(argv)
    {"train": train, "filter": filter_dir, "export": export}[a.cmd](a)


if __name__ == "__main__":
    main(sys.argv[1:])
