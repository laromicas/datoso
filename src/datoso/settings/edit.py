"""Change the text of a settings file: only the lines of a setting change, comments stay."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


def with_value(text: str, section: str, option: str, value: str) -> str:
    """Return the text of a settings file with one value changed; every other line stays."""
    lines, current, end = text.splitlines(), '', None
    for number, line in enumerate(lines):
        if header := re.match(r'\[(.+)\]', line.strip()):
            current = header[1].upper()
        elif current == section and re.match(rf'{re.escape(option)}\s*([=:]|$)', line, re.IGNORECASE):
            lines[number] = f'{re.split("[=:]", line)[0].strip()} = {value}'
            return '\n'.join(lines) + '\n'
        if current == section and line.strip():
            end = number + 1
    new = [f'{option} = {value}']
    if end is None:
        end, new = len(lines), [*([''] if lines else []), f'[{section}]', *new]
    return '\n'.join([*lines[:end], *new, *lines[end:]]) + '\n'


def without(text: str, keys: set[tuple[str, str]], sections: Iterable[str] = ()) -> str:
    """Return the text of a settings file without some keys and whole sections; every other line stays."""
    lines, current, removing = [], '', False
    for line in text.splitlines():
        if header := re.match(r'\[(.+)\]', line.strip()):
            current, removing = header[1].upper(), False
        elif line.strip() and not line[0].isspace():  # an indented line continues the value before it
            removing = (current, re.split('[=:]', line)[0].strip().lower()) in keys
        elif not line.strip():
            removing = False
        if not removing and current not in sections:
            lines.append(line)
    return '\n'.join(lines) + '\n'
