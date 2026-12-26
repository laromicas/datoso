"""What a run tells its listeners (O11 iv): in order, in the run's thread (``Progress`` also in download threads).

When seeds run at the same time, the events of a seed come in its own thread. The listeners of the plugins are never
called at the same time.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, Any

from datoso.domain.plan import Action
from datoso.pipeline import DatResult

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from datoso.api.runs import SeedRun
    from datoso.features.migration import Migration
    from datoso.fetch.run import FetchResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunStarted:
    """A seed starts."""

    seed: str
    fetch: bool
    process: bool


@dataclass(frozen=True)
class RunFinished:
    """A seed ended."""

    seed: str
    run: SeedRun


@dataclass(frozen=True)
class ProcessStarted:
    """The DATs of a seed are read; ``PlanReady`` comes after it."""

    seed: str


@dataclass(frozen=True)
class SeedsStarted:
    """Several seeds begin, some at the same time: their events come mixed."""

    seeds: tuple[str, ...]


@dataclass(frozen=True)
class SeedsFinished:
    """The seeds of ``SeedsStarted`` ended, or were stopped."""


@dataclass(frozen=True)
class RunFailed:
    """One of the seeds of ``SeedsStarted`` could not run (it is locked, or broken)."""

    seed: str
    error: str


@dataclass(frozen=True)
class FetchFinished:
    """A fetch ended, well or not."""

    seed: str
    result: FetchResult


@dataclass(frozen=True)
class PlanReady:
    """What will be done with each DAT; nothing is written yet."""

    seed: str
    plan: tuple[DatResult, ...]
    only_plan: bool  # a preview: nothing will be written


@dataclass(frozen=True)
class Progress:
    """How far a download (bytes, if ``is_file``), a step of the seed, or the DATs of a run are."""

    seed: str
    label: str
    done: int
    total: int | None = None
    is_file: bool = False
    finished: bool = False
    state: str = ''  # Downloading, Extracting, Processing; at the end of a file Done or Not changed; '': a step


@dataclass(frozen=True)
class ChildrenMarked:
    """DATs that will be built again at their own next run, because a parent changed."""

    seed: str
    keys: tuple[str, ...]


@dataclass(frozen=True)
class Exported:
    """The files of an ``Export`` are in the user's folder."""

    seed: str
    name: str
    folder: Path
    written: int
    removed: int


@dataclass(frozen=True)
class Migrated:
    """The 1.x database was migrated."""

    migration: Migration


@dataclass(frozen=True)
class Warned:
    """Something the user should know; the run goes on."""

    text: str
    seed: str | None = None


class Events:
    """The listeners of one application."""

    def __init__(self) -> None:
        """Start with none."""
        self._listeners: dict[type, list[Callable[[Any], None]]] = defaultdict(list)
        self.plugins = RLock()  # held while something of a plugin runs

    def on(self, event: type, listener: Callable[[Any], None], *, name: str | None = None) -> None:
        """Call ``listener`` with each ``event``; with ``name`` (a plugin), its errors do not stop the run."""
        if name is None:
            self._listeners[event].append(listener)
            return

        def guarded(value: object) -> None:
            try:
                with self.plugins:
                    listener(value)
            except Exception as exc:
                logger.debug('%s', name, exc_info=exc)
                if event is not Warned:
                    self.send(Warned(f'plugin {name}: {type(exc).__name__}: {exc}'))
        self._listeners[event].append(guarded)

    def send(self, event: object) -> None:
        """Call the listeners of the event."""
        for listener in self._listeners[type(event)]:
            listener(event)


__all__ = [
    'Action', 'ChildrenMarked', 'DatResult', 'Events', 'Exported', 'FetchFinished', 'Migrated', 'PlanReady',
    'ProcessStarted', 'Progress', 'RunFailed', 'RunFinished', 'RunStarted', 'SeedsFinished', 'SeedsStarted', 'Warned',
]
