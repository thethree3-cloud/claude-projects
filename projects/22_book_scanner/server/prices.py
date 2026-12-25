"""Book lookups: spine title -> likely ISBNs (Google Books) -> buyback offers (BooksRun).

The API keys travel only to those two services. They never appear in results, errors or logs.
"""
import asyncio
import logging
import re
import time
import unicodedata

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)      # its INFO lines print full URLs, BooksRun's key included
logging.getLogger("httpcore").setLevel(logging.WARNING)

GOOGLE = "https://www.googleapis.com/books/v1/volumes"
BOOKSRUN = "https://booksrun.com/api/price/sell/"
MAX_BOOKS, MAX_ISBNS = 25, 8
DAY = 86400


class ServiceError(Exception):
    """A message that is safe to show."""


def words(s):
    s = "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if unicodedata.category(c) != "Mn")
    s = s.replace("&", " and ").replace("'", "").replace("’", "")
    return [w for w in re.sub(r"[^\w]+", " ", s).split() if w not in ("the", "a", "an", "and")]


def isbn13(raw):
    s = re.sub(r"[^0-9X]", "", str(raw or "").upper())
    check = lambda d: (10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(d)) % 10) % 10  # noqa: E731
    if re.fullmatch(r"97[89]\d{10}", s):
        return s if check(s[:12]) == int(s[12]) else None
    if re.fullmatch(r"\d{9}[\dX]", s):
        if sum((10 if c == "X" else int(c)) * (10 - i) for i, c in enumerate(s)) % 11:
            return None
        return "978" + s[:9] + str(check("978" + s[:9]))
    return None


# Books about a book, and codes sold with one: their offers say nothing about the book on the shelf.
NOT_THE_BOOK = set("workbook study guide manual companion summary analysis instructor instructors solutions test bank access card mylab bundle package".split())


def same_title(spine, title, subtitle=""):
    """Every spine word is in the full title, and the main title is about the spine's words."""
    main, _, rest = str(title).partition(":")
    want, main, rest = words(spine), words(main), words(rest) + words(subtitle)
    if not want or not set(want) <= set(main + rest):
        return False
    extra = [w for w in main if w not in want]
    if NOT_THE_BOOK & set(extra) or len(extra) > (1 if len(want) == 1 else 3):
        return False
    return len(main) - len(extra) >= len(extra)     # rejects "The Penguin Gladwell: Outliers, ..." for Outliers


class Cache:
    def __init__(self, seconds, size=20000):
        self.seconds, self.size, self.data = seconds, size, {}

    def get(self, k):
        hit = self.data.get(k)
        return hit[1] if hit and hit[0] > time.time() else None

    def put(self, k, v):
        if len(self.data) >= self.size:
            self.data.pop(next(iter(self.data)))
        self.data[k] = (time.time() + self.seconds, v)


