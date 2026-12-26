"""python -m unittest test_server      No keys, no internet: the book services are stand-ins.

    python test_server.py --live       also asks the real services about a few books (keys from .env)
"""
import asyncio
import base64
import hashlib
import json
import logging
import re
import socket
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import OAuthClientMetadata

import auth
from app import build
from prices import Prices, isbn13, same_title

CB, PW, SECRET = "http://localhost:9/cb", "correct horse battery", "s" * 40


def vol(title, author, year, *isbns, **kw):
    return {"volumeInfo": {"title": title, "authors": [author], "publishedDate": year,
                           "industryIdentifiers": [{"type": "ISBN_13", "identifier": i} for i in isbns], **kw}}


class Fake:
    """Google Books and BooksRun."""
    def __init__(self):
        self.calls, self.mode = [], ""

    def __call__(self, req):
        self.calls.append(str(req.url))
        if "sold-comps" in req.url.host:
            assert req.headers["authorization"] == "Bearer SKEY"
            if self.mode in ("402", "500"):
                return httpx.Response(int(self.mode), text="SKEY")
            if self.mode == "down":
                raise httpx.ConnectError("SKEY")
            sale = lambda t, p, s=None, d="2026-12-01", **k: {"title": t, "soldPrice": str(p), "shippingPrice": s, "soldCurrency": "USD", "endedAt": d, "url": "https://www.ebay.com/itm/1", **k}  # noqa: E731
            q = req.url.params["keyword"]
            items = {"9780531100561": [sale("Growth of Cities", 10, "4.00"), sale("Growth Cities Hanmer", 8, None, "2026-12-09"), sale("Lot of 5 books", 90),
                                       sale("Growth of Cities", 30, soldCurrency="GBP"), sale("The Growth of Cities", 20, url="javascript:x")],
                     "Cookie Cookbook clem": [sale("The Cookie Cookbook Clem 1966", 16, "3.98"), sale("Cookie Cookbook Betty Crocker", 40),
                                              sale("SIGNED Cookie Cookbook Clem", 200)]}.get(q, [])
            return httpx.Response(200, json={"items": items}, headers={"x-usage-remaining": "93"})
        if "booksrun" in req.url.host:
            if self.mode == "spent":
                return httpx.Response(200, json={"result": {"status": "error", "text": "API limit is reached, contact affiliate@booksrun.com for assistance."}})
            if self.mode == "badkey":
                return httpx.Response(200, json={"result": {"status": "error", "text": "Invalid key"}})
            offers = {"9780138049546": 73.23, "9780138019990": 0.3, "9780531100561": 0}
            i = req.url.path.split("/")[-1]
            t = {"Average": 1, "Good": offers[i], "New": 2} if i in offers else "Isbn not found"
            return httpx.Response(200, json={"result": {"status": "success", "text": t}}, headers={"content-type": "text/html"})
        if "openlibrary" in req.url.host:
            if req.url.path.endswith("editions.json"):
                return httpx.Response(200, json={"entries": [{"isbn_13": ["9780138019990"], "publish_date": "2010"}, {"isbn_10": ["0138049548"], "publish_date": "Jan 2023"}, {}]})
            if req.url.params.get("isbn"):
                return httpx.Response(200, json={"docs": [{"title": "Growth of Cities", "author_name": ["Hanmer"]}]})
            if self.mode in ("limit", "down") or "Effective" not in req.url.params.get("title", ""):
                return httpx.Response(200, json={"docs": []}) if self.mode == "day" else httpx.Response(429, json={})
            return httpx.Response(200, json={"docs": [{"key": "/works/OL2W", "title": "REVEL for Effective Practices", "author_name": ["Bredekamp"]},
                                                      {"key": "/works/OL1W", "title": "Effective practices", "author_name": ["Sue Bredekamp"]}][::-1]})
        if self.mode == "day":
            return httpx.Response(429, json={"error": {"message": "Quota exceeded for limit 'Queries per day'", "details": [{"window_start_time": str(int(time.time()) - 100)}]}})
        if self.mode == "limit":
            return httpx.Response(429, json={})
        if self.mode == "down":
            raise httpx.ConnectError("secret-in-url")
        q = req.url.params["q"]
        if "Effective Practices" in q:
            items = [vol("Effective Practices", "Bredekamp", "2010", "9780138019990"), vol("Effective Practices", "Bredekamp", "2023-01", "9780138049546"),
                     vol("Effective Practices Workbook For Very Busy Teachers", "Bredekamp", "2024", "9780531100561")]
        elif "Cookie" in q:
            items = [vol("The Cookie Cookbook", "Clem", "1966")]
        elif "Lords" in q:
            items = [vol("Lords of the Air", "Masterton", "1990", "9780138019990"), vol("Lords of the Air", "Page", "1995", "9780531100561")]
        elif "isbn:" in q:
            items = [vol("The Growth of Cities", "Hanmer", "1985", "9780531100561")]
        else:
            items = []
        return httpx.Response(200, json={"items": items} if items else {})


