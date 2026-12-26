"""python -m unittest test_web      No keys, no internet: Claude and the price services are stand-ins."""
import asyncio
import json
import tempfile
import time
import unittest
from types import SimpleNamespace as NS

import anthropic
import httpx
from starlette.testclient import TestClient

import web

PW, SECRET, H, JPG = "correct horse battery", "s" * 40, {"X-Scanner": "1"}, b"\xff\xd8\xff" + b"0" * 50


class Prices:
    async def by_isbn(self, isbn):
        return {"status": "ok", "isbn": isbn, "title": "T", "author": "A", "year": "2020", "offer": {"average": 6, "good": 9, "new": 12}}

    async def by_title(self, title, author, offers=True):
        return {"status": "no_match", "asked": title}

    async def sold(self, isbn, title, author):
        return {"status": "none", "count": 0, "left": 5}


class Claude:
    """Stands in for AsyncAnthropic().messages.stream(...)."""
    def __init__(self, text="1|Zoo|Patterson|S|\nEND|0", stop="end_turn", error=None, tokens=(5000, 6000), wait=0):
        self.text, self.stop, self.error, self.usage, self.wait, self.calls = text, stop, error, NS(input_tokens=tokens[0], output_tokens=tokens[1]), wait, []
        self.messages = NS(stream=self.stream)

    def stream(self, **kw):
        self.calls.append(kw)
        return self

    async def __aenter__(self):
        if self.error:
            raise self.error
        self.current_message_snapshot = NS(usage=self.usage)
        return self

    async def __aexit__(self, *_):
        return False

    @property
    def text_stream(self):
        async def go():
            for i in range(0, len(self.text), 9):
                if self.wait:
                    await asyncio.sleep(self.wait)
                yield self.text[i:i + 9]
        return go()

    async def get_final_message(self):
        return NS(usage=self.usage, stop_reason=self.stop)


def api_error(kind, status, text):
    return kind(text, response=httpx.Response(status, request=httpx.Request("POST", "http://x")), body=None)


