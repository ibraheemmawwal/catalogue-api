"""What counts as a disagreement.

The page tells strangers that a source is wrong, or that two are both right.
Each verdict here is a case taken from the real catalogue.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from api.mcp.comparison import FieldComparison, compare_sources, normalise


def record(source: str, **payload: Any) -> Any:
    return SimpleNamespace(source=source, raw_payload=payload)


def google(**volume: Any) -> Any:
    return record("googlebooks", volumeInfo=volume)


def field(name: str, *records: Any, **options: Any) -> FieldComparison:
    return next(c for c in compare_sources(records, **options) if c.field == name)


class TestSpelling:
    @pytest.mark.parametrize(
        "date", ["1990", 1990, "1990-02-01", "1990-02", "Feb 1, 1990", "February 1990", "c1990"]
    )
    def test_a_date_and_its_year_are_the_same_answer(self, date: Any) -> None:
        compared = field(
            "published_year", record("openlibrary", publish_date="1990"), google(publishedDate=date)
        )

        assert compared.verdict == "agree"

    def test_what_the_source_wrote_is_what_is_shown(self) -> None:
        compared = field("published_year", google(publishedDate="1990-02-01"))

        assert compared.claims["googlebooks"].value == "1990-02-01"

    def test_a_date_with_no_year_in_it_is_compared_as_written(self) -> None:
        assert normalise("published_year", "19--") == "19"

    def test_spacing_does_not_make_two_publishers(self) -> None:
        compared = field(
            "publisher",
            record("openlibrary", publishers=["Harper Perennial"]),
            google(publisher="HarperPerennial"),
        )

        assert compared.verdict == "agree"

    def test_a_subtitle_kept_apart_is_the_same_title(self) -> None:
        compared = field(
            "title",
            record("openlibrary", title="Dune: A Novel"),
            google(title="Dune", subtitle="A Novel"),
        )

        assert compared.verdict == "agree"

    def test_punctuation_alone_is_not_erased(self) -> None:
        # "!!!" and "???" would otherwise both become the empty string and agree.
        assert normalise("title", "!!!") != normalise("title", "???")


class TestWorkAndEdition:
    """The Longman reader of "2001": 1968 is the novel, 2008 is this printing."""

    WORK = record(
        "openlibrary",
        title="2001",
        first_publish_year=1968,
        publisher=["Debolsillo", "Longman"],
        number_of_pages_median=237,
    )
    EDITION = google(title="2001", publishedDate="2008", publisher="Longman", pageCount=90)

    def test_a_first_year_and_an_edition_year_can_both_be_right(self) -> None:
        compared = field("published_year", self.WORK, self.EDITION)

        assert compared.verdict == "different_question"
        assert compared.claims["openlibrary"].about == "work"
        assert compared.claims["googlebooks"].about == "edition"

    def test_a_publisher_among_the_works_publishers_agrees(self) -> None:
        compared = field("publisher", self.WORK, self.EDITION)

        assert compared.verdict == "agree"
        assert compared.claims["openlibrary"].value == "Debolsillo and 1 more"

    def test_two_editions_with_different_years_conflict(self) -> None:
        compared = field(
            "published_year",
            record("openlibrary", publish_date="2013"),
            google(publishedDate="2014-08-18"),
        )

        assert compared.verdict == "conflict"

    def test_a_third_source_does_not_hide_a_conflict_between_two_editions(self) -> None:
        compared = field(
            "published_year", self.WORK, self.EDITION, record("gutendex", published="2011")
        )

        assert compared.verdict == "conflict"

    def test_different_titles_conflict_even_across_levels(self) -> None:
        # Usually the source matched another book, which must not read as a
        # harmless difference of scope.
        compared = field("title", self.WORK, google(title="The Dark Forest"))

        assert compared.verdict == "conflict"


class TestSeveralRecordsFromOneSource:
    def test_the_edition_record_is_preferred(self) -> None:
        work = record("openlibrary", first_publish_year=1968)
        edition = record("openlibrary", publish_date="2008")

        for order in ((work, edition), (edition, work)):
            assert field("published_year", *order).claims["openlibrary"].value == "2008"

    def test_otherwise_the_first_record_wins(self) -> None:
        newest = record("openlibrary", publish_date="2008")
        older = record("openlibrary", publish_date="2001")

        assert field("published_year", newest, older).claims["openlibrary"].value == "2008"


class TestWhatIsLeftOut:
    def test_a_hidden_source_has_no_part_in_the_verdict(self) -> None:
        compared = field(
            "title",
            record("goodreads", title="Dune (Dune, #1)"),
            google(title="Dune"),
            hidden=frozenset({"goodreads"}),
        )

        assert compared.verdict == "single_source"
        assert set(compared.claims) == {"googlebooks"}

    def test_a_field_nobody_reported_is_absent(self) -> None:
        assert [c.field for c in compare_sources([google(title="Dune")])] == ["title"]

    def test_blank_entries_in_a_list_are_not_answers(self) -> None:
        assert compare_sources([record("openlibrary", publishers=["", None])]) == []
