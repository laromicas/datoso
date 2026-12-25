"""How new a DAT is (decisions 6 and O20): dates, numeric versions and release numbers.

A stamp has a raw date and a raw version. Dates are compared first, then versions, part by part as numbers
(``0.282.1`` > ``0.282`` > ``0.99``). A release number (``#3452 + z1757``) compares by its ``#`` part, then the other
parts by letter; no part is ignored. Any other text is unknown.
"""
from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datoso.store.records import Stamp

DATE = re.compile(r'(\d{4})-(\d{2})-(\d{2})(?:[ _T](\d{2})[-:](\d{2})[-:](\d{2}))?')
DAY_FIRST = re.compile(r'(\d{2})-(\d{2})-(\d{4})')
COMPACT = re.compile(r'(\d{4})(\d{2})(\d{2})(?:-(\d{2})(\d{2})(\d{2}))?')
LONG = re.compile(r'(?:[A-Za-z]+, *)?([A-Za-z]+) +(\d{1,2}), *(\d{4})(?:[ @]+(\d{2}):(\d{2})(?::(\d{2}))?)?')
MONTHS = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
RELEASE = re.compile(r'#\d+(?:\s*\+\s*[A-Za-z]+\d+)*')
RELEASE_PART = re.compile(r'(#|[A-Za-z]+)(\d+)')
PLACEHOLDER = re.compile(r'-insert .*-')


class Order(StrEnum):
    """How a new stamp compares with the stored one."""

    NEWER = 'newer'
    EQUAL = 'equal'
    OLDER = 'older'
    UNKNOWN = 'unknown'


def parse_date(text: str | None, date_format: str | None = None) -> datetime | None:
    """Read a date in the formats DATs use (or in ``date_format``, for a seed that declares one)."""
    text = (text or '').strip()
    try:
        if date_format:
            return datetime.strptime(text, date_format)  # noqa: DTZ007 - DAT dates have no time zone
        if match := DATE.fullmatch(text) or COMPACT.fullmatch(text):
            return datetime(*(int(part) for part in match.groups() if part is not None))  # noqa: DTZ001
        if match := DAY_FIRST.fullmatch(text):
            day, month, year = (int(part) for part in match.groups())
            return datetime(year, month, day)  # noqa: DTZ001
        if match := LONG.fullmatch(text):
            month, day, year, *time = match.groups()
            number = MONTHS.index(month[:3].lower()) + 1
            return datetime(int(year), number, int(day), *(int(part) for part in time if part))  # noqa: DTZ001
    except ValueError:  # 2026-13-40, or a word that is not a month
        return None
    return None


def parse_release(text: str | None) -> dict[str, int] | None:
    """Read a release number: ``'#3452 + z1757'`` → ``{'#': 3452, 'z': 1757}``."""
    text = (text or '').strip()
    if not RELEASE.fullmatch(text):
        return None
    return {part.lower(): int(number) for part, number in RELEASE_PART.findall(text)}


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """Read the numbers of a version: ``'3.6 Beta 483'`` → ``(3, 6, 483)``; ``None`` when it has none."""
    text = (text or '').strip()
    if PLACEHOLDER.fullmatch(text) or RELEASE.fullmatch(text):
        return None
    if DAY_FIRST.fullmatch(text) and (date := parse_date(text)):  # a version that is a date
        return date.year, date.month, date.day
    numbers = tuple(int(number) for number in re.findall(r'\d+', text))
    return numbers or None


def release_of(stamp: Stamp) -> dict[str, int] | None:
    """Return the release number of a stamp (in its date or its version), if that is all it has."""
    if parse_date(stamp.date):
        return None
    return parse_release(stamp.date) or parse_release(stamp.version)


def _order(old: object, new: object) -> Order:
    if new == old:
        return Order.EQUAL
    return Order.NEWER if new > old else Order.OLDER  # type: ignore[operator]


def compare(old: Stamp, new: Stamp, date_format: str | None = None) -> Order:
    """Say whether ``new`` is newer, equal or older than ``old``; ``UNKNOWN`` when they can't be compared."""
    old_release, new_release = release_of(old), release_of(new)
    if old_release or new_release:
        if not (old_release and new_release):
            return Order.UNKNOWN
        parts = sorted({*old_release, *new_release} - {'#'})
        return _order(*([release['#'], *(release.get(part, 0) for part in parts)]
                        for release in (old_release, new_release)))
    old_date, new_date = parse_date(old.date, date_format), parse_date(new.date, date_format)
    old_version, new_version = parse_version(old.version), parse_version(new.version)
    if old_date and new_date and old_date != new_date:
        return _order(old_date, new_date)
    if old_version and new_version:
        return _order(old_version, new_version)
    return Order.EQUAL if old_date and new_date else Order.UNKNOWN
