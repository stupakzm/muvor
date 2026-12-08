#!/usr/bin/env python3
"""detcoco: the split is by site, blanks are dropped, boxes reach COCO unchanged."""

import os
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detcoco  # noqa: E402


def png(path, w, h):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data))
    raw = b"".join(b"\0" + b"\0" * w for _ in range(h))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def shot(d, name, n, w=32, h=16):
    png(os.path.join(d, name + ".png"), w, h)
    with open(os.path.join(d, name + ".truth"), "w") as f:
        for i in range(n):
            f.write(f"{i} 1 2 3  # note\n")


# Every shot of one host is one site, scrolled or not, www. or not.
assert detcoco.site("www.rust-lang.org-f9152345-1920") == "rust-lang.org"
assert detcoco.site("rust-lang.org-0badc0de-1600s") == "rust-lang.org"
# A desktop shot is its own app.
assert detcoco.site("baobab") == "baobab"

with tempfile.TemporaryDirectory() as d:
    # Pick one host on each side of a 50% split, so both splits are seen.
    hosts = [f"h{i}.example" for i in range(50)]
    v = next(h for h in hosts if detcoco.is_val(h, 50))
    t = next(h for h in hosts if not detcoco.is_val(h, 50))
    for h in (v, t):
        shot(d, f"{h}-00000000-1920", 3)
        shot(d, f"{h}-00000000-1920s", 4)
    shot(d, f"{t}-11111111-1600", 2)  # a near-blank render
    out, dropped = detcoco.convert([d], 50, 3)

    assert dropped == 1, dropped
    for split, host in (("val", v), ("train", t)):
        sites = {i["site"] for i in out[split]["images"]}
        assert sites == {host}, (split, sites)
        assert len(out[split]["images"]) == 2
        assert len(out[split]["annotations"]) == 7
    img = out["train"]["images"][0]
    assert (img["width"], img["height"]) == (32, 16)
    assert os.path.isabs(img["file_name"])
    assert out["train"]["annotations"][1]["bbox"] == [1, 1, 2, 3]
    assert {a["category_id"] for a in out["train"]["annotations"]} == {0}

    # The val split as a screen directory, for detpredict and detscore:
    # MIN_CONF is chosen there, never on held-out.
    link = os.path.join(d, "out", "val")
    detcoco.link_split(link, out["val"])
    got = sorted(os.listdir(link))
    want = sorted(f"{v}-00000000-1920{s}.{e}" for s in ("", "s") for e in ("png", "truth"))
    assert got == want, got
    assert os.path.samefile(os.path.join(link, want[0]), os.path.join(d, want[0]))
    detcoco.link_split(link, out["val"])  # a rerun replaces, not fails

print("detcoco: ok")
