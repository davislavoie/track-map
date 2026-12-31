#!/usr/bin/env python3
"""Phone layout check in a real browser (390x844, touch): tab pill, sheet detents after slow drags and flicks, map buttons that never
move, no page errors, and the public map without Activities. Not run by pytest (needs a browser and a running map).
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
DETENT = "() => ['down','peek','half','full'].findIndex(x => document.getElementById('panel').classList.contains('sheet-' + x))"
HEIGHT = "() => Math.round(innerHeight - document.getElementById('panel').getBoundingClientRect().top)"

def run(p, public=False):
    b = p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    c = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                      color_scheme="dark" if a.dark else "light")
    c.add_init_script("localStorage.clear()")   # first launch: Ski at small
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
    check(labels == ["Ski", "Weather", "Resorts", "Routes", "Activities"], "private pill: Ski Weather Resorts Routes Activities")
    check(g.evaluate(DETENT) == 1 and g.inner_text("#sheet-title") == "Ski", "first launch: Ski at small")
    base = g.evaluate(BUTTONS)
    same = lambda what: check(g.evaluate(BUTTONS) == base, f"map buttons and map unchanged ({what}) h={g.evaluate(HEIGHT)}")
    ds = g.evaluate("() => { const r = getComputedStyle(document.documentElement).getPropertyValue('--sheet-large'); return r; }")
    print("large:", ds, "height now", g.evaluate(HEIGHT))

    # tabs switch; a tap on another tab keeps the size, on the open tab collapses, again reopens
    for name in ["Resorts", "Routes", "Activities", "Ski"]:
        g.tap(f"#tabbar button:has-text('{name}')"); g.wait_for_timeout(900)
        check(g.inner_text("#sheet-title") == name and g.get_attribute(f"#tabbar button:has-text('{name}')", "aria-selected") == "true", f"tab {name} shows")
    same("after tab taps")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 0, "tap on the open tab collapses")
    same("collapsed")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 2, "tap again opens Ski at medium")
    same("medium")

    # drags on the header: slow ones land on the nearest detent, flicks go one detent their way, fast ones may go to the end
    def drags(note):
        ds = [float(x) for x in g.get_attribute("#panel", "data-detents").split()]
        print(f"   detents ({note}):", ds)
        head = lambda: g.evaluate("() => document.getElementById('sheet-head').getBoundingClientRect().top + 20")
        near = lambda h: min(range(4), key=lambda i: abs(ds[i] - h))
        g.tap("#handle"); g.wait_for_timeout(900)
        while g.evaluate(DETENT) != 2: g.tap("#handle"); g.wait_for_timeout(900)
        y = head(); drag(y, y + 0.3 * (ds[2] - ds[1]), 900, 30, rest=120); check(g.evaluate(DETENT) == 2, f"{note}: slow short drag down: back to medium")
        y = head(); drag(y, y - 0.7 * (ds[3] - ds[2]), 900, 30, rest=120); check(g.evaluate(DETENT) == 3, f"{note}: slow long drag up: large")
        y = head(); drag(y, y + 40, 60, 5); check(g.evaluate(DETENT) == 2, f"{note}: flick down from large: medium")
        y = head(); drag(y, y - 40, 60, 5); check(g.evaluate(DETENT) == 3, f"{note}: flick up from medium: large")
        same(f"{note}, large")
        y = head(); drag(y, y + 40, 60, 5); y = head(); drag(y, y + 40, 60, 5); check(g.evaluate(DETENT) == 1, f"{note}: two flicks down from large: small")
        same(f"{note}, small")
        y = head(); drag(y, y + 40, 50, 5); check(g.evaluate(DETENT) == 0, f"{note}: flick down from small: collapsed")
        same(f"{note}, collapsed")
        y = g.evaluate("() => document.getElementById('handle').getBoundingClientRect().top + 8"); drag(y, y - 130, 40, 5)
        check(g.evaluate(DETENT) == 3, f"{note}: very fast flick up from collapsed: large")
        y = head(); drag(y, y + 250, 1200, 40, rest=150); d = g.evaluate(DETENT)
        check(d == near(ds[3] - 250), f"{note}: slow drag down 250 px from large: nearest ({d})")
        y = head(); drag(y, y - 1.6 * (ds[3] - ds[2]) - 40, 160, 10); check(g.evaluate(DETENT) == 3 and g.evaluate(HEIGHT) == round(ds[3]), f"{note}: pull past large rubber-bands back")
    drags("no bar")
    # the pill: swipe up from it drags the sheet
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900)
    if g.evaluate(DETENT) != 0: g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900)
    yp = g.evaluate("() => document.getElementById('tabbar').getBoundingClientRect().top + 30"); drag(yp, yp - 120, 80, 6)
    check(g.evaluate(DETENT) >= 1, "swipe up on the pill lifts the sheet")
    # grabber tap: next larger
    d0 = g.evaluate(DETENT); g.tap("#handle"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == min(d0 + 1, 3) if d0 < 3 else 2, "grabber tap: next size")
    same("after all drags")
    g.tap("#tabbar button:has-text('Weather')"); g.wait_for_timeout(2500); drags("weather bar up"); same("weather bar, after drags")

    # Weather (open since the drags): a layer came on, its time bar is in the sheet
    check(g.evaluate("() => !document.getElementById('sheet-dock').hidden && !!document.querySelector('#sheet-dock .wx-dock')"), "Weather: time bar in the sheet")
    check(g.evaluate("() => !!document.querySelector('[data-wx][aria-pressed=true]')"), "Weather: a weather layer is on")
    same("weather dock up")
    # Layers pop-up
    g.tap("#layers-btn"); g.wait_for_timeout(600); check(g.is_visible("#settings"), "Layers pop-up opens")
    same("pop-up open")
    g.tap("#layers-btn"); g.wait_for_timeout(400); check(not g.is_visible("#settings"), "Layers button closes it")
    # search
    g.tap("#sheet-search"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 3 and g.is_visible("#search"), "search: large with the box")
    g.tap("#search-cancel"); g.wait_for_timeout(900); check(g.inner_text("#sheet-title") == "Weather", "search cancel: back to Weather")
    same("after search")
    b.close()

    b, g, drag, labels = run(p, public=True)
    print("public tabs:", labels)
    check("Activities" not in labels and labels[:4] == ["Ski", "Weather", "Resorts", "Routes"], "public pill: no Activities")
    b.close()

check(not errors, "no page errors" + (": " + " | ".join(errors) if errors else ""))
print(f"\n{len(fails)} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
