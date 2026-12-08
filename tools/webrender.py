#!/usr/bin/env python3
"""webrender: training screens for the own detector from rendered web pages (plan.md §13, source A).

    webrender.py URLS OUT        # one URL per line, `#` comments; writes OUT/<name>.png + .truth
    webrender.py --selftest      # render a local fixture and check what is boxed (no network)

Run with the render venv's Python (Playwright, Apache-2.0, drives the system
Chromium):  ~/.local/share/muvor/render/venv/bin/python tools/webrender.py ...

The page's own DOM is the label: every visible element a user could click,
at the pixels the screenshot has. Exact, free, and at any window size — the
part no hand-labelled set can match. §13.6's collection rules are enforced
here, not left to the URL list:

- a held-out site (§13.3) is refused, or the held-out number is fiction;
- robots.txt is obeyed for this crawler's user agent, and a TDM reservation
  (the `tdm-reservation: 1` header or /.well-known/tdmrep.json) skips the page;
- every context is fresh: logged out, no cookies carried between pages;
- every rendered and every skipped URL is appended, dated, to
  OUT/manifest.tsv, so a takedown means dropping a site and retraining.

The corpus stays outside the repo and is never shared (§13.6).
"""

import datetime
import fnmatch
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

UA = "muvor-webrender/1 (UI detector training; obeys robots.txt and TDMRep)"

# The held-out screens' sites (plan.md §13.3). A page from any of them in
# training would let the model memorise the test.
HELD_OUT = (
    "youtube.com", "github.com", "duckduckgo.com", "stackoverflow.com", "docs.rs",
    "bbc.com", "bbc.co.uk", "ycombinator.com", "openstreetmap.org", "wikipedia.org",
    "mozilla.org", "archlinux.org", "gnome.org", "python.org", "gitlab.com",
    "debian.org", "kernel.org",
)

# Window sizes a desktop really has; 1048 is 1080 less GNOME's top bar.
VIEWPORTS = ((1920, 1048), (1366, 705), (1280, 960), (1600, 860))

# Anything a click is meant for. `cursor: pointer` catches the clickable divs
# frameworks make, which no tag or role declares.
EXTRACT = r"""
() => {
  const SEL = 'a[href], button, input:not([type=hidden]), select, textarea, summary, label[for],'
    + ' [role=button], [role=link], [role=tab], [role=checkbox], [role=radio], [role=switch],'
    + ' [role=menuitem], [role=option], [role=combobox], [role=textbox], [role=searchbox],'
    + ' [role=slider], [onclick], [tabindex]:not([tabindex="-1"]), [contenteditable=true]';
  const W = innerWidth, H = innerHeight;
  const pointer = e => e && e.nodeType === 1 && getComputedStyle(e).cursor === 'pointer';
  const picked = new Set();
  for (const e of document.querySelectorAll('*')) {
    if (e.matches(SEL) || (pointer(e) && !pointer(e.parentElement))) picked.add(e);
  }
  const out = [];
  for (const e of picked) {
    // The outermost clickable wins: a link around a card is one target.
    let a = e.parentElement, inside = false;
    while (a) { if (picked.has(a)) { inside = true; break; } a = a.parentElement; }
    if (inside) continue;
    const s = getComputedStyle(e);
    if (s.visibility !== 'visible' || +s.opacity < 0.1) continue;
    const r = e.getBoundingClientRect();
    const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top);
    const x1 = Math.min(W, r.right), y1 = Math.min(H, r.bottom);
    if (x1 - x0 < 4 || y1 - y0 < 4) continue;
    // Something drawn over its centre (a banner, a modal) takes the click.
    const hit = document.elementFromPoint((x0 + x1) / 2, (y0 + y1) / 2);
    if (!hit || !(e === hit || e.contains(hit))) continue;
    out.push([x0, y0, x1 - x0, y1 - y0, e.tagName.toLowerCase() + (e.getAttribute('role') ? ':' + e.getAttribute('role') : '')]);
  }
  return out;
}
"""


