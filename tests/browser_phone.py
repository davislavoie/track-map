#!/usr/bin/env python3
"""Phone layout check in a real browser (390x844, touch): the one sheet with its tab row (collapsed, quarter, full) after taps, slow drags
and flicks; map buttons that never move and that the raised sheet covers; the tab row that never moves; no page errors; the public map
without Activities. Not run by pytest (needs a browser and a running map).
  build/venv/bin/python tests/browser_phone.py [--url http://100.107.153.41:8096/] [--dark]"""
import argparse, sys, time
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

a = argparse.ArgumentParser(); a.add_argument("--url", default="http://100.107.153.41:8096/"); a.add_argument("--dark", action="store_true"); a.add_argument("-v", action="store_true")
a = a.parse_args()
assert urlparse(a.url).hostname in ("localhost", "127.0.0.1", "100.107.153.41"), "own pages only"
fails, errors = [], []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok: fails.append(what)

BUTTONS = """() => ['layers-btn','locate','terrain','compass'].map(id => { const r = document.getElementById(id)?.getBoundingClientRect();
  return r ? [id, Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)] : [id]; })
  .concat([[ 'canvas', ...(() => { const r = document.querySelector('#map canvas').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })() ]])"""
DETENT = "() => ['down','peek','full'].findIndex(x => document.getElementById('panel').classList.contains('sheet-' + x))"
HEIGHT = "() => Math.round(document.getElementById('sheet-wrap').getBoundingClientRect().bottom - document.getElementById('panel').getBoundingClientRect().top)"
TABROW = "() => { const r = document.getElementById('tabbar').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }"
# the sheet is above the map buttons: at full, what is under the middle of each button belongs to the sheet
COVERED = """() => ['layers-btn','locate','terrain','compass'].every(id => { const r = document.getElementById(id).getBoundingClientRect();
  return document.getElementById('sheet-wrap').contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); })"""

def run(p, public=False):
    b = p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    c = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                      color_scheme="dark" if a.dark else "light")
    c.add_init_script("localStorage.clear()")   # first launch: Ski at a quarter
    g = c.new_page()
    g.on("pageerror", lambda e: errors.append(str(e)[:300]))
    if public:   # the public page is the same file with data-public on <html> (app/mode.py); set it before app.js runs
        c.add_init_script("""(() => { const set = () => { if (!document.documentElement) return false; document.documentElement.dataset.public = ''; return true; };
          if (!set()) new MutationObserver((m, o) => { if (set()) o.disconnect(); }).observe(document, { childList: true }); })()""")
    g.goto(a.url); g.wait_for_function("document.querySelectorAll('#tabbar button').length >= 4", timeout=30000); g.wait_for_timeout(2500)
    cdp = c.new_cdp_session(g)
    # touch events carry made-up timestamps, so a flick's speed is exact however slowly the browser takes them in
    def touch(kind, x, y, t):
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "timestamp": t, "touchPoints": [] if kind == "touchEnd" else [{"x": x, "y": y}]})
    def drag(y0, y1, ms, steps=12, x=195, rest=0):
        t0 = time.time(); touch("touchStart", x, y0, t0)
        for i in range(1, steps + 1): touch("touchMove", x, y0 + (y1 - y0) * i / steps, t0 + ms * i / steps / 1000)
        touch("touchEnd", x, y1, t0 + (ms + rest + 8) / 1000); g.wait_for_timeout(1400)
        if "-v" in sys.argv: print("   drag", y0, "->", y1, g.evaluate(f"() => [document.elementFromPoint({x},{y0})?.id || document.elementFromPoint({x},{y0})?.className, ({DETENT})(), ({HEIGHT})()]"))
    labels = g.eval_on_selector_all("#tabbar button", "bs => bs.map(b => b.textContent.trim())")
    return b, g, drag, labels

