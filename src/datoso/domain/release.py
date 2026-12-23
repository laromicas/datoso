"""Which DATs a seed uses when a group publishes dated and release-number DATs (decision O20)."""
from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from datoso.domain.stamp import release_of

if TYPE_CHECKING:
    from datoso.store.records import Stamp

MODES = ('dated', 'release', 'both')


class Use(StrEnum):
    """What to do with one DAT."""

    NORMAL = 'normal'  # its normal name and folder
    OWN_RECORD = 'own record'  # ``<name> (release)``, in a last ReleaseFolder folder
    SKIP = 'skip'  # not processed, and not missing


def use_of(stamp: Stamp, mode: str) -> Use:
    """Say how a DAT is used under ``ReleaseMode``."""
    release = release_of(stamp) is not None
    if mode == 'both':
        return Use.OWN_RECORD if release else Use.NORMAL
    if mode == 'release':
        return Use.NORMAL if release else Use.SKIP
    return Use.SKIP if release else Use.NORMAL


def record_name(name: str) -> str:
    """Return the record name of a release-number DAT that has its own record."""
    return f'{name} (release)'
