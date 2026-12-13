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
# A dark-scheme shot (`d`) is its site's too: read as its own site, the
# dark shot of a val site could land in train.
assert detcoco.site("www.rust-lang.org-f9152345-1366d") == "rust-lang.org"
assert detcoco.site("rust-lang.org-0badc0de-1920ds") == "rust-lang.org"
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
    out, dropped, ignored = detcoco.convert([d], 50, 3)

    assert (dropped, ignored) == (1, 0), (dropped, ignored)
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

# §13.7: a shot's .text lines are class 1 beside its targets, and a shot
# whose .ignore covers more than max_ignore of it is dropped (no ignore
# flag in D-FINE). A shot with neither file reads as before.
with tempfile.TemporaryDirectory() as d:
    def beside(name, ext, lines):
        with open(os.path.join(d, name + ext), "w") as f:
            f.write("# web https://x.test/\n" + "".join(line + "\n" for line in lines))

    shot(d, "a.example-00000000-1920", 3, 100, 100)
    beside("a.example-00000000-1920", ".text", ["0 50 60 10  # web text:h2"])
    beside("a.example-00000000-1920", ".ignore", ["0 0 10 10  # web ignore:canvas"])  # 1%
    shot(d, "b.example-00000000-1920", 3, 100, 100)
    beside("b.example-00000000-1920", ".ignore", ["0 0 50 50  # web ignore:video"])  # 25%
    out, dropped, ignored = detcoco.convert([d], 0, 3, text=True)
    assert (dropped, ignored) == (0, 1), (dropped, ignored)
    tr = out["train"]
    assert [i["site"] for i in tr["images"]] == ["a.example"], tr["images"]
    cats = sorted((a["category_id"], a["bbox"]) for a in tr["annotations"])
    assert cats == [(0, [0, 1, 2, 3]), (0, [1, 1, 2, 3]), (0, [2, 1, 2, 3]), (1, [0, 50, 60, 10])], cats
    assert [c["name"] for c in tr["categories"]] == ["target", "text"]
    _, _, ignored = detcoco.convert([d], 0, 3, max_ignore=0.3)
    assert ignored == 0
    # Without text=True (a one-class model) the .text lines stay out.
    plain, _, _ = detcoco.convert([d], 0, 3)
    assert {a["category_id"] for a in plain["train"]["annotations"]} == {0}

# PHASE 5: a train shot with a target <= 16 px on its longer side is listed
# `repeat_small` times, every copy its own image id with its own boxes;
# other train shots once, and val never repeated. A 60x12 text line is
# not small; a 14x14 radio is.
with tempfile.TemporaryDirectory() as d:
    hosts = [f"h{i}.example" for i in range(50)]
    v = next(h for h in hosts if detcoco.is_val(h, 50))
    t1, t2 = [h for h in hosts if not detcoco.is_val(h, 50)][:2]

    def boxes(name, lines):
        png(os.path.join(d, name + ".png"), 100, 100)
        with open(os.path.join(d, name + ".truth"), "w") as f:
            f.write("".join(line + "\n" for line in lines))

    big = ["0 0 40 20", "0 30 40 20"]
    boxes(f"{t1}-00000000-1920", big + ["50 50 14 14"])
    boxes(f"{t2}-00000000-1920", big + ["50 50 60 12"])
    boxes(f"{v}-00000000-1920", big + ["50 50 14 14"])
    out, _, _ = detcoco.convert([d], 50, 3, repeat_small=3)
    tr = out["train"]
    names = sorted(i["site"] for i in tr["images"])
    assert names == [t1, t1, t1, t2], names
    assert len({i["id"] for i in tr["images"]}) == 4
    assert len(tr["annotations"]) == 12 and len({a["id"] for a in tr["annotations"]}) == 12
    per = {i["id"]: 0 for i in tr["images"]}
    for a in tr["annotations"]:
        per[a["image_id"]] += 1
    assert set(per.values()) == {3}, per
    assert len(out["val"]["images"]) == 1
    # The default repeats nothing.
    out, _, _ = detcoco.convert([d], 50, 3)
    assert len(out["train"]["images"]) == 2

print("detcoco: ok")
