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

import contextlib
import datetime
import fnmatch
import hashlib
import http.client
import json
import os
import signal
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
  // Any element with an href is a link: web components carry it on their
  // own tags (IBM's c4d-text-cta), which `a[href]` never matched.
  const SEL = '[href], button, input:not([type=hidden]), select, textarea, summary, label[for],'
    + ' [role=button], [role=link], [role=tab], [role=checkbox], [role=radio], [role=switch],'
    + ' [role=menuitem], [role=option], [role=combobox], [role=textbox], [role=searchbox],'
    + ' [role=slider], [onclick], [tabindex]:not([tabindex="-1"]), [contenteditable=true]';
  const W = innerWidth, H = innerHeight;
  const pointer = e => e && e.nodeType === 1 && getComputedStyle(e).cursor === 'pointer';
  // Web components keep their buttons in shadow roots, which
  // querySelectorAll never enters; crossing them needs `host` for a parent.
  const up = n => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
  const all = [];
  const walk = root => { for (const e of root.querySelectorAll('*')) { all.push(e); if (e.shadowRoot) walk(e.shadowRoot); } };
  walk(document);
  const picked = new Set();
  // A click listener of its own (mark_listeners) makes a target, unless the
  // element is a page-sized delegate (React listens on its root).
  const listened = e => e.hasAttribute('data-muvor-click') && !/^(HTML|BODY)$/.test(e.tagName)
    && (r => r.width * r.height < W * H / 2)(e.getBoundingClientRect());
  for (const e of all) {
    if (e.matches(SEL) || (pointer(e) && !pointer(up(e))) || listened(e)) picked.add(e);
  }
  const deepHit = (x, y) => {
    let h = document.elementFromPoint(x, y);
    while (h && h.shadowRoot) { const i = h.shadowRoot.elementFromPoint(x, y); if (!i || i === h) break; h = i; }
    return h;
  };
  const holds = (e, n) => { for (; n; n = n.parentNode || n.host) if (n === e) return true; return false; };
  // A link or button around other targets is ONE target (a card). Anything
  // weaker that holds targets — a focusable banner, a clickable row — is a
  // container: its targets are boxed and it is not.
  const STRONG = '[href], button, summary, label[for], input, select, textarea, [role=button], [role=link]';
  const holder = new Set(), underStrong = new Set();
  for (const e of picked) {
    for (let a = up(e); a; a = up(a)) {
      if (!picked.has(a)) continue;
      holder.add(a);
      if (a.matches(STRONG)) underStrong.add(e);
    }
  }
  const out = [];
  for (const e of picked) {
    if (underStrong.has(e) || (holder.has(e) && !e.matches(STRONG))) continue;
    const s = getComputedStyle(e);
    if (s.visibility !== 'visible' || +s.opacity < 0.1) continue;
    // A link that wraps has one rect per line, and its bounding box's centre
    // can be blank space beside a short last line: box each line whose
    // centre takes the click. Every line is clickable, and boxing only one
    // taught the model that the others are not (plan.md §13, precision).
    // `display: contents` draws no box of its own (netangels's logo link):
    // its children's boxes are where it is clicked.
    const own = e => { const r = [...e.getClientRects()]; return r.length ? r : [...e.children].flatMap(own); };
    const parts = own(e);
    const rects = parts.length > 1 && e.getClientRects().length > 1 ? parts
      : parts.length ? [parts.reduce((a, r) => new DOMRect(Math.min(a.left, r.left), Math.min(a.top, r.top),
          Math.max(a.right, r.right) - Math.min(a.left, r.left), Math.max(a.bottom, r.bottom) - Math.min(a.top, r.top)))]
      : [e.getBoundingClientRect()];
    // An input without a role says its type: a radio and a checkbox are
    // the same 13 px `input` otherwise (PHASE 5 counts them).
    const sub = e.getAttribute('role') || (e.tagName === 'INPUT' ? e.type : '');
    const tag = e.tagName.toLowerCase() + (sub ? ':' + sub : '');
    for (const r of rects) {
      const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top);
      const x1 = Math.min(W, r.right), y1 = Math.min(H, r.bottom);
      if (x1 - x0 < 4 || y1 - y0 < 4) continue;
      // Something drawn over its centre (a banner, a modal) takes the click.
      if (!holds(e, deepHit((x0 + x1) / 2, (y0 + y1) / 2))) continue;
      out.push([x0, y0, x1 - x0, y1 - y0, tag]);
    }
  }
  // Text no click is meant for, boxed line by line as `text:<tag>`: a
  // heading styled like a link is only absent from the targets, and the
  // model learned to box it (plan.md §13.7 A1). A text node inside a target
  // is the target's own label. Neighbouring pieces of one line (a <b> in a
  // sentence) are joined, but never across a target.
  const targets = out.map(b => [b[0], b[1], b[0] + b[2], b[1] + b[3]]);
  const meets = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
  const inTarget = n => { for (let a = up(n); a; a = up(a)) if (picked.has(a)) return true; return false; };
  const lines = [];
  const texts = root => {
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      const p = n.parentElement;
      if (!p || !n.data.trim() || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION|TEXTAREA)$/.test(p.tagName) || inTarget(n)) continue;
      const s = getComputedStyle(p);
      if (s.visibility !== 'visible' || +s.opacity < 0.1) continue;
      const rg = document.createRange();
      rg.selectNodeContents(n);
      for (const r of rg.getClientRects()) {
        const b = [Math.max(0, r.left), Math.max(0, r.top), Math.min(W, r.right), Math.min(H, r.bottom)];
        if (b[2] - b[0] < 4 || b[3] - b[1] < 4) continue;
        if (!holds(p, deepHit((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))) continue;
        const last = lines[lines.length - 1];
        const joined = last && [Math.min(last[0], b[0]), Math.min(last[1], b[1]), Math.max(last[2], b[2]), Math.max(last[3], b[3])];
        if (last && Math.abs(last[1] - b[1]) < 4 && b[0] - last[2] < 8 && b[0] >= last[0]
            && !targets.some(t => meets(t, joined))) {
          lines[lines.length - 1] = [...joined, last[4]];
        } else {
          lines.push([...b, 'text:' + p.tagName.toLowerCase()]);
        }
      }
    }
    for (const e of root.querySelectorAll('*')) if (e.shadowRoot) texts(e.shadowRoot);
  };
  texts(document);
  for (const [x0, y0, x1, y1, tag] of lines) {
    if (!targets.some(t => meets(t, [x0, y0, x1, y1]))) out.push([x0, y0, x1 - x0, y1 - y0, tag]);
  }
  // Pixels the DOM cannot label (§13.7 A2): a canvas or a video may draw
  // buttons no element declares, so training must not call them background.
  for (const e of all) {
    if (!/^(CANVAS|VIDEO|EMBED|OBJECT)$/.test(e.tagName)) continue;
    const r = e.getBoundingClientRect();
    const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top), x1 = Math.min(W, r.right), y1 = Math.min(H, r.bottom);
    if (x1 - x0 < 4 || y1 - y0 < 4 || getComputedStyle(e).visibility !== 'visible') continue;
    if (!holds(e, deepHit((x0 + x1) / 2, (y0 + y1) / 2))) continue;
    out.push([x0, y0, x1 - x0, y1 - y0, 'ignore:' + e.tagName.toLowerCase()]);
  }
  // A page under an invisible backdrop (a cookie dialog's full-screen
  // wrapper with no dimming) takes no clicks, and nothing in its pixels says
  // so: its links are unlabelled correctly and unlearnably (INPS's nav, the
  // 12-12 review). A visibly dimmed page is learnable and stays.
  const big = e => (r => r.width * r.height >= 0.6 * W * H)(e.getBoundingClientRect());
  const alpha = c => { const m = c.match(/rgba?\(([^)]*)\)/); if (!m) return 0; const v = m[1].split(/[ ,\/]+/).filter(Boolean); return v.length > 3 ? +v[3] : 1; };
  const covers = e => { const s = getComputedStyle(e); return (s.position === 'fixed' || s.position === 'absolute') && big(e); };
  const dims = e => { const s = getComputedStyle(e); return +s.opacity >= 0.1 && s.visibility === 'visible' && (alpha(s.backgroundColor) >= 0.2 || s.backgroundImage !== 'none' || s.backdropFilter !== 'none'); };
  const dimmed = all.some(e => covers(e) && dims(e));
  const catchers = new Set();
  for (const fx of [0.1, 0.3, 0.5, 0.7, 0.9]) for (const fy of [0.1, 0.3, 0.5, 0.7, 0.9]) {
    for (let h = deepHit(W * fx, H * fy); h; h = up(h)) {
      if (covers(h)) { if (!dims(h)) catchers.add(h); break; }
    }
  }
  if (!dimmed) for (const e of catchers) {
    const r = e.getBoundingClientRect();
    const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top), x1 = Math.min(W, r.right), y1 = Math.min(H, r.bottom);
    out.push([x0, y0, x1 - x0, y1 - y0, 'ignore:backdrop']);
  }
  return out;
}
"""


def kind(tag):
    """`target`, `text` (no click meant for it) or `ignore` (pixels the DOM
    cannot label), from EXTRACT's tag, framed or not."""
    k = tag.removeprefix("frame:").split(":", 1)[0]
    return k if k in ("text", "ignore") else "target"


