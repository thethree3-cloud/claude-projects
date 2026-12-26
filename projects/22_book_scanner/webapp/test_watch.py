"""python -m unittest test_watch      No keys, no internet: BooksRun and email are stand-ins."""
import asyncio
import tempfile
import unittest

import web
from starlette.testclient import TestClient
from test_web import PW, SECRET, H
from watch import Watch, least, mailer, note_offer, watched

NOW = 1_798_300_800.0                      # Dec 26 2026, 9 AM in Utah
DAY = 86400
A, B, C = "9780138049546", "9780531100561", "9780878576135"


class ServiceError(Exception):
    pass


class Run:
    """BooksRun: a Good offer per ISBN, or an error."""
    def __init__(self, **_):
        self.good, self.asked, self.down = {}, [], False

    async def offer(self, isbn, fresh=False):
        assert fresh
        self.asked.append(isbn)
        if self.down:
            raise ServiceError("BooksRun limit reached. Try again later")
        g = self.good.get(isbn)
        return None if g is None else {"average": g / 2, "good": g, "new": g + 1}


def shelf(*books, at=NOW, name="Shelf 1"):
    return {"at": at * 1000, "name": name, "books": [{"t": t, "a": "", "r": 1, "n": n + 1, "st": st, "o": {"g": g, "lo": g, "i": i}} for n, (t, i, g, st) in enumerate(books)]}


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.store, self.run_, self.mail, self.t = web.Store(t.name), Run(), [], NOW
        self.dir = t.name
        self.w = Watch(self.store, self.run_, lambda s, b: self.mail.append((s, b)), "https://x", 0, lambda: self.t)

    def put(self, path, v):
        asyncio.run(self.store.write(path, {"set": v}))

    def go(self, **k):
        asyncio.run(self.w.run(**k))
        return self.w.doc()

    def test_rules(self):
        self.assertEqual(least(None), 4)
        self.assertEqual(least({"cost": "1.50", "min": "2", "tmin": "0.5"}), 2)
        self.assertEqual(least({"cost": 2, "min": 2, "tmin": 0}), 2)
        self.assertEqual(least({"cost": 2, "min": 3, "tmin": ""}), 5)
        it, up = note_offer(None, 2.98, "d1", 4, 2.98)
        self.assertFalse(up)
        it, up = note_offer(it, 9.5, "d2", 4)
        self.assertTrue(up)
        self.assertEqual(it["up"], {"from": 2.98, "to": 9.5, "d": "d2"})
        it, up = note_offer(it, 9.9, "d3", 4)
        self.assertFalse(up)                        # told once; small moves only update the price shown
        self.assertEqual(it["up"]["to"], 9.9)
        it, up = note_offer(it, 10.5, "d4", 4)
        self.assertTrue(up)                         # another $1
        it, up = note_offer(it, 1, "d5", 4)
        self.assertNotIn("up", it)                  # fell back: off the list
        self.assertTrue(note_offer(it, 5, "d6", 4)[1])
        self.assertFalse(note_offer(None, 6, "d1", 4, 6)[1])     # already good when scanned

    def test_climb_is_told_once(self):
        self.put("shelves/s1", shelf(("Skipped one", A, 2, "skip"), ("Flat", B, .3, ""), ("Picked up", C, 1, "got")))
        self.run_.good = {A: 9.5, B: .3, C: 50}
        d = self.go()
        self.assertEqual(sorted(self.run_.asked), [A, B])
        self.assertEqual(d["items"][A]["up"]["from"], 2)
        self.assertEqual((d["done"], d["n"], d["going"], d["problem"]), ("2026-12-26", 2, None, ""))
        self.assertEqual(len(self.mail), 1)
        self.assertIn("$2.00 -> $9.50", self.mail[0][1])
        self.assertIn("Shelf 1, row 1, book 1", self.mail[0][1])
        self.assertNotIn("Flat", self.mail[0][1])
        self.go()
        self.assertEqual(len(self.run_.asked), 2)   # already checked today
        self.t += DAY
        self.go()
        self.assertEqual((len(self.run_.asked), len(self.mail)), (4, 1))

    def test_what_is_watched(self):
        self.put("shelves/new", shelf(("Same book", A, 1, ""), ("In cart", B, 1, "")))
        self.put("shelves/old", shelf(("Same book", A, 9, ""), ("Too old", C, 1, ""), at=NOW - 31 * DAY))
        self.put("cart/c1", {"isbn": B, "t": "In cart", "src": "new/1", "at": NOW * 1000, "cond": "a", "br": {"a": 1, "g": 2, "n": 3}})
        self.put("cart/c2", {"isbn": C, "t": "Bought", "own": 1, "at": NOW * 1000})
        got = watched(self.store.docs, NOW * 1000)
        self.assertEqual(list(got), [B, A])         # scanned barcodes first
        self.assertEqual((got[B]["e"], got[B]["k"], got[B]["saved"], got[A]["saved"]), (1, "a", 1, 1))
        self.run_.good = {A: 1, B: 20}
        self.assertEqual(self.go()["items"][B]["p"], 10)        # the offer for its condition

    def test_limit_stops_at_once(self):
        class LimitReached(ServiceError):
            pass

        async def spent(isbn, fresh=False):
            self.run_.asked.append(isbn)
            raise LimitReached("BooksRun's lookup limit is reached")
        self.run_.offer = spent
        self.put("shelves/s1", shelf(("One", A, 1, ""), ("Two", B, 1, "")))
        self.assertIn("limit is reached", self.go()["problem"])
        self.assertEqual(len(self.run_.asked), 1)

    def test_unpriced_books_are_not_called_climbers(self):
        s = shelf(("ISBN only", A, 0, ""), ("Priced", B, 1, ""))
        s["books"][0]["o"] = {"s": "isbn", "i": A}
        self.put("shelves/s1", s)
        self.assertEqual(list(watched(self.store.docs, NOW * 1000)), [B])

    def test_uses_your_minimum(self):
        self.put("settings/main", {"cost": "1.50", "min": "2", "tmin": "0.5"})
        self.put("shelves/s1", shelf(("Cheap", A, 1.5, "")))
        self.run_.good = {A: 2}
        self.assertIn("up", self.go()["items"][A])

    def test_booksrun_down_carries_on_later(self):
        self.put("shelves/s1", shelf(*[(f"Book {i}", f"97800000000{i:02}", 0, "") for i in range(30)]))
        self.run_.down = True
        d = self.go()
        self.assertEqual(len(self.run_.asked), 3)
        self.assertNotIn("done", d)
        self.assertIn("limit reached", d["problem"])
        self.assertIsNone(d["going"])
        self.run_.down = False
        self.assertEqual(self.go()["done"], "2026-12-26")

    def test_dismissed_on_a_phone_stays_dismissed(self):
        self.put("shelves/s1", shelf(("Up", A, 1, "")))
        self.run_.good = {A: 9}
        self.go()
        asyncio.run(self.store.write("settings/watch", {"changes": [[["items", A, "up", "x"], 1]]}))
        self.t += DAY
        self.assertEqual(self.go()["items"][A]["up"]["x"], 1)
        self.run_.good[A] = 12
        self.t += DAY
        self.assertNotIn("x", self.go()["items"][A]["up"])      # climbed again: told again

    def test_failed_email_goes_out_next_time(self):
        self.put("shelves/s1", shelf(("Up", A, 1, "")))
        self.run_.good, good = {A: 9}, self.w.send

        def fail(*_):
            raise OSError
        self.w.send = fail
        with self.assertLogs("scanner.watch", "ERROR"):
            d = self.go()
        self.assertEqual((d["unsent"], d["problem"]), ([A], "The alert email could not be sent"))
        self.w.send = good
        self.t += DAY
        self.assertEqual((self.go()["unsent"], len(self.mail)), ([], 1))

    def test_no_email_set_up(self):
        self.w.send = None
        self.put("shelves/s1", shelf(("Up", A, 1, "")))
        self.run_.good = {A: 9}
        self.assertFalse(self.go()["mail"])

    def test_mailer(self):
        did = []

        class Smtp:
            def __init__(self, *a, **k): did.append(a)
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def starttls(self): did.append("tls")
            def login(self, *a): did.append(a)
            def send_message(self, m): did.append((m["To"], m["Subject"]))
        mailer("me@x.com", "pw", "a@x.com, b@x.com", smtp=Smtp)("Hi", "text")
        self.assertEqual(did, [("smtp.gmail.com", 587), "tls", ("me@x.com", "pw"), ("a@x.com, b@x.com", "Hi")])

    def test_daily_starts_after_six(self):
        self.put("shelves/s1", shelf(("Up", A, 1, "")))

        async def look(t):
            self.t = t
            job = asyncio.create_task(self.w.daily())
            await asyncio.sleep(.05)
            job.cancel()
        asyncio.run(look(NOW - 4 * 3600))            # 5 AM
        self.assertEqual(self.run_.asked, [])
        asyncio.run(look(NOW - 3 * 3600 + 60))       # 6:01 AM
        self.assertEqual(self.run_.asked, [A])

    def test_check_now_button(self):
        with TestClient(web.build(self.run_, None, self.dir, PW, SECRET, https=False, pause=0)) as c:
            self.assertEqual(c.post("/api/watch", headers=H).status_code, 401)
            c.post("/login", data={"password": PW})
            self.assertEqual(c.post("/api/watch").status_code, 403)
            self.assertIn("Checking", c.post("/api/watch", headers=H).json()["say"])
            r = c.post("/api/watch", headers=H)
            self.assertIn("lready checking" if r.status_code == 200 else "just checked", r.json()["say"])


if __name__ == "__main__":
    unittest.main()
