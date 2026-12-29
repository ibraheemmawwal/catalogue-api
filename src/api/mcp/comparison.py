"""What each source said about a book, field by field, and whether it conflicts.

Two sources giving different values is not the same as two sources disagreeing.
Open Library's search records describe a *work* — the year it first appeared,
every publisher it has ever had, a median page count — while Google Books
describes one *edition*. For a Longman reader of "2001" the first says 1968 and
the second says 2008, and both are right. Reporting that as a contradiction
would be this catalogue inventing an error in somebody else's data.

So every value carries what it is about, and a field gets one of four verdicts:

* ``agree`` — the sources mean the same thing, however they spelled it.
* ``conflict`` — the same question, answered differently.
* ``different_question`` — one answered for the work, another for an edition.
* ``single_source`` — nothing to compare it with, which is not corroboration.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

About = Literal["edition", "work"]
Verdict = Literal["agree", "conflict", "different_question", "single_source"]

# Fields worth comparing across sources, and the keys a source's raw payload
# uses for each. Sources spell the same fact differently, which is half the
# reason disagreement is worth surfacing at all.
_COMPARABLE = {
    "title": ("title",),
    "published_year": ("published", "publish_date", "publishedDate", "first_publish_year"),
    "publisher": ("publisher", "publishers"),
    "page_count": ("page_count", "number_of_pages", "pageCount", "number_of_pages_median"),
}

# Any of these marks a record that describes a work across all its editions.
_WORK_LEVEL_KEYS = frozenset({"first_publish_year", "number_of_pages_median", "author_key"})

# Payload roots to search, in order. Google Books nests every field under
# volumeInfo, so a flat lookup finds nothing and reports agreement — which is
# worse than reporting an error, because a confident "the sources agree" is
# indistinguishable from a real one.
_PAYLOAD_ROOTS = ("", "volumeInfo")

_YEAR = re.compile(r"(?<!\d)(1[4-9]\d{2}|20\d{2})(?!\d)")
_NOT_WORD = re.compile(r"[\W_]+")


@dataclass(frozen=True)
class Claim:
    """One source's answer for one field."""

    value: str
    about: About
    # Every spelling this answer should be recognised by. A set, because a
    # work-level record names all of its publishers at once.
    keys: frozenset[str]
    # How many answers the source listed. Above one, `value` shows the first.
    listed: int = 1


@dataclass(frozen=True)
class FieldComparison:
    """Every source's answer for one field, and what they add up to."""

    field: str
    claims: dict[str, Claim]
    verdict: Verdict


def _readable(payload: dict[str, Any]) -> dict[str, Any]:
    """Flatten the roots a source might nest its fields under.

    Outer keys win: a field present at the top level is the source's own
    spelling, not a nested copy.
    """
    merged: dict[str, Any] = {}
    for root in reversed(_PAYLOAD_ROOTS):
        section = payload if root == "" else payload.get(root)
        if isinstance(section, dict):
            merged.update(section)
    return merged


def normalise(field: str, value: Any) -> str:
    """The form two spellings of one answer share.

    "1990", "1990-02-01" and "Feb 1, 1990" are the same publication year.
    "DUNE" and "Dune" are the same title, and "HarperPerennial" is the same
    publisher as "Harper Perennial", so spacing and punctuation are dropped.
    """
    text = str(value).strip()
    if field == "published_year" and (year := _YEAR.search(text)):
        return year.group(1)
    # Falls back to the raw text for a value that is all punctuation, rather
    # than letting two unrelated ones collapse into the same empty string.
    return _NOT_WORD.sub("", text.casefold()) or text


def _claim(field: str, payload: dict[str, Any]) -> Claim | None:
    for key in _COMPARABLE[field]:
        found = payload.get(key)
        values = [v for v in (found if isinstance(found, list) else [found]) if v not in (None, "")]
        if not values:
            continue

        keys = {normalise(field, value) for value in values}
        if field == "title" and (subtitle := payload.get("subtitle")):
            # One source keeps the subtitle apart and another runs it on.
            keys.add(normalise(field, f"{values[0]} {subtitle}"))

        shown = str(values[0]).strip()
        if len(values) > 1:
            shown = f"{shown} and {len(values) - 1} more"
        work_level = not _WORK_LEVEL_KEYS.isdisjoint(payload)
        return Claim(shown, "work" if work_level else "edition", frozenset(keys), len(values))
    return None


def _share_an_answer(claims: Iterable[Claim]) -> bool:
    return bool(frozenset.intersection(*(claim.keys for claim in claims)))


def _verdict(field: str, claims: dict[str, Claim]) -> Verdict:
    if len(claims) < 2:
        return "single_source"
    if _share_an_answer(claims.values()):
        return "agree"
    # A title names the book either way. Two records with different titles are
    # usually two different books, and calling that a difference of scope would
    # hide a wrong match.
    if field == "title":
        return "conflict"
    for about in ("edition", "work"):
        level = [claim for claim in claims.values() if claim.about == about]
        if len(level) > 1 and not _share_an_answer(level):
            return "conflict"
    return "different_question"


def compare_sources(
    records: Iterable[Any], *, hidden: frozenset[str] = frozenset()
) -> list[FieldComparison]:
    """Compare what each source reported, for every field any of them reported.

    Read from each source's *raw payload*, not the merged record — the merged
    record agrees with itself by construction, so comparing it would report
    harmony that was never there.

    A source can hold several records for one book. Its edition-level answer is
    preferred, because that is the level the other sources mostly speak at; at
    the same level the first record wins, so callers pass the newest first.
    """
    chosen: dict[str, dict[str, Claim]] = {field: {} for field in _COMPARABLE}
    for record in records:
        if record.source in hidden or not isinstance(record.raw_payload, dict):
            continue
        payload = _readable(record.raw_payload)
        for field, claims in chosen.items():
            claim = _claim(field, payload)
            if claim is None:
                continue
            held = claims.get(record.source)
            if held is None or (held.about == "work" and claim.about == "edition"):
                claims[record.source] = claim

    return [
        FieldComparison(field, claims, _verdict(field, claims))
        for field, claims in chosen.items()
        if claims
    ]