class Prices:
    def __init__(self, google_key, booksrun_key, client=None):
        self.google_key, self.booksrun_key = google_key, booksrun_key
        self.http = client or httpx.AsyncClient(timeout=12, headers={"User-Agent": "book-lookup/1.0"})
        self.google_gate, self.booksrun_gate = asyncio.Semaphore(4), asyncio.Semaphore(4)
        self.editions_seen, self.offers_seen = Cache(30 * DAY), Cache(DAY // 2)

    async def _json(self, gate, name, url, **kw):
        for attempt in range(3):
            try:
                async with gate:
                    r = await self.http.get(url, **kw)
            except httpx.HTTPError:
                if attempt == 2:
                    raise ServiceError(f"{name} did not answer") from None
                await asyncio.sleep(1)
                continue
            if r.status_code in (429, 500, 502, 503) and attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 429:
                raise ServiceError(f"{name} limit reached. Try again later")
            if r.status_code != 200:
                raise ServiceError(f"{name} refused the request ({r.status_code})")
            try:
                return r.json()
            except ValueError:
                raise ServiceError(f"{name} sent an unreadable answer") from None

    async def _google(self, q):
        d = await self._json(self.google_gate, "Google Books", GOOGLE, headers={"X-goog-api-key": self.google_key},
                             params={"q": q, "maxResults": 20, "printType": "books", "country": "US"})
        return [v.get("volumeInfo", {}) for v in d.get("items", [])]

    async def editions(self, title, author=""):
        """Editions whose title fits the spine, newest first: [{isbn, title, author, year}]."""
        k = (" ".join(words(title)), " ".join(words(author)))
        if (hit := self.editions_seen.get(k)) is not None:
            return hit
        clean = lambda s: re.sub(r'["\\]', " ", s).strip()  # noqa: E731
        found = await self._google(f'intitle:"{clean(title)}"' + (f' inauthor:"{clean(author)}"' if author else ""))
        fits = [i for i in found if same_title(title, i.get("title", ""), i.get("subtitle", ""))]
        if not fits and author:                    # the spine may name a publisher, or only part of the author
            last = set(words(author))
            fits = [i for i in await self._google(f"{clean(title)} {clean(author)}")
                    if same_title(title, i.get("title", ""), i.get("subtitle", ""))
                    and last & set(words(" ".join(i.get("authors", [])) + " " + i.get("publisher", "")))]
        out = {}
        for i in fits:
            for y in i.get("industryIdentifiers", []):
                isbn = isbn13(y.get("identifier"))
                if isbn and re.match(r"978[01]|979", isbn):     # English-language ISBN groups
                    out.setdefault(isbn, {"isbn": isbn, "title": i.get("title", ""), "author": (i.get("authors") or [""])[0],
                                          "year": str(i.get("publishedDate", ""))[:4]})
        res = {"fits": len(fits), "authors": len({tuple(words((i.get("authors") or [""])[0])[-1:]) for i in fits}),
               "list": sorted(out.values(), key=lambda e: e["year"], reverse=True)}
        self.editions_seen.put(k, res)
        return res

    async def offer(self, isbn):
        """BooksRun's buyback offer {average, good, new} in dollars, or None if it doesn't know the ISBN."""
        if (hit := self.offers_seen.get(isbn)) is not None:
            return hit or None
        d = await self._json(self.booksrun_gate, "BooksRun", BOOKSRUN + isbn, params={"key": self.booksrun_key})
        res = d.get("result") if isinstance(d, dict) else None
        t = res.get("text") if isinstance(res, dict) else None
        if isinstance(t, dict):
            val = {k.lower(): float(t.get(k) or 0) for k in ("Average", "Good", "New")}
        elif "not found" in str(t).lower():
            val = {}
        else:                                      # e.g. a bad key: never report that as "no offer"
            raise ServiceError("BooksRun gave an unexpected answer")
        self.offers_seen.put(isbn, val)
        return val or None

    async def by_title(self, title, author=""):
        title, author = str(title or "").strip()[:200], str(author or "").strip()[:120]
        if not words(title):
            return {"status": "no_match"}
        try:
            ed = await self.editions(title, author)
            if not ed["fits"]:
                return {"status": "no_match"}
            if not ed["list"]:
                return {"status": "no_isbn"}
            some = ed["list"][:MAX_ISBNS]
            offers = await asyncio.gather(*(self.offer(e["isbn"]) for e in some))
        except ServiceError as e:
            return {"status": "error", "message": str(e)}
        rows = [{**e, "good": o["good"] if o else None} for e, o in zip(some, offers)]
        known = sorted((r for r in rows if r["good"] is not None), key=lambda r: r["good"], reverse=True)
        base = {"editions": len(ed["list"]), "checked": len(some), "unsure": not author and ed["authors"] > 1}
        if not known:
            return {"status": "no_offer", **base}
        return {"status": "ok", **base, "best": known[0], "low": known[-1]["good"]}

    async def by_isbn(self, raw):
        isbn = isbn13(raw)
        if not isbn:
            return {"status": "bad_isbn"}

        async def about():
            try:
                hit = self.editions_seen.get(isbn)
                if hit is None:
                    hit = next((i for i in await self._google(f"isbn:{isbn}")
                                if isbn in {isbn13(y.get("identifier")) for y in i.get("industryIdentifiers", [])}), {})
                    self.editions_seen.put(isbn, hit)
                return {"title": hit.get("title", ""), "author": (hit.get("authors") or [""])[0], "year": str(hit.get("publishedDate", ""))[:4]}
            except ServiceError:
                return {"title": "", "author": "", "year": ""}

        async def price():
            try:
                o = await self.offer(isbn)
                return {"status": "ok", "offer": o} if o else {"status": "no_offer"}
            except ServiceError as e:
                return {"status": "error", "message": str(e)}

        a, p = await asyncio.gather(about(), price())
        return {"isbn": isbn, **a, **p}