# Shown instead of the page to a client the site takes for a bot. The site
# has said no, and there is nothing on it to learn from.
BOT_WALL = (
    "verify you are human", "performing security verification", "not a robot",
    "unusual activity from your device", "access is temporarily restricted",
    "checking your browser", "access denied",
)


def bot_wall(text):
    t = text.lower()
    return any(s in t for s in BOT_WALL)


def is_bot_wall(page):
    """A bot wall in the page or in any frame on it (captcha pages use one)."""
    return any(bot_wall(f.evaluate("() => document.body ? document.body.innerText.slice(0, 20000) : ''")) for f in page.frames)


CLICKS = ("click", "mousedown", "mouseup", "pointerdown", "pointerup", "touchstart", "touchend")


def mark_listeners(page):
    """Tag every element with a click listener of its own `data-muvor-click`.

    `cursor` is inherited: a row a framework makes clickable passes `pointer`
    to the buttons in it, so the cursor rule boxes the row and none of them
    (sportybet's odds, 92 boxes on one val screen, §13.7 B). Only the browser
    knows which element listens; EXTRACT reads the tag. Main frame only.
    """
    cdp = page.context.new_cdp_session(page)
    try:
        cdp.send("DOM.getDocument", {"depth": 0})
        doc = cdp.send("Runtime.evaluate", {"expression": "document"})["result"]["objectId"]
        found = cdp.send("DOMDebugger.getEventListeners", {"objectId": doc, "depth": -1, "pierce": True})
        ids = {ls["backendNodeId"] for ls in found["listeners"] if ls["type"] in CLICKS and "backendNodeId" in ls}
        for i in ids:
            obj = cdp.send("DOM.resolveNode", {"backendNodeId": i})["object"]["objectId"]
            cdp.send("Runtime.callFunctionOn", {
                "objectId": obj,
                "functionDeclaration": "function () { if (this.nodeType === 1) this.setAttribute('data-muvor-click', '') }",
            })
    finally:
        cdp.detach()