def fake_prices():
    f = Fake()
    return f, Prices("GKEY", "BKEY", httpx.AsyncClient(transport=httpx.MockTransport(f)), "SKEY")


class Lookups(unittest.TestCase):
    def ask(self, p, *a):
        return asyncio.run(p.by_title(*a) if len(a) > 1 else p.by_isbn(*a))

    def test_isbn(self):
        self.assertEqual(isbn13("0-531-10056-1"), "9780531100561")
        self.assertEqual(isbn13("080442957X"), "9780804429573")
        for bad in ("9780531100562", "123", "", None, "0071831003997"):
            self.assertIsNone(isbn13(bad))

    def test_title_match(self):
        self.assertTrue(same_title("Swallows & Martins", "Swallows and Martins", "An identification guide"))
        self.assertFalse(same_title("Zoo", "Zoology"))
        self.assertFalse(same_title("Emergency", "Emergency Care and Transportation of the Sick"))
        self.assertTrue(same_title("Outliers", "Outliers: The Story of Success"))
        self.assertTrue(same_title("The Curious Writer", "The Curious Writer, MLA Update"))
        self.assertTrue(same_title("Super Health: Foods That Heal", "Super Health", "Foods that heal"))
        self.assertTrue(same_title("Student Study Guide", "Student Study Guide"))
        for spine, other, sub in (("Outliers", "The Penguin Gladwell", "Outliers, Blink"), ("The Curious Writer", "Study Guide for The Curious Writer", ""),
                                  ("Curious Writer", "Curious Writer Access Card", "")):
            self.assertFalse(same_title(spine, other, sub))

    def test_best_edition(self):
        f, p = fake_prices()
        r = self.ask(p, "Effective Practices", "Bredekamp")
        self.assertEqual((r["status"], r["best"]["isbn"], r["best"]["good"], r["low"], r["editions"]), ("ok", "9780138049546", 73.23, 0.3, 2))

    def test_other_answers(self):
        f, p = fake_prices()
        self.assertEqual(self.ask(p, "The Cookie Cookbook", "Clem")["status"], "no_isbn")
        self.assertEqual(self.ask(p, "Nothing Like This", "Nobody")["status"], "no_match")
        self.assertEqual(self.ask(p, "...", "")["status"], "no_match")
        self.assertTrue(self.ask(p, "Lords of the Air", "")["unsure"])
        self.assertEqual(self.ask(p, "bad")["status"], "bad_isbn")
        self.assertEqual(self.ask(p, "0531100561"), {"isbn": "9780531100561", "title": "The Growth of Cities", "author": "Hanmer", "year": "1985",
                                                     "status": "ok", "offer": {"average": 1.0, "good": 0.0, "new": 2.0}})

    def test_failures_are_not_called_worthless(self):
        for mode, say in (("limit", "limit reached"), ("down", "did not answer"), ("badkey", "unexpected")):
            f, p = fake_prices()
            f.mode = mode
            r = self.ask(p, "Effective Practices", "Bredekamp")
            self.assertEqual(r["status"], "error")
            self.assertIn(say, r["message"])
            self.assertNotRegex(json.dumps(r), "KEY|secret")

    def test_sold(self):
        f, p = fake_prices()

        async def go():
            a, again = await p.sold("0531100561"), await p.sold("9780531100561")
            return a, again, len(f.calls), await p.sold(title="Cookie Cookbook", author="Deloris Clem"), await p.sold(title="Nothing Here Now"), await p.sold("123"), await p.sold()
        a, again, n, t, none, bad, empty = asyncio.run(go())
        self.assertEqual((a["count"], a["ignored"], a["typical"], a["low"], a["high"], a["left"], a["by"]), (3, 2, 14, 8, 20, 93, "isbn"))
        self.assertEqual((a["sales"][0]["date"], {s["url"] for s in a["sales"]}), ("2026-12-09", {"https://www.ebay.com/itm/1", ""}))
        self.assertEqual((again, n), (a, 1))           # a repeat costs nothing
        self.assertEqual((t["count"], t["typical"], t["ignored"]), (1, 19.98, 2))
        self.assertEqual([x["status"] for x in (none, bad, empty)], ["none", "bad_isbn", "no_title"])

    def test_sold_failures(self):
        for mode, say in (("402", "used up"), ("500", "problem"), ("down", "did not answer")):
            f, p = fake_prices()
            f.mode = mode
            r = asyncio.run(p.sold("9780531100561"))
            self.assertEqual(r["status"], "error")
            self.assertIn(say, r["message"])
            self.assertNotIn("KEY", json.dumps(r))
            self.assertEqual(len(f.calls), 1)          # failures are not retried
        self.assertEqual(asyncio.run(Prices("a", "b").sold("9780531100561"))["status"], "error")

    def test_google_used_up_for_the_day(self):
        f, p = fake_prices()
        f.mode, p.lib_pause = "day", 0
        r = self.ask(p, "Effective Practices", "Bredekamp")
        self.assertEqual((r["status"], r["best"]["isbn"], r["low"]), ("ok", "9780138049546", .3))
        self.assertEqual(self.ask(p, "Some Other Book", "Nobody"), {"status": "later"})      # not called unknown
        self.assertEqual(sum("googleapis" in c for c in f.calls), 1)                          # Google isn't asked again
        self.assertGreater(p.google_back, time.time() + 80000)
        r = asyncio.run(p.by_isbn("9780531100561"))
        self.assertEqual((r["title"], r["author"], r["status"]), ("Growth of Cities", "Hanmer", "ok"))
        f.mode = ""
        p.google_back = 0
        self.assertEqual(self.ask(p, "Some Other Book", "Nobody")["status"], "no_match")

    def test_booksrun_used_up(self):
        f, p = fake_prices()
        f.mode = "spent"
        self.assertEqual(self.ask(p, "Effective Practices", "Bredekamp"), {"status": "limit", "kept": False, "editions": 2, "checked": 0, "isbn": "9780138049546"})
        n = sum("booksrun" in c for c in f.calls)
        r = asyncio.run(p.by_isbn("9780138049546"))
        self.assertEqual((r["status"], r["message"]), ("error", "BooksRun's lookup limit is reached"))
        self.assertEqual(sum("booksrun" in c for c in f.calls), n)       # not asked again for a while

    def test_shelves_leave_lookups_for_barcodes(self):
        f, p = fake_prices()
        with mock.patch("prices.SHELF_MOST", 1):
            r = self.ask(p, "Effective Practices", "Bredekamp")
        self.assertEqual((r["status"], r["kept"], r["isbn"]), ("limit", True, "9780138049546"))
        self.assertEqual(asyncio.run(p.by_isbn("9780138049546"))["status"], "ok")

    def test_isbn_only_leaves_booksrun_alone(self):
        f, p = fake_prices()
        r = asyncio.run(p.by_title("Effective Practices", "Bredekamp", offers=False))
        self.assertEqual((r["status"], r["isbn"]), ("isbn", "9780138049546"))
        self.assertFalse([c for c in f.calls if "booksrun" in c])

    def test_repeat_uses_cache(self):
        f, p = fake_prices()

        async def twice():
            await p.by_title("Effective Practices", "Bredekamp")
            n = len(f.calls)
            await p.by_title("effective practices", "BREDEKAMP")
            return n, len(f.calls)
        self.assertEqual(*asyncio.run(twice()))

    def test_keys_not_logged(self):
        f, p = fake_prices()
        with self.assertLogs(level="DEBUG") as log:
            logging.info("start")
            self.ask(p, "Effective Practices", "Bredekamp")
        self.assertNotIn("KEY", "".join(log.output))


