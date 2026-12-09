#!/usr/bin/env python3
"""omnid: OmniParser's UI-element detector behind a local socket, for muvor.

A stopgap until muvor has its own licence-free model, which will run in Rust.
The OmniParser v2 icon_detect weights are AGPL (they were trained with
Ultralytics YOLO): fine on this machine, and the reason they are never
shipped with muvor or committed.

Protocol, one request per connection on $XDG_RUNTIME_DIR/muvor-omni.sock:
    client -> u32 big-endian length, then that many bytes of PNG
    server -> u32 big-endian length, then that many bytes of text,
              one box per line: "x y w h conf" in the PNG's pixels
An error is reported as a single line starting with "error ".

The frame is decoded in memory and dropped after the answer: pixels are never
retained, as for the rest of muvor.
"""

import io
import os
import socket
import struct
import sys

# The weights expect this input size; 1280 doubled the cost for no gain on
# the three screenshots measured on 2026-12-07 (plan.md).
IMGSZ = 640
# Every box the model offers down to here is returned with its confidence:
# where the cut sits is muvor's decision, not the helper's.
MIN_CONF = 0.05
IOU = 0.1
MAX_PNG = 64 << 20


def sock_path():
    return os.path.join(os.environ["XDG_RUNTIME_DIR"], "muvor-omni.sock")


def read_exact(conn, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError(f"peer closed after {len(buf)} of {n} bytes")
        buf.extend(chunk)
    return bytes(buf)


def format_boxes(boxes):
    return "".join(f"{x} {y} {w} {h} {c:.3f}\n" for x, y, w, h, c in boxes)


def handle(conn, detect):
    (n,) = struct.unpack(">I", read_exact(conn, 4))
    if n > MAX_PNG:
        reply = f"error frame of {n} bytes is over {MAX_PNG}\n"
    else:
        try:
            reply = format_boxes(detect(read_exact(conn, n)))
        except Exception as e:  # reported to muvor, which surfaces it
            reply = f"error {type(e).__name__}: {e}\n".replace("\n", " ").rstrip() + "\n"
    data = reply.encode()
    conn.sendall(struct.pack(">I", len(data)) + data)


def serve(path, detect, once=False):
    # Bound under another name and renamed into place once listening: the
    # path exists only when a connect to it will be accepted. Bound at the
    # path, it existed before listen() and a client that came straight in
    # was refused (tools/test_omnid.py, 1 run in 10).
    tmp = f"{path}.{os.getpid()}"
    if os.path.exists(tmp):
        os.unlink(tmp)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(tmp)
    finally:
        os.umask(old)
    srv.listen(4)
    os.replace(tmp, path)
    print(f"omnid: listening on {path}", flush=True)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                handle(conn, detect)
            except (ConnectionError, struct.error) as e:
                print(f"omnid: dropped a request: {e}", file=sys.stderr, flush=True)
        if once:
            return


def omniparser(weights, device):
    from PIL import Image
    from ultralytics import YOLO

    model = YOLO(weights)

    def detect(png):
        img = Image.open(io.BytesIO(png)).convert("RGB")
        r = model.predict(img, device=device, imgsz=IMGSZ, conf=MIN_CONF, iou=IOU, verbose=False)[0]
        out = []
        for (x0, y0, x1, y1), c in zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist()):
            x, y = round(x0), round(y0)
            out.append((x, y, round(x1) - x, round(y1) - y, c))
        return out

    # The first predict initialises CUDA and costs seconds: pay it at start,
    # not on the user's first hint.
    blank = io.BytesIO()
    Image.new("RGB", (64, 64)).save(blank, "PNG")
    detect(blank.getvalue())
    return detect


def main():
    weights = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser(
        "~/.local/share/muvor/omni/icon_detect/model.pt"
    )
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"omnid: {weights} on {device}", flush=True)
    serve(sock_path(), omniparser(weights, device))


if __name__ == "__main__":
    main()
