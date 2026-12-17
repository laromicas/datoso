"""Where datoso keeps its files: XDG base directories by default, PATHS settings override them."""
import os
import shutil
from pathlib import Path

from datoso import ROOT_FOLDER
from datoso.configuration.configuration import config
from datoso.helpers.file_utils import parse_path

APP = 'datoso'


def _xdg(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or default).expanduser() / APP


def config_dir() -> Path:
    """$XDG_CONFIG_HOME/datoso (~/.config/datoso): settings you edit."""
    return _xdg('XDG_CONFIG_HOME', '~/.config')


def data_dir() -> Path:
    """$XDG_DATA_HOME/datoso (~/.local/share/datoso): the database and downloads."""
    return _xdg('XDG_DATA_HOME', '~/.local/share')


def state_dir() -> Path:
    """$XDG_STATE_HOME/datoso (~/.local/state/datoso): the log."""
    return _xdg('XDG_STATE_HOME', '~/.local/state')


def legacy_database_dir() -> Path:
    """Where datoso < 2.0 kept the database by default."""
    return config_dir()


def legacy_download_dir() -> Path:
    """Where datoso < 2.0 kept downloads by default."""
    return Path('~/.datoso/dats').expanduser()


def _setting(option: str) -> Path | None:
    value = config.get('PATHS', option)
    return parse_path(value) if value else None


def config_file() -> Path:
    """Return the user config file (read by datoso, written by ``config --save`` / ``--set``)."""
    return config_dir() / 'datoso.config'


def database_name() -> str:
    """File name of the database (PATHS.DatabaseFile)."""
    return config.get('PATHS', 'DatabaseFile') or 'datoso.json'


def database_dir() -> Path:
    """PATHS.DatosoPath if set; else the XDG data dir, or the pre-2.0 location while the database is still there."""
    if (path := _setting('DatosoPath')) is not None:
        return path
    new, old = data_dir(), legacy_database_dir()
    if not (new / database_name()).exists() and (old / database_name()).exists():
        return old
    return new


def database_file() -> Path:
    """Return the database file."""
    return database_dir() / database_name()


def log_dir() -> Path:
    """PATHS.LogPath, else PATHS.DatosoPath (next to the database, as before 2.0), else the XDG state dir."""
    for option in ('LogPath', 'DatosoPath'):
        if (path := _setting(option)) is not None:
            return path
    return state_dir()


def log_file() -> Path:
    """Return the log file."""
    return log_dir() / (config.get('LOG', 'LogFile') or 'datoso.log')


def download_dir() -> Path:
    """PATHS.DownloadPath if set; else the XDG data dir, or the pre-2.0 location while downloads are still there."""
    if (path := _setting('DownloadPath')) is not None:
        return path
    new, old = data_dir() / 'dats', legacy_download_dir()
    if not new.exists() and old.exists():
        return old
    return new


def reference_dir() -> Path:
    """Where updated systems.json / mia.json are written: PATHS.DatosoPath if set, else the XDG data dir."""
    return _setting('DatosoPath') or data_dir()


def reference_file(name: str, *, bundled: bool = False) -> Path:
    """Return the user's updated copy of a reference file if there is one, else the copy bundled with datoso."""
    user = reference_dir() / name
    return ROOT_FOLDER / name if bundled or not user.exists() else user


def reference_target(name: str, *, bundled: bool = False) -> Path:
    """Where an update of a reference file is written (``bundled``: into the installed package, for development)."""
    return ROOT_FOLDER / name if bundled else reference_dir() / name


def legacy_moves() -> list[tuple[Path, Path]]:
    """(old, new) moves that bring default pre-2.0 locations to the XDG ones; empty if there is nothing to move."""
    moves = []
    if _setting('DatosoPath') is None and database_dir() == legacy_database_dir():
        names = (database_name(), f'{database_name()}.bak')
        moves.extend((legacy_database_dir() / name, data_dir() / name)
                     for name in names if (legacy_database_dir() / name).exists())
    if _setting('DownloadPath') is None and download_dir() == legacy_download_dir():
        moves.append((legacy_download_dir(), data_dir() / 'dats'))
    return moves


def migrate_legacy() -> list[tuple[Path, Path]]:
    """Move the pre-2.0 default database and downloads to the XDG locations; return what was moved."""
    moves = legacy_moves()
    for old, new in moves:
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(old, new)
    return moves