def extract(page):
    """Boxes from the page and from every frame drawn on it, in page pixels.

    Consent dialogs live in iframes: missed, their buttons would be
    labelled background on exactly the screens that show them.
    """
    boxes = page.evaluate(EXTRACT)
    vw, vh = page.viewport_size["width"], page.viewport_size["height"]
    from playwright.sync_api import Error

    for frame in page.frames[1:]:
        try:
            boxes += frame_boxes(frame, vw, vh)
        except Error as e:
            # Removed between listing and reading: no longer on screen.
            if "detached" not in str(e):
                raise
    return boxes


def frame_boxes(frame, vw, vh):
    """One frame's boxes in page pixels, clipped to the frame and the viewport."""
    boxes = []
    el = frame.frame_element()
    # An iframe something else covers takes no clicks, same as a button.
    if not el.evaluate(
        "e => { const r = e.getBoundingClientRect();"
        " const h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);"
        " return h === e; }"
    ):
        return boxes
    bb = el.bounding_box()
    if not bb:
        return boxes
    for x, y, w, h, tag in frame.evaluate(EXTRACT):
        x0, y0 = max(bb["x"] + x, bb["x"], 0), max(bb["y"] + y, bb["y"], 0)
        x1 = min(bb["x"] + x + w, bb["x"] + bb["width"], vw)
        y1 = min(bb["y"] + y + h, bb["y"] + bb["height"], vh)
        if x1 - x0 >= 4 and y1 - y0 >= 4:
            boxes.append([x0, y0, x1 - x0, y1 - y0, "frame:" + tag])
    return boxes


