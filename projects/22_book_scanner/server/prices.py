"""Book lookups: spine title -> likely ISBNs (Google Books, or Open Library when Google is used up) -> buyback offers
(BooksRun), and eBay sales (SoldComps).

Google allows 1,000 lookups a day. BooksRun has a limit too, but doesn't say how big, so shelves get at most SHELF_MOST
BooksRun lookups a day (counted since this server started) and the rest are kept for scanned barcodes.

Each API key travels only to its own service. They never appear in results, errors or logs.
"""
import asyncio
import logging
import re
import statistics
import time
import unicodedata

import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)      # its INFO lines print full URLs, BooksRun's key included
logging.getLogger("httpcore").setLevel(logging.WARNING)

GOOGLE = "https://www.googleapis.com/books/v1/volumes"
BOOKSRUN = "https://booksrun.com/api/price/sell/"
SOLDCOMPS = "https://api.sold-comps.com/v1/scrape"
OPENLIB = "https://openlibrary.org"
MAX_BOOKS, MAX_ISBNS, SHELF_MOST = 25, 3, 600
DAY = 86400


class ServiceError(Exception):
    """A message that is safe to show."""


class LimitReached(ServiceError):
    """Used up for now: asking again soon won't help."""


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


def is_sale_of(listing, title, author):
    """An eBay listing title that names this one book: its first words, plus the author when the title is short."""
    have, want = set(words(listing)), words(str(title).partition(":")[0])[:6]
    surname = author_word(author)
    if not want or not set(want) <= have or (NOT_THE_BOOK | {"lot", "signed", "autographed"}) & have - set(words(title)):
        return False
    return len(want) > 2 or not surname or surname in have


