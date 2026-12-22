"""A small value checker for settings, records and the seed API (decision 3c): no external library.

Each function converts one value or raises :class:`CheckError` with where it came from, for example
``records/eggman.json: "Sega Elefun": settings.automerge must be true or false, not "ture"``.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

TRUE = frozenset({'true', 'yes', 'on', '1'})
FALSE = frozenset({'false', 'no', 'off', '0', ''})


class CheckError(ValueError):
    """A value is not valid; the message says where it came from and what was expected."""


def _fail(where: str, expected: str, value: object) -> CheckError:
    return CheckError(f'{where} must be {expected}, not {value!r}')


def as_bool(value: object, where: str) -> bool:
    """``True``/``False``, or a text such as true/false, yes/no, on/off, 1/0 (case ignored)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in TRUE | FALSE:
        return value.strip().lower() in TRUE
    raise _fail(where, 'true or false', value)


def as_int(value: object, where: str, *, minimum: int | None = None) -> int:
    """Return an integer (or its text), not below ``minimum``."""
    if isinstance(value, bool):
        raise _fail(where, 'a whole number', value)
    try:
        number = int(str(value).strip()) if isinstance(value, str) else int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        raise _fail(where, 'a whole number', value) from None
    if isinstance(value, float) and value != number:
        raise _fail(where, 'a whole number', value)
    if minimum is not None and number < minimum:
        raise _fail(where, f'{minimum} or more', value)
    return number


def as_str(value: object, where: str) -> str:
    """Return a text."""
    if not isinstance(value, str):
        raise _fail(where, 'a text', value)
    return value


def as_optional_str(value: object, where: str) -> str | None:
    """Return a text, or ``None``."""
    return None if value is None else as_str(value, where)


def as_list(value: object, where: str) -> list[str]:
    """Return a list of texts: a JSON list, or a comma-separated text (empty parts dropped)."""
    if isinstance(value, str):
        return [part.strip() for part in value.split(',') if part.strip()]
    if isinstance(value, list | tuple) and all(isinstance(item, str) for item in value):
        return list(value)
    raise _fail(where, 'a list of texts', value)


def as_path(value: object, where: str, *, base: Path | None = None) -> Path:
    """Return a path: ``~`` expanded, made absolute (relative to ``base``, else the current folder)."""
    if not isinstance(value, str | Path) or not str(value).strip():
        raise _fail(where, 'a path', value)
    path = Path(str(value).strip()).expanduser()
    if not path.is_absolute():
        path = (base or Path.cwd()) / path
    return path


def as_choice(value: object, where: str, choices: Iterable[str]) -> str:
    """One of ``choices`` (case ignored; the result is the choice as written there)."""
    options = list(choices)
    if isinstance(value, str):
        for option in options:
            if value.strip().lower() == option.lower():
                return option
    raise _fail(where, 'one of ' + ', '.join(options), value)