class Running:
    def __init__(self, prices, password=PW, port=None):
        if not port:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        self.port, self.url = port, f"http://localhost:{port}"
        app = build(prices, self.url, password, SECRET, port, callbacks=(CB,)).streamable_http_app()
        self.srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        self.t = threading.Thread(target=self.srv.run, daemon=True)
        self.t.start()
        while not self.srv.started:
            time.sleep(.02)

    def stop(self):
        self.srv.should_exit = True
        self.t.join(5)


class Store:
    tokens = client = None
    async def get_tokens(self): return self.tokens
    async def set_tokens(self, t): self.tokens = t
    async def get_client_info(self): return self.client
    async def set_client_info(self, c): self.client = c


async def session(url, store, use, password=PW):
    """A real MCP client: discovers the login, registers, signs in like a person would, then runs use(session)."""
    got = {}

    async def browser(link):
        async with httpx.AsyncClient(follow_redirects=False) as c:
            r = await c.get(link)
            page = await c.get(r.headers["location"])
            tok = re.search(r'name=r value="([^"]+)"', page.text).group(1)
            r = await c.post(url + "/login", data={"r": tok, "password": password})
            got.update({k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()})

    async def callback():
        return got["code"], got.get("state")
    a = OAuthClientProvider(url + "/mcp", OAuthClientMetadata(client_name="Claude", redirect_uris=[CB], scope="prices", token_endpoint_auth_method="none"), store, browser, callback)
    async with streamablehttp_client(url + "/mcp", auth=a) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await use(s)


