"""Which DATs a seed uses when a group publishes dated and release-number DATs (decision O20)."""
from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from datoso.domain.stamp import release_of

if TYPE_CHECKING:
    from collections.abc import Sequence

    from datoso.store.records import Stamp

MODES = ('dated', 'release', 'both')


class Use(StrEnum):
    """What to do with one DAT."""

    NORMAL = 'normal'  # its normal name and folder
    OWN_RECORD = 'own record'  # ``<name> (release)``, in a last ReleaseFolder folder
    SKIP = 'skip'  # not processed, and not missing


def uses(stamps: Sequence[Stamp], mode: str) -> list[Use]:
    """Say how each DAT of one name is used under ``ReleaseMode``.

    ``dated`` and ``release`` choose only when the download has both kinds; a kind that is alone is used.
    """
    releases = [release_of(stamp) is not None for stamp in stamps]
    if mode == 'both':
        return [Use.OWN_RECORD if release else Use.NORMAL for release in releases]
    if len(set(releases)) < 2:  # noqa: PLR2004 - only one kind
        return [Use.NORMAL] * len(releases)
    return [Use.NORMAL if release == (mode == 'release') else Use.SKIP for release in releases]


def record_name(name: str) -> str:
    """Return the record name of a release-number DAT that has its own record."""
    return f'{name} (release)'
