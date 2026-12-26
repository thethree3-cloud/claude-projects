"""What the page does when Google or BooksRun runs out of lookups. Run like test_scanner.py."""
import functools
import http.server
import json
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_scanner import HERE, MOCK, cover
from test_wake import Quiet

LINES = "1|Nursing Care|Smith|S|\n1|Zoo|Patterson|S|\n1|Calculus|Stewart|S|\n1|Old Pots|Ray|S|30,30 Specialist\nEND|0"


def main():
    bad, errs = [], []

    def check(name, ok, got=""):
        print("ok   " if ok else "FAIL ", name, "" if ok else str(got)[:500])
        if not ok:
            bad.append(name)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
        b, photo = p.chromium.launch(), Path(tmp) / "a.jpg"
        photo.write_bytes(cover("", 6)["buffer"])
        books = {t: {"status": "ok", "editions": 1, "checked": 1, "unsure": False, "low": g, "best": {"title": t, "year": "2020", "isbn": i, "good": g}}
                 for t, i, g in (("Nursing Care", "9780138049546", 20), ("Zoo", "9780878576135", .1), ("Calculus", "9780531100561", 9), ("Old Pots", "9780138019990", .3))}

        def scan(setup, daily=False):
            g = b.new_context(viewport={"width": 360, "height": 780}).new_page()
            g.set_default_timeout(8000)
            g.on("pageerror", lambda e: errs.append(str(e)))
            g.add_init_script(MOCK % json.dumps(LINES))
            g.add_init_script(f"window.__offers={json.dumps(books)};window.limitWait=200;{setup}")
            g.goto(f"http://127.0.0.1:{srv.server_port}/index.html")
            if daily:
                g.click('nav a[href="#daily"]')
            g.set_input_files("[data-side=A]" if daily else "#shelfFile", [str(photo)])
            box = "#dayOffer" if daily else "#offerSt"
            g.wait_for_function("document.querySelector('#scanSt').hidden && !/Checking|again in a minute/.test(document.querySelector('#offerSt').innerText) && (window.__mcp||[]).some(c=>c[1]==='value_titles') && document.querySelector('#priceSt').hidden")
            g.wait_for_timeout(700)
            return g, g.evaluate("document.querySelector('#offerSt').innerText"), box

        def sent(g):
            return [x for m in g.evaluate("__mcp") if m[1] == "value_titles" for x in m[2]["books"]]

        g, note, _ = scan("window.__daily=1")
        check("Google used up: says so, and when it is back", "daily lookup limit is used up" in note and "1 AM" in note and "saved" in note, note)
        check("and doesn't keep trying", len(sent(g)) == 3, sent(g))
        check("the count left is the likely titles", "3 titles not checked" in note, note)
        check("no sideways scroll", g.evaluate("document.documentElement.scrollWidth-innerWidth") <= 0)

        g, note, _ = scan("window.__daily='old'")
        check("an older price server that never recovers isn't waited on for long", "daily lookup limit is used up" in note and len(sent(g)) == 6, (note, len(sent(g))))

        g, note, _ = scan("window.__spent='limit'")
        check("BooksRun used up: says so", "BooksRun's lookup limit is reached" in note and "BookScouter" in note, note)
        g.evaluate("window.__spent=null")
        check("button offers the likely ones again", g.inner_text("#offers") == "Check 3 likely titles with BooksRun", g.inner_text("#offers"))
        g.click("#offers")
        g.wait_for_function("document.querySelector('#look').innerText.includes('makes $18.00')")
        check("and they work once BooksRun is back", g.inner_text("#offers") == "Check the other title with BooksRun" or "other 1 title" in g.inner_text("#offers"), g.inner_text("#offers"))

        g, note, _ = scan("")
        check("asks for the reader that sees most", g.evaluate("__asked") == ["claude-sonnet-5-6", "medium"] and not g.is_visible("#scanSt"), g.evaluate("__asked"))
        g = b.new_context(viewport={"width": 360, "height": 780}).new_page()
        g.add_init_script(MOCK % json.dumps(LINES))
        g.add_init_script("window.__otherModel=1")
        g.goto(f"http://127.0.0.1:{srv.server_port}/index.html")
        g.set_input_files("#shelfFile", [str(photo)])
        g.wait_for_function("document.querySelector('#scanSt').innerText.includes('another Claude read this')")
        check("says when another Claude read the photo, and keeps the books", g.inner_text("#c-all") == "4", g.inner_text("#c-all"))

        g, note, _ = scan("window.__spent='kept'")
        check("kept for barcodes: says so", "to keep BooksRun lookups for your barcode scans" in note, note)

        g, note, _ = scan("", daily=True)
        s = sent(g)
        check("daily cart: likely books get offers, the rest only an ISBN", [x["title"] for x in s if x.get("offers") is False] == ["Zoo"] and len(s) == 4, s)
        check("daily cart: every ISBN is in the file", g.inner_text("#d-isbn") == "4", g.inner_text("#d-isbn"))
        g, note, _ = scan("window.__spent='limit'", daily=True)
        check("daily cart still gets ISBNs with BooksRun used up", g.inner_text("#d-isbn") == "4", g.inner_text("#d-isbn"))
        check("no page errors", not errs, errs)
        b.close()
    print(f"\n{len(bad)} failed" if bad else "\nall passed")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    main()