class Web(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def app(self, claude=None, limit=10.0, signed=True, **kw):
        c = TestClient(web.build(Prices(), claude, self.dir, PW, SECRET, limit, https=False, **kw), follow_redirects=False)
        if signed:
            self.assertEqual(c.post("/login", data={"password": PW}).status_code, 303)
        return c

    def read(self, c, kind="shelf", files=None):
        r = c.post("/api/read/" + kind, headers=H, files=files or [("image", ("0.jpg", JPG, "image/jpeg"))])
        return r, [json.loads(x) for x in r.text.splitlines()] if r.status_code == 200 else r.json()

    # ---- the door
    def test_shelf_photos_are_kept_and_closed(self):
        c = self.app()
        n = c.post("/api/photos", content=JPG, headers=H).json()["id"]
        r = c.get("/_blob/" + n)
        self.assertEqual((r.status_code, r.content, r.headers["content-type"]), (200, JPG, "image/jpeg"))
        self.assertIn("private", r.headers["cache-control"])
        self.assertEqual(self.app().get("/_blob/" + n).status_code, 200)            # survives a restart
        out = self.app(signed=False)
        self.assertEqual([out.get("/_blob/" + n).status_code, out.post("/api/photos", content=JPG, headers=H).status_code, out.delete("/api/photos/" + n, headers=H).status_code], [401] * 3)
        self.assertEqual(c.post("/api/photos", content=JPG).status_code, 403)         # no X-Scanner header
        self.assertEqual(c.post("/api/photos", content=b"<svg onload=alert(1)>", headers=H).status_code, 400)
        self.assertEqual(c.post("/api/photos", content=JPG + b"0" * web.MAX_PHOTO, headers=H).status_code, 413)
        for bad in ("..%2f..%2fetc%2fpasswd", "a" * 31, "A" * 32):
            self.assertEqual(c.get("/_blob/" + bad).status_code, 404)
            self.assertIn(c.delete("/api/photos/" + bad, headers=H).status_code, (404, 405))
        self.assertTrue(c.delete("/api/photos/" + n, headers=H).json()["deleted"])
        self.assertEqual(c.get("/_blob/" + n).status_code, 404)

    def test_photo_storage_has_a_limit(self):
        c, was = self.app(), web.MAX_PHOTOS
        self.addCleanup(setattr, web, "MAX_PHOTOS", was)
        web.MAX_PHOTOS = 1
        self.assertEqual([c.post("/api/photos", content=JPG, headers=H).status_code for _ in range(2)], [200, 507])

    def test_closed_without_password(self):
        c = self.app(Claude(), signed=False)
        self.assertIn("Password", c.get("/").text)
        self.assertNotIn("SHELF_PROMPT", c.get("/").text)
        for m, u in (("GET", "/api/data"), ("POST", "/api/data/cart/a"), ("POST", "/api/prices/value_isbn"), ("POST", "/api/read/shelf"), ("GET", "/api/use")):
            self.assertEqual(c.request(m, u, headers=H).status_code, 401, u)

    def test_wrong_passwords_lock_but_signed_in_phones_stay(self):
        c = self.app()
        other = TestClient(c.app, follow_redirects=False)
        self.assertEqual([other.post("/login", data={"password": "nope"}).status_code for _ in range(9)], [401] * 8 + [429])
        self.assertEqual(other.post("/login", data={"password": PW}).status_code, 429)
        self.assertEqual(c.get("/api/data", headers=H).status_code, 200)

    def test_forged_old_and_other_password_cookies(self):
        c = self.app(signed=False)
        door = c.app.state.door
        old = str(int(time.time()) - 5)
        for bad in ("", "x", f"{int(time.time()) + 999}.abc", f"{old}.{door._sign(old)}", web.Door("another password", SECRET).ticket(), "é.é"):
            c.cookies.clear()
            self.assertEqual(c.get("/api/data", headers={**H, "Cookie": f"scanner={bad}".encode()}).status_code, 401, bad)

    def test_cookie_flags_and_other_sites(self):
        c = TestClient(web.build(Prices(), None, self.dir, PW, SECRET), follow_redirects=False)
        k = c.post("/login", data={"password": PW + " "}).headers["set-cookie"]
        self.assertTrue(all(x in k for x in ("HttpOnly", "Secure", "SameSite=lax")), k)
        self.assertEqual(self.app().get("/api/data").status_code, 403)

    def test_page(self):
        t = self.app().get("/").text
        self.assertLess(t.index("/web.js"), t.index("cdn.jsdelivr.net/npm/zxing"))
        self.assertNotIn(PW, t)

    # ---- the shared list
    def test_two_phones_change_one_shelf(self):
        c = self.app()
        w = lambda p, b: c.post("/api/data/" + p, headers=H, json=b)  # noqa: E731
        w("shelves/a", {"set": {"books": [{"t": "A", "st": ""}, {"t": "B", "st": ""}], "name": "x"}})
        w("shelves/a", {"changes": [[["books", 0, "st"], "got"]]})
        r = w("shelves/a", {"changes": [[["books", 1, "st"], "skip"], [["name"]]]}).json()
        self.assertEqual(r["data"], {"books": [{"t": "A", "st": "got"}, {"t": "B", "st": "skip"}]})
        self.assertEqual(w("shelves/a", {"changes": [[["books", 7, "st"], "x"]]}).status_code, 409)
        first = c.get("/api/data", headers=H).json()
        self.assertTrue(first["all"])
        w("cart/b", {"set": {"t": "New"}})
        w("shelves/a", {"set": None})
        later = c.get("/api/data?since=" + first["now"], headers=H).json()
        self.assertEqual((later["all"], {k: v["data"] for k, v in later["docs"].items()}), (False, {"cart/b": {"t": "New"}, "shelves/a": None}))
        self.assertEqual(w("shelves/a", {"changes": [[["name"], "y"]]}).json(), {"gone": True})

    def test_list_survives_restart(self):
        self.app().post("/api/data/cart/b", headers=H, json={"set": {"t": "Café"}})
        d = self.app().get("/api/data?since=deadbeef.9", headers=H).json()
        self.assertEqual((d["all"], d["docs"]["cart/b"]["data"]), (True, {"t": "Café"}))

    def test_bad_paths_and_sizes(self):
        c = self.app()
        for p in ("cart/../../x", "cart/A.B", "photo_costs/2026-12", "settings/other", "cart/" + "a" * 41):
            self.assertEqual(c.post("/api/data/" + p.replace("..", "%2e%2e"), headers=H, json={"set": {}}).status_code, 404, p)
        self.assertEqual(c.post("/api/data/cart/a", headers=H, json={"set": "text"}).status_code, 400)
        self.assertEqual(c.post("/api/data/cart/a", headers=H, json={"set": {"t": "x" * 1_100_000}}).status_code, 400)
        self.assertEqual(c.post("/api/data/cart/a", headers=H, content="{").status_code, 400)

    # ---- prices
    def test_prices(self):
        c = self.app()
        self.assertEqual(c.post("/api/prices/value_isbn", headers=H, json={"isbn": "1"}).json()["offer"]["good"], 9)
        self.assertEqual(len(c.post("/api/prices/value_titles", headers=H, json={"books": [{"title": "a"}, {"title": "b"}]}).json()["results"]), 2)
        for tool, b in (("value_titles", {"books": []}), ("value_titles", {"books": ["x"]}), ("value_titles", {"books": [{}] * 26}), ("other", {})):
            self.assertEqual(c.post("/api/prices/" + tool, headers=H, json=b).status_code, 400)

    # ---- photos
    def test_shelf_read_and_cost(self):
        k = Claude()
        c = self.app(k)
        r, out = self.read(c, files=[("image", (f"{i}.jpg", JPG, "image/jpeg")) for i in range(5)])
        self.assertEqual("".join(x.get("t", "") for x in out), k.text)
        self.assertEqual((out[-1]["end"], out[-1]["use"]), ("ok", {"spent": .07, "limit": 10.0}))
        sent = k.calls[0]["messages"][0]["content"]
        self.assertEqual([x["type"] for x in sent], ["image"] * 5 + ["text"])
        self.assertTrue(sent[-1]["text"].startswith("Image 1 is a photo of bookshelves"))

    def test_limit_is_never_passed(self):
        k = Claude(tokens=(5000, 32000))                    # as dear as a photo can get
        c = self.app(k, limit=1.0)
        codes = [self.read(c)[0].status_code for _ in range(5)]
        self.assertEqual(codes, [200, 200, 402, 402, 402])
        self.assertLessEqual(c.app.state.budget.spent(), 1.0)
        self.assertEqual(len(k.calls), 2)
        self.assertIn("photo limit", self.read(c)[1]["say"])

    def test_failures_are_explained_and_free(self):
        for e, code, word in ((api_error(anthropic.BadRequestError, 400, "Your credit balance is too low"), "sampling_disabled", "credit has run out"),
                              (api_error(anthropic.AuthenticationError, 401, "SECRETKEY"), "sampling_disabled", "key isn't working"),
                              (api_error(anthropic.RateLimitError, 429, "x"), "rate_limited", "limit"),
                              (api_error(anthropic.BadRequestError, 400, "bad image"), "image_rejected", "photo")):
            c = self.app(Claude(error=e))
            _, out = self.read(c)
            self.assertEqual(out[-1]["end"], code)
            self.assertIn(word, out[-1]["say"])
            self.assertNotIn("SECRETKEY", str(out))
            self.assertEqual(c.app.state.budget.spent(), 0)
        _, out = self.read(self.app(Claude(stop="refusal")))
        self.assertEqual(out[-1]["end"], "refused")
        _, out = self.read(self.app(Claude(stop="max_tokens")))
        self.assertTrue(out[-1]["cut"])

    def test_bad_photos_cost_nothing(self):
        k = Claude()
        c = self.app(k)
        for files in ([("image", ("a.jpg", b"<svg>", "image/jpeg"))], [("other", ("a.jpg", JPG, "image/jpeg"))]):
            self.assertEqual(self.read(c, files=files)[0].status_code, 400)
        self.assertEqual(self.read(c, "other")[0].status_code, 404)
        self.assertEqual(self.read(self.app(None))[0].status_code, 503)
        self.assertEqual((k.calls, c.app.state.budget.spent()), ([], 0))


if __name__ == "__main__":
    unittest.main()
