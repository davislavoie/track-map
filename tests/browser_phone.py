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
    # a fake iOS keyboard: visualViewport reports 336 px less once the search field has focus, and the page gets scrolled the way iOS
    # scrolls a fixed field into view (offsetTop follows the page scroll, as on iOS)
    c.add_init_script("""(() => { const fake = new EventTarget(); let kb = 0;
      Object.defineProperties(fake, { height: { get: () => innerHeight - kb }, width: { get: () => innerWidth }, offsetTop: { get: () => scrollY },
        offsetLeft: { get: () => 0 }, pageTop: { get: () => scrollY }, scale: { get: () => 1 } });
      Object.defineProperty(window, 'visualViewport', { value: fake, configurable: true });
      window.__kb = h => { kb = h; fake.dispatchEvent(new Event('resize')); };
      addEventListener('scroll', () => fake.dispatchEvent(new Event('scroll')));
      // like iOS: the page is scrolled only when the field would end up under the keyboard; the keyboard then rises over ~300 ms
      window.__iosScrolled = 0;
      document.addEventListener('focusin', e => { if (!e.target.matches('input')) return; clearTimeout(window.__hide); if (window.__kbUp) return; window.__kbUp = 1; const r = e.target.getBoundingClientRect(), K = 291;   // iPhone, Safari 26 (Davis's debug log: vv 635 -> 344)
        if (r.bottom > innerHeight - K) { document.documentElement.style.minHeight = '200vh'; window.__iosScrolled = Math.round(r.bottom - (innerHeight - K) + 12); scrollTo(0, __iosScrolled); }
        let i = 0; const up = () => { __kb(Math.round(K * Math.min(1, ++i / 10))); if (i < 10) setTimeout(up, 30); }; setTimeout(up, 60); });
      document.addEventListener('focusout', e => { if (e.target.matches('input')) window.__hide = setTimeout(() => { window.__kbUp = 0; __kb(0); document.documentElement.style.minHeight = ''; }, 400); });   // iOS: focus moving to another field keeps the keyboard   // iOS: the keyboard leaves a moment later
    })()""")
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
    return b, g, drag, labels, touch