def host(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def held_out(url):
    h = host(url)
    return any(h == d or h.endswith("." + d) for d in HELD_OUT)


def tdm_reserved(headers, tdmrep, path):
    """True if the page reserves text-and-data-mining rights (TDMRep, W3C CG)."""
    if str(headers.get("tdm-reservation", "")).strip() == "1":
        return True
    # A file that is not a list of rule objects is broken, and a broken
    # tdmrep.json reserves nothing (see checks); the header still counts.
    rules = tdmrep if isinstance(tdmrep, list) else []
    for rule in (r for r in rules if isinstance(r, dict)):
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


# Wall-clock limits. urllib's timeout is per read, so a server that trickles
# bytes never trips it; Playwright's evaluate has no timeout at all, and a
# page in a script loop hung the web3 run for 100 min (2026-12-08).
CHECK_DEADLINE = 60
SHOT_DEADLINE = 90  # goto's 30 s, the waits, the screenshot, the extract


class Deadline(TimeoutError):
    """A step ran past its deadline. A TimeoutError, so the handlers that
    refuse or fail one URL take it, and the run goes on."""


@contextlib.contextmanager
def deadline(seconds):
    """Raise Deadline in the main thread if the block runs past `seconds`.

    SIGALRM interrupts Playwright's wait on its driver; the browser stays
    usable for the next page (selftest)."""
    def expire(_sig, _frame):
        raise Deadline(f"no answer in {seconds} s")

    old = signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def refusal(url):
    """Why this URL may not be rendered, or None.

    A site that cannot be asked has not said yes: a network error while
    checking is a refusal, logged with its cause, never a crash of the run.
    """
    try:
        with deadline(CHECK_DEADLINE):
            return checks(url)
    # URLError is an OSError; a bad host, InvalidURL and UnicodeError are
    # ValueErrors; a body cut short (IncompleteRead) is an HTTPException.
    except (OSError, ValueError, http.client.HTTPException) as e:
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
        if is_bot_wall(page):
            return page.url, None, None
        png = page.screenshot()
        mark_listeners(page)
        return page.url, png, extract(page)
    finally:
        ctx.close()


def variants(url):
    """The default shot, plus one other size and scheme chosen by the URL."""
    k = int(hashlib.sha1(url.encode()).hexdigest(), 16)
    other = VIEWPORTS[1 + k % (len(VIEWPORTS) - 1)]
    return [(VIEWPORTS[0], False, False), (VIEWPORTS[0], False, True), (other, bool(k >> 8 & 1), False)]


def log(out, *cols):
    with open(os.path.join(out, "manifest.tsv"), "a") as f:
        cells = [datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), *map(str, cols)]
        f.write("\t".join(" ".join(c.split()) for c in cells) + "\n")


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
                    with deadline(SHOT_DEADLINE):
                        final, png, boxes = shoot(browser, url, vp, dark, scroll)
                except Exception as e:  # one page's failure is logged, not fatal to the run
                    log(out, "FAIL", url, f"{type(e).__name__}: {str(e)[:120]}")
                    print(f"fail  {url}: {type(e).__name__}")
                    break
                if png is None:
                    log(out, "SKIP", url, "bot wall")
                    print(f"skip  {url}: bot wall")
                    break
                if held_out(final):
                    log(out, "SKIP", url, f"redirected to held-out {host(final)}")
                    break
                with open(os.path.join(out, name + ".png"), "wb") as f:
                    f.write(png)
                # Targets only in .truth, so detscore and every older corpus
                # read as before; text and ignore regions beside it (§13.7).
                by = {k: [b for b in boxes if kind(b[4]) == k] for k in ("target", "text", "ignore")}
                for k, ext in (("target", ".truth"), ("text", ".text"), ("ignore", ".ignore")):
                    with open(os.path.join(out, name + ext), "w") as f:
                        f.write(f"# web {final}\n" + truth_lines(by[k]))
                log(out, "OK", url, final, f"{vp[0]}x{vp[1]}", "dark" if dark else "light", "scrolled" if scroll else "top", name, len(by["target"]))
                print(f"ok    {name}: {len(by['target'])} boxes, {len(by['text'])} text, {len(by['ignore'])} ignore")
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
<div id=host style="position:absolute;left:500px;top:300px"></div>
<div tabindex=0 style="position:absolute;left:10px;top:300px;width:300px;height:60px">
  <button style="position:absolute;left:10px;top:10px;width:80px;height:30px">accept</button>
  <button style="position:absolute;left:110px;top:10px;width:80px;height:30px">reject</button></div>