def host(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def held_out(url):
    h = host(url)
    return any(h == d or h.endswith("." + d) for d in HELD_OUT)


def tdm_reserved(headers, tdmrep, path):
    """True if the page reserves text-and-data-mining rights (TDMRep, W3C CG)."""
    if str(headers.get("tdm-reservation", "")).strip() == "1":
        return True
    for rule in tdmrep or []:
        if fnmatch.fnmatch(path, rule.get("location", "")) and int(rule.get("tdm-reservation", 0)) == 1:
            return True
    return False


def robots_allows(robots_txt, url):
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(robots_txt.splitlines())
    return rp.can_fetch(UA, url)


def truth_lines(boxes):
    return "".join(f"{x:.0f} {y:.0f} {w:.0f} {h:.0f}  # web {tag}\n" for x, y, w, h, tag in boxes)


def fetch(url):
    """(status, headers, text); a missing file is (404, {}, '')."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(1 << 20).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, ""


def refusal(url):
    """Why this URL may not be rendered, or None.

    A site that cannot be asked has not said yes: a network error while
    checking is a refusal, logged with its cause, never a crash of the run.
    """
    try:
        return checks(url)
    except (OSError, TimeoutError) as e:  # URLError is an OSError
        return f"unreachable: {type(e).__name__}: {e}"


def checks(url):
    if held_out(url):
        return "held-out site"
    parts = urllib.parse.urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    status, _, robots = fetch(root + "/robots.txt")
    if status == 200 and not robots_allows(robots, url):
        return "robots.txt"
    if status in (401, 403):
        return f"robots.txt answered {status}"  # RFC 9309: treat as disallow-all
    status, headers, _ = fetch(url)
    rep = []
    s, _, body = fetch(root + "/.well-known/tdmrep.json")
    if s == 200:
        try:
            rep = json.loads(body)
        except ValueError:
            pass  # a broken tdmrep.json reserves nothing; the header still counts
    if tdm_reserved(headers, rep, parts.path or "/"):
        return "TDM reserved"
    return None


def shoot(browser, url, viewport, dark, scroll):
    ctx = browser.new_context(
        viewport={"width": viewport[0], "height": viewport[1]},
        color_scheme="dark" if dark else "light",
        user_agent=None,  # the browser's own: a page renders for browsers, not for crawlers
    )
    try:
        page = ctx.new_page()
        page.goto(url, wait_until="load", timeout=30000)
        page.wait_for_timeout(1500)
        if scroll:
            page.mouse.wheel(0, viewport[1] * 0.8)
            page.wait_for_timeout(700)
        return page.url, page.screenshot(), page.evaluate(EXTRACT)
    finally:
        ctx.close()


def variants(url):
    """The default shot, plus one other size and scheme chosen by the URL."""
    k = int(hashlib.sha1(url.encode()).hexdigest(), 16)
    other = VIEWPORTS[1 + k % (len(VIEWPORTS) - 1)]
    return [(VIEWPORTS[0], False, False), (VIEWPORTS[0], False, True), (other, bool(k >> 8 & 1), False)]


def log(out, *cols):
    with open(os.path.join(out, "manifest.tsv"), "a") as f:
        f.write("\t".join([datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), *map(str, cols)]) + "\n")


def run(urls_file, out):
    from playwright.sync_api import sync_playwright

    os.makedirs(out, exist_ok=True)
    urls = [u.split("#", 1)[0].strip() for u in open(urls_file)]
    urls = [u for u in urls if u]
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        for url in urls:
            why = refusal(url)
            if why:
                log(out, "SKIP", url, why)
                print(f"skip  {url}: {why}")
                continue
            for vp, dark, scroll in variants(url):
                name = f"{host(url)}-{hashlib.sha1(url.encode()).hexdigest()[:8]}-{vp[0]}{'d' if dark else ''}{'s' if scroll else ''}"
                try:
                    final, png, boxes = shoot(browser, url, vp, dark, scroll)
                except Exception as e:  # one page's failure is logged, not fatal to the run
                    log(out, "FAIL", url, f"{type(e).__name__}: {str(e)[:120]}")
                    print(f"fail  {url}: {type(e).__name__}")
                    break
                if held_out(final):
                    log(out, "SKIP", url, f"redirected to held-out {host(final)}")
                    break
                with open(os.path.join(out, name + ".png"), "wb") as f:
                    f.write(png)
                with open(os.path.join(out, name + ".truth"), "w") as f:
                    f.write(f"# web {final}\n" + truth_lines(boxes))
                log(out, "OK", url, final, f"{vp[0]}x{vp[1]}", "dark" if dark else "light", "scrolled" if scroll else "top", name, len(boxes))
                print(f"ok    {name}: {len(boxes)} boxes")
            time.sleep(2)  # one page at a time, and not hammering anyone
        browser.close()


FIXTURE = """<!doctype html><body style="margin:0;font:16px sans-serif">
<a id=link href="#" style="position:absolute;left:10px;top:10px">a link</a>
<button style="position:absolute;left:10px;top:50px;width:100px;height:30px">button</button>
<a href="#" style="position:absolute;left:10px;top:100px;display:block;width:200px;height:60px">
  <span style="display:block">card title</span><button>inner</button></a>
<div onclick="" style="position:absolute;left:300px;top:10px;width:50px;height:50px;cursor:pointer"></div>
<button style="position:absolute;left:300px;top:100px;visibility:hidden">hidden</button>
<button style="position:absolute;left:300px;top:200px;width:80px;height:30px">covered</button>
<div style="position:absolute;left:290px;top:190px;width:120px;height:60px;background:#fff"></div>
<button style="position:absolute;left:10px;top:2000px">below the fold</button>
<p style="position:absolute;left:500px;top:10px">plain text</p>
</body>"""


def selftest():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page(viewport={"width": 800, "height": 600})
        page.set_content(FIXTURE)
        boxes = page.evaluate(EXTRACT)
        browser.close()
    got = sorted((round(x), round(y)) for x, y, _w, _h, _t in boxes)
    # link, button, the card as ONE target, the pointer div; not the hidden,
    # covered or off-screen buttons, nor plain text.
    want = [(10, 10), (10, 50), (10, 100), (300, 10)]
    assert got == want, f"boxed {got}, want {want}"
    print("webrender selftest: ok")


def main(argv):
    if argv[1:] == ["--selftest"]:
        selftest()
    elif len(argv) == 3:
        run(argv[1], argv[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
