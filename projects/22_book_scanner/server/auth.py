"""One-person login for the connector, on the MCP library's OAuth support.

Nothing is stored: client ids, codes and tokens are signed blobs, so the server can sleep and
restart without signing anyone out. Changing the password or the secret signs everyone out.
Only Claude's own callback addresses may register.
"""
import base64
import hashlib
import hmac
import html
import json
import secrets
import time

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizeError, RefreshToken, RegistrationError, TokenError,
                                      construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.responses import HTMLResponse, RedirectResponse

CALLBACKS = ("https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback")
SCOPE = "prices"
CODE_S, ACCESS_S, REFRESH_S, LOGIN_S = 120, 3600, 90 * 86400, 900
MAX_FAILS, FAIL_WINDOW = 8, 900


class Signer:
    def __init__(self, secret):
        self.key = hashlib.sha256(secret.encode()).digest()

    def _mac(self, body):
        return base64.urlsafe_b64encode(hmac.new(self.key, body.encode(), hashlib.sha256).digest()).decode().rstrip("=")

    def make(self, kind, data, seconds=None):
        d = {**data, "k": kind, "n": secrets.token_urlsafe(9)}
        if seconds:
            d["exp"] = int(time.time() + seconds)
        body = base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode().rstrip("=")
        return body + "." + self._mac(body)

    def read(self, kind, token):
        try:
            body, mac = str(token).split(".")
            if not hmac.compare_digest(mac.encode(), self._mac(body).encode()):
                return None
            d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except (ValueError, TypeError):
            return None
        return d if d.get("k") == kind and d.get("exp", time.time() + 1) > time.time() else None


class OnePersonLogin:
    def __init__(self, base_url, password, secret, callbacks=CALLBACKS):
        if len(password) < 12 or len(secret) < 32:
            raise SystemExit("BOOK_SERVER_PASSWORD needs 12+ characters and BOOK_SERVER_SECRET 32+.")
        self.base, self.resource, self.password, self.callbacks = base_url, base_url + "/mcp", password, callbacks
        self.sign, self.used, self.fails = Signer(secret + "\n" + password), {}, []

    # ---- clients
    async def register_client(self, c):
        uris = [str(u) for u in c.redirect_uris or []]
        if not uris or any(u not in self.callbacks for u in uris):
            raise RegistrationError("invalid_redirect_uri", "Only Claude can connect to this server.")
        c.client_id = self.sign.make("client", {"r": uris, "m": c.token_endpoint_auth_method})
        if c.token_endpoint_auth_method != "none":
            c.client_secret = self.sign._mac("secret:" + c.client_id)

    async def get_client(self, client_id):
        d = self.sign.read("client", client_id)
        if not d:
            return None
        return OAuthClientInformationFull(client_id=client_id, redirect_uris=d["r"], token_endpoint_auth_method=d["m"], scope=SCOPE,
                                          client_secret=None if d["m"] == "none" else self.sign._mac("secret:" + client_id),
                                          grant_types=["authorization_code", "refresh_token"], response_types=["code"])

    # ---- sign-in
    async def authorize(self, client, p):
        if p.resource and p.resource.rstrip("/") not in (self.base, self.resource):
            raise AuthorizeError("invalid_request", "Unknown resource")
        t = self.sign.make("login", {"c": client.client_id, "u": str(p.redirect_uri), "x": p.redirect_uri_provided_explicitly,
                                     "h": p.code_challenge, "s": p.state}, LOGIN_S)
        return construct_redirect_uri(self.base + "/login", r=t)

    def _page(self, token, message="", status=200):
        note = f"<p role=alert><b>{html.escape(message)}</b></p>" if message else ""
        form = (f'<form method=post action="/login"><input type=hidden name=r value="{html.escape(token, True)}">'
                "<label>Password<input type=password name=password autocomplete=current-password required autofocus></label>"
                "<button>Connect</button></form>") if token else ""
        return HTMLResponse(f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Book price server</title><style>:root{{color-scheme:light dark}}body{{font:17px/1.5 system-ui;max-width:24rem;margin:12vh auto;padding:0 1rem}}
input,button{{font:inherit;width:100%;padding:.7rem;margin:.4rem 0 1rem;box-sizing:border-box}}button{{background:#f47a20;color:#1b1613;border:0;border-radius:6px;font-weight:600}}</style>
<h1>Book price server</h1><p>Sign in only if you just chose to connect this server in Claude.</p>{note}{form}</html>""", status, headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"})

    async def login(self, request):
        if request.method == "GET":
            t = request.query_params.get("r", "")
            return self._page(t) if self.sign.read("login", t) else self._page("", "This sign-in link has expired. Connect again from Claude.", 400)
        if int(request.headers.get("content-length") or 0) > 20000:
            return self._page("", "Too much data.", 413)
        form = await request.form()
        t = str(form.get("r", ""))
        d = self.sign.read("login", t)
        if not d:
            return self._page("", "This sign-in link has expired. Connect again from Claude.", 400)
        now = time.time()
        self.fails = [f for f in self.fails if f > now - FAIL_WINDOW]
        if len(self.fails) >= MAX_FAILS:
            return self._page("", "Too many wrong passwords. Try again in 15 minutes.", 429)
        if not hmac.compare_digest(str(form.get("password", "")).encode(), self.password.encode()):
            self.fails.append(now)
            return self._page(t, "That password is not right.", 401)
        code = self.sign.make("code", {x: d[x] for x in "cuxh"}, CODE_S)
        return RedirectResponse(construct_redirect_uri(d["u"], code=code, state=d["s"]), 302, headers={"Cache-Control": "no-store"})

    # ---- tokens
    async def load_authorization_code(self, client, code):
        d = self.sign.read("code", code)
        if not d or d["c"] != client.client_id or d["n"] in self.used:
            return None
        return AuthorizationCode(code=code, scopes=[SCOPE], expires_at=d["exp"], client_id=d["c"], code_challenge=d["h"],
                                 redirect_uri=d["u"], redirect_uri_provided_explicitly=d["x"], resource=self.resource, subject="owner")

    def _tokens(self, client_id):
        return OAuthToken(access_token=self.sign.make("access", {"c": client_id}, ACCESS_S), token_type="Bearer", expires_in=ACCESS_S,
                          scope=SCOPE, refresh_token=self.sign.make("refresh", {"c": client_id}, REFRESH_S))

    async def exchange_authorization_code(self, client, code):
        d, now = self.sign.read("code", code.code), time.time()
        self.used = {n: e for n, e in self.used.items() if e > now}
        if not d or d["n"] in self.used:
            raise TokenError("invalid_grant", "Code already used")
        self.used[d["n"]] = d["exp"]
        return self._tokens(client.client_id)

    async def load_refresh_token(self, client, token):
        d = self.sign.read("refresh", token)
        return RefreshToken(token=token, client_id=d["c"], scopes=[SCOPE], expires_at=d["exp"], resource=self.resource, subject="owner") \
            if d and d["c"] == client.client_id else None

    async def exchange_refresh_token(self, client, token, scopes):
        return self._tokens(client.client_id)

    async def load_access_token(self, token):
        d = self.sign.read("access", token)
        return AccessToken(token=token, client_id=d["c"], scopes=[SCOPE], expires_at=d["exp"], resource=self.resource, subject="owner") if d else None

    async def revoke_token(self, token):
        """Nothing is stored to revoke; tokens end on their own, or all at once when the password changes."""