<script>document.getElementById('host').attachShadow({mode:'open'})
  .innerHTML='<button style="width:90px;height:30px">in shadow</button>'</script>
<p style="position:absolute;left:500px;top:150px;width:160px;margin:0;line-height:40px">filler text
  <a id=wrap href="#">sign in or set up</a></p>
<h2 id=twin style="position:absolute;left:10px;top:420px;margin:0;font:16px sans-serif;color:#00e;text-decoration:underline">same look</h2>
<a id=twinlink href="#" style="position:absolute;left:10px;top:460px;font:16px sans-serif">same look</a>
<div id=row style="position:absolute;left:600px;top:500px;width:190px;height:40px;cursor:pointer">
  <span id=odds style="position:absolute;left:100px;top:5px;width:60px;height:30px">2.30</span></div>
<div id=delegate style="position:absolute;left:0;top:0;width:800px;height:600px;pointer-events:none"></div>
<script>document.getElementById('odds').addEventListener('click', () => {});
  document.getElementById('delegate').addEventListener('click', () => {})</script>
<a href="#" style="display:contents"><span style="position:absolute;left:200px;top:540px;width:40px;height:30px;display:block"></span></a>
<c4d-cta href="#" style="position:absolute;left:250px;top:540px;width:40px;height:30px;display:block"></c4d-cta>
<canvas width=100 height=50 style="position:absolute;left:300px;top:500px"></canvas>
<canvas width=100 height=50 style="position:absolute;left:420px;top:500px"></canvas>
<div style="position:absolute;left:410px;top:490px;width:120px;height:70px;background:#fff"></div>
<iframe style="position:absolute;left:500px;top:400px;width:200px;height:100px;border:0"
  srcdoc="<body style='margin:0'><button style='margin:10px;width:80px;height:30px'>in frame</button></body>"></iframe>
