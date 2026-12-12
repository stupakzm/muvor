#!/usr/bin/env python3
"""detexport: a trained D-FINE checkpoint -> ONNX, for muvor to run in-process.

    ~/.local/share/muvor/dfine/venv/bin/python tools/detexport.py \\
        CHECKPOINT OUT.onnx [--config C] [--check IMG_DIR PRED_DIR]

The graph is detpredict's model and postprocessor, batch 1, at the config's
input size: in `images` f32 [1,3,H,W] in 0..1 and `orig_target_sizes` i64
[1,2] (w, h); out `labels`, `boxes` (x0 y0 x1 y1 in image px), `scores`.
--check runs the exported file through ONNX Runtime over IMG_DIR and writes
detscore's `.boxes`, so `detscore.py score` shows the export lost nothing.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detpredict  # noqa: E402


def export(config, checkpoint, out):
    sys.path.insert(0, detpredict.DFINE)
    import torch

    model, post, (h, w) = detpredict.load(config, checkpoint, "cpu")

    class Graph(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model, self.post = model, post

        def forward(self, images, orig_target_sizes):
            return self.post(self.model(images), orig_target_sizes)

    torch.onnx.export(
        Graph().eval(),
        (torch.rand(1, 3, h, w), torch.tensor([[1920, 1048]])),
        out,
        input_names=["images", "orig_target_sizes"],
        output_names=["labels", "boxes", "scores"],
        opset_version=17,
        do_constant_folding=True,
        dynamo=False,
    )
    print(f"{checkpoint} -> {out} at {w}x{h}")


def check(onnx_path, img_dir, pred_dir):
    import numpy as np
    import onnxruntime as ort
    from PIL import Image

    # The CUDA and cuDNN libraries come from torch's pip wheels in this venv,
    # not the system, so ONNX Runtime has to be pointed at them.
    ort.preload_dlls()
    s = ort.InferenceSession(onnx_path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    _, _, h, w = s.get_inputs()[0].shape
    os.makedirs(pred_dir, exist_ok=True)
    names = sorted(f[:-4] for f in os.listdir(img_dir) if f.endswith(".png"))
    # The same resize as detpredict (torchvision's on a PIL image is PIL's
    # bilinear), so a score difference is the export's, not the resize's.
    times = []
    for name in names:
        im = Image.open(os.path.join(img_dir, name + ".png")).convert("RGB")
        x = np.asarray(im.resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0
        x = x.transpose(2, 0, 1)[None]
        t0 = time.perf_counter()
        labels, boxes, scores = s.run(None, {"images": x, "orig_target_sizes": np.array([im.size], dtype=np.int64)})
        times.append(time.perf_counter() - t0)
        with open(os.path.join(pred_dir, name + ".boxes"), "w") as f:
            for b in detpredict.to_boxes(boxes[0].tolist(), scores[0].tolist(), labels[0].tolist()):
                f.write("%d %d %d %d %.3f\n" % b)
    print(f"{len(names)} screens -> {pred_dir} on {s.get_providers()[0]}")
    kept = sorted(times[1:])
    if kept:
        print(f"model time: median {kept[len(kept) // 2] * 1000:.1f} ms, "
              f"worst {kept[-1] * 1000:.1f} ms over {len(kept)} screens")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("out")
    ap.add_argument("--config", default=os.path.join(detpredict.DFINE, "configs/dfine/custom/muvor_s.yml"))
    ap.add_argument("--check", nargs=2, metavar=("IMG_DIR", "PRED_DIR"))
    a = ap.parse_args(argv)
    export(a.config, a.checkpoint, a.out)
    if a.check:
        check(a.out, *a.check)


if __name__ == "__main__":
    main(sys.argv[1:])
