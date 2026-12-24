"""Where datoso 2.0 keeps its files: the ``PATHS`` settings, else the XDG base directories."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from datoso import ROOT_FOLDER
from datoso.checker import CheckError

if TYPE_CHECKING:
    from datoso.settings import Settings

APP = 'datoso'


def _xdg(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or default).expanduser() / APP


@dataclass(frozen=True)
class Paths:
    """The places of one ``Settings``."""

    settings: Settings

    @property
    def store(self) -> Path:
        """The store folder: ``DatosoPath``; else the XDG data folder, or ``~/.config/datoso`` if only it has one."""
        if path := self.settings.path('PATHS', 'DatosoPath'):
            return path
        new, old = _xdg('XDG_DATA_HOME', '~/.local/share'), _xdg('XDG_CONFIG_HOME', '~/.config')
        name = self.settings.get('PATHS', 'DatabaseFile') or 'datoso.json'
        return old if not (new / name).exists() and (old / name).exists() else new

    @property
    def database(self) -> Path:
        """The database of datoso 1.x (the manifest has the same place, with the default name)."""
        return self.store / (self.settings.get('PATHS', 'DatabaseFile') or 'datoso.json')

    @property
    def downloads(self) -> Path:
        """``DownloadPath``; else the XDG data folder, or ``~/.datoso/dats`` if only it is there."""
        if path := self.settings.path('PATHS', 'DownloadPath'):
            return path
        new, old = _xdg('XDG_DATA_HOME', '~/.local/share') / 'dats', Path('~/.datoso/dats').expanduser()
        return old if not new.exists() and old.exists() else new

    @property
    def dat_root(self) -> Path:
        """``DatPath``."""
        if path := self.settings.path('PATHS', 'DatPath'):
            return path
        msg = 'PATHS.DatPath is not set'
        raise CheckError(msg)

    @property
    def log(self) -> Path:
        """The log file: in ``LogPath``, else in ``DatosoPath``, else in the XDG state folder."""
        folder = self.settings.path('PATHS', 'LogPath') or self.settings.path('PATHS', 'DatosoPath') \
            or _xdg('XDG_STATE_HOME', '~/.local/state')
        return folder / (self.settings.get('LOG', 'LogFile') or 'datoso.log')

    def reference_target(self, name: str) -> Path:
        """Where an updated reference file (the systems sheet, the MIA list) is written."""
        return (self.settings.path('PATHS', 'DatosoPath') or _xdg('XDG_DATA_HOME', '~/.local/share')) / name

    def reference(self, name: str) -> Path:
        """Return the updated copy of a reference file, else the one in the package."""
        path = self.reference_target(name)
        return path if path.is_file() else ROOT_FOLDER / name

    # ------------------------------------------------------------------ the default places of 1.x

    def legacy_moves(self) -> list[tuple[Path, Path]]:
        """Return the (old, new) moves that bring the default places of 1.x to the XDG ones."""
        moves = []
        old, new = _xdg('XDG_CONFIG_HOME', '~/.config'), _xdg('XDG_DATA_HOME', '~/.local/share')
        if not self.settings.path('PATHS', 'DatosoPath') and self.store == old:
            name = self.settings.get('PATHS', 'DatabaseFile') or 'datoso.json'
            names = dict.fromkeys((name, 'datoso.json', 'records', 'datoso.json.schema1.bak', f'{name}.bak'))
            moves += [(old / one, new / one) for one in names if (old / one).exists() and not (new / one).exists()]
        if not self.settings.path('PATHS', 'DownloadPath') and self.downloads != new / 'dats':
            moves.append((self.downloads, new / 'dats'))
        return moves
