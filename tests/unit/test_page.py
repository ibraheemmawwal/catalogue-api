"""The "Who says?" page and the tools behind it."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from api.config import Settings
from api.main import create_app, lifespan
from api.mcp.page import PageTools
from api.routers.page import STATIC
from tests.unit.test_mcp_tool_errors import FakeEngine


def client(**settings: Any) -> httpx.AsyncClient:
    app = create_app(Settings(**settings))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


class TestThePage:
    async def test_it_renders_with_the_site_key(self) -> None:
        async with client(tensorpass_site_key="tpk_abc123") as http:
            page = await http.get("/")

        assert page.status_code == 200
        assert 'data-site-key="tpk_abc123"' in page.text
        assert "{{" not in page.text

    async def test_it_works_without_a_key(self) -> None:
        async with client() as http:
            assert 'data-site-key=""' in (await http.get("/")).text

    def test_a_key_that_could_break_out_of_the_attribute_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="tensorpass_site_key"):
            Settings(tensorpass_site_key='tpk_"><script>')  # type: ignore[call-arg]

    async def test_every_local_file_it_names_is_served(self) -> None:
        async with client() as http:
            html = (await http.get("/")).text
            named = set(re.findall(r'(?:src|href)="(/page/[^"]+)"', html))
            assert named
            for path in (*named, "/page/evidence.js", "/page/examples.json", "/page/callback.html"):
                assert (await http.get(path)).status_code == 200, path

    async def test_nothing_from_a_third_party_loads_with_the_page(self) -> None:
        """The notice says so, and a visitor decides on the strength of it."""
        async with client() as http:
            page = await http.get("/")

        assert not re.findall(r'<(?:script|link|img|iframe)[^>]+(?:src|href)="https?:', page.text)
        assert "default-src 'none'" in page.headers["content-security-policy"]

    async def test_the_api_is_still_where_it_was(self) -> None:
        async with client() as http:
            assert (await http.get("/live")).status_code == 200
            missing = await http.get("/nothing-here")

        assert missing.status_code == 404
        assert missing.headers["content-type"] == "application/problem+json"

    async def test_its_own_origin_may_call_its_tools(self) -> None:
        # Exercised without a database, so a refusal here is about the origin.
        app = create_app(Settings())  # type: ignore[call-arg]
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        headers = {"Accept": "application/json, text/event-stream", "Host": "localhost:8000"}
        statuses = {}
        async with (
            lifespan(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
            ) as http,
        ):
            for origin in ("http://localhost:8000", "https://elsewhere.example"):
                response = await http.post(
                    "/mcp/page", json=body, headers={**headers, "Origin": origin}
                )
                statuses[origin] = response.status_code

        assert statuses["http://localhost:8000"] != 403
        assert statuses["https://elsewhere.example"] == 403

    def test_the_recorded_examples_hold_no_hidden_source(self) -> None:
        text = (STATIC / "examples.json").read_text()

        for book in json.loads(text)["books"]:
            assert book["facts"]
            assert "goodreads" not in book["sources"]
            assert all("goodreads" not in fact["said"] for fact in book["facts"])


def book(**fields: Any) -> Any:
    return SimpleNamespace(
        **{
            "id": 1,
            "title": "Dune",
            "isbn13": None,
            "published_year": 1965,
            "publisher": None,
            "page_count": None,
            **fields,
        }
    )


def record(source: str, **payload: Any) -> Any:
    return SimpleNamespace(source=source, raw_payload=payload)


@pytest.fixture
def tools() -> PageTools:
    return PageTools(FakeEngine(), Settings())  # type: ignore[arg-type,call-arg]


def serve(monkeypatch: pytest.MonkeyPatch, target: str, value: Any) -> None:
    async def answer(*_a: Any, **_k: Any) -> Any:
        return value

    monkeypatch.setattr(f"api.repositories.{target}", answer)


class TestSearchBooks:
    async def test_the_exact_title_with_most_sources_comes_first(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The real order of the catalogue's search for this title.
        titles = {1: "Go the F**k to Sleep", 2: "Before I Go to Sleep", 3: "Before I go to sleep"}
        serve(
            monkeypatch,
            "search.search",
            ([book(id=n, title=title) for n, title in titles.items()], None),
        )
        serve(monkeypatch, "books.authors_for", {})
        serve(
            monkeypatch,
            "provenance.source_names_for",
            {1: ["goodreads", "openlibrary"], 2: ["goodreads"], 3: ["googlebooks", "openlibrary"]},
        )

        result = await tools.search_books("Before I Go to Sleep")

        assert [m["id"] for m in result["matches"]] == [3, 2, 1]
        assert "goodreads" not in json.dumps(result)
        assert "does not have it" in result["note"]

    async def test_nothing_found_says_so(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        serve(monkeypatch, "search.search", ([], None))
        serve(monkeypatch, "books.authors_for", {})

        result = await tools.search_books("Zzyzx")

        assert result["matches"] == []
        assert "no book" in result["note"]


class TestCompareBookSources:
    async def compare(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch, found: Any, *records: Any
    ) -> dict[str, Any]:
        serve(monkeypatch, "books.get_book_by_id", found)
        serve(monkeypatch, "books.authors_for", {1: [SimpleNamespace(name="Frank Herbert")]})
        serve(monkeypatch, "provenance.sources_for", list(records))
        return await tools.compare_book_sources(1)

    async def test_goodreads_values_never_leave(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(
            tools,
            monkeypatch,
            book(),
            record("goodreads", title="Dune (Dune, #1)"),
            record("openlibrary", title="Dune"),
        )

        assert result["sources"] == ["openlibrary"]
        assert "#1" not in json.dumps(result)

    async def test_it_says_which_sources_gave_the_kept_value(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(
            tools,
            monkeypatch,
            book(published_year=2014),
            record("openlibrary", publish_date="2013"),
            record("googlebooks", publishedDate="2014-08-18"),
        )

        (year,) = result["facts"]
        assert year["kept"] == "2014"
        assert year["kept_from"] == ["googlebooks"]

    async def test_a_kept_value_no_shown_source_gave_has_no_origin(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(
            tools, monkeypatch, book(title="Other"), record("openlibrary", title="Dune")
        )

        assert "kept_from" not in result["facts"][0]

    async def test_a_kept_publisher_is_named_from_a_long_list(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(
            tools,
            monkeypatch,
            book(publisher="Longman"),
            record("openlibrary", publisher=["Debolsillo", "Longman"], first_publish_year=1968),
        )

        publisher = next(f for f in result["facts"] if f["field"] == "publisher")
        assert publisher["said"]["openlibrary"]["value"] == "Longman, one of 2 listed"

    async def test_a_field_the_catalogue_kept_nothing_for(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(
            tools, monkeypatch, book(), record("openlibrary", publishers=["Ace"])
        )

        assert "kept" not in result["facts"][0]

    async def test_an_unknown_book_points_at_search(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = await self.compare(tools, monkeypatch, None)

        assert "search_books" in result["error"]


class TestListConflictingBooks:
    async def test_only_real_conflicts_between_shown_sources_are_listed(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        payloads = {
            1: [record("openlibrary", title="A"), record("googlebooks", title="B")],
            2: [
                record("openlibrary", publish_date="2013"),
                record("googlebooks", publishedDate="2014"),
            ],
            # Both can be right.
            3: [
                record("openlibrary", first_publish_year=1968),
                record("googlebooks", publishedDate="2008"),
            ],
            # Compared with nothing once Goodreads is out.
            4: [record("goodreads", title="A"), record("openlibrary", title="B")],
        }
        serve(monkeypatch, "contested.multi_source_books", [book(id=n) for n in payloads])
        serve(monkeypatch, "contested.payloads_for", payloads)

        result = await tools.list_conflicting_books()

        # One book with two dates comes before two books mistaken for one.
        assert [b["id"] for b in result["books"]] == [2, 1]
        assert (result["conflicting"], result["checked"]) == (2, 3)

    async def test_the_limit_is_capped(
        self, tools: PageTools, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair = [record("openlibrary", title="A"), record("googlebooks", title="B")]
        serve(monkeypatch, "contested.multi_source_books", [book(id=n) for n in range(30)])
        serve(monkeypatch, "contested.payloads_for", dict.fromkeys(range(30), pair))

        result = await tools.list_conflicting_books(limit=500)

        assert len(result["books"]) == 10
