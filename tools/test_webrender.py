#!/usr/bin/env python3
"""webrender's collection rules (plan.md §13.6), without a browser or the network."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import webrender as w  # noqa: E402

# Held-out sites are refused, subdomains included, look-alikes not.
assert w.held_out("https://en.wikipedia.org/wiki/X")
assert w.held_out("https://www.youtube.com/")
assert w.held_out("https://news.ycombinator.com/")
assert not w.held_out("https://notwikipedia.org/")
assert not w.held_out("https://example.com/")

# robots.txt, for this crawler's agent and for everyone.
assert not w.robots_allows("User-agent: *\nDisallow: /\n", "https://a.test/x")
assert w.robots_allows("User-agent: *\nDisallow: /private\n", "https://a.test/x")
assert not w.robots_allows("User-agent: muvor-webrender\nDisallow: /\n", "https://a.test/x")
assert w.robots_allows("", "https://a.test/x")

# TDMRep: the header, or a matching rule in tdmrep.json.
assert w.tdm_reserved({"tdm-reservation": "1"}, [], "/")
assert not w.tdm_reserved({"tdm-reservation": "0"}, [], "/")
rep = [{"location": "/news/*", "tdm-reservation": 1}]
assert w.tdm_reserved({}, rep, "/news/today")
assert not w.tdm_reserved({}, rep, "/about")
# A 200 that is not a rule list (alidns.com: an error object) reserves
# nothing, like unparseable JSON; it once killed the overnight run.
assert not w.tdm_reserved({}, {"status": 500, "body": {}}, "/")
assert not w.tdm_reserved({}, ["/news/*", rep[0]], "/about")
assert w.tdm_reserved({}, ["/news/*", rep[0]], "/news/x")

# Three shots per URL, the first always the common desktop size, all valid.
v = w.variants("https://example.com/")
assert len(v) == 3 and v[0] == ((1920, 1048), False, False)
assert all(vp in w.VIEWPORTS for vp, _d, _s in v)

assert w.truth_lines([(1.4, 2.6, 30, 40, "a")]) == "1 3 30 40  # web a\n"

# A bot wall is the site saying no, and a screen of nothing to learn from.
assert w.bot_wall("Performing security verification ... not a bot")
assert w.bot_wall("We detected unusual activity from your device or network.")
assert not w.bot_wall("Download GIMP 3.0 for free")

# The manifest stays one row per entry, whatever an error message holds.
d = __import__("tempfile").mkdtemp()
w.log(d, "FAIL", "https://a.test/", "Error: goto\nCall log:\n\t- navigating")
rows = open(os.path.join(d, "manifest.tsv")).read().splitlines()
assert len(rows) == 1 and rows[0].count("\t") == 3, rows

# A site that cannot be asked is not rendered, and the run goes on.
def down(_url):
    raise TimeoutError("The read operation timed out")


w.fetch = down
why = w.refusal("https://slow.test/")
assert why and "unreachable" in why, why

# A malformed host on the way (urllib raises UnicodeError, a ValueError)
# is the same: refused with its cause, the run goes on.
def bad_host(_url):
    raise UnicodeEncodeError("idna", ".x", 0, 1, "label empty")


w.fetch = bad_host
why = w.refusal("https://quickconnect.to/")
assert why and "unreachable" in why, why

# A server that drops a chunked answer midway raises an HTTPException, which
# is neither: it killed the web3 run at URL 369.
def cut_short(_url):
    import http.client
    raise http.client.IncompleteRead(b"x" * 10)


w.fetch = cut_short
why = w.refusal("https://chunked.test/")
assert why and "unreachable" in why, why

# A server that trickles bytes defeats urllib's per-read timeout: the whole
# check has a deadline, and missing it is a refusal, not a stalled run.
def trickle(_url):
    import time
    time.sleep(30)


w.fetch = trickle
w.CHECK_DEADLINE = 1
import time  # noqa: E402
t = time.monotonic()
why = w.refusal("https://trickle.test/")
assert why and "unreachable" in why, why
assert time.monotonic() - t < 5, time.monotonic() - t

print("webrender: ok")
