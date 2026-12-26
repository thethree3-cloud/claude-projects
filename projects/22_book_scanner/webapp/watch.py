"""The daily price watch: asks BooksRun again about every book seen in the last 30 days, and tells you when one climbs.

A book counts as up when its offer now covers the store price plus the smallest trade-in profit and didn't before,
or when it already did and has climbed another $1. The page's noteOffer() and watched() follow the same rules.
Only BooksRun is asked: no Claude credit, Google lookups or eBay searches.
"""
import asyncio
import copy
import logging
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

DOC, HOME = "settings/watch", ZoneInfo("America/Denver")
START_HOUR, KEEP_DAYS, MOST, STEP, SAVE_EVERY = 6, 30, 300, 1.0, 25     # MOST: BooksRun has a limit, and the store needs lookups too
FULL = {"a": "average", "g": "good", "n": "new"}
log = logging.getLogger("scanner.watch")


def num(v):
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return 0.0


def least(rules):
    """The smallest offer worth buying for."""
    r = {"cost": 2, "min": 2, **(rules or {})}
    given = str(r.get("tmin") if r.get("tmin") is not None else "").strip()
    return round(num(r["cost"]) + num(given or r["min"]), 2)


def note_offer(old, price, day, need, saved=0.0):
    """One new offer for one book. Returns (what to remember, whether it just climbed). saved: the offer when it was scanned."""
    it = copy.deepcopy(old) if old else {"was": num(saved), "h": []}
    if not it["h"] or it["h"][-1][1] != price:
        it["h"] = (it["h"] + [[day, price]])[-40:]
    it["p"], it["c"], was = price, day, it["was"]
    if price < need:
        if was >= need:
            it["was"] = price
        it.pop("up", None)
        return it, False
    if price > was if was < need else price >= was + STEP:
        it["up"], it["was"] = {"from": was, "to": price, "d": day}, price
        return it, True
    if "up" in it:
        it["up"]["to"] = price
    return it, False


def watched(docs, now_ms):
    """Books to check, best prospects first: {isbn: {t, w, e, k, saved}}. e = the ISBN came from this copy's barcode."""
    cut, out = now_ms - KEEP_DAYS * 86400e3, {}
    data = {p: d["data"] for p, d in docs.items() if isinstance(d.get("data"), dict)}
    cart = [c for p, c in data.items() if p.startswith("cart/")]
    for c in cart:
        if c.get("isbn") and not c.get("own") and not c.get("sale") and num(c.get("at")) > cut:
            k = c.get("cond") if c.get("cond") in FULL else "g"
            out[c["isbn"]] = {"t": str(c.get("t") or "")[:160], "w": "In your cart", "e": 1, "k": k, "saved": num((c.get("br") or {}).get(k))}
    done = {c.get("src") for c in cart}
    shelves = sorted(((p[8:], s) for p, s in data.items() if p.startswith("shelves/") and num(s.get("at")) > cut), key=lambda x: -num(x[1]["at"]))
    for sid, s in shelves:
        for i, b in enumerate(s.get("books") or []):
            o = b.get("o") or {}
            if o.get("i") and o.get("s") not in ("isbn", "limit") and b.get("st") != "got" and f"{sid}/{i}" not in done and o["i"] not in out:
                out[o["i"]] = {"t": str(b.get("t") or "")[:160], "w": f"{s.get('name') or 'Shelf'}, row {b.get('r')}, book {b.get('n')}", "e": 0, "k": "g", "saved": num(o.get("g"))}
    return dict(sorted(out.items(), key=lambda x: (-x[1]["e"], -x[1]["saved"]))[:MOST])


def letter(ups, url=""):
    n = len(ups)
    lines = [f"{n} book{'' if n == 1 else 's'} went up enough to buy.", ""]
    for it in ups:
        lines += [it["t"] or "Untitled book", f"  BooksRun: ${it['up']['from']:.2f} -> ${it['up']['to']:.2f}", f"  Last seen: {it['w']}",
                  "  This copy's barcode was scanned." if it["e"] else "  Likely edition only. Scan the barcode before you buy.", ""]
    return f"Book scanner: {n} to pick up", "\n".join(lines + ([f"Open the list: {url}/#pull"] if url else []))


