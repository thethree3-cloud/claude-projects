"""Checks that the page wakes the price server by itself and keeps it awake while on screen. Run like test_scanner.py."""
import functools
import http.server
import json
import threading

from playwright.sync_api import sync_playwright

from test_scanner import HERE, MOCK, REPLY


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main():
    bad = []

    def check(name, ok, got=""):
        print("ok   " if ok else "FAIL ", name, "" if ok else got)
        if not ok:
            bad.append(name)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        b = p.chromium.launch()

        def page(fail=None):
            g = b.new_context(viewport={"width": 360, "height": 740}).new_page()
            g.set_default_timeout(8000)
            g.clock.install()
            g.add_init_script(MOCK % json.dumps(REPLY))
            g.add_init_script(f"window.__mcpFail={json.dumps(fail)}")
            g.goto(f"http://127.0.0.1:{srv.server_port}/index.html")
            g.wait_for_function("(window.__mcp||[]).length>0")
            return g

        def calls(g):
            return g.evaluate("__mcp")

        def ahead(g, seconds):
            g.clock.run_for(seconds * 1000)
            g.wait_for_timeout(150)

        g = page()
        g.wait_for_timeout(200)
        check("woken on opening, with no real lookup", calls(g) == [["Book prices", "value_isbn", {"isbn": "0"}]], calls(g))
        check("no note when it is already awake", not g.is_visible("#awake"))
        ahead(g, 120)
        check("not asked again too soon", len(calls(g)) == 1, len(calls(g)))
        ahead(g, 720)
        n = len(calls(g))
        check("kept awake while on screen, less than 5 minutes apart", 4 <= n <= 6, n)
        check("still no real lookups", all(c[2] == {"isbn": "0"} for c in calls(g)))
        g.evaluate("Object.defineProperty(document,'visibilityState',{value:'hidden',configurable:true})")
        ahead(g, 900)
        check("left to sleep when off screen", len(calls(g)) == n, len(calls(g)))
        g.evaluate("Object.defineProperty(document,'visibilityState',{value:'visible',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
        g.wait_for_timeout(150)
        check("woken again on coming back", len(calls(g)) == n + 1, len(calls(g)))

        g = page({"code": "server_unavailable"})
        ahead(g, 3)
        check("says it is waking up", "Waking up the price server" in g.inner_text("#awake"), g.inner_text("#awake"))
        check("no sideways scroll with the note", g.evaluate("document.documentElement.scrollWidth-innerWidth") <= 0)
        g.evaluate("window.__mcpFail=null")
        ahead(g, 10)
        check("note goes away once it answers", not g.is_visible("#awake"), g.inner_text("#awake"))

        g = page({"code": "server_unavailable"})
        ahead(g, 60)
        check("says when it never answers", "Check your signal" in g.inner_text("#awake"), g.inner_text("#awake"))
        g.evaluate("window.__mcpFail=null")
        ahead(g, 30)
        check("and keeps trying after that", not g.is_visible("#awake"), g.inner_text("#awake"))

        g = page({"code": "needs_reauth"})
        g.wait_for_selector("#awake:visible")
        check("says to reconnect", "Reconnect Book prices" in g.inner_text("#awake"), g.inner_text("#awake"))
        ahead(g, 60)
        check("without asking over and over", len(calls(g)) == 1, len(calls(g)))
        b.close()
    print(f"\n{len(bad)} failed" if bad else "\nall passed")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    main()
