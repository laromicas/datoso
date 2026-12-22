"""The byte editor (decision 3a): change a DAT by cutting and inserting at byte positions, never re-serializing.

Collect the edits (``remove`` a rom or game, ``cut`` a range, ``insert`` bytes), then ``apply``: the cuts are sorted,
a cut of an element alone on its line takes the whole line, a cut inside a larger cut is dropped (a removed game
takes its rom cuts with it), cuts that only partly overlap and inserts inside a cut are errors. The new file is
written in one forward pass to ``<name>.datoso-tmp`` and renamed over the target, so every byte that is not edited
stays exactly as in the original, and a failed write leaves the original as it was.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from datoso.dats.xmldat import _mapped

if TYPE_CHECKING:
    import mmap

    from datoso.dats.model import Game, Rom

WHITESPACE = b' \t\r'


class EditError(ValueError):
    """The edits can't be applied together (overlapping cuts, an insert inside a cut, a range outside the file)."""


@dataclass
class Edits:
    """Cuts and inserts on one file, in positions of that file."""

    cuts: list[tuple[int, int]] = field(default_factory=list)
    inserts: list[tuple[int, bytes]] = field(default_factory=list)

    def cut(self, start: int, end: int) -> None:
        """Remove ``data[start:end]`` (and its line, if nothing else is on it)."""
        if not 0 <= start <= end:
            msg = f'not a range: {start}-{end}'
            raise EditError(msg)
        self.cuts.append((start, end))

    def remove(self, item: Rom | Game) -> None:
        """Remove a rom or a game (its byte range)."""
        self.cut(item.start, item.end)

    def insert(self, position: int, data: bytes | str) -> None:
        """Insert ``data`` before the byte at ``position`` (text is written as UTF-8)."""
        if position < 0:
            msg = f'not a position: {position}'
            raise EditError(msg)
        self.inserts.append((position, data.encode('utf-8') if isinstance(data, str) else data))

    def __bool__(self) -> bool:
        """Whether there is anything to change."""
        return bool(self.cuts or self.inserts)

    # ------------------------------------------------------------------ planning

    def _whole_line(self, data: bytes | mmap.mmap, start: int, end: int) -> tuple[int, int]:
        line_start = data.rfind(b'\n', 0, start) + 1
        line_end = data.find(b'\n', end)
        line_end = len(data) if line_end == -1 else line_end + 1
        alone = not data[line_start:start].strip(WHITESPACE) and not data[end:line_end].strip(WHITESPACE + b'\n')
        return (line_start, line_end) if alone and start < end else (start, end)

    def plan(self, data: bytes | mmap.mmap) -> list[tuple[int, int, bytes]]:
        """Return the edits as ``(start, end, replacement)`` in file order (a cut has no replacement)."""
        size = len(data)
        for start, end in self.cuts:
            if end > size:
                msg = f'cut {start}-{end} is past the end of the file ({size} bytes)'
                raise EditError(msg)
        kept: list[tuple[int, int]] = []
        for start, end in sorted(self._whole_line(data, start, end) for start, end in self.cuts):
            if kept and start < kept[-1][1]:
                if end <= kept[-1][1]:
                    continue  # inside a larger cut
                msg = f'cuts overlap: {kept[-1][0]}-{kept[-1][1]} and {start}-{end}'
                raise EditError(msg)
            kept.append((start, end))
        for position, _data in self.inserts:
            if position > size or any(start < position < end for start, end in kept):
                msg = f'insert at {position} is inside a cut or past the end of the file'
                raise EditError(msg)
        ops = [(start, end, b'') for start, end in kept]
        ops += [(position, position, text) for position, text in self.inserts]
        return sorted(ops, key=lambda op: (op[0], op[1] - op[0]))  # at one position: the insert before the cut

    # ------------------------------------------------------------------ applying

    def render(self, data: bytes | mmap.mmap) -> bytes:
        """Return the edited bytes (in memory; ``apply`` writes a file without holding it all)."""
        out, position = [], 0
        for start, end, replacement in self.plan(data):
            out.append(data[position:start])
            out.append(replacement)
            position = end
        out.append(data[position:])
        return b''.join(out)

    def apply(self, path: str | Path, target: str | Path | None = None) -> Path:
        """Write ``path`` with the edits to ``target`` (default: ``path`` itself), atomically; return the target."""
        source, target = Path(path), Path(target or path)
        temporary = target.with_name(f'{target.name}.datoso-tmp')
        try:
            with _mapped(source) as data, temporary.open('wb') as out:
                position = 0
                for start, end, replacement in self.plan(data):
                    out.write(data[position:start])
                    out.write(replacement)
                    position = end
                out.write(data[position:])
                out.flush()
                os.fsync(out.fileno())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return target
