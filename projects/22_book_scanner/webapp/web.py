"""The book scanner as a small web app for two people: one page, one shared password, one shared list.

    python web.py          # settings come from the environment

GOOGLE_BOOKS_API_KEY, BOOKSRUN_API_KEY    book lookups; SOLDCOMPS_API_KEY adds eBay sold prices
ANTHROPIC_API_KEY                         reads shelf photos; without it, everything else still works
SCANNER_WEB_PASSWORD, SCANNER_WEB_SECRET  the shared password (12+) and cookie-signing secret (32+)
DATA_DIR                                  where the shared list is kept
PHOTO_LIMIT                               most dollars a month for reading photos (default 10)
BOOK_ALERT_USER, _PASSWORD, _TO           optional: email price-watch alerts from this address (an app password) to these

The page is ../index.html, the same file the Claude artifact uses; web.js stands in for Claude.
Run one copy only: the list is held in memory and written through to DATA_DIR.
"""
import asyncio
import base64
import contextlib
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "server"))
from prices import MAX_BOOKS, Prices  # noqa: E402
from watch import Watch, mailer  # noqa: E402

MODEL = "claude-sonnet-5-6"          # read 75 of 79 hand-checked titles, against 70-73 for Opus 5.5 at three times the cost
PRICE_IN, PRICE_OUT = 2 / 1e6, 10 / 1e6
KINDS = {"shelf": (32000, .38), "cover": (4000, .06)}      # most tokens to write, and the most one photo could cost
COOKIE, STAY = "scanner", 180 * 86400
MAX_FAILS, FAIL_WINDOW = 8, 900
MAX_DOC, MAX_DOCS, MAX_IMAGE = 1_000_000, 3000, 5_000_000
MAX_PHOTO, MAX_PHOTOS = 1_500_000, 2500       # saved shelf photos; the storage share holds 5 GB
PATH = re.compile(r"(shelves|cart)/[a-z0-9]{1,40}|settings/(?:main|watch)")
log = logging.getLogger("scanner")


class Say(Exception):
    """A problem to show the person, in plain words."""
    def __init__(self, status, code, say):
        self.status, self.code, self.say = status, code, say


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def apply_to(doc, changes):
    """The page's applyTo(): each change is [path, value], or [path] to remove."""
    doc = copy.deepcopy(doc)
    for path, *v in changes:
        if not path:
            doc = v[0]
            continue
        o = doc
        for k in path[:-1]:
            o = o[k]
        if v:
            o[path[-1]] = v[0]
        elif isinstance(o, dict):
            o.pop(path[-1], None)
    return doc


class Store:
    """One JSON file per shelf, cart book and settings; every write gets the next revision number."""
    def __init__(self, folder):
        self.dir, self.boot, self.rev, self.docs, self.lock = Path(folder), secrets.token_hex(4), 1, {}, asyncio.Lock()
        for f in self.dir.glob("*/*.json"):
            path = f"{f.parent.name}/{f.stem}"
            if PATH.fullmatch(path):
                try:
                    self.docs[path] = {"rev": 1, "data": json.loads(f.read_text(encoding="utf-8"))}
                except ValueError:
                    log.error("unreadable file left alone: %s", path)

    def since(self, mark):
        boot, _, n = mark.partition(".")
        same = boot == self.boot and n.isdigit()
        docs = {p: d for p, d in self.docs.items() if (d["rev"] > int(n) if same else d["data"] is not None)}
        return {"now": f"{self.boot}.{self.rev}", "all": not same, "docs": docs}

    async def write(self, path, body):
        async with self.lock:
            old = self.docs.get(path, {}).get("data")
            if "changes" in body:
                if old is None:
                    return {"gone": True}
                try:
                    new = apply_to(old, body["changes"])
                except (KeyError, IndexError, TypeError, ValueError):
                    raise Say(409, "conflict", "That book changed on the other phone. Reload and try again.") from None
            else:
                new = body.get("set")
            if new is not None and (not isinstance(new, dict) or len(json.dumps(new)) > MAX_DOC):
                raise Say(400, "bad_data", "That could not be saved.")
            if new is not None and path not in self.docs and sum(d["data"] is not None for d in self.docs.values()) >= MAX_DOCS:
                raise Say(507, "quota_exceeded", "The shared list is full. Delete old shelves.")
            f = self.dir / (path + ".json")
            await asyncio.to_thread(save, f, new) if new is not None else await asyncio.to_thread(f.unlink, True)
            self.rev += 1
            self.docs[path] = {"rev": self.rev, "data": new}
            return self.docs[path]


