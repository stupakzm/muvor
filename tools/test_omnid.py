#!/usr/bin/env python3
"""omnid's wire protocol, with a stub detector: no torch, no model, no GPU.

The Rust side (src/omni.rs) parses exactly what this checks is sent.
"""

import os
import socket
import struct
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import omnid  # noqa: E402


def ask(path, payload):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.connect(path)
    c.sendall(struct.pack(">I", len(payload)) + payload)
    (n,) = struct.unpack(">I", omnid.read_exact(c, 4))
    reply = omnid.read_exact(c, n).decode()
    c.close()
    return reply


def run(detect, payload):
    d = tempfile.mkdtemp()
    path = os.path.join(d, "omni.sock")
    t = threading.Thread(target=omnid.serve, args=(path, detect, True), daemon=True)
    t.start()
    for _ in range(200):
        if os.path.exists(path):
            break
        threading.Event().wait(0.01)
    mode = os.stat(path).st_mode & 0o777
    assert mode == 0o600, f"socket mode {oct(mode)}: other users could send frames"
    reply = ask(path, payload)
    t.join(5)
    return reply


def main():
    seen = []

    def stub(png):
        seen.append(png)
        return [(10, 20, 30, 40, 0.912), (0, 0, 5, 5, 0.05)]

    assert run(stub, b"PNGBYTES") == "10 20 30 40 0.912\n0 0 5 5 0.050\n"
    assert seen == [b"PNGBYTES"], seen

    def broken(png):
        raise ValueError("cannot identify image\nfile")

    reply = run(broken, b"x")
    assert reply == "error ValueError: cannot identify image file\n", repr(reply)

    assert run(lambda png: [], b"x") == ""

    # The path appears only once the socket accepts: a client that connects
    # the moment it exists — muvor, while owndetd restarts — must not be
    # refused. A slow listen() makes the old bind-then-listen gap certain;
    # it failed 1 run in 10 as it was.
    class SlowListen(socket.socket):
        def listen(self, *a):
            threading.Event().wait(0.3)
            return super().listen(*a)

    real, omnid.socket.socket = omnid.socket.socket, SlowListen
    try:
        assert run(lambda png: [], b"x") == ""
    finally:
        omnid.socket.socket = real
    print("omnid protocol: ok")


if __name__ == "__main__":
    main()
