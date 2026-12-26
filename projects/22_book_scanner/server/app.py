"""Private price server for the book scanner page: a remote MCP server Claude can connect to.

    python app.py          # reads the settings below from the environment

GOOGLE_BOOKS_API_KEY, BOOKSRUN_API_KEY   the services it looks books up in
SOLDCOMPS_API_KEY                       eBay sold prices; optional
BOOK_SERVER_PASSWORD, BOOK_SERVER_SECRET the sign-in password (12+) and signing secret (32+)
PUBLIC_URL                               this server's https address, without a trailing slash
"""
import asyncio
import os
from urllib.parse import urlparse

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.responses import PlainTextResponse

from auth import CALLBACKS, SCOPE, OnePersonLogin
from prices import MAX_BOOKS, Prices


class Book(BaseModel):
    title: str = Field(max_length=300, description="Title as read from the spine")
    author: str = Field(default="", max_length=200, description="Author or publisher from the spine, if known")
    offers: bool = Field(default=True, description="False finds the ISBN only, without using a BooksRun lookup")


def build(prices, base_url, password, secret, port=8000, callbacks=CALLBACKS):
    login = OnePersonLogin(base_url, password, secret, callbacks)
    host = urlparse(base_url).netloc
    mcp = FastMCP(
        "Book prices", host="0.0.0.0", port=port, stateless_http=True, json_response=True, log_level="WARNING",
        auth_server_provider=login,
        auth=AuthSettings(issuer_url=base_url, resource_server_url=base_url + "/mcp", required_scopes=[SCOPE], validate_token_resource=True,
                          client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE])),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[host],
                                                     allowed_origins=[base_url, "https://claude.ai", "https://claude.com"]),
    )
    look = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

    @mcp.tool(annotations=look, structured_output=False)
    async def value_titles(books: list[Book]) -> dict:
        """BooksRun buyback offers for up to 25 books known only by title and author, such as from a shelf photo.

        Returns {"results": [...]} in the same order. Each has a status: ok, no_offer, no_isbn, no_match, isbn, limit, later or error.
        ok adds best (the edition with the highest offer in Good condition: isbn, title, author, year, good),
        no_offer adds isbn (the newest edition found). ok also has low (the lowest offer among the editions checked), editions, checked, and unsure (the title fits several authors).
        isbn (offers was false) and limit (no BooksRun lookups to spare) add isbn only; kept means lookups are being kept for barcodes.
        The spine doesn't show the edition, so best is a possible value; confirm it with value_isbn.
        """
        if not 1 <= len(books) <= MAX_BOOKS:
            raise ValueError(f"Send 1 to {MAX_BOOKS} books at a time.")
        return {"results": await asyncio.gather(*(prices.by_title(b.title, b.author, b.offers) for b in books))}

    @mcp.tool(annotations=look, structured_output=False)
    async def value_isbn(isbn: str) -> dict:
        """BooksRun's buyback offer for one exact edition, by ISBN-10 or ISBN-13.

        Returns status (ok, no_offer, bad_isbn or error), isbn, title, author, year and, when ok,
        offer: dollars by condition (average, good, new).
        """
        return await prices.by_isbn(isbn[:40])

    @mcp.tool(annotations=look, structured_output=False)
    async def value_sold(isbn: str = "", title: str = "", author: str = "") -> dict:
        """Recent eBay sales of one book, by ISBN or, without an ISBN, by title and author.

        Each new search uses one of a small monthly allowance (left), so ask for single books only.
        Returns status (ok, none, bad_isbn, no_title or error), by, count, ignored and left. ok adds typical (the median),
        low, high and up to 6 sales; all are dollars the buyer paid, with shipping when eBay showed it.
        """
        return await prices.sold(isbn[:40], title, author)

    mcp.custom_route("/login", methods=["GET", "POST"])(login.login)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_):
        return PlainTextResponse("ok")

    return mcp


def main():
    need = ("GOOGLE_BOOKS_API_KEY", "BOOKSRUN_API_KEY", "BOOK_SERVER_PASSWORD", "BOOK_SERVER_SECRET", "PUBLIC_URL")
    if missing := [n for n in need if not os.environ.get(n)]:
        raise SystemExit("Missing settings: " + ", ".join(missing))
    g, b, password, secret, url = (os.environ[n].strip() for n in need)
    build(Prices(g, b, sold_key=os.environ.get("SOLDCOMPS_API_KEY", "").strip()), url.rstrip("/"), password, secret, int(os.environ.get("PORT", 8000))).run(transport="streamable-http")


if __name__ == "__main__":
    main()
