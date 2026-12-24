"""When two DAT names are the same DAT (decision 4)."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

MODES = ('confirm', 'auto', 'off')
UNCERTAIN = 0.3  # with fewer of the old roms, it is another DAT


def normalized(name: str) -> str:
    """Return a name without case, punctuation and spaces (``MD+`` is not ``MD``)."""
    return ''.join(letter for letter in name.casefold() if letter.isalnum() or letter == '+')


@dataclass(frozen=True)
class Candidate:
    """``new`` may be the new name of ``old``: this share of the old roms is in it."""

    old: str
    new: str
    share: float


def same_names(old: Iterable[str], new: Iterable[str]) -> dict[str, str]:
    """Return ``{new: old}`` for the names that differ only in case or punctuation; one that is not unique is left."""
    def index(names: Iterable[str]) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for name in names:
            found.setdefault(normalized(name), []).append(name)
        return found
    before = index(old)
    return {names[0]: before[key][0] for key, names in index(new).items()
            if key and len(names) == 1 and len(before.get(key, ())) == 1}


def best_first(candidates: Iterable[Candidate]) -> Iterator[Candidate]:
    """Yield the candidates to look at: the largest share, then the most similar name."""
    yield from sorted((one for one in candidates if one.share >= UNCERTAIN), key=lambda one: (
        -one.share, -SequenceMatcher(None, one.old.casefold(), one.new.casefold()).ratio(), one.old, one.new))