class Budget:
    """Dollars spent on photos this month. The most a photo could cost is held before it is sent, so the limit can't be passed."""
    def __init__(self, folder, limit):
        self.dir, self.limit = Path(folder) / "photo_costs", limit

    def _file(self):
        return self.dir / f"{datetime.now(timezone.utc):%Y-%m}.json"

    def spent(self):
        try:
            return float(json.loads(self._file().read_text())["spent"])
        except FileNotFoundError:
            return 0.0

    def add(self, dollars):
        save(self._file(), {"spent": round(max(0, self.spent() + dollars), 5)})

    def hold(self, dollars):
        if self.spent() + dollars > self.limit:
            raise Say(402, "photo_limit", f"This month's ${self.limit:.0f} photo limit is used up. Barcodes, prices and the cart still work, or use the Claude version for shelves.")
        self.add(dollars)

    def show(self):
        return {"spent": round(self.spent(), 2), "limit": self.limit}


class Door:
    """The shared password and the signed cookie. Changing either setting signs both phones out."""
    def __init__(self, password, secret):
        if len(password) < 12 or len(secret) < 32:
            raise SystemExit("SCANNER_WEB_PASSWORD needs 12+ characters and SCANNER_WEB_SECRET 32+.")
        self.password, self.key, self.fails = password.encode(), hashlib.sha256((secret + "\n" + password).encode()).digest(), []

    def _sign(self, until):
        return base64.urlsafe_b64encode(hmac.new(self.key, until.encode(), hashlib.sha256).digest()).decode()

    def ticket(self):
        until = str(int(time.time()) + STAY)
        return f"{until}.{self._sign(until)}"

    def ok(self, request):
        until, _, sig = request.cookies.get(COOKIE, "").partition(".")
        return until.isdigit() and hmac.compare_digest(sig.encode(), self._sign(until).encode()) and int(until) > time.time()

    def check(self, given):
        now = time.time()
        self.fails = [f for f in self.fails if f > now - FAIL_WINDOW]
        if len(self.fails) >= MAX_FAILS:
            raise Say(429, "locked", "Too many wrong passwords. Try again in 15 minutes.")
        if not hmac.compare_digest(given.strip().encode(), self.password):
            self.fails.append(now)
            raise Say(401, "wrong", "That password is not right.")


def picture_type(b):
    return "image/jpeg" if b[:3] == b"\xff\xd8\xff" else "image/png" if b[:8] == b"\x89PNG\r\n\x1a\n" else None


SAFE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(self)", "Content-Security-Policy":
        "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' https://cdn.jsdelivr.net; style-src 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}


