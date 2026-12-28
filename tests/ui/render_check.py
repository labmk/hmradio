#!/usr/bin/env python3
"""Render check for the HMRadio web UI, in Chromium AND WebKit.

    python3 tests/ui/render_check.py [--shots DIR] [--engine chromium|webkit]

Starts the mock API (tests/ui/mock_api.py, serving hmradiod/static at /), then for each engine,
at 390x844 and 1280x800, light and dark, walks every screen, saves a screenshot, and asserts:
no horizontal overflow, no console errors, the key controls are really on top at their centre
(document.elementFromPoint: getBoundingClientRect alone reports boxes that are never painted),
every touch target is at least 44 px with 8 px between neighbours, and the behaviour that matters (tapping a station POSTs its
play route, reorder, delete with confirmation, volume, the polling fallback, the service worker
keeping /api out of its cache). Exit status is non-zero on any failure.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mock_api import Mock  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

SHOTS = Path(os.environ.get("SHOTS", "/tmp/hmradio-shots"))
VIEWPORTS = [(390, 844), (1280, 800)]
SCHEMES = ["light", "dark"]

HIT_JS = """([sel, n]) => {
  // "button::Rescan music" picks by text, since querySelectorAll has no :has-text
  const [css, text] = sel.split('::');
  const all = [...document.querySelectorAll(css)].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (!text || e.textContent.includes(text)); });
  const el = all[n]; if (!el) return 'missing';
  el.scrollIntoView({block: 'center', inline: 'center'});
  const r = el.getBoundingClientRect();
  const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  if (top && (el === top || el.contains(top))) return 'ok';
  return 'covered by ' + (top ? top.tagName + '.' + top.className : 'nothing');
}"""

SMALL_JS = """() => [...document.querySelectorAll('main button, main a[href], main input, main select, main textarea, main summary, #tabs a')]
  .filter(e => !e.closest('p') && !(e.matches('input[type=checkbox][role=switch]')) && !e.closest('[hidden]'))
  .map(e => { const r = e.getBoundingClientRect(); return {t: e.tagName + '.' + e.className + ':' + (e.getAttribute('aria-label') || e.textContent || '').trim().slice(0, 24), w: Math.round(r.width), h: Math.round(r.height)}; })
  .filter(o => o.w > 0 && o.h > 0 && (o.h < 43.5 || o.w < 43.5))"""

# Every pair of tappable controls keeps 8 px between them: side by side on one row, or one
# above the other in the same column. Nested controls, segmented groups and rows of one divided
# list are skipped.
GAP_JS = """() => {
  const els = [...document.querySelectorAll('main button, main a[href], main select, main summary, #tabs a, header button')]
    .filter(e => !e.closest('[hidden]') && !e.closest('.seg'))
    .map(e => [e, e.getBoundingClientRect()]).filter(([, r]) => r.width > 0 && r.height > 0);
  const bad = [];
  const name = e => (e.getAttribute('aria-label') || e.textContent || e.tagName).trim().slice(0, 20);
  for (let i = 0; i < els.length; i++) for (let j = i + 1; j < els.length; j++) {
    const [a, ra] = els[i], [b, rb] = els[j];
    if (a.contains(b) || b.contains(a)) continue;
    const la = a.closest('ul.rows'), lb = b.closest('ul.rows');
    if (la && la === lb) continue;  // rows of one list, split by its dividers
    if (!!a.closest('#tabs') !== !!b.closest('#tabs')) continue;  // content scrolls past the fixed bar; HIT_JS covers that
    const vOver = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
    const hOver = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
    const gap = vOver > 0 ? -hOver : hOver > 0 ? -vOver : null;
    if (gap !== null && gap < 7.5) bad.push(`${name(a)} | ${name(b)}: ${Math.round(gap)}px`);
  }
  return bad;
}"""


# a child that is null reaches the page as the word "null" when it skips h() and setKids()
NULL_JS = """() => {
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), out = [];
  while (w.nextNode()) if (/^(null|undefined|NaN)$/.test(w.currentNode.data.trim())) out.push(w.currentNode.parentElement.className || w.currentNode.parentElement.tagName);
  return out;
}"""


class Report:
    def __init__(self, engine):
        self.engine, self.ok, self.fail = engine, 0, []

    def check(self, label, cond, detail=""):
        if cond:
            self.ok += 1
        else:
            self.fail.append(f"{label}{': ' + str(detail) if detail else ''}")


def run_engine(pw, engine, mock, base, shots):
    rep = Report(engine)
    browser = getattr(pw, engine).launch()
    shots.mkdir(parents=True, exist_ok=True)

    def new_page(vw, vh, scheme, ignore=()):
        ctx = browser.new_context(viewport={"width": vw, "height": vh}, color_scheme=scheme, service_workers="allow")
        page = ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" and not any(i in m.text for i in ignore) else None)
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        return ctx, page, errs

    def go(page, hash_, wait):
        page.evaluate("h => { location.hash = h }", hash_)
        page.wait_for_selector(wait, state="visible", timeout=8000)
        page.wait_for_timeout(250)

    def at(page, label, sel, n=0):
        r = page.evaluate(HIT_JS, [sel, n])
        rep.check(f"{label}: {sel} reachable", r == "ok", r)

    def screen(page, tag, label, full=False):
        page.wait_for_timeout(150)
        page.screenshot(path=str(shots / f"{engine}-{tag}.png"), full_page=full)
        sw, iw = page.evaluate("[document.scrollingElement.scrollWidth, innerWidth]")
        rep.check(f"{label}: no horizontal overflow", sw <= iw, f"scrollWidth {sw} > {iw}")
        nul = page.evaluate(NULL_JS)
        rep.check(f"{label}: no null or undefined printed", not nul, nul[:4])
        small = page.evaluate(SMALL_JS)
        rep.check(f"{label}: touch targets >= 44px", not small, small[:4])
        tight = page.evaluate(GAP_JS)
        rep.check(f"{label}: 8px between controls", not tight, tight[:4])

    # ------------------------------------------------------------------ every screen
    for vw, vh in VIEWPORTS:
        for scheme in SCHEMES:
            tag0 = f"{vw}-{scheme}"
            lab0 = f"{engine} {vw} {scheme}"
            mock.reset()
            ctx, page, errs = new_page(vw, vh, scheme)
            page.goto(base + "/#/now")
            page.wait_for_selector(".np-title", state="visible", timeout=8000)
            page.wait_for_function("document.querySelector('.np-title').textContent === 'Blue in Green'")
            page.wait_for_function("document.getElementById('version').textContent !== ''")

            # now playing
            lab = f"{lab0} now"
            for sel in ["button[aria-label='Previous']", "button[aria-label='Pause']", "button[aria-label='Next']", ".vol input[type=range]"]:
                at(page, lab, sel)
            for i in range(4):
                at(page, lab, "#tabs a", i)
            # the light is pointer-events:none by design (it reports, it is not a control), so it is
            # checked by state, not by hit test
            # signed in, the attention light carries the connection too; the plain light steps aside
            page.wait_for_function("!document.getElementById('attn').hidden")
            at(page, lab, "#attn")
            rep.check(f"{lab}: attention light is red with its count", page.get_attribute("#attn", "data-level") == "red"
                      and page.inner_text("#attn .attn-n") == "2" and page.locator("#netdot").is_hidden())
            ab = page.locator("#attn").bounding_box()
            rep.check(f"{lab}: attention light sits top right", ab["x"] + ab["width"] > page.viewport_size["width"] - 60 and ab["y"] < 60, ab)
            page.wait_for_function("document.querySelector('.art img') && document.querySelector('.art img').naturalWidth > 0")
            rep.check(f"{lab}: badge says Library", page.inner_text(".chip") == "Library")
            rep.check(f"{lab}: version in footer", page.inner_text("#version") == "0.1.0")
            rep.check(f"{lab}: duration shown", page.inner_text(".prog .num:last-child") == "5:37")
            screen(page, f"{tag0}-now", lab)

            # more like this: asked for only when opened, plays a track list or an unsaved station
            lab = f"{lab0} similar"
            rep.check(f"{lab}: nothing asked before it is opened", not mock.calls("GET", "/api/recommendations"))
            page.click("summary:has-text('More like this')")
            page.wait_for_selector(".similar li.row", timeout=5000)
            rep.check(f"{lab}: says what it goes by", "Like Miles Davis · jazz" in page.inner_text(".similar"), page.inner_text(".similar"))
            for sel in ["button::Play all", "button[aria-label='Add Radio Swiss Jazz']"]:
                at(page, lab, sel)
            rep.check(f"{lab}: Refresh stays on one line", page.locator(".similar button:has-text('Refresh')").bounding_box()["height"] < 50)
            page.locator(".similar").scroll_into_view_if_needed()
            screen(page, f"{tag0}-similar", lab, full=True)
            page.click(".similar button[aria-label='Add Radio Swiss Jazz']")
            page.wait_for_selector(".similar button:has-text('Added')", timeout=5000)
            rep.check(f"{lab}: Add saves the station", bool(mock.calls("POST", "/api/stations")))
            page.click(".similar .row-main:has-text('Flamenco')")
            page.wait_for_timeout(300)
            sent = mock.calls("POST", "/api/library/play")
            rep.check(f"{lab}: a track plays from its place in the list", bool(sent) and sent[-1][2]["pos"] == 1 and len(sent[-1][2]["uris"]) == 2, sent)
            page.click(".similar .row-main:has-text('Radio Swiss Jazz')")
            page.wait_for_function("document.querySelector('.np-title').textContent === 'Radio Swiss Jazz'")
            rep.check(f"{lab}: a station plays without saving", bool(mock.calls("POST", "/api/stations/play")))
            mock.stations = [x for x in mock.stations if x["name"] != "Radio Swiss Jazz"]
            mock.set_state(**Mock.playing_state())
            page.click("summary:has-text('More like this')")
            page.evaluate("scrollTo(0, 0)")

            # the alarm, under the player
            lab = f"{lab0} alarm"
            page.wait_for_function("document.querySelector('.alarm [role=status]').textContent.startsWith('Alarm on: 06:55')")
            for sel in ["#alarm-on", "#alarm-time", "#alarm-station", "#alarm-vol"]:
                at(page, lab, sel)
            for i in range(7):
                at(page, lab, ".days button", i)
            rep.check(f"{lab}: Monday first, Mon-Fri pressed", page.evaluate(
                "[...document.querySelectorAll('.days button')].map(b => b.textContent + (b.getAttribute('aria-pressed') === 'true' ? '+' : '')).join(' ')")
                == "Mo+ Tu+ We+ Th+ Fr+ Sa Su")
            page.fill("#alarm-time", "0710")
            page.press("#alarm-time", "Tab")
            page.wait_for_function("document.querySelector('.alarm [role=status]').textContent.startsWith('Alarm on: 07:10')")
            rep.check(f"{lab}: 0710 reads as 07:10", page.input_value("#alarm-time") == "07:10")
            page.fill("#alarm-time", "7pm")
            page.press("#alarm-time", "Tab")
            rep.check(f"{lab}: am/pm refused", page.get_attribute("#alarm-time", "aria-invalid") == "true" and mock.alarm["hour"] == 7)
            page.click(".days button[data-day='5']")
            page.wait_for_function("document.querySelector('.days button[data-day=\"5\"]').getAttribute('aria-pressed') === 'true'")
            at(page, lab, "#alarm-holidays")
            page.click("#alarm-holidays")
            page.wait_for_function("document.querySelector('#alarm-holidays-hint').textContent === 'Quiet: Weihnachtsferien, until Fri 8 Jan.'")
            rep.check(f"{lab}: holidays switched on", mock.alarm["skip_holidays"] is True and page.is_checked("#alarm-holidays"))
            at(page, lab, "#alarm-fallback")
            page.locator(".alarm").scroll_into_view_if_needed()
            screen(page, f"{tag0}-alarm", lab)
            # the history, under the alarm
            page.click("summary:has-text('History')")
            page.wait_for_selector(".history li", timeout=5000)
            rep.check(f"{lab0} history: what and why", "by alarm" in page.inner_text(".history")
                      and "Song · Band" in page.inner_text(".history"), page.inner_text(".history"))
            page.locator(".history").scroll_into_view_if_needed()
            screen(page, f"{tag0}-history", f"{lab0} history")
            page.evaluate("scrollTo(0, 0)")

            # nothing playing
            mock.set_state(**Mock.idle_state())
            page.wait_for_selector(".empty", state="visible", timeout=5000)
            screen(page, f"{tag0}-now-empty", f"{lab0} now-empty")
            mock.set_state(**Mock.playing_state())
            page.wait_for_selector(".now", state="visible", timeout=5000)

            # radio
            lab = f"{lab0} radio"
            go(page, "#/radio", ".rows .row")
            rep.check(f"{lab}: four stations", page.locator("li.row").count() == 4)
            at(page, lab, ".row-main", 0)
            screen(page, f"{tag0}-radio", lab)
            page.locator(".row-main").first.click()
            page.wait_for_timeout(300)
            rep.check(f"{lab}: tapping a station POSTs /api/stations/s1/play", bool(mock.calls("POST", "/api/stations/s1/play")))
            page.wait_for_selector(".row.playing", timeout=5000)
            page.get_by_role("button", name="Edit").click()
            page.wait_for_selector(".row-actions", state="visible")
            at(page, lab, "button[aria-label^='Move Radio Paradise down']")
            at(page, lab, "button.btn-danger")
            screen(page, f"{tag0}-radio-edit", f"{lab} edit")
            page.get_by_role("button", name="Done").click()
            page.fill("input[aria-label='Search stations']", "jazz")
            page.wait_for_selector("button[aria-label='Add Smooth Jazz Florida']", timeout=5000)
            at(page, lab, "button[aria-label='Add Smooth Jazz Florida']")
            rep.check(f"{lab}: saved result shows Added", page.locator("button[aria-label='Add Jazz FM']").is_disabled())
            screen(page, f"{tag0}-radio-search", f"{lab} search")
            page.fill("input[aria-label='Search stations']", "zzzz")
            page.wait_for_selector("text=No stations found", timeout=5000)
            screen(page, f"{tag0}-radio-noresults", f"{lab} no results")

            # library
            lab = f"{lab0} library"
            go(page, "#/library", ".rows .row")
            rep.check(f"{lab}: folders by default", "Jazz" in page.inner_text(".rows"))
            screen(page, f"{tag0}-library-folders", lab)
            go(page, "#/library/folders/Jazz", "a.back")
            at(page, lab, "a.back")
            at(page, lab, "button.btn-primary")
            rep.check(f"{lab}: Back is an href to the parent", page.get_attribute("a.back", "href") == "#/library/folders")
            screen(page, f"{tag0}-library-folder", f"{lab} folder")
            go(page, "#/library/artists", ".rows .row")
            screen(page, f"{tag0}-library-artists", f"{lab} artists")
            go(page, "#/library/artists/Miles%20Davis", "a.back")
            screen(page, f"{tag0}-library-albums", f"{lab} albums")
            go(page, "#/library/artists/Miles%20Davis/Kind%20of%20Blue", ".rows .row")
            rep.check(f"{lab}: album Back is an href", page.get_attribute("a.back", "href") == "#/library/artists/Miles%20Davis")
            screen(page, f"{tag0}-library-album", f"{lab} album")
            page.locator(".row-main").nth(2).click()
            page.wait_for_timeout(300)
            plays = mock.calls("POST", "/api/library/play")
            rep.check(f"{lab}: tapping a track POSTs the list from that track",
                      bool(plays) and plays[-1][2].get("pos") == 2 and len(plays[-1][2].get("uris", [])) == 5, plays[-1:] )
            go(page, "#/library/search", "input[type=search]")
            page.fill("input[type=search]", "blue")
            page.wait_for_selector(".rows .row", timeout=5000)
            screen(page, f"{tag0}-library-search", f"{lab} search")
            page.fill("input[type=search]", "nothing like this")
            page.wait_for_selector("text=Nothing found", timeout=5000)
            go(page, "#/library/free", "#free-cat")
            at(page, lab, "#free-cat")
            page.select_option("#free-cat", "jamendo")
            rep.check(f"{lab}: a catalogue without its key says so and cannot be searched",
                      "needs its key" in page.inner_text(".lib-body") and page.is_disabled("#free-search"))
            page.select_option("#free-cat", "fma")
            page.fill("#free-search", "raul")
            page.wait_for_selector("text=AEM004 RAUL", timeout=4000)
            at(page, lab, "#free-search")
            screen(page, f"{tag0}-library-free", f"{lab} free")
            page.click("a.row-main:has-text('AEM004 RAUL')")
            page.wait_for_selector("text=Latin America", timeout=4000)
            rep.check(f"{lab}: a free album's Back returns to its catalogue", page.get_attribute("a.back", "href") == "#/library/free/fma")
            page.click("button.row-main:has-text('Latin America')")
            page.wait_for_selector("text=Playing Latin America", timeout=4000)
            rep.check(f"{lab}: a free track plays", len(mock.calls("POST", "/api/catalogues/play")) >= 1)
            screen(page, f"{tag0}-library-free-album", f"{lab} free album")
            go(page, "#/library/free", "#free-search")
            rep.check(f"{lab}: the catalogue and its search are kept", page.input_value("#free-cat") == "fma"
                      and page.input_value("#free-search") == "raul")
            go(page, "#/library/folders/Rock", ".empty")
            rep.check(f"{lab}: empty folder says so", "empty" in page.inner_text(".empty"))

            # podcasts
            lab = f"{lab0} podcasts"
            go(page, "#/podcasts", ".rows .row")
            rep.check(f"{lab}: the new count shows on the show", "2 new" in page.inner_text(".rows"))
            rep.check(f"{lab}: a feed that failed says so", "Not updated" in page.inner_text(".rows"))
            at(page, lab, "a.row-main")
            screen(page, f"{tag0}-podcasts", lab)
            page.fill("#podcast-search", "night")
            page.wait_for_selector("text=Morning Facts", timeout=4000)
            rep.check(f"{lab}: a followed show reads Following", page.locator("button:has-text('Following')").count() == 1)
            go(page, "#/podcasts/1", ".rows .row")
            rep.check(f"{lab}: Back is an href to the list", page.get_attribute("a.back", "href") == "#/podcasts")
            txt = page.inner_text(".rows")
            rep.check(f"{lab}: episodes show New, time left and Played", "New" in txt and "47:26 left" in txt and "Played" in txt, txt)
            rep.check(f"{lab}: opening the show clears its badge", len(mock.calls("POST", "/api/podcasts/1/seen")) >= 1)
            screen(page, f"{tag0}-podcast-show", f"{lab} show")
            page.click(".row[data-id='12'] .row-main")
            page.wait_for_selector("text=Resuming at", timeout=4000)
            rep.check(f"{lab}: a started episode resumes", len(mock.calls("POST", "/api/episodes/12/play")) >= 1)
            tabs = page.locator("#tabs a").all()
            rep.check(f"{lab}: five tabs fit", len(tabs) == 5 and all(t.bounding_box()["width"] >= 44 for t in tabs))

            # settings: first run, login, signed in
            lab = f"{lab0} settings"
            mock.auth.update(configured=False, signed_in=False)
            go(page, "#/settings", "#pp1")
            at(page, lab, "#pp1")
            at(page, lab, "#pp2")
            screen(page, f"{tag0}-settings-setup", f"{lab} setup")
            mock.auth.update(configured=True, signed_in=False)
            go(page, "#/radio", ".rows .row")
            go(page, "#/settings", "#pp")
            at(page, lab, "button[type=submit]")
            screen(page, f"{tag0}-settings-login", f"{lab} login")
            page.fill("#pp", "correct horse")
            page.click("button[type=submit]")
            page.wait_for_selector("details.foldsec", timeout=5000)
            for d in page.locator("details.foldsec").all():
                d.evaluate("d => d.open = true")
            at(page, lab, "#s-name")
            at(page, lab, "#s-output")
            at(page, lab, "label.sw[for=s-keypad_on]")
            at(page, lab, "button::Left")
            at(page, lab, "button::Right")
            rep.check(f"{lab}: output shows the MiniAmp label", "MiniAmp" in page.eval_on_selector("#s-output", "e => e.selectedOptions[0].textContent"))
            page.click("button:has-text('Right')")
            page.wait_for_selector("text=Right: played", timeout=4000)
            at(page, lab, "button::Rescan music")
            at(page, lab, "button::Update now")
            at(page, lab, "button::Reboot")
            at(page, lab, "button::Sign out")
            at(page, lab, "button::Check now")
            at(page, lab, "button::Send test message")
            at(page, lab, "button::Make writable")
            rep.check(f"{lab}: health lists the issue", "Under-voltage" in page.inner_text(".issues"))
            rep.check(f"{lab}: system partition shown read-only", "Read-only" in page.inner_text("body"))
            rep.check(f"{lab}: update shows installed and candidate", "0.2.0" in page.inner_text(".facts") and "0.1.0" in page.inner_text(".facts"))
            rep.check(f"{lab}: last run is 24-hour", "2026-12-17 15:05" in page.inner_text(".facts"), page.inner_text(".facts"))
            screen(page, f"{tag0}-settings", lab, full=True)
            # Telegram chats: the waiting one has Approve, approving it leaves Revoke only
            rep.check(f"{lab}: the waiting chat is listed", "Anna (@anna)" in page.inner_text("#tg-chats"))
            at(page, lab, "#tg-chats button::Approve")
            page.locator("#tg-chats button", has_text="Approve").click()
            page.wait_for_function("![...document.querySelectorAll('#tg-chats button')].some((b) => b.textContent === 'Approve')", timeout=4000)
            rep.check(f"{lab}: approved chat shows Revoke", page.locator("#tg-chats button", has_text="Revoke").count() == 2)
            # API tokens: listed, a new one shown once with Copy, revoke reachable
            at(page, lab, "#api-make")
            rep.check(f"{lab}: the token list shows Home Assistant", "Home Assistant" in page.inner_text("#api-tokens"))
            page.fill("#api-name", "Assistant")
            page.click("#api-make")
            page.wait_for_selector(".api-token", state="visible", timeout=4000)
            rep.check(f"{lab}: the new token is shown", "hmr_mock" in page.inner_text(".api-token"))
            page.wait_for_function("document.querySelectorAll('#api-tokens .row').length === 2", timeout=4000)
            at(page, lab, "#api-tokens .row-actions button")
            page.locator(".api-fresh").scroll_into_view_if_needed()
            screen(page, f"{tag0}-settings-api", f"{lab} api")
            # the API key's Test button sits on its right, on the same line
            at(page, lab, ".input-btn button")
            kb = page.locator("#s-assistant\\.key").bounding_box()
            tb = page.locator(".input-btn button").bounding_box()
            rep.check(f"{lab}: Test is right of the key", tb["x"] >= kb["x"] + kb["width"] and abs(tb["y"] - kb["y"]) < 12, (kb, tb))
            page.click(".input-btn button")
            page.wait_for_selector("text=Model in use: gpt-5.2-mini", timeout=4000)
            sel = "#s-assistant\\.model"
            rep.check(f"{lab}: the model drop-down offers Automatic, both models and Other", page.locator(f"{sel} option").count() == 4
                      and page.locator(sel).is_visible(), page.locator(f"{sel} option").all_inner_texts())
            rep.check(f"{lab}: Automatic names the model it picks", "gpt-5.2-mini" in page.locator(f"{sel} option").first.inner_text())
            at(page, lab, sel)
            page.select_option(sel, "gpt-5.2")
            rep.check(f"{lab}: picking a model is a change to save", "Save 1 change" in page.inner_text("button[type=submit]"))
            other = "#s-assistant\\.model-other"
            rep.check(f"{lab}: the name field stays hidden until Other", not page.locator(other).is_visible())
            page.select_option(sel, label="Other…")
            rep.check(f"{lab}: Other opens a name field", page.locator(other).is_visible())
            page.select_option(sel, "")
            rep.check(f"{lab}: back to Automatic leaves nothing to save", "Save settings" in page.inner_text("button[type=submit]"))
            bk = page.locator("section.sec:has(h2:text-is('Backup'))")
            page.wait_for_function("document.body.innerText.includes('Last nightly copy')", timeout=4000)
            at(page, lab, "#backup-download")
            page.check("#backup-secrets")
            rep.check(f"{lab}: Backup downloads with the secrets once asked",
                      bk.locator("a.btn").get_attribute("href") == "/api/backup?secrets=true", bk.locator("a.btn").get_attribute("href"))
            rep.check(f"{lab}: Backup names the last nightly copy", "HMRadio-2026-12-19.json" in bk.inner_text(), bk.inner_text())
            # search
            page.evaluate("scrollTo(0, 0)")
            at(page, lab, "#settings-search")
            page.fill("#settings-search", "keypad")
            rep.check(f"{lab}: search finds the keypad switch", page.locator("label.sw[for=s-keypad_on]").is_visible()
                      and not page.locator("#s-name").is_visible())
            rep.check(f"{lab}: search hides the other cards", not page.locator("section.sec:has(h2:text-is('Updates'))").is_visible())
            screen(page, f"{tag0}-settings-search", f"{lab} search")
            page.fill("#settings-search", "qqqzz")
            page.wait_for_selector("text=Nothing matches", timeout=2000)
            page.fill("#settings-search", "")
            rep.check(f"{lab}: clearing the search shows everything", page.locator("#s-name").is_visible()
                      and page.locator("section.sec:has(h2:text-is('Updates'))").is_visible())
            upd = page.locator("section.sec:has(h2:text-is('Updates'))")
            page.wait_for_function("document.body.innerText.includes('03:00 to 05:00')", timeout=4000)
            rep.check(f"{lab}: Updates shows the window, the failed run and its error",
                      page.locator("#s-update\\.window").is_visible() and "Failed" in upd.inner_text()
                      and "E: boom" in upd.inner_text())
            # status: alerts, values, a chart with a crosshair
            go(page, "#/status", ".chart-svg")
            slab = f"{lab} status"
            rep.check(f"{slab}: the alert names its fix", "move the music to the share" in page.inner_text(".attn-list"))
            rep.check(f"{slab}: values with units", "23.4%" in page.inner_text(".status-facts") and "51.5°C" in page.inner_text(".status-facts"))
            at(page, slab, "#status-metric")
            box = page.locator(".chart-svg").bounding_box()
            page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] / 2)
            rep.check(f"{slab}: hovering the chart shows the bucket", page.locator(".chart-tip").is_visible()
                      and "average" in page.inner_text(".chart-tip"))
            screen(page, f"{tag0}-status", slab, full=True)
            page.select_option("#status-metric", "ram")
            page.click(".seg a[data-range='7d']")
            page.wait_for_selector(".chart-svg", timeout=4000)
            rep.check(f"{slab}: the range picker marks 7 days", page.get_attribute(".seg a[data-range='7d']", "aria-selected") == "true")
            go(page, "#/settings", "#open-status")
            rep.check(f"{lab0}: no console errors", not errs, errs[:3])
            ctx.close()

    # ------------------------------------------------------------------ behaviour, phone, light
    mock.reset()
    ctx, page, errs = new_page(390, 844, "light")
    page.goto(base + "/#/now")
    page.wait_for_selector(".np-title", state="visible")
    lab = f"{engine} behaviour"

    # live over the socket
    page.wait_for_function("document.querySelector('.foot .live').textContent.includes('live')", timeout=8000)
    mock.set_state(title="Pushed over the socket")
    page.wait_for_function("document.querySelector('.np-title').textContent === 'Pushed over the socket'", timeout=4000)
    rep.check(f"{lab}: WS push updates the screen", True)
    page.click("button[aria-label='Pause']")
    page.wait_for_selector("button[aria-label='Play']", timeout=4000)
    rep.check(f"{lab}: play/pause POSTs toggle", bool(mock.calls("POST", "/api/player/toggle")))
    page.click("button[aria-label='Next']")
    page.click("button[aria-label='Previous']")
    page.wait_for_timeout(300)
    rep.check(f"{lab}: next and prev POST", bool(mock.calls("POST", "/api/player/next")) and bool(mock.calls("POST", "/api/player/prev")))
    n0 = len(mock.calls("POST", "/api/volume"))
    page.evaluate("""() => { const r = document.querySelector('.vol input'); for (const v of [50, 55, 60, 65]) { r.value = v; r.dispatchEvent(new Event('input', {bubbles: true})); } }""")
    page.wait_for_timeout(600)
    vcalls = mock.calls("POST", "/api/volume")
    rep.check(f"{lab}: volume is debounced to one POST {{level: 65}}", len(vcalls) == n0 + 1 and vcalls[-1][2] == {"level": 65}, vcalls[-2:])

    # reorder, delete with confirmation, add by address
    go(page, "#/radio", ".rows .row")
    page.get_by_role("button", name="Edit").click()
    page.click("button[aria-label='Move Radio Paradise down']")
    page.wait_for_timeout(300)
    order = mock.calls("POST", "/api/stations/order")
    rep.check(f"{lab}: reorder POSTs the new id order", bool(order) and order[-1][2] == {"ids": ["s2", "s1", "s3", "s4"]}, order[-1:])
    page.locator("button.btn-danger").nth(0).click()
    page.wait_for_selector("dialog[open]", timeout=3000)
    rep.check(f"{lab}: delete asks first", not mock.calls("DELETE", "/api/stations/"))
    page.locator("dialog button:has-text('Cancel')").click()
    page.wait_for_timeout(200)
    rep.check(f"{lab}: cancel deletes nothing", not mock.calls("DELETE", "/api/stations/") and page.locator("li.row").count() == 4)
    page.locator("button.btn-danger").nth(0).click()
    page.wait_for_selector("dialog[open]")
    at(page, lab, "dialog button::Delete station")
    page.screenshot(path=str(shots / f"{engine}-390-light-confirm.png"))
    page.locator("dialog button:has-text('Delete station')").click()
    page.wait_for_timeout(400)
    rep.check(f"{lab}: confirmed delete sends DELETE", bool(mock.calls("DELETE", "/api/stations/s2")) and page.locator("li.row").count() == 3)
    page.get_by_role("button", name="Done").click()
    page.fill("#add-name", "My stream")
    page.fill("#add-url", "http://example.org/live")
    page.click("#add-form button[type=submit]")
    page.wait_for_selector("text=Station added", timeout=3000)
    added = mock.calls("POST", "/api/stations")
    rep.check(f"{lab}: add by address POSTs name and url", bool(added) and added[-1][2] == {"name": "My stream", "url": "http://example.org/live"}, added[-1:])
    page.fill("input[aria-label='Search stations']", "jazz")
    page.wait_for_selector("button[aria-label='Add Radio Swiss Jazz']", timeout=5000)
    page.click("button[aria-label='Add Radio Swiss Jazz']")
    page.wait_for_function("document.querySelector(\"button[aria-label='Add Radio Swiss Jazz']\").textContent === 'Added'", timeout=3000)
    rep.check(f"{lab}: search result Add POSTs the station", any(c[2].get("name") == "Radio Swiss Jazz" for c in mock.calls("POST", "/api/stations")))
    # empty list
    mock.stations = []
    page.reload()
    page.wait_for_selector("text=No stations yet", timeout=5000)
    screen(page, "390-light-radio-empty", f"{lab} empty radio")

    # attention: the light opens the list, worst first, with Update now on the update
    mock.reset()
    go(page, "#/now", ".np-title")
    page.wait_for_function("!document.getElementById('attn').hidden")
    page.click("#attn")
    page.wait_for_selector(".attn-item", timeout=4000)
    items = page.locator(".attn-item")
    rep.check(f"{lab}: attention lists the issue first, then the update", items.count() == 2
              and items.nth(0).get_attribute("data-level") == "red" and "Update available" in items.nth(1).inner_text())
    at(page, f"{lab} attention", "button::Update now")
    page.click("button:has-text('Update now')")
    page.wait_for_function("document.body.innerText.includes('Update started')", timeout=4000)
    rep.check(f"{lab}: Update now starts the update", bool(mock.calls("POST", "/api/system/update")))
    screen(page, "390-light-attention", f"{lab} attention")
    # the last update went well: no error line, and nothing printed in its place
    mock.update_ok = True
    go(page, "#/settings", "#s-name")
    page.evaluate("document.querySelectorAll('details').forEach(d => { d.open = true })")
    page.wait_for_function("[...document.querySelectorAll('.facts dd')].some(d => d.textContent.endsWith('Done'))", timeout=4000)
    screen(page, "390-light-update-done", f"{lab} update done", full=True)
    mock.update_ok = False
    go(page, "#/attention", ".attention")
    # a page older than the daemon offers a reload, and never reloads by itself
    mock.page_version = "0.0.9"
    page.reload()
    page.wait_for_selector("#update-bar:not([hidden])", timeout=5000)
    at(page, f"{lab} old page", "#reload")
    mock.page_version = "0.1.0"
    page.click("#reload")
    page.wait_for_selector(".attention", timeout=5000)
    page.wait_for_function("document.getElementById('version').textContent !== ''")
    rep.check(f"{lab}: after Reload the page is current, no banner", page.locator("#update-bar").is_hidden())

    # settings: only the changed key is sent; a secret left empty is not
    mock.reset()
    mock.auth.update(configured=True, signed_in=True)
    go(page, "#/now", ".np-title")
    go(page, "#/settings", "details.foldsec")
    for d in page.locator("details.foldsec").all():
        d.evaluate("d => d.open = true")
    page.fill("#s-max_volume", "999")
    page.click("form button.btn-primary")
    page.wait_for_selector("text=At most 100", timeout=3000)
    rep.check(f"{lab}: int above max is refused before sending", not mock.calls("PUT", "/api/settings"))
    page.fill("#s-max_volume", "60")
    page.fill("#s-layout", "{not json")
    page.click("form button.btn-primary")
    page.wait_for_selector("text=not valid JSON", timeout=3000)
    rep.check(f"{lab}: bad JSON is refused before sending", not mock.calls("PUT", "/api/settings"))
    page.fill("#s-layout", '{"font": "sans"}')
    page.select_option("#s-output", "hdmi")
    page.evaluate("document.querySelector('form.sec').dataset.mark = 'same'")
    page.click("form button.btn-primary")
    page.wait_for_selector("text=Settings saved", timeout=4000)
    page.wait_for_function("document.querySelector('form.sec button.btn-primary').textContent === 'Save settings'")
    rep.check(f"{lab}: saving keeps the page, nothing is rebuilt",
              page.evaluate("document.querySelector('form.sec').dataset.mark === 'same'") and page.locator("#s-output").is_visible())
    puts = mock.calls("PUT", "/api/settings")
    rep.check(f"{lab}: PUT carries only the changed keys", bool(puts) and puts[-1][2] == {"output": "hdmi", "max_volume": 60, "layout": {"font": "sans"}}, puts[-1:])
    # reboot is confirmed, sign-out drops back to login
    page.locator("button:has-text('Reboot')").first.click()
    page.wait_for_selector("dialog[open]")
    rep.check(f"{lab}: reboot asks first", not mock.calls("POST", "/api/system/reboot"))
    page.locator("dialog button:has-text('Cancel')").click()
    page.locator("button:has-text('Sign out')").click()
    page.wait_for_selector("#pp", timeout=4000)
    rep.check(f"{lab}: sign out returns to the login form", bool(mock.calls("POST", "/api/auth/logout")))
    page.wait_for_function("document.getElementById('attn').hidden && !document.getElementById('netdot').hidden", timeout=6000)
    rep.check(f"{lab}: signed out, the plain connection light shows a state",
              page.evaluate("/\\b(good|fair)\\b/.test(document.getElementById('netdot').className)"))
    # first-run mismatch
    mock.auth.update(configured=False, signed_in=False)
    go(page, "#/now", ".np-title")
    go(page, "#/settings", "#pp1")
    page.fill("#pp1", "one")
    page.fill("#pp2", "two")
    page.click("button[type=submit]")
    page.wait_for_selector("text=differ", timeout=3000)
    rep.check(f"{lab}: mismatching passphrases are refused", not mock.calls("POST", "/api/auth/setup"))

    # service worker: shell cached, /api never
    try:
        page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
        page.reload()
        page.wait_for_timeout(1500)
        keys = page.evaluate("""async () => { const out = []; for (const k of await caches.keys()) { const c = await caches.open(k); out.push(...(await c.keys()).map(r => new URL(r.url).pathname)); } return out; }""")
        rep.check(f"{lab}: service worker cached the shell", "/app.js" in keys and "/style.css" in keys, keys[:5])
        rep.check(f"{lab}: service worker never cached /api", not [k for k in keys if k.startswith("/api/")], keys)
    except Exception as e:  # noqa: BLE001
        rep.check(f"{lab}: service worker", False, e)
    rep.check(f"{lab}: no console errors", not [e for e in errs if "401" not in e], errs[:3])
    ctx.close()

    # polling fallback: socket refused, state still follows within 5 s
    mock.reset(ws=False)
    ctx, page, errs = new_page(390, 844, "light", ignore=("WebSocket", "api/events", "403"))
    page.goto(base + "/#/now")
    page.wait_for_selector(".np-title", state="visible")
    page.wait_for_function("document.querySelector('.foot .live').textContent.includes('refreshing')", timeout=8000)
    mock.state = {**mock.state, "title": "Seen by polling"}
    page.wait_for_function("document.querySelector('.np-title').textContent === 'Seen by polling'", timeout=8000)
    rep.check(f"{lab}: socket down falls back to polling", True)
    polls = len(mock.calls("GET", "/api/state"))
    rep.check(f"{lab}: polled /api/state", polls >= 2, polls)
    # daemon unreachable
    mock.down = True   # page.route() is not seen by every engine once a service worker controls the page
    page.wait_for_selector(".banner", state="visible", timeout=12000)
    screen(page, "390-light-unreachable", f"{lab} unreachable")
    rep.check(f"{lab}: unreachable banner shown", True)
    ctx.close()
    browser.close()
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", default=str(SHOTS))
    ap.add_argument("--engine", choices=["chromium", "webkit"])
    a = ap.parse_args()
    mock = Mock()
    base = mock.start()
    bad = 0
    t0 = time.time()
    with sync_playwright() as pw:
        for engine in ([a.engine] if a.engine else ["chromium", "webkit"]):
            try:
                rep = run_engine(pw, engine, mock, base, Path(a.shots))
            except Exception as e:  # noqa: BLE001
                print(f"{engine}: CRASHED {type(e).__name__}: {str(e)[:600]}")
                bad += 1
                continue
            print(f"{engine}: {rep.ok} checks passed, {len(rep.fail)} failed")
            for f in rep.fail:
                print(f"  FAIL {f}")
            bad += len(rep.fail)
    mock.close()
    print(f"screenshots: {a.shots}  ({time.time() - t0:.0f}s)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