async def value(s):
    r = await s.call_tool("value_titles", {"books": [{"title": "Effective Practices", "author": "Bredekamp"}, {"title": "The Cookie Cookbook"}]})
    return json.loads(r.content[0].text)["results"]


class Login(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Running(fake_prices()[1])

    @classmethod
    def tearDownClass(cls):
        cls.s.stop()

    def register(self, uri=CB, **kw):
        return httpx.post(self.s.url + "/register", json={"client_name": "x", "redirect_uris": [uri], "token_endpoint_auth_method": "none", **kw})

    def start(self, client_id, **kw):
        ch = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 50).digest()).decode().rstrip("=")
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": CB, "code_challenge": ch, "code_challenge_method": "S256", "state": "st", "scope": "prices", **kw}
        return httpx.get(self.s.url + "/authorize", params=q)

    def code(self, cid):
        tok = parse_qs(urlparse(self.start(cid).headers["location"]).query)["r"][0]
        r = httpx.post(self.s.url + "/login", data={"r": tok, "password": PW})
        return parse_qs(urlparse(r.headers["location"]).query)["code"][0]

    def trade(self, cid, code, verifier="v" * 50):
        return httpx.post(self.s.url + "/token", data={"grant_type": "authorization_code", "client_id": cid, "code": code, "redirect_uri": CB, "code_verifier": verifier})

    def test_real_client_end_to_end(self):
        store = Store()
        r = asyncio.run(session(self.s.url, store, value))
        self.assertEqual((r[0]["best"]["good"], r[1]["status"]), (73.23, "no_isbn"))

        async def tools(s):
            many = await s.call_tool("value_titles", {"books": [{"title": "x"}] * 26})
            return [t.name for t in (await s.list_tools()).tools], many.isError
        self.assertEqual(asyncio.run(session(self.s.url, store, tools)), (["value_titles", "value_isbn", "value_sold"], True))

    def test_closed_without_login(self):
        self.assertEqual(httpx.get(self.s.url + "/health").text, "ok")
        for h in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer a.b"}):
            r = httpx.post(self.s.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h)
            self.assertEqual(r.status_code, 401)

    def test_only_claude_may_register(self):
        self.assertEqual(self.register("https://evil.example/cb").status_code, 400)
        self.assertEqual(auth.CALLBACKS, ("https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback"))

    def test_code_works_once_and_needs_its_verifier(self):
        cid = self.register().json()["client_id"]
        c = self.code(cid)
        self.assertEqual(self.trade(cid, c, "w" * 50).status_code, 400)
        self.assertEqual(self.trade(cid, c).status_code, 200)
        self.assertEqual(self.trade(cid, c).status_code, 400)
        self.assertEqual(self.trade(self.register().json()["client_id"], self.code(cid)).status_code, 400)

    def test_refresh_and_token_kinds(self):
        cid = self.register().json()["client_id"]
        t = self.trade(cid, self.code(cid)).json()
        r = httpx.post(self.s.url + "/token", data={"grant_type": "refresh_token", "client_id": cid, "refresh_token": t["refresh_token"]})
        self.assertEqual(r.status_code, 200)
        r = httpx.post(self.s.url + "/mcp", json={}, headers={"Authorization": "Bearer " + t["refresh_token"]})
        self.assertEqual(r.status_code, 401)     # a refresh token is not a pass

    def test_secret_client(self):
        c = self.register(token_endpoint_auth_method="client_secret_post").json()
        code = self.code(c["client_id"])
        d = {"grant_type": "authorization_code", "client_id": c["client_id"], "code": code, "redirect_uri": CB, "code_verifier": "v" * 50}
        self.assertEqual(httpx.post(self.s.url + "/token", data={**d, "client_secret": "wrong"}).status_code, 401)
        self.assertEqual(httpx.post(self.s.url + "/token", data={**d, "client_secret": c["client_secret"]}).status_code, 200)

    def test_expired_and_forged(self):
        s = auth.Signer("a")
        self.assertIsNone(s.read("access", s.make("access", {}, -1)))
        self.assertIsNone(s.read("access", s.make("code", {}, 60)))
        self.assertIsNone(s.read("access", auth.Signer("b").make("access", {}, 60)))

    def test_wrong_passwords_lock(self):
        s = Running(fake_prices()[1])
        try:
            cid = httpx.post(s.url + "/register", json={"redirect_uris": [CB], "token_endpoint_auth_method": "none"}).json()["client_id"]
            r = httpx.get(s.url + "/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": CB, "code_challenge": "x" * 43, "code_challenge_method": "S256"})
            tok = parse_qs(urlparse(r.headers["location"]).query)["r"][0]
            codes = [httpx.post(s.url + "/login", data={"r": tok, "password": "guess"}).status_code for _ in range(9)]
            self.assertEqual(codes, [401] * 8 + [429])
            self.assertEqual(httpx.post(s.url + "/login", data={"r": tok, "password": PW}).status_code, 429)
        finally:
            s.stop()

    def test_restart_keeps_login_new_password_ends_it(self):
        s, store = Running(fake_prices()[1]), Store()
        asyncio.run(session(s.url, store, value))
        s.stop()
        call = lambda: httpx.post(s.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={  # noqa: E731
            "Authorization": "Bearer " + store.tokens.access_token, "Accept": "application/json, text/event-stream"}).status_code
        s = Running(fake_prices()[1], port=s.port)
        self.assertEqual(call(), 200)
        s.stop()
        s = Running(fake_prices()[1], "another long password", s.port)
        self.assertEqual(call(), 401)
        s.stop()