def build(prices, claude, folder, password, secret, limit=10.0, https=True, page=HERE.parent / "index.html", send=None, url="", daily=False, pause=.5):
    html = page.read_text(encoding="utf-8")
    prompts = {k: re.search(rf"const {k.upper()}_PROMPT = `(.*?)`;", html, re.S)[1] for k in KINDS}
    first = '<script src="https://cdn.jsdelivr.net/'
    if html.count(first) != 1:
        raise SystemExit("index.html changed: can't tell where to add web.js")
    html = html.replace(first, '<script src="/web.js"></script>\n' + first)
    store, budget, door = Store(folder), Budget(folder, limit), Door(password, secret)
    watch, tasks = Watch(store, prices, send, url, pause), set()

    def answer(fn, signed=True):
        async def go(request):
            try:
                if signed and not door.ok(request):
                    raise Say(401, "signed_out", "Sign in again.")
                # A page on another site can't add this header, so it can't act with your cookie.
                if signed and request.headers.get("x-scanner") != "1":
                    raise Say(403, "bad_request", "That request was refused.")
                r = await fn(request)
                return r if isinstance(r, Response) else JSONResponse(r, headers={"Cache-Control": "no-store"})
            except Say as e:
                return JSONResponse({"code": e.code, "say": e.say}, e.status)
        return go

    async def body(request, most=MAX_DOC * 2):
        if int(request.headers.get("content-length") or 0) > most:
            raise Say(413, "too_big", "That is too much data.")
        try:
            d = json.loads(await request.body())
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Say(400, "bad_request", "That request was not understood.")
        return d

    def sign_in(message="", status=200):
        note = f"<p role=alert><b>{message}</b></p>" if message else ""
        return HTMLResponse(f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Book scanner</title>
<style>:root{{color-scheme:light dark}}body{{font:18px/1.5 system-ui;max-width:24rem;margin:10vh auto;padding:0 1rem}}input,button{{font:inherit;width:100%;padding:.8rem;margin:.4rem 0 1rem;box-sizing:border-box}}button{{background:#4a5562;color:#fff;border:0;border-radius:6px;font-weight:600}}</style>
<h1>Book scanner</h1>{note}<form method=post action="/login"><label>Password<input type=password name=password autocomplete=current-password autocapitalize=none required autofocus></label><button>Open the scanner</button></form></html>""",
                            status, headers={**SAFE, "Cache-Control": "no-store"})

    async def home(request):
        return HTMLResponse(html, headers={**SAFE, "Cache-Control": "no-store"}) if door.ok(request) else sign_in()

    async def login(request):
        if int(request.headers.get("content-length") or 0) > 5000:
            return sign_in("That is too much data.", 413)
        try:
            door.check(str((await request.form()).get("password", "")))
        except Say as e:
            return sign_in(e.say, e.status)
        r = RedirectResponse("/", 303)
        r.set_cookie(COOKIE, door.ticket(), max_age=STAY, httponly=True, secure=https, samesite="lax")
        return r

    async def data(request):
        return store.since(request.query_params.get("since", ""))

    async def write(request):
        path = request.path_params["path"]
        if not PATH.fullmatch(path):
            raise Say(404, "bad_request", "There is nothing there.")
        return await store.write(path, await body(request))

    async def price(request):
        d, tool = await body(request), request.path_params["tool"]
        text = lambda o, k, n: str(o.get(k) or "")[:n]  # noqa: E731
        if tool == "value_isbn":
            return await prices.by_isbn(text(d, "isbn", 40))
        if tool == "value_sold":
            return await prices.sold(text(d, "isbn", 40), text(d, "title", 300), text(d, "author", 200))
        books = d.get("books")
        if tool != "value_titles" or not isinstance(books, list) or not 1 <= len(books) <= MAX_BOOKS or not all(isinstance(b, dict) for b in books):
            raise Say(400, "bad_request", "That request was not understood.")
        return {"results": await asyncio.gather(*(prices.by_title(text(b, "title", 300), text(b, "author", 200), b.get("offers") is not False) for b in books))}

    photos, photo_id = Path(folder) / "photos", re.compile(r"[0-9a-f]{32}")

    async def add_photo(request):
        if int(request.headers.get("content-length") or MAX_PHOTO + 1) > MAX_PHOTO:
            raise Say(413, "too_large", "That photo is too large to save.")
        b = await request.body()
        if len(b) > MAX_PHOTO or picture_type(b) != "image/jpeg":
            raise Say(400, "unsupported_type", "That photo could not be saved.")

        def put():
            photos.mkdir(parents=True, exist_ok=True)
            if sum(1 for _ in photos.glob("*.jpg")) >= MAX_PHOTOS:
                raise Say(507, "quota_or_state", "Photo storage is full. Delete old shelves.")
            name = secrets.token_hex(16)
            (photos / f"{name}.jpg").write_bytes(b)
            return {"id": name}
        return await asyncio.to_thread(put)

    async def drop_photo(request):
        name = request.path_params["id"]
        if not photo_id.fullmatch(name):
            raise Say(404, "bad_request", "There is nothing there.")
        await asyncio.to_thread((photos / f"{name}.jpg").unlink, True)
        return {"deleted": True}

    async def show_photo(request):           # an <img> can't send the X-Scanner header; this only reads, and needs the sign-in
        if not door.ok(request):
            return PlainTextResponse("Sign in again.", 401)
        name = request.path_params["id"]
        f = photos / f"{name}.jpg"
        b = await asyncio.to_thread(lambda: f.read_bytes() if f.is_file() else None) if photo_id.fullmatch(name) else None
        if b is None:
            return PlainTextResponse("Not found", 404)
        return Response(b, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})

    async def use(_):
        return budget.show()

    async def read(request):
        kind = request.path_params["kind"]
        if kind not in KINDS:
            raise Say(404, "bad_request", "There is nothing there.")
        if not claude:
            raise Say(503, "sampling_disabled", "Reading photos isn't set up on this server.")
        if int(request.headers.get("content-length") or MAX_IMAGE * 6) > MAX_IMAGE * 5:
            raise Say(413, "image_rejected", "Those photos are too large.")
        images = []
        async with request.form(max_files=5, max_fields=1) as form:
            for f in form.getlist("image"):
                b = await f.read()
                if not (t := picture_type(b)) or len(b) > MAX_IMAGE:
                    raise Say(400, "image_rejected", "That file couldn't be read as a photo. Try a JPEG.")
                images.append({"type": "image", "source": {"type": "base64", "media_type": t, "data": base64.standard_b64encode(b).decode()}})
        if not images:
            raise Say(400, "image_rejected", "No photo arrived. Try again.")
        most_tokens, most = KINDS[kind]
        budget.hold(most)

        async def stream():
            line, cost, sent, tokens_in = (lambda **d: json.dumps(d) + "\n"), None, 0, 0
            try:
                yield line(use=budget.show())
                end = {"end": "ok"}
                try:
                    async with claude.messages.stream(model=MODEL, max_tokens=most_tokens, output_config={"effort": "medium"},
                                                      messages=[{"role": "user", "content": images + [{"type": "text", "text": prompts[kind]}]}]) as s:
                        async for t in s.text_stream:
                            tokens_in = tokens_in or s.current_message_snapshot.usage.input_tokens
                            sent += len(t)
                            yield line(t=t)
                        r = await s.get_final_message()
                    cost = r.usage.input_tokens * PRICE_IN + r.usage.output_tokens * PRICE_OUT
                    if r.stop_reason == "refusal":
                        end = {"end": "refused", "say": "Claude declined that photo. Try another angle."}
                    elif r.stop_reason == "max_tokens":
                        end["cut"] = True
                except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
                    cost, end = 0, {"end": "sampling_disabled", "say": "The server's Claude key isn't working."}
                except anthropic.RateLimitError:
                    cost, end = 0, {"end": "rate_limited", "say": "Claude is at its limit for now. Wait a bit, then try again."}
                except anthropic.BadRequestError as e:
                    low = "credit balance" in str(e).lower()
                    cost, end = 0, {"end": "sampling_disabled", "say": "The Claude API credit has run out, so photos can't be read. Everything else still works."} if low \
                        else {"end": "image_rejected", "say": "Claude couldn't open that photo. Try another one."}
                    log.warning("photo refused by the API: %s", type(e).__name__)
                except anthropic.APIError as e:
                    log.warning("photo failed: %s", type(e).__name__)
                    end = {"end": "upstream_error", "say": "Claude could not be reached. Try that photo again."}
            finally:                     # also runs when the phone stops or drops out: then the cost is an estimate, on the high side
                if cost is None:
                    cost = min(most, max(most / 3, tokens_in * PRICE_IN + sent / 2 * PRICE_OUT))
                budget.add(cost - most)
            yield line(use=budget.show(), **end)
        return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    def file(path, kind):
        text = path.read_text(encoding="utf-8")
        tag = '"' + hashlib.sha256(text.encode()).hexdigest()[:20] + '"'

        async def go(request):
            h = {"ETag": tag, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
            return Response(status_code=304, headers=h) if request.headers.get("if-none-match") == tag else Response(text, media_type=kind, headers=h)
        return go

    def start(job):
        t = asyncio.create_task(job)
        tasks.add(t)                         # asyncio only keeps a weak hold on tasks
        t.add_done_callback(tasks.discard)

    async def check_now(_):
        if watch.busy:
            return {"say": "Already checking."}
        if (ago := time.time() - watch.tried) < 1800:
            raise Say(429, "too_soon", f"Prices were just checked. Try again in {int((1800 - ago) // 60) + 1} minutes.")
        start(watch.run(again=True))
        return {"say": "Checking BooksRun. New offers show up here as they come in."}

    @contextlib.asynccontextmanager
    async def life(_):
        if daily:
            start(watch.daily())
        yield
        for t in list(tasks):
            t.cancel()

    async def health(_):
        return PlainTextResponse("ok")

    app = Starlette(routes=[
        Route("/", home), Route("/login", login, methods=["POST"]), Route("/health", health),
        Route("/web.js", file(HERE / "web.js", "text/javascript")), Route("/zxing_reader.js", file(page.parent / "zxing_reader.js", "text/javascript")),
        Route("/api/data", answer(data)), Route("/api/data/{path:path}", answer(write), methods=["POST"]),
        Route("/api/prices/{tool}", answer(price), methods=["POST"]),
        Route("/api/photos", answer(add_photo), methods=["POST"]), Route("/api/photos/{id}", answer(drop_photo), methods=["DELETE"]), Route("/_blob/{id}", show_photo),
        Route("/api/watch", answer(check_now), methods=["POST"]),
        Route("/api/use", answer(use)), Route("/api/read/{kind}", answer(read), methods=["POST"])], lifespan=life)
    app.state.watch = watch
    app.state.store, app.state.budget, app.state.door = store, budget, door
    return app


def main():
    import uvicorn
    env = lambda n, d="": os.environ.get(n, d).strip()  # noqa: E731
    if missing := [n for n in ("GOOGLE_BOOKS_API_KEY", "BOOKSRUN_API_KEY", "SCANNER_WEB_PASSWORD", "SCANNER_WEB_SECRET", "DATA_DIR") if not env(n)]:
        raise SystemExit("Missing settings: " + ", ".join(missing))
    claude = anthropic.AsyncAnthropic(api_key=env("ANTHROPIC_API_KEY"), timeout=300, max_retries=1) if env("ANTHROPIC_API_KEY") else None
    mail = [env(n) for n in ("BOOK_ALERT_USER", "BOOK_ALERT_PASSWORD", "BOOK_ALERT_TO")]
    send = mailer(*mail, env("BOOK_ALERT_HOST", "smtp.gmail.com")) if all(mail) else None
    url = f"https://{env('CONTAINER_APP_NAME')}.{env('CONTAINER_APP_ENV_DNS_SUFFIX')}" if env("CONTAINER_APP_ENV_DNS_SUFFIX") else ""
    app = build(Prices(env("GOOGLE_BOOKS_API_KEY"), env("BOOKSRUN_API_KEY"), sold_key=env("SOLDCOMPS_API_KEY")), claude, env("DATA_DIR"),
                env("SCANNER_WEB_PASSWORD"), env("SCANNER_WEB_SECRET"), float(env("PHOTO_LIMIT", "10")), https=env("HTTPS", "1") != "0", send=send, url=url, daily=True)
    uvicorn.run(app, host=env("HOST", "0.0.0.0"), port=int(env("PORT", "8000")), log_level="warning")


if __name__ == "__main__":
    main()
