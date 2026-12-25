"""The installed seeds and plugins: the entry points ``datoso.seeds`` and ``datoso.plugins``."""
from __future__ import annotations

from dataclasses import dataclass, field
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from datoso.api.errors import SeedLoadError
from datoso.seed import SeedDefinition

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from datoso.api.app import Datoso
    from datoso.api.report import Reporter
    from datoso.api.runs import SeedRun
    from datoso.pipeline import DatResult

SEEDS, PLUGINS = 'datoso.seeds', 'datoso.plugins'


@dataclass(frozen=True)
class Plugin:
    """What a plugin adds; its settings are in the section with its name."""

    name: str
    commands: Any = None  # a typer app: ``datoso <name> …``
    listeners: Mapping[type, Callable[[Any], None]] = field(default_factory=dict)  # by event; read only
    transform: Callable[[Path, str], None] | None = None  # change a built DAT file (path, seed:name) before the swap
    after_dat: Callable[[DatResult], None] | None = None
    after_run: Callable[[SeedRun], None] | None = None
    # ``datoso dat`` on a terminal: the application, the filter, and the seed:name to open (or None)
    browse: Callable[[Datoso, str, str | None], None] | None = None
    # ``datoso`` alone on a terminal: the application, and what shows its events
    home: Callable[[Datoso, Reporter], None] | None = None


class Seeds:
    """The installed seeds, each one loaded only when it is used."""

    def __init__(self, definitions: Mapping[str, Callable[[], object]] | None = None) -> None:
        """``definitions``: the loader of each seed (default: the entry points)."""
        self._loaders = {point.name: point.load for point in entry_points(group=SEEDS)} \
            if definitions is None else dict(definitions)
        self._loaded: dict[str, SeedDefinition] = {}

    def names(self) -> list[str]:
        """Return the names, without loading the seeds."""
        return sorted(self._loaders)

    def load(self, name: str) -> SeedDefinition:
        """Return the definition of a seed; ``SeedLoadError`` if it is not there or it is broken."""
        if name in self._loaded:
            return self._loaded[name]
        if name not in self._loaders:
            msg = f'the seed {name} is not installed'
            raise SeedLoadError(msg)
        try:
            definition = self._loaders[name]()
        except Exception as exc:
            msg = f'the seed {name} can not be loaded: {type(exc).__name__}: {exc}'
            raise SeedLoadError(msg) from exc
        if not isinstance(definition, SeedDefinition) or definition.name != name:
            msg = f'the seed {name} can not be loaded: its entry point is not the SeedDefinition of {name}'
            raise SeedLoadError(msg)
        self._loaded[name] = definition
        return definition

    def load_all(self) -> tuple[list[SeedDefinition], list[SeedLoadError]]:
        """Return the seeds that load, and the errors of the others."""
        definitions, errors = [], []
        for name in self.names():
            try:
                definitions.append(self.load(name))
            except SeedLoadError as exc:
                errors.append(exc)
        return definitions, errors


def installed_plugins() -> tuple[list[Plugin], list[str]]:
    """Return the plugins that load, and what is wrong with the others."""
    plugins, errors = [], []
    for point in entry_points(group=PLUGINS):
        try:
            plugin = point.load()
        except Exception as exc:  # noqa: BLE001 - a broken plugin never stops datoso
            errors.append(f'the plugin {point.name} can not be loaded: {type(exc).__name__}: {exc}')
            continue
        if isinstance(plugin, Plugin):
            plugins.append(plugin)
        else:
            errors.append(f'the plugin {point.name} can not be loaded: its entry point is not a Plugin')
    return plugins, errors
