"""The tools behind the "Who says?" page.

A second, smaller MCP server at ``/mcp/page``, over the same engine and the
same comparison as the first. It exists because the page's audience is
different in two ways:

* The chat belongs to a visitor, not a developer. It gets three tools about
  books and no SQL, so a question cannot turn into a query plan.
* The page publishes what the sources said. Goodreads is an unofficial scrape,
  used only to adjudicate records elsewhere, so its values never leave here.
  They are dropped before a result is built rather than hidden when it is
  drawn: anything in a tool result is something the model can repeat.
"""

from __future__ import annotations

from typing import Any

import structlog
from mcp.server.mcpserver import MCPServer
from sqlalchemy.ext.asyncio import AsyncEngine

from api.config import Settings
from api.mcp import descriptions
from api.mcp.comparison import Claim, FieldComparison, compare_sources, normalise
from api.mcp.tools import CatalogueTools, compact
from api.repositories import books as book_repo
from api.repositories import contested as contested_repo
from api.repositories import provenance as provenance_repo

logger = structlog.get_logger(__name__)

HIDDEN_SOURCES = frozenset({"goodreads"})
SAMPLE_SIZE = 200

NOTE = "Goodreads is also in this catalogue but is left out of this page."


def _said(claim: Claim, kept: Any, *, is_kept: bool) -> dict[str, Any]:
    """One cell of the card.

    A work-level record lists every publisher it knows. When the kept one is
    among them that is the name worth showing, not whichever came first.
    """
    value = f"{kept}, one of {claim.listed} listed" if is_kept and claim.listed > 1 else claim.value
    return {"value": value, "about": claim.about}


def fact(compared: FieldComparison, book: Any) -> dict[str, Any]:
    """One row of the card: who said what, and which answer was kept."""
    kept = getattr(book, compared.field, None)
    kept_key = None if kept is None else normalise(compared.field, kept)
    kept_from = [source for source, claim in compared.claims.items() if kept_key in claim.keys]
    return compact(
        {
            "field": compared.field,
            "verdict": compared.verdict,
            "kept": None if kept is None else str(kept),
            # Absent when no shown source gave the kept value, which happens
            # when it came from the source this page leaves out.
            "kept_from": kept_from,
            "said": {
                source: _said(claim, kept, is_kept=source in kept_from)
                for source, claim in compared.claims.items()
            },
        }
    )


class PageTools:
    """Tool implementations for the page, bound to one engine."""

    def __init__(self, engine: AsyncEngine, settings: Settings) -> None:
        self._engine = engine
        self._settings = settings
        self._catalogue = CatalogueTools(engine, settings)

    async def search_books(self, query: str) -> dict[str, Any]:
        """See descriptions.FIND_BOOKS.

        The catalogue's own search, reordered for this page's one question. It
        ranks "Go the F**k to Sleep" above "Before I Go to Sleep" for the query
        "Before I Go to Sleep", because the words that differ are stop words,
        and it cannot know that a copy with two sources is the useful one here.
        """
        found = await self._catalogue.search_books(
            query=query, limit=self._settings.mcp_max_results
        )
        matches = found["matches"]
        async with self._engine.connect() as connection:
            sources = await provenance_repo.source_names_for(
                connection, [match["id"] for match in matches]
            )
        for match in matches:
            match["sources"] = [s for s in sources.get(match["id"], []) if s not in HIDDEN_SOURCES]

        sought = normalise("title", query)
        matches.sort(
            key=lambda match: (
                normalise("title", match["title"]) != sought,
                -len(match["sources"]),
            )
        )
        shown = matches[: self._settings.mcp_default_results]
        if not shown:
            return {"matches": [], "note": "The catalogue has no book like this."}
        return {
            "matches": shown,
            "note": (
                "These are the closest titles, which may not include the book that was "
                "asked about. If none of them is that book, the catalogue does not have it."
            ),
        }

    async def compare_book_sources(self, book_id: int) -> dict[str, Any]:
        """See descriptions.COMPARE_BOOK_SOURCES."""
        async with self._engine.connect() as connection:
            book = await book_repo.get_book_by_id(connection, book_id=book_id)
            if book is None:
                return {"error": "No such book. Use search_books to find its id."}
            authors = (await book_repo.authors_for(connection, [book.id])).get(book.id, [])
            records = await provenance_repo.sources_for(connection, book_id=book.id)

        shown = sorted({record.source for record in records} - HIDDEN_SOURCES)
        return {
            "book": compact(
                {
                    "id": book.id,
                    "title": book.title,
                    "authors": [author.name for author in authors],
                    "isbn13": book.isbn13,
                }
            ),
            "sources": shown,
            "facts": [
                fact(compared, book) for compared in compare_sources(records, hidden=HIDDEN_SOURCES)
            ],
            "note": NOTE,
        }

    async def list_conflicting_books(self, limit: int = 5) -> dict[str, Any]:
        """See descriptions.LIST_CONFLICTING_BOOKS."""
        capped = max(1, min(limit, self._settings.mcp_default_results))

        async with self._engine.connect() as connection:
            sample = await contested_repo.multi_source_books(connection, limit=SAMPLE_SIZE)
            payloads = await contested_repo.payloads_for(connection, [book.id for book in sample])

        checked = 0
        conflicting: list[dict[str, Any]] = []
        for book in sample:
            compared = compare_sources(payloads.get(book.id, []), hidden=HIDDEN_SOURCES)
            if len({source for field in compared for source in field.claims}) < 2:
                continue
            checked += 1
            fields = [field.field for field in compared if field.verdict == "conflict"]
            if fields:
                conflicting.append(
                    compact({"id": book.id, "title": book.title, "conflicting_fields": fields})
                )

        # A different title usually means a source matched the wrong book, so
        # those go last. Two years for one book is the easiest conflict to see.
        conflicting.sort(
            key=lambda item: (
                "title" in item["conflicting_fields"],
                "published_year" not in item["conflicting_fields"],
                -len(item["conflicting_fields"]),
            )
        )
        return {
            "books": conflicting[:capped],
            "conflicting": len(conflicting),
            "checked": checked,
            "note": NOTE,
        }


def build_page_mcp_server(engine: AsyncEngine, settings: Settings) -> MCPServer:
    """The page's MCP server, over the same engine as everything else."""
    page = PageTools(engine, settings)

    server = MCPServer(
        name="who-says",
        title="Who says?",
        instructions=descriptions.PAGE_INSTRUCTIONS,
    )

    @server.tool(name="search_books", description=descriptions.FIND_BOOKS)
    async def search_books(query: str) -> dict[str, Any]:
        return await page.search_books(query)

    @server.tool(name="compare_book_sources", description=descriptions.COMPARE_BOOK_SOURCES)
    async def compare_book_sources(book_id: int) -> dict[str, Any]:
        return await page.compare_book_sources(book_id)

    @server.tool(name="list_conflicting_books", description=descriptions.LIST_CONFLICTING_BOOKS)
    async def list_conflicting_books(limit: int = 10) -> dict[str, Any]:
        return await page.list_conflicting_books(limit)

    logger.info("mcp.page_server_built", tools=3)
    return server