def mailer(user, password, to, host="smtp.gmail.com", port=587, smtp=smtplib.SMTP):
    def send(subject, text):
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = subject, user, to
        m.set_content(text)
        with smtp(host, port, timeout=30) as s:
            s.starttls()
            s.login(user, password)
            s.send_message(m)
    return send


class Watch:
    def __init__(self, store, prices, send=None, url="", pause=.5, now=time.time):
        self.store, self.prices, self.send, self.url, self.pause, self.now = store, prices, send, url, pause, now
        self.busy, self.tried = False, 0

    def doc(self):
        return self.store.docs.get(DOC, {}).get("data") or {"items": {}}

    def today(self):
        return datetime.fromtimestamp(self.now(), HOME).strftime("%Y-%m-%d")

    async def _save(self, got, books, ups, **more):
        """Applied to the list as it is now, so a book dismissed on a phone during the check stays dismissed."""
        d, need, day = copy.deepcopy(self.doc()), least((self.store.docs.get("settings/main") or {}).get("data")), self.today()
        for isbn, price in got.items():
            b = books[isbn]
            it, up = note_offer(d["items"].get(isbn), price, day, need, b["saved"])
            d["items"][isbn] = {**it, "t": b["t"], "w": b["w"], "e": b["e"]}
            if up:
                ups[isbn] = d["items"][isbn]
        d["items"] = {i: x for i, x in d["items"].items() if i in books}
        d.update(more)
        await self.store.write(DOC, {"set": d})

    async def run(self, again=False):
        """Check every watched book not yet checked today (or all of them, with again)."""
        if self.busy:
            return
        self.busy, self.tried = True, self.now()
        try:
            books, day = watched(self.store.docs, self.now() * 1000), self.today()
            seen = self.doc()["items"]
            todo = [i for i in books if again or seen.get(i, {}).get("c") != day]
            got, ups, fails, n, problem = {}, {}, 0, 0, ""
            for isbn in todo:
                try:
                    o = await self.prices.offer(isbn, fresh=True)
                    got[isbn], fails, n = num((o or {}).get(FULL[books[isbn]["k"]])), 0, n + 1
                except Exception as e:                     # BooksRun is down or says slow down: stop, and carry on later
                    fails += 1
                    kinds = {c.__name__ for c in type(e).__mro__}
                    problem = str(e)[:80] if "ServiceError" in kinds else "BooksRun could not be checked"
                    fails = 3 if "LimitReached" in kinds else fails
                    if fails == 3:
                        break
                if len(got) >= SAVE_EVERY:
                    await self._save(got, books, ups, going=[n, len(todo), int(self.now() * 1000)])
                    got = {}
                await asyncio.sleep(self.pause)
            done = fails < 3
            await self._save(got, books, ups, going=None, at=int(self.now() * 1000), n=len(books), mail=bool(self.send),
                             problem="" if done else problem, **({"done": day} if done else {}))
            # Kept until it is really sent, so a failed email goes out with the next check.
            d = copy.deepcopy(self.doc())
            wait = [i for i in dict.fromkeys([*d.get("unsent", []), *ups]) if d["items"].get(i, {}).get("up")]
            if self.send and wait:
                try:
                    await asyncio.to_thread(self.send, *letter([d["items"][i] for i in wait], self.url))
                    wait = []
                except Exception as e:
                    log.error("alert email failed: %s", type(e).__name__)
                    await self.store.write(DOC, {"changes": [[["problem"], "The alert email could not be sent"]]})
            if wait != d.get("unsent", []):
                await self.store.write(DOC, {"changes": [[["unsent"], wait if self.send else []]]})
        finally:
            self.busy = False

    async def daily(self):
        """Runs once a day from 6 AM, whenever the app is awake; tries again an hour after a problem."""
        while True:
            try:
                hour = datetime.fromtimestamp(self.now(), HOME).hour
                if hour >= START_HOUR and self.doc().get("done") != self.today() and self.now() - self.tried > 3600:
                    await self.run()
            except Exception:
                log.exception("price watch")
            await asyncio.sleep(60)
