#!/usr/bin/env python3
"""detpredict: run a trained D-FINE checkpoint over screens, write detscore's `.boxes`.

    ~/.local/share/muvor/dfine/venv/bin/python tools/detpredict.py \\
        CHECKPOINT IMG_DIR PRED_DIR [--config C]

One `<name>.boxes` per `<name>.png` in IMG_DIR: `x y w h conf`, image px, every
box the model returns above 0.01 — the confidence cut belongs to
`detscore.py score --min-conf`, so one prediction run serves a whole sweep.
Runs in D-FINE's venv (tools/dettrain.sh makes it); the config defaults to the
copy dettrain.sh put in the checkout.
"""

import argparse
import os
import sys

DFINE = os.environ.get("DFINE", os.path.expanduser("~/.local/share/muvor/dfine"))
sys.path.insert(0, DFINE)

import torch  # noqa: E402
import torchvision.transforms as T  # noqa: E402
from PIL import Image  # noqa: E402
from src.core import YAMLConfig  # noqa: E402

FLOOR = 0.01


def load(config, checkpoint, device):
    cfg = YAMLConfig(config)
    cfg.yaml_cfg["HGNetv2"]["pretrained"] = False
    state = torch.load(checkpoint, map_location="cpu")
    cfg.model.load_state_dict(state["ema"]["module"] if "ema" in state else state["model"])
    model = cfg.model.deploy().to(device)
    post = cfg.postprocessor.deploy().to(device)
    return model, post


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("img_dir")
    ap.add_argument("pred_dir")
    ap.add_argument("--config", default=os.path.join(DFINE, "configs/dfine/custom/muvor_s.yml"))
    ap.add_argument("--size", type=int, default=640)
    a = ap.parse_args(argv)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, post = load(a.config, a.checkpoint, device)
    tf = T.Compose([T.Resize((a.size, a.size)), T.ToTensor()])
    os.makedirs(a.pred_dir, exist_ok=True)
    names = sorted(f[:-4] for f in os.listdir(a.img_dir) if f.endswith(".png"))
    with torch.no_grad():
        for name in names:
            im = Image.open(os.path.join(a.img_dir, name + ".png")).convert("RGB")
            size = torch.tensor([im.size], device=device)
            _, boxes, scores = post(model(tf(im).unsqueeze(0).to(device)), size)
            with open(os.path.join(a.pred_dir, name + ".boxes"), "w") as f:
                for (x0, y0, x1, y1), s in zip(boxes[0].tolist(), scores[0].tolist()):
                    if s >= FLOOR:
                        f.write(f"{x0:.0f} {y0:.0f} {x1 - x0:.0f} {y1 - y0:.0f} {s:.3f}\n")
    print(f"{len(names)} screens -> {a.pred_dir}")


if __name__ == "__main__":
    main(sys.argv[1:])
