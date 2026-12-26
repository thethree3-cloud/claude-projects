"""The price watch on the page: the Claude version, the web app on two phones, and that both follow the same rules.
Run like test_scanner.py: LD_LIBRARY_PATH=<nss libs> python test_watch_page.py [--shots DIR]"""
import argparse
import functools
import http.server
import json
import random
import socket
import sys
import tempfile
import threading
import time

import uvicorn
from playwright.sync_api import sync_playwright

from test_scanner import HERE, MOCK, REPLY
from test_wake import Quiet

sys.path[:0] = [str(HERE / "webapp"), str(HERE / "server")]
import web  # noqa: E402
from test_watch import PW, SECRET, A, B, Run, shelf  # noqa: E402
from watch import note_offer, watched  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots")
    a, bad, errs = ap.parse_args(), [], []

    def check(name, ok, got=""):
        print("ok   " if ok else "FAIL ", name, "" if ok else str(got)[:400])
        if not ok:
            bad.append(name)

    def wait(g, sel, want):
        try:
            g.wait_for_function("([s,w])=>document.querySelector(s)?.innerText.includes(w)", arg=[sel, want], timeout=9000)
            return True
        except Exception:
            return False

    now = time.time()
    docs = {"shelves/s1": shelf(("Effective Practices", A, .3, "skip"), ("Bird Guide <b>", B, 1, ""), at=now - 3 * 86400, name="Dec 23 shelf"),
            "cart/c1": {"isbn": "9780878576135", "t": "Stocking Up", "a": "", "at": now * 1000, "paid": 2, "offer": "1.00", "sold": "", "br": {"a": 1, "g": 1, "n": 1}}}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        b = p.chromium.launch()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def phone(url, dark=False, init=()):
            g = b.new_context(viewport={"width": 360, "height": 780}, color_scheme="dark" if dark else "light").new_page()
            g.set_default_timeout(9000)
            g.on("pageerror", lambda e: errs.append(str(e)))
            for s in init:
                g.add_init_script(s)
            g.goto(url)
            return g
        pages = f"http://127.0.0.1:{srv.server_port}/index.html"
        g = phone(pages, init=[MOCK % json.dumps(REPLY), f"window.__docs={json.dumps(docs)};window.__isbn={{status:'ok',title:'',author:'',year:'',offer:{{average:7,good:9.5,new:11}}}}"])
        g.click('nav a[href="#pull"]')
        check("says what is watched", wait(g, "#watchNote", "Watching 3 books"), g.inner_text("#watchNote"))
        check("no list before a check", not g.is_visible("#upBox"))
        g.click("#watchGo")
        check("test version checks", wait(g, "#watchSt", "Checked 3 books. 3 went up"), g.inner_text("#watchSt"))
        t = g.inner_text("#ups")
        check("a skipped book comes back", "Effective Practices" in t and "Dec 23 shelf, row 1, book 1" in t and "from $0.30 to $9.50, makes $7.50" in t, t)
        check("scanned says Buy, likely edition says Maybe", g.locator("#ups .tag").all_inner_texts().count("Buy") == 1 and g.locator("#ups .tag").all_inner_texts().count("Maybe") == 2)
        check("titles are shown as text", "Bird Guide <b>" in t)
        check("count on the tab", g.inner_text("#pullTab") == "Pull list (3)")
        check("no sideways scroll", g.evaluate("document.documentElement.scrollWidth-innerWidth") <= 0)
        check("tabs keep their height", g.evaluate("document.querySelector('nav').offsetHeight") < 80, g.evaluate("document.querySelector('nav').offsetHeight"))
        if a.shots:
            g.screenshot(path=f"{a.shots}/watch.png", full_page=True)
        g.click(f'[data-updone="{A}"]')
        check("Done takes it off", wait(g, "#pullTab", "(2)"))
        g.click("#toast button")
        check("Undo puts it back", wait(g, "#pullTab", "(3)"))
        g.click(f'[data-updone="{A}"]')
        g.wait_for_function(f"__docs['settings/watch']?.items['{A}']?.up?.x===1")
        g.click('nav a[href="#profit"]')
        g.fill("#p-tmin", "8")
        check("a higher minimum hides them", wait(g, "#pullTab", "Pull list") and g.inner_text("#pullTab") == "Pull list", g.inner_text("#pullTab"))
        g.fill("#p-tmin", "2")
        g.evaluate("window.__mcpFail={code:'server_not_connected'}")
        g.click('nav a[href="#pull"]')
        g.click("#watchGo")
        check("says when Book prices is missing", wait(g, "#watchSt", "Add the"), g.inner_text("#watchSt"))
        check("a failed check keeps the list", g.inner_text("#pullTab") == "Pull list (2)", g.inner_text("#pullTab"))

        # the page and the server must agree on every price history
        r, tests = random.Random(5), []
        for _ in range(400):
            need, saved = r.choice([2, 4, 7]), r.choice([0, .3, 1.5, 2, 4, 5.5, 9])
            tests.append([need, saved, [r.choice([0, .3, 1.99, 2, 2.5, 3, 4, 4.99, 5, 6, 7, 8, 12.25]) for _ in range(8)]])
        py = []
        for need, saved, prices in tests:
            it = None
            for d, x in enumerate(prices):
                it, _ = note_offer(it, x, str(d), need, saved)
            py.append(it)
        js = g.evaluate("T=>T.map(([need,saved,P])=>{let it=null;P.forEach((x,d)=>it=noteOffer(it,x,String(d),need,saved));return it})", tests)
        check("page and server agree on 400 price histories", js == py, next(((t, x, y) for t, x, y in zip(tests, js, py) if x != y), ""))

        # the web app, on two phones
        run = Run()
        app = web.build(run, None, tmp, PW, SECRET, https=False, pause=.02)
        for path, v in docs.items():
            app.state.store.docs[path] = {"rev": 1, "data": v}
        run.good = {A: 73.23, B: 1, "9780878576135": 1}
        check("server watches the same books", set(watched(app.state.store.docs, now * 1000)) == {A, B, "9780878576135"})
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        u = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        threading.Thread(target=u.run, kwargs={"sockets": [s]}, daemon=True).start()
        P = [phone(f"http://localhost:{s.getsockname()[1]}/", dark=i == 1) for i in (0, 1)]
        for g in P:
            g.fill("[name=password]", PW)
            g.click("button")
            g.click('nav a[href="#pull"]')
        check("web app says it checks every morning", wait(P[0], "#watchNote", "every morning after 6"), P[0].inner_text("#watchNote"))
        P[0].click("#watchGo")
        check("shows on both phones", all(wait(g, "#ups", "from $0.30 to $73.23") for g in P), P[1].inner_text("#v-pull"))
        check("only the one that climbed", all(g.inner_text("#pullTab") == "Pull list (1)" for g in P))
        if a.shots:
            P[1].screenshot(path=f"{a.shots}/watch_dark.png", full_page=True)
        P[1].click("[data-updone]")
        check("Done on one phone clears the other", wait(P[0], "#pullTab", "Pull list") and P[0].wait_for_function("()=>document.querySelector('#pullTab').innerText==='Pull list'") is not None)
        P[0].click("#watchGo")
        check("can't be checked over and over", wait(P[0], "#watchSt", "just checked"), P[0].inner_text("#watchSt"))
        check("no page errors", not errs, errs)
        b.close()
    print(f"\n{len(bad)} failed" if bad else "\nall passed")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    main()