with sync_playwright() as p:
    b, g, drag, labels = run(p)
    print("tabs:", labels)
    check(labels == ["Ski", "Weather", "Resorts", "Routes", "Activities"], "private tabs: Ski Weather Resorts Routes Activities")
    check(g.evaluate(DETENT) == 1 and g.inner_text("#sheet-title") == "Ski", "first launch: Ski at a quarter")
    base, row = g.evaluate(BUTTONS), g.evaluate(TABROW)
    def same(what):
        check(g.evaluate(BUTTONS) == base, f"map buttons and map unchanged ({what})")
        check(g.evaluate(TABROW) == row, f"tab row in the same place ({what})")
    ds = [float(x) for x in g.get_attribute("#panel", "data-detents").split()]
    print("   detents:", ds)
    check(len(ds) == 3, "three detents")
    top = lambda: g.evaluate("() => document.getElementById('panel').getBoundingClientRect().top")
    check(abs((844 - top()) - 844 * .25) < 30 or ds[1] == ds[0] + 120, f"quarter: the sheet's top near 75% of the screen ({round(top())})")

    # taps: another tab keeps the size; the open tab collapses; a tab tapped while collapsed opens a quarter
    for name in ["Resorts", "Routes", "Activities", "Ski"]:
        g.tap(f"#tabbar button:has-text('{name}')"); g.wait_for_timeout(900)
        check(g.inner_text("#sheet-title") == name and g.get_attribute(f"#tabbar button:has-text('{name}')", "aria-selected") == "true" and g.evaluate(DETENT) == 1, f"tab {name} shows, still a quarter")
    same("after tab taps")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 0, "tap on the open tab collapses")
    check(g.evaluate(HEIGHT) == round(ds[0]), "collapsed: grabber and tabs only"); same("collapsed")
    g.tap("#tabbar button:has-text('Resorts')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 1 and g.inner_text("#sheet-title") == "Resorts", "tab tap while collapsed: a quarter with that tab")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900)

    head = lambda: g.evaluate("() => document.getElementById('sheet-head').getBoundingClientRect().top + 20")
    grab = lambda: g.evaluate("() => document.getElementById('handle').getBoundingClientRect().top + 8")
    tabs_y = lambda: g.evaluate("() => document.getElementById('tabbar').getBoundingClientRect().top + 30")
    near = lambda h: min(range(3), key=lambda i: abs(ds[i] - h))
    y = head(); drag(y, y + 0.3 * (ds[1] - ds[0]), 900, 30, rest=120); check(g.evaluate(DETENT) == 1, "slow short drag down: back to a quarter")
    y = head(); drag(y, y - 0.6 * (ds[2] - ds[1]), 900, 30, rest=120); check(g.evaluate(DETENT) == 2, "slow long drag up: full")
    check(g.evaluate(COVERED), "full: the sheet covers the map buttons"); same("full")
    y = head(); drag(y, y + 40, 60, 5); check(g.evaluate(DETENT) == 1, "flick down from full: a quarter")
    same("quarter")
    y = head(); drag(y, y - 40, 60, 5); check(g.evaluate(DETENT) == 2, "flick up from a quarter: full")
    y = head(); drag(y, y + 40, 60, 5); y = head(); drag(y, y + 40, 50, 5); check(g.evaluate(DETENT) == 0, "two flicks down from full: collapsed")
    y = grab(); drag(y, y - 40, 60, 5); check(g.evaluate(DETENT) == 1, "flick up on the grabber from collapsed: a quarter")
    y = head(); drag(y, y + 40, 50, 5)
    y = tabs_y(); drag(y, y - 160, 40, 6); check(g.evaluate(DETENT) == 2, "very fast flick up on the tab row from collapsed: full")
    y = head(); drag(y, y + 0.7 * (ds[2] - ds[1]), 1200, 40, rest=150); check(g.evaluate(DETENT) == near(ds[2] - 0.7 * (ds[2] - ds[1])), "slow drag down from full: nearest")
    g.tap("#tabbar button:has-text('Ski')") if g.evaluate(DETENT) else None; g.wait_for_timeout(900)
    y = tabs_y(); drag(y, y - 60, 80, 6); check(g.evaluate(DETENT) == 1, "swipe up on the tab row lifts the sheet")
    y = head(); drag(y, y - 1.6 * (ds[2] - ds[1]), 160, 10); check(g.evaluate(DETENT) == 2 and g.evaluate(HEIGHT) == round(ds[2]), "pull past full rubber-bands back")
    g.tap("#handle"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 1, "grabber tap at full: a quarter")
    g.tap("#handle"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 2, "grabber tap at a quarter: full")
    same("after all drags")

    # Weather: a layer comes on, its time bar heads the Weather page and fits the quarter sheet
    g.tap("#tabbar button:has-text('Weather')"); g.wait_for_timeout(300); g.tap("#handle"); g.wait_for_timeout(2500)
    check(g.evaluate(DETENT) == 1, "Weather at a quarter")
    check(g.evaluate("() => !!document.querySelector('[data-wx][aria-pressed=true]')"), "Weather: a weather layer is on")
    check(g.evaluate("""() => { const d = document.querySelector('#sheet-dock .wx-dock'), t = document.getElementById('tabbar'); if (!d) return false;
      const r = d.getBoundingClientRect(); return r.height > 40 && r.top >= document.getElementById('panel').getBoundingClientRect().top && r.bottom <= t.getBoundingClientRect().top + 1; }"""), "Weather: the time bar shows whole above the tabs at a quarter")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(600)
    check(g.evaluate("() => { const d = document.querySelector('#sheet-dock .wx-dock'); return !d || !d.offsetHeight; }"), "Ski: no weather bar")
    same("weather layer on")
    g.tap("#layers-btn"); g.wait_for_timeout(600); check(g.is_visible("#settings"), "Layers pop-up opens")
    g.tap("#layers-btn"); g.wait_for_timeout(400); check(not g.is_visible("#settings"), "Layers button closes it")
    g.tap("#sheet-search"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 2 and g.is_visible("#search"), "search: full with the box")
    g.tap("#search-cancel"); g.wait_for_timeout(900); check(g.inner_text("#sheet-title") == "Ski" and g.evaluate(DETENT) == 1, "search cancel: back to Ski at a quarter")
    same("after search")
    b.close()

    b, g, drag, labels = run(p, public=True)
    print("public tabs:", labels)
    check("Activities" not in labels and labels == ["Ski", "Weather", "Resorts", "Routes"], "public tabs: no Activities")
    b.close()

check(not errors, "no page errors" + (": " + " | ".join(errors) if errors else ""))
print(f"\n{len(fails)} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