FIELD = "() => { const r = document.getElementById('search').getBoundingClientRect(); return [Math.round(r.top), Math.round(r.bottom)]; }"
def run_search(g, drag, base, touch):
    """The search field, with the fake keyboard: full sheet fitted above the keyboard, field in view, results between, nothing jumps."""
    before = g.text_content("#sheet-title"), g.evaluate(DETENT)
    # record the field's top every frame from the tap on
    g.evaluate("""() => { window.__tops = []; const t0 = performance.now(); const f = () => { const r = document.getElementById('search').getBoundingClientRect();
      const w = document.getElementById('sheet-wrap').getBoundingClientRect();
      __tops.push([Math.round(performance.now() - t0), Math.round(r.top), scrollY, Math.round(visualViewport.offsetTop + visualViewport.height - w.bottom), document.body.classList.contains('searching')]); if (performance.now() - t0 < 1400) requestAnimationFrame(f); }; requestAnimationFrame(f); }""")
    g.tap("#search-btn"); g.wait_for_timeout(1500)
    trace = g.evaluate("__tops"); tops = [t[1] for t in trace if t[4]]   # the field shows once search is open (the map's button opens it)
    if "-v" in sys.argv: print("   trace:", trace[::3])
    vv = g.evaluate("() => [visualViewport.height, visualViewport.offsetTop, scrollY]")
    print("   viewport/offset/scroll:", vv)
    check(min(tops) >= 0, f"search: the field never leaves the screen (lowest top {min(tops)})")
    check(all(b <= a + 1 for a, b in zip(tops, tops[1:])), "search: the field only moves up, no jumps back")
    check(vv[0] == 844 - 291, "fake keyboard is up")
    check(vv[2] == 0 and g.evaluate("__iosScrolled") == 0, f"iOS had no reason to scroll the page (field already at the top when focused; scrolled {g.evaluate('__iosScrolled')})")
    gaps = [t[3] for t in trace if t[4]]
    check(gaps and max(gaps) <= 1, f"search: no map shows between sheet and keyboard on any frame (gaps {sorted(set(gaps))}; negative = tucked under the keyboard)")
    moves = sum(1 for a, b in zip(tops, tops[1:]) if a != b)
    st = [b - a for a, b in zip(tops, tops[1:])]
    check(sum(d for d in st if d > 0) <= 14 and len(set(tops)) >= 6 and max(abs(d) for d in st) < 160, f"search: the field glides up in one direction ({len(set(tops))} positions)")
    check(g.evaluate(DETENT) == 2 and g.evaluate("() => document.body.classList.contains('searching')"), "search: the sheet is full")
    check(not g.is_visible("#tabbar") and g.is_visible("#search-cancel"), "search: tab row hidden, Cancel shown")
    f = g.evaluate(FIELD); check(0 <= f[0] and f[1] <= vv[0], f"search: the field is in view above the keyboard {f}")
    check(len(set(tops[-10:] + [f[0]])) == 1, "search: the field holds still once the keyboard is up")
    wb = g.evaluate("() => document.getElementById('sheet-wrap').getBoundingClientRect().bottom")
    check(g.evaluate("() => [10, 30, 56].every(d => document.getElementById('sheet-wrap').contains(document.elementFromPoint(innerWidth / 2, visualViewport.height + d)))"),
          "search: the band under the visual viewport (Safari 26's address pill, then the keyboard) shows sheet, not map")
    wb = vv[0]   # results must sit above the keyboard
    check(g.is_visible("#search-hint"), "search: an empty field shows a hint")
    g.type("#search", "camels hump", delay=40); g.wait_for_timeout(3000)
    r = g.evaluate("() => { const b = document.querySelector('#places:not([hidden]) .place'); return b ? b.getBoundingClientRect().bottom : null; }")
    check(r is not None and r <= wb, f"search: results show between the field and the keyboard ({r})")
    check(g.evaluate(BUTTONS) == base, "map buttons and map unchanged (searching)")
    # a real finger: touch, wobble 5 px, lift. One tap must open the result (a wobble used to hide the keyboard and lose the tap)
    pr = g.evaluate("() => { const r = document.querySelector('#places .place').getBoundingClientRect(); return [r.x + 40, r.y + r.height / 2]; }")
    t0 = time.time(); touch("touchStart", pr[0], pr[1], t0); touch("touchMove", pr[0] + 2, pr[1] + 5, t0 + .04); touch("touchEnd", pr[0] + 2, pr[1] + 5, t0 + .09)
    g.wait_for_timeout(1500)
    check(not g.evaluate("() => document.body.classList.contains('searching')") and g.input_value("#search").lower().startswith("camel") and g.is_visible("#tabbar"),
          "tapping a result closes search, keeps its name, tabs back")
    g.wait_for_timeout(1200)
    check(not g.evaluate("() => [...document.querySelectorAll('.maplibregl-popup')].some(p => p.offsetHeight)"), "after a result: no card open to eat the next tap")
    if g.is_visible(".place-pin"):
        xr = g.evaluate("() => { const r = document.querySelector('.pin-x').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }")
        t0 = time.time(); touch("touchStart", xr[0], xr[1], t0); touch("touchEnd", xr[0], xr[1], t0 + .08); g.wait_for_timeout(600)
        check(not g.is_visible(".place-pin"), "one finger tap on the pin's × removes it")
    else: check(False, "a result drops a pin")
    check(g.evaluate("() => scrollY") == 0 and g.evaluate("() => visualViewport.height") == 844, "keyboard away, no page scroll")
    g.keyboard.press("Escape"); g.evaluate("() => document.querySelectorAll('.maplibregl-popup-close-button').forEach(b => b.click())"); g.wait_for_timeout(400)
    g.evaluate("() => { const i = document.getElementById('search'); i.value = ''; i.dispatchEvent(new Event('input')); }"); g.wait_for_timeout(600)
    # Cancel: back to the tab and size from before
    g.tap("#tabbar button:has-text('Ski')") if g.text_content("#sheet-title") != "Ski" else None; g.wait_for_timeout(600)
    before = g.text_content("#sheet-title"), g.evaluate(DETENT)
    g.tap("#search-btn"); g.wait_for_timeout(1200); g.tap("#search-cancel"); g.wait_for_timeout(1200)
    check((g.text_content("#sheet-title"), g.evaluate(DETENT)) == before and g.is_visible("#tabbar"), f"Cancel: back to {before}")
    # swipe down on the field area: search ends the same way
    g.tap("#search-btn"); g.wait_for_timeout(1200)
    y = g.evaluate("() => document.getElementById('handle').getBoundingClientRect().top + 8"); drag(y, y + 90, 60, 6); g.wait_for_timeout(800)
    check((g.text_content("#sheet-title"), g.evaluate(DETENT)) == before and not g.evaluate("() => document.body.classList.contains('searching')"), "swipe down: search ends, back as before")

