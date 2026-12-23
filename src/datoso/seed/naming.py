"""Shared naming helpers for the seeds' namers (O4b.4). They take text, not paths: pass ``dat.file.name``."""
from __future__ import annotations

import re

GROUP = re.compile(r'\((.*?)\)')


def groups(text: str | None) -> list[str]:
    """Return the text of each ``(…)`` group: ``'A (1) (2026-01-02)'`` → ``['1', '2026-01-02']``."""
    return GROUP.findall(text or '')


def last_group(text: str | None) -> str | None:
    """Return the text of the last ``(…)`` group (often the date), or ``None`` when there is none."""
    found = groups(text)
    return found[-1] if found else None


def split_name(text: str, sep: str = ' - ') -> list[str]:
    """Split a DAT name into its parts: ``'Sony - PlayStation'`` → ``['Sony', 'PlayStation']``."""
    return [part.strip() for part in text.split(sep)]


def remove_extra_spaces(text: str) -> str:
    """Collapse runs of spaces to one and strip the ends."""
    return re.sub(r' +', ' ', text).strip()