def author_word(author):
    first = words(re.split(r"[,;&/]| and ", str(author or ""))[0])
    return first[-1] if first else ""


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
    def __init__(self, google_key, booksrun_key, client=None, sold_key=""):
        self.google_key, self.booksrun_key, self.sold_key = google_key, booksrun_key, sold_key
        self.http = client or httpx.AsyncClient(timeout=12, headers={"User-Agent": "book-lookup/1.0"})
        self.google_gate, self.booksrun_gate = asyncio.Semaphore(4), asyncio.Semaphore(4)
        self.editions_seen, self.offers_seen = Cache(30 * DAY), Cache(DAY // 2)
        self.sales_seen, self.sold_gate = Cache(DAY), asyncio.Semaphore(2)
        self.google_back = self.booksrun_back = self.lib_next = 0      # when each may be asked again
        self.lib_turn, self.lib_pause, self.shelf = asyncio.Lock(), 1.05, ["", 0]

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
            if name == "Google Books" and r.status_code == 429 and "per day" in r.text.lower():
                m = re.search(r'window_start_time\W+(\d{9,11})', r.text)
                self.google_back = max(time.time() + 600, int(m[1]) + DAY if m else 0)
                raise LimitReached("Google's daily limit is reached")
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
        if self.google_back > time.time():
            raise LimitReached("Google's daily limit is reached")
        d = await self._json(self.google_gate, "Google Books", GOOGLE, headers={"X-goog-api-key": self.google_key},
                             params={"q": q, "maxResults": 20, "printType": "books", "country": "US"})
        return [v.get("volumeInfo", {}) for v in d.get("items", [])]

    async def _library(self, path, **params):
        """Open Library, at the one request a second it allows."""
        async with self.lib_turn:
            await asyncio.sleep(max(0, self.lib_next - time.time()))
            self.lib_next = time.time() + self.lib_pause
        return await self._json(self.google_gate, "Open Library", OPENLIB + path, params=params)

    async def _library_books(self, title, author):
        """Open Library's editions of a title, in the shape Google Books uses."""
        d = await self._library("/search.json", title=title, limit=5, fields="key,title,subtitle,author_name", **({"author": author} if author else {}))
        works = [w for w in d.get("docs", []) if same_title(title, w.get("title", ""), w.get("subtitle", "")) and re.fullmatch(r"/works/OL\d+W", str(w.get("key")))]
        if not works:
            return []
        w = works[0]
        out = []
        for e in (await self._library(w["key"] + "/editions.json", limit=50)).get("entries", []):
            year = re.search(r"\b(1[5-9]|20)\d\d\b", str(e.get("publish_date", "")))
            out.append({"title": w["title"], "authors": w.get("author_name", [])[:3], "publishedDate": year[0] if year else "",
                        "industryIdentifiers": [{"identifier": i} for i in [*(e.get("isbn_13") or []), *(e.get("isbn_10") or [])]]})
        # Several works fitting a title with no author means it could be any of them.
        return out + [{"title": x["title"], "authors": x.get("author_name", [])[:1]} for x in works[1:]]

    async def editions(self, title, author=""):
        """Editions whose title fits the spine, newest first: [{isbn, title, author, year}]."""
        k = (" ".join(words(title)), " ".join(words(author)))
        if (hit := self.editions_seen.get(k)) is not None:
            return hit
        clean = lambda s: re.sub(r'["\\]', " ", s).strip()  # noqa: E731
        sure = True
        try:
            found = await self._google(f'intitle:"{clean(title)}"' + (f' inauthor:"{clean(author)}"' if author else ""))
            fits = [i for i in found if same_title(title, i.get("title", ""), i.get("subtitle", ""))]
            if not fits and author:                    # the spine may name a publisher, or only part of the author
                last = set(words(author))
                fits = [i for i in await self._google(f"{clean(title)} {clean(author)}")
                        if same_title(title, i.get("title", ""), i.get("subtitle", ""))
                        and last & set(words(" ".join(i.get("authors", [])) + " " + i.get("publisher", "")))]
        except ServiceError as e:
            try:
                fits, sure = await self._library_books(clean(title), clean(author)), False
            except ServiceError as e2:
                raise type(e)(f"{e}, and {e2}") from None
        out = {}
        for i in fits:
            for y in i.get("industryIdentifiers", []):
                isbn = isbn13(y.get("identifier"))
                if isbn and re.match(r"978[01]|979", isbn):     # English-language ISBN groups
                    out.setdefault(isbn, {"isbn": isbn, "title": i.get("title", ""), "author": (i.get("authors") or [""])[0],
                                          "year": str(i.get("publishedDate", ""))[:4]})
        res = {"sure": sure, "fits": len(fits), "authors": len({tuple(words((i.get("authors") or [""])[0])[-1:]) for i in fits}),
               "list": sorted(out.values(), key=lambda e: e["year"], reverse=True)}
        if sure or res["list"]:                    # Google may still know a title Open Library doesn't
            self.editions_seen.put(k, res)
        return res

    async def offer(self, isbn, fresh=False):
        """BooksRun's buyback offer {average, good, new} in dollars, or None if it doesn't know the ISBN. fresh: don't reuse a recent answer."""
        if not fresh and (hit := self.offers_seen.get(isbn)) is not None:
            return hit or None
        if self.booksrun_back > time.time():
            raise LimitReached("BooksRun's lookup limit is reached")
        d = await self._json(self.booksrun_gate, "BooksRun", BOOKSRUN + isbn, params={"key": self.booksrun_key})
        res = d.get("result") if isinstance(d, dict) else None
        t = res.get("text") if isinstance(res, dict) else None
        if isinstance(t, dict):
            val = {k.lower(): float(t.get(k) or 0) for k in ("Average", "Good", "New")}
        elif "not found" in str(t).lower():
            val = {}
        elif "limit" in str(t).lower():
            self.booksrun_back = time.time() + 900
            raise LimitReached("BooksRun's lookup limit is reached")
        else:                                      # e.g. a bad key: never report that as "no offer"
            raise ServiceError("BooksRun gave an unexpected answer")
        self.offers_seen.put(isbn, val)
        return val or None

    def _shelf_may(self, n):
        """Whether a shelf title may use n more BooksRun lookups today."""
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600))
        if self.shelf[0] != day:
            self.shelf = [day, 0]
        if self.shelf[1] + n > SHELF_MOST:
            return False
        self.shelf[1] += n
        return True

    async def by_title(self, title, author="", offers=True):
        """offers=False finds the ISBN only and leaves BooksRun alone."""
        title, author = str(title or "").strip()[:200], str(author or "").strip()[:120]
        if not words(title):
            return {"status": "no_match"}
        try:
            ed = await self.editions(title, author)
            if not ed["fits"]:
                return {"status": "no_match" if ed["sure"] else "later"}      # later: ask Google again when it is back
            if not ed["list"]:
                return {"status": "no_isbn"}
            some = ed["list"][:MAX_ISBNS]
            if not offers:
                return {"status": "isbn", "editions": len(ed["list"]), "checked": 0, "isbn": some[0]["isbn"]}
            if not self._shelf_may(sum(self.offers_seen.get(e["isbn"]) is None for e in some)):
                return {"status": "limit", "kept": True, "editions": len(ed["list"]), "checked": 0, "isbn": some[0]["isbn"]}
            offers = await asyncio.gather(*(self.offer(e["isbn"]) for e in some))
        except LimitReached as e:
            if "BooksRun" not in str(e):
                return {"status": "error", "message": str(e), "daily": True}
            return {"status": "limit", "kept": False, "editions": len(ed["list"]), "checked": 0, "isbn": some[0]["isbn"]}
        except ServiceError as e:
            return {"status": "error", "message": str(e)}
        rows = [{**e, "good": o["good"] if o else None} for e, o in zip(some, offers)]
        known = sorted((r for r in rows if r["good"] is not None), key=lambda r: r["good"], reverse=True)
        base = {"editions": len(ed["list"]), "checked": len(some), "unsure": not author and ed["authors"] > 1}
        if not known:
            return {"status": "no_offer", **base, "isbn": some[0]["isbn"]}      # the newest edition; others may still buy it
        return {"status": "ok", **base, "best": known[0], "low": known[-1]["good"]}

    async def by_isbn(self, raw):
        isbn = isbn13(raw)
        if not isbn:
            return {"status": "bad_isbn"}

        async def about():
            try:
                hit = self.editions_seen.get(isbn)
                if hit is None:
                    try:
                        hit = next((i for i in await self._google(f"isbn:{isbn}")
                                    if isbn in {isbn13(y.get("identifier")) for y in i.get("industryIdentifiers", [])}), {})
                    except LimitReached:           # don't hold up the offer if Open Library is busy with a shelf
                        d = await asyncio.wait_for(self._library("/search.json", isbn=isbn, limit=1, fields="title,author_name"), 5)
                        hit = next(({"title": x.get("title", ""), "authors": x.get("author_name", [])} for x in d.get("docs", [])), None)
                    if hit is None:
                        hit = {}
                    else:
                        self.editions_seen.put(isbn, hit)
                return {"title": hit.get("title", ""), "author": (hit.get("authors") or [""])[0], "year": str(hit.get("publishedDate", ""))[:4]}
            except (ServiceError, asyncio.TimeoutError):
                return {"title": "", "author": "", "year": ""}

        async def price():
            try:
                o = await self.offer(isbn)
                return {"status": "ok", "offer": o} if o else {"status": "no_offer"}
            except ServiceError as e:
                return {"status": "error", "message": str(e)}

        a, p = await asyncio.gather(about(), price())
        return {"isbn": isbn, **a, **p}

    async def sold(self, raw_isbn="", title="", author=""):
        """Recent eBay sales by ISBN or, without one, by title. Never retried: every search counts against a small monthly allowance."""
        isbn, title, author = isbn13(raw_isbn), str(title or "").strip()[:200], str(author or "").strip()[:120]
        if raw_isbn and not isbn:
            return {"status": "bad_isbn"}
        main = title.partition(":")[0]
        if not isbn and not words(main):
            return {"status": "no_title"}
        if not self.sold_key:
            return {"status": "error", "message": "Sold prices are not set up on the server"}
        q = isbn or " ".join(re.sub(r'[^\w\s\'&]', " ", main).split() + [author_word(author)]).strip()
        k = q.lower()
        async with self.sold_gate:
            if (hit := self.sales_seen.get(k)) is not None:
                return hit
            try:
                r = await self.http.get(SOLDCOMPS, params={"keyword": q, "count": 60}, timeout=45,
                                        headers={"Authorization": "Bearer " + self.sold_key})
            except httpx.HTTPError:
                return {"status": "error", "message": "SoldComps did not answer"}
            if r.status_code != 200:
                why = {401: "SoldComps refused the key", 403: "SoldComps refused the key", 402: "The monthly SoldComps searches are used up",
                       429: "The SoldComps limit is reached"}.get(r.status_code, f"SoldComps had a problem ({r.status_code})")
                return {"status": "error", "message": why}
            try:
                items = r.json()["items"]
                assert isinstance(items, list)
            except (ValueError, KeyError, TypeError, AssertionError):
                return {"status": "error", "message": "SoldComps sent an unreadable answer"}
            sales = []
            for i in items:
                try:
                    price, ship = float(i["soldPrice"]), float(i.get("shippingPrice") or 0)
                except (KeyError, TypeError, ValueError):
                    continue
                name = str(i.get("title") or "")
                if price <= 0 or i.get("soldCurrency", "USD") != "USD" or (not isbn and not is_sale_of(name, title, author)) \
                        or (isbn and "lot" in words(name)):
                    continue
                url = str(i.get("url") or "")
                sales.append({"total": round(price + ship, 2), "date": str(i.get("endedAt") or "")[:10], "condition": str(i.get("condition") or "")[:40],
                              "title": name[:120], "url": url[:300] if url.startswith("https://www.ebay.com/") else ""})
            left = r.headers.get("x-usage-remaining", "")
            out = {"status": "ok" if sales else "none", "by": "isbn" if isbn else "title", "count": len(sales), "ignored": len(items) - len(sales),
                   "left": int(left) if left.isdigit() else None}
            if sales:
                t = [x["total"] for x in sales]
                out |= {"typical": round(statistics.median(t), 2), "low": min(t), "high": max(t),
                        "sales": sorted(sales, key=lambda x: x["date"], reverse=True)[:6]}
            self.sales_seen.put(k, out)
            return out