with sync_playwright() as p:
    b, g, drag, labels, touch = run(p)
    print("tabs:", labels)
    check(labels == ["Ski", "Weather", "Resorts", "Routes", "Sun & Moon", "Activities"], "private tabs: Ski Weather Resorts Routes Sun & Moon Activities")
    check(g.evaluate("""() => [...document.querySelectorAll('#tabbar button')].every(b => { const s = b.querySelector('span'); return s.scrollWidth <= s.clientWidth + .5
      && parseFloat(getComputedStyle(s).fontSize) >= 10.5 && b.getBoundingClientRect().width >= 44 && b.getBoundingClientRect().height >= 44; })"""), "six tabs fit: labels whole, >= 10.5 px, tap targets >= 44")
    check(g.evaluate(DETENT) == 1 and g.text_content("#sheet-title") == "Ski", "first launch: Ski at the middle size")
    base, row = g.evaluate(BUTTONS), g.evaluate(TABROW)
    def same(what):
        check(g.evaluate(BUTTONS) == base, f"map buttons and map unchanged ({what})")
        check(g.evaluate(TABROW) == row, f"tab row in the same place ({what})")
    ds = [float(x) for x in g.get_attribute("#panel", "data-detents").split()]
    print("   detents:", ds)
    check(len(ds) == 3, "three detents")
    top = lambda: g.evaluate("() => document.getElementById('panel').getBoundingClientRect().top")
    check(abs(top() - 844 * 0.6) < 30, f"middle: the sheet shows 40% of the screen (its top at {round(top())})")

    # taps: another tab keeps the size; the open tab collapses; a tab tapped while collapsed opens a quarter
    for name in ["Resorts", "Routes", "Activities", "Ski"]:
        g.tap(f"#tabbar button:has-text('{name}')"); g.wait_for_timeout(900)
        check(g.text_content("#sheet-title") == name and g.get_attribute(f"#tabbar button:has-text('{name}')", "aria-selected") == "true" and g.evaluate(DETENT) == 1, f"tab {name} shows, still the middle size")
    same("after tab taps")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 0, "tap on the open tab collapses")
    check(g.evaluate(HEIGHT) == round(ds[0]), "collapsed: grabber and tabs only"); same("collapsed")
    check(g.is_visible("#search-btn") and not g.is_visible("#search"), "collapsed: no search field in the sheet; the search button is on the map")
    g.tap("#tabbar button:has-text('Resorts')"); g.wait_for_timeout(900); check(g.evaluate(DETENT) == 1 and g.text_content("#sheet-title") == "Resorts", "tab tap while collapsed: a quarter with that tab")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(900)

    head = lambda: g.evaluate("() => document.getElementById('handle').getBoundingClientRect().top + 10")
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

    # Weather: cycling through the tabs draws nothing; the layer choices show until one is tapped (Davis, 1 Jan)
    g.tap("#handle"); g.wait_for_timeout(900)   # back to the middle
    pic = "() => ['snow-radar','snow-fall','snow-wind','snow-temp','snow-depth'].filter(id => document.querySelector(`[data-pick=${id}][aria-pressed=true]`) || 0).length + (window.tm.getLayer('snow-img') ? 10 : 0)"
    for name in ["Ski", "Weather", "Resorts"]:
        g.tap(f"#tabbar button:has-text('{name}')"); g.wait_for_timeout(1200)
        if name == "Weather":
            check(g.is_visible(".wx-start [data-pick=snow-radar]") and g.is_visible(".wx-hint"), "Weather with nothing on: the layer choices and a hint")
    check(g.evaluate(DETENT) == 1 and not g.evaluate("() => !!window.tm.getLayer('snow-img')"), "Ski -> Weather -> Resorts with nothing picked: no weather on the map")
    g.tap("#tabbar button:has-text('Weather')"); g.wait_for_timeout(900)
    g.tap(".wx-start [data-pick=snow-radar]"); g.wait_for_timeout(3500)
    check(g.evaluate("() => !!document.querySelector('#sheet-dock .wx-dock') && document.querySelector('#sheet-dock .wx-layers [aria-pressed=true]')?.textContent === 'Radar'"), "tapping Radar turns it on, its bar heads the page")
    check(g.evaluate("() => document.querySelector('.wx-wins [aria-pressed=true]')?.dataset.win") == "next6", "radar opens on Next 6 h")
    win = g.evaluate("""() => { const big = document.querySelector('.wx-big').textContent, tag = document.querySelector('.wx-tag').textContent,
      labels = [...document.querySelectorAll('.wx-ticks b')].map(b => b.textContent); return [big, tag, labels]; }""")
    print("   radar:", win)
    check(win[1].startswith("NOW") and len(win[2]) >= 6, f"radar: NOW and hour ticks ({win[1]}, {win[2]})")
    check(g.evaluate("""() => { const f = [...document.querySelectorAll('.wx-ticks span')]; return f.length > 0; }"""), "radar: slider ticks drawn")
    # everything the Weather page needs at the middle size is whole above the tab row
    # no element straddles the top of the tab row (whole above it, or wholly hidden behind it)
    CUT = """sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top;
      return [...document.querySelectorAll(sel)].filter(e => e.offsetHeight && e.getClientRects().length).every(e => { const r = e.getBoundingClientRect(); return r.bottom <= t + 1 || r.top >= t - 1; }); }"""
    VIS = """sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top, p = document.getElementById('panel').getBoundingClientRect().top;
      return [...document.querySelectorAll(sel)].filter(e => e.offsetHeight).every(e => { const r = e.getBoundingClientRect(); return r.top >= p - 1 && r.bottom <= t + 1; }) && !!document.querySelector(sel)?.offsetHeight; }"""
    check(g.evaluate("() => { const l = document.querySelector('#sheet-dock .wx-layers'), w = document.querySelector('#sheet-dock .wx-wins'); return l.getBoundingClientRect().bottom <= w.getBoundingClientRect().top; }"), "Weather: the layers row sits above the time-window row")
    check(g.evaluate(CUT, "#sheet-dock .wx-dock *"), "Radar at the middle size: nothing cut by the tab row")
    for sel, what in [("#sheet-dock .wx-layers", "layer chips"), ("#sheet-dock .wx-wins", "window chips"), (".wx-now-row", "play + time"), (".wx-track", "slider"), (".wx-scale .wx-lg", "legend")]:
        check(g.evaluate(VIS, sel), f"Weather at the middle size: the {what} show whole above the tabs")
    g.tap(".wx-wins [data-win=next72]"); g.wait_for_timeout(2500)
    # while it plays, the chips and slider stay the same elements (a rebuilt chip under the finger loses the tap on iOS)
    g.evaluate("() => { window.__chip = document.querySelector('#sheet-dock .wx-wins [data-win=past24]'); window.__lay = document.querySelector('#sheet-dock .wx-layers button'); }")
    if g.evaluate("() => document.querySelector('.wx-play').getAttribute('aria-label')") == "Play": g.tap("#sheet-dock .wx-play")
    g.wait_for_timeout(1500)
    check(g.evaluate("() => document.querySelector('.wx-play').getAttribute('aria-label') === 'Pause' && __chip.isConnected && __lay.isConnected"), "playing: the chips are not rebuilt under the finger")
    g.tap("#sheet-dock .wx-play"); g.wait_for_timeout(300)
    labels = g.evaluate("() => [...document.querySelectorAll('.wx-ticks b')].map(b => b.textContent)")
    check(g.evaluate("() => document.querySelector('.wx-wins [aria-pressed=true]')?.dataset.win") == "next72" and len(labels) >= 2, f"Next 72 h: day ticks ({labels})")
    check(g.evaluate("() => document.querySelectorAll('#sheet-dock .wx-layers [data-pick]').length") == 6, "the layers row has all six")
    g.tap("#sheet-dock .wx-layers [data-pick=snow-fall]"); g.wait_for_timeout(3000)
    check(g.evaluate("() => document.querySelector('#sheet-dock .wx-layers [aria-pressed=true]')?.textContent") == "Snowfall" and g.evaluate("() => document.querySelector('.wx-wins [aria-pressed=true]')?.dataset.win") == "next72", "Snowfall: opens on Next 72 h")
    check(g.evaluate(CUT, "#sheet-dock .wx-dock *"), "Snowfall at the middle size: nothing cut by the tab row")
    for sel, what in [("#sheet-dock .wx-wins", "window chips"), (".wx-now-row", "time"), (".wx-track", "slider"), (".wx-scale .wx-lg", "legend")]:
        check(g.evaluate(VIS, sel), f"Snowfall at the middle size: the {what} show whole above the tabs")
    g.tap("#tabbar button:has-text('Ski')"); g.wait_for_timeout(600)
    check(g.evaluate("() => { const d = document.querySelector('#sheet-dock .wx-dock'); return !d || !d.offsetHeight; }") and g.evaluate("() => !!window.tm.getLayer('snow-img')"), "Ski: no weather bar, the picked layer stays on the map")
    g.tap("#tabbar button:has-text('Weather')"); g.wait_for_timeout(900)
    check(g.evaluate("() => document.querySelector('#sheet-dock .wx-layers [aria-pressed=true]')?.textContent") == "Snowfall" and g.evaluate("() => document.querySelector('.wx-start').hidden"), "back on Weather: the layer as left")
    # each tab's first useful content is whole above the tab row at the middle size
    for tab_id, sel, what in [("ski", ".spot", "first ski pick"), ("ski", ".spots-modes", "ski modes"), ("resorts", ".rs-item", "first resort row"), ("plan", ".rt-acts", "Create route"),
                              ("activities", "#list li", "first activity")]:
        g.tap(f"#tabbar [data-tab={tab_id}]"); g.wait_for_timeout(2500)
        if g.evaluate(DETENT) != 1: g.tap(f"#tabbar [data-tab={tab_id}]"); g.wait_for_timeout(900)
        check(g.evaluate("""sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top, p = document.getElementById('panel').getBoundingClientRect().top,
          e = [...document.querySelectorAll(sel)].find(x => x.offsetHeight); if (!e) return false; const r = e.getBoundingClientRect(); return r.top >= p && r.bottom <= t + 1; }""", sel), f"{tab_id} at the middle size: the {what} shows whole")
    # full Weather: now / next 6 h, totals ahead, the hourly graph, the 10 days
    g.tap("#tabbar [data-tab=weather]"); g.wait_for_timeout(900)
    if g.evaluate(DETENT) != 1: g.tap("#tabbar [data-tab=weather]"); g.wait_for_timeout(900)
    g.tap("#handle"); g.wait_for_timeout(4000)
    check(g.evaluate(DETENT) == 2 and g.evaluate("() => !!document.querySelector('.wx-hours svg') && document.querySelectorAll('.wx-tiles > div').length >= 3 && /now/i.test(document.querySelector('.wx-fall')?.textContent || '')"),
          "full Weather: falling now, totals ahead and the hourly graph")
    g.tap("#handle"); g.wait_for_timeout(900)
    # Sun & Moon: its own tab; the graph and today's times whole at the middle size
    g.tap("#tabbar [data-tab=sky]"); g.wait_for_timeout(2500)
    check(g.evaluate(DETENT) == 1 and g.evaluate(VIS, "#sheet-dock .sky-dock canvas") and g.evaluate(VIS, "#sheet-dock .sky-row"), "Sun & Moon at the middle size: the day graph and its times whole")
    check(g.evaluate(CUT, "#sheet-dock .sky-dock *"), "Sun & Moon at the middle size: nothing cut by the tab row")
    same("weather layer on")
    g.tap("#layers-btn"); g.wait_for_timeout(600); check(g.is_visible("#settings"), "Layers pop-up opens")
    g.tap("#layers-btn"); g.wait_for_timeout(400); check(not g.is_visible("#settings"), "Layers button closes it")
    run_search(g, drag, base, touch)
    same("after search")
    b.close()

    b, g, drag, labels, touch = run(p, public=True)
    print("public tabs:", labels)
    check(labels == ["Ski", "Weather", "Resorts", "Routes", "Sun & Moon"], f"public tabs: Ski Weather Resorts Routes Sun & Moon ({labels})")
    b.close()

check(not errors, "no page errors" + (": " + " | ".join(errors) if errors else ""))
print(f"\n{len(fails)} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