async def live():
    import os
    from pathlib import Path

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3] / ".env", override=True)
    s = Running(Prices(os.environ["GOOGLE_BOOKS_API_KEY"], os.environ["BOOKSRUN_API_KEY"]))
    books = [b.split("|") for b in ("Effective Practices in Early Childhood Education|", "The Curious Writer|Ballenger", "Swallows & Martins|Angela Turner, Chris Rose",
             "Rescued by the U.S. Coast Guard|Noble", "The Cookie Cookbook|Clem", "Zoo|James Patterson", "44 Charles Street|Danielle Steel", "Outliers|Malcolm Gladwell",
             "Macroeconomics|Colander", "Mormon America|Ostling", "Heartsblood|", "Stocking Up|Rodale Press", "The Bellwether Revivals|Benjamin Wood", "Vocal Power|Arthur Samuel Joseph",
             "Emergency!|Mark Brown, M.D.", "Mind Over Medicine|Lissa Rankin, M.D.", "The President's Daughter|James Patterson, Bill Clinton", "Niềm Vui Tin Mừng|",
             "Power Plants|Kim O'Neill, Byron Murray", "Einstein|Walter Isaacson")]

    async def use(m):
        t = time.time()
        r = await m.call_tool("value_titles", {"books": [{"title": a, "author": b} for a, b in books]})
        for (a, _), x in zip(books, json.loads(r.content[0].text)["results"]):
            b = x.get("best")
            print(f"{a:50} {x['status']:9}", f"up to ${b['good']:.2f} ({b['year']}, {b['isbn']}), low ${x['low']:.2f}, {x['checked']} of {x['editions']}{' UNSURE' if x['unsure'] else ''}" if b else x.get("message", ""))
        print(f"{len(books)} books in {time.time() - t:.1f}s")
        print((await m.call_tool("value_isbn", {"isbn": "9780138049546"})).content[0].text)
    await session(s.url, Store(), use)
    s.stop()


if __name__ == "__main__":
    if "--live" in sys.argv:
        asyncio.run(live())
    else:
        unittest.main()
