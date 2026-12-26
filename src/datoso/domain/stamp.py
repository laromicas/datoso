"""How new a DAT is (decisions 6 and O20): dates, numeric versions and release numbers.

A stamp has a raw date and a raw version. Dates are compared first, then versions, part by part as numbers
(``0.282.1`` > ``0.282`` > ``0.99``). A release number (``#3452 + z1757``) compares by its ``#`` part, then the other
parts by letter; no part is ignored. Any other text is unknown.
"""
from __future__ import annotations

import re
from contextlib import suppress
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datoso.store.records import Stamp

TIME = r'(?:[ _T@]+(?P<H>\d{2})[-:.](?P<M>\d{2})(?:[-:.](?P<S>\d{2}))?)?'
WEEKDAY = r'(?:[A-Za-z]+, *)?'
DATES = tuple(re.compile(pattern) for pattern in (
    r'(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})(?:-(?P<H>\d{2})(?P<M>\d{2})(?P<S>\d{2}))?',  # 20260304-102030
    r'(?P<y>\d{4})(?P<sep>[-/._])(?P<m>\d{1,2})(?P=sep)(?P<d>\d{1,2})' + TIME,  # 2026-03-04
    r'(?P<d>\d{1,2})(?P<sep>[-/._])(?P<m>\d{1,2})(?P=sep)(?P<y>\d{4})' + TIME,  # 04-03-2026
    WEEKDAY + r'(?P<m>[A-Za-z]{3,9})\.? +(?P<d>\d{1,2}),? *(?P<y>\d{4})' + TIME,  # March 4, 2026
    WEEKDAY + r'(?P<d>\d{1,2})[ -](?P<m>[A-Za-z]{3,9})\.?,?[ -](?P<y>\d{4})' + TIME,  # 4 March 2026
))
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
    """Read a date in any format DATs use (first in ``date_format``, for a seed that declares one).

    A numeric date with the year at the end has the day first, unless that is not possible (``02/25/2024``).
    """
    text = (text or '').strip()
    if date_format:
        with suppress(ValueError):  # a new release can use another format
            return datetime.strptime(text, date_format)  # noqa: DTZ007 - DAT dates have no time zone
    match = next(filter(None, (pattern.fullmatch(text) for pattern in DATES)), None)
    if match is None:
        return None
    try:
        year, month, day = int(match['y']), match['m'], int(match['d'])
        month = int(month) if month.isdigit() else MONTHS.index(month[:3].lower()) + 1
        if month > 12 and match.start('d') < match.start('m'):  # noqa: PLR2004 - 02/25/2024
            day, month = month, day
        return datetime(year, month, day, *(int(match[part] or 0) for part in 'HMS'))  # noqa: DTZ001
    except ValueError:  # 2026-13-40, or a word that is not a month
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
    if date := parse_date(text):
        return date.timetuple()[:6]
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
    mixed = bool(parse_date(old.version)) != bool(parse_date(new.version))  # a date and another number: no order
    if old_version and new_version and not mixed:
        return _order(old_version, new_version)
    return Order.EQUAL if old_date and new_date else Order.UNKNOWN