</body>"""


def selftest():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page(viewport={"width": 800, "height": 600})
        page.set_content(FIXTURE)
        page.wait_for_timeout(300)
        mark_listeners(page)
        every = extract(page)
        boxes = [b for b in every if kind(b[4]) == "target"]
        text = [b for b in every if kind(b[4]) == "text"]
        ignore = sorted((round(b[0]), round(b[1]), b[4]) for b in every if kind(b[4]) == "ignore")
        twin = page.evaluate("[...document.querySelectorAll('#twin, #twinlink')]"
                             ".map(e => { const r = document.createRange(); r.selectNodeContents(e);"
                             " const b = r.getBoundingClientRect(); return [b.left, b.top]; })")
        frags = page.evaluate("[...document.getElementById('wrap').getClientRects()]"
                              ".map(r => [r.left, r.top, r.width, r.height])")
        browser.close()
    # A link that wraps is boxed line by line, never by its bounding box:
    # that box's centre is blank space, which both hid the link from the
    # occlusion test (GOV.UK lost every two-line link) and misses a click.
    # Every line is a click that lands, so every line is a target.
    assert len(frags) == 2, frags
    lines = sorted([round(v) for v in f] for f in frags)
    wrapped = sorted([round(v) for v in b[:4]] for b in boxes if b[1] > 140 and b[1] < 250)
    assert wrapped == lines, f"wrapped link boxed {wrapped}, want each line {lines}"
    got = sorted((round(x), round(y)) for x, y, _w, _h, _t in boxes)
    # link, button, the card as ONE target, the pointer div; not the hidden,
    # covered or off-screen buttons, nor plain text. The shadow-DOM and
    # iframe buttons are where consent dialogs and web components live.
    # A focusable banner gives way to the buttons inside it.
    want = [(10, 10), (10, 50), (10, 100), (20, 310), (120, 310), (300, 10), (500, 300), (510, 410), (10, 460), (700, 505), (200, 540), (250, 540)]
    want = sorted(want + [tuple(line[:2]) for line in lines])
    assert got == want, f"boxed {got}, want {want}"
    # Text is boxed as text, never where a target is: a heading that looks
    # exactly like the link below it is the lesson the model lacked (§13.7).
    # The wrapped link's line keeps "filler text" as text beside it.
    heading, link = [tuple(round(v) for v in t) for t in twin]
    tags = {(round(x), round(y)): t for x, y, _w, _h, t in text}
    assert tags.get(heading) == "text:h2", f"heading not boxed as text: {sorted(tags)}"
    assert link in got and link not in tags, (link, sorted(tags))
    assert any(t == "text:p" and abs(y - min(line[1] for line in lines)) < 2 for (_x, y), t in tags.items()), sorted(tags.items())
    # A canvas is a hole in the labels; one drawn over is not on screen.
    assert ignore == [(300, 500, "ignore:canvas")], ignore
    tb = [b[:4] for b in boxes]
    for x, y, w, h, t in text:
        assert not any(x < bx + bw and bx < x + w and y < by + bh and by < y + h for bx, by, bw, bh in tb), (t, x, y)
    # A dialog over an invisible full-screen backdrop: the page under it is
    # an ignore region. Under a visibly dimmed one it is not, and a page
    # with no dialog has none.
    backdrop = ("<p>news</p><a href='#'>a link</a>"
                "<div style='position:fixed;inset:0;background:{}'>"
                "<div style='margin:200px auto;width:300px;background:#fff'><button>Accept</button></div></div>")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page(viewport={"width": 800, "height": 600})
        got = {}
        for name, html in (("clear", backdrop.format("transparent")), ("dim", backdrop.format("rgba(0,0,0,.5)")),
                           ("none", "<p>news</p><a href='#'>a link</a>")):
            page.set_content(html)
            page.wait_for_timeout(200)
            got[name] = [b[4] for b in extract(page) if kind(b[4]) == "ignore"]
        browser.close()
    assert got == {"clear": ["ignore:backdrop"], "dim": [], "none": []}, got

    # An input says what kind it is: a radio and a checkbox are both a
    # 13 px `input` otherwise, and PHASE 5 needs to count radios. A role
    # still wins, as on every other tag.
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page()
        page.set_content("<input type=radio><input type=checkbox><input><input type=checkbox role=switch>")
        page.wait_for_timeout(200)
        tags = sorted(b[4] for b in extract(page))
        browser.close()
    assert tags == ["input:checkbox", "input:radio", "input:switch", "input:text"], tags

    # A bot wall drawn inside an iframe is still a bot wall.
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page()
        page.set_content("<p>Etsy</p><iframe srcdoc='<p>Access is temporarily restricted</p>'></iframe>")
        page.wait_for_timeout(300)
        walled = is_bot_wall(page)
        page.set_content("<p>Etsy</p><iframe srcdoc='<p>Handmade gifts</p>'></iframe>")
        page.wait_for_timeout(300)
        clean = is_bot_wall(page)
        browser.close()
    assert walled and not clean, (walled, clean)

    # A frame removed between listing and reading (ads, consent scripts do
    # this) is gone from the screen: its boxes are skipped, the page kept.
    from playwright.sync_api import Error

    class Gone:
        def frame_element(self):
            raise Error("Frame.frame_element: Frame was detached")

    class Page:
        viewport_size = {"width": 800, "height": 600}
        frames = [None, Gone()]

        def evaluate(self, _js):
            return [[1, 2, 30, 40, "button"]]

    assert extract(Page()) == [[1, 2, 30, 40, "button"]]

    # A page stuck in a script loop never answers evaluate, which has no
    # timeout of its own: the web3 run sat 100 min on one. The deadline
    # breaks it off, and the browser serves the next page.
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        page.set_content("<p>x</p><script>setTimeout(() => { for (;;) {} }, 100)</script>")
        page.wait_for_timeout(400)
        t = time.monotonic()
        try:
            with deadline(2):
                extract(page)
            raise AssertionError("a hung page was extracted")
        except Deadline:
            pass
        assert time.monotonic() - t < 5, time.monotonic() - t
        ctx.close()
        page = browser.new_page()
        page.set_content(FIXTURE)
        assert extract(page), "the browser is unusable after a deadline"
        browser.close()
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
