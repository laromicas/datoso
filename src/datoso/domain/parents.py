"""The parent graph (O6 iii): parents before children, cycles found, children to build again when a parent changes."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


class ParentGraph:
    """Which DAT (``seed:name``) has which parents."""

    def __init__(self, parents: Mapping[str, Iterable[str]]) -> None:
        """``parents``: each DAT and the parents it is deduped against."""
        self.parents = {key: list(values) for key, values in parents.items()}
        self.cycles = self._find_cycles()

    def _find_cycles(self) -> set[str]:
        """Return the DATs that are their own ancestor."""
        return {key for key in self.parents if key in self.ancestors(key)}

    def ancestors(self, key: str) -> set[str]:
        """Return every parent, parent of a parent, and so on (``key`` itself only in a cycle)."""
        found: set[str] = set()
        pending = list(self.parents.get(key, ()))
        while pending:
            parent = pending.pop()
            if parent not in found:
                found.add(parent)
                pending.extend(self.parents.get(parent, ()))
        return found

    def children(self, changed: Iterable[str]) -> set[str]:
        """Return every DAT that must be built again when these change (children, their children, …)."""
        roots = set(changed)
        return {key for key in self.parents if key not in roots and self.ancestors(key) & roots}

    def order(self, keys: Iterable[str]) -> list[str]:
        """Sort ``keys`` so that a parent comes before its children; otherwise their order is kept."""
        wanted = list(dict.fromkeys(keys))
        members, done, result = set(wanted), set(), []

        def visit(key: str) -> None:
            stack = [(key, iter(self.parents.get(key, ())))]
            done.add(key)
            while stack:
                current, rest = stack[-1]
                parent = next((item for item in rest if item not in done), None)
                if parent is None:
                    stack.pop()
                    if current in members:
                        result.append(current)
                    continue
                done.add(parent)
                stack.append((parent, iter(self.parents.get(parent, ()))))

        for key in wanted:
            if key not in done:
                visit(key)
        return result
