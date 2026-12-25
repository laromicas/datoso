"""Settings for datoso 2.0 (overhaul O13): read once, frozen, passed down (``Settings``, ``load_settings``).

Sources, from low to high priority: the package ``datoso.ini``, ``~/.datosorc``, ``$XDG_CONFIG_HOME/datoso/
datoso.config``, ``./.datosorc``, environment variables, then CLI values. Section and key names are case-insensitive.

- Environment: ``DATOSO_<SECTION>__<OPTION>`` (e.g. ``DATOSO_PATHS__DATPATH=/data``). The pre-2.0 form
  ``SECTION.OPTION`` is still read, with a deprecation warning.
- A key that a core section does not know goes to ``Settings.unknown``, with its file and the closest known key.
- A seed section may set any ``[PROCESS]`` or ``[DOWNLOAD]`` key; for that seed it wins.
- Path keys are given back ``~``-expanded and absolute.
- ``Settings.warnings`` has what is wrong; the caller shows it.
"""
from __future__ import annotations

import configparser
import difflib
import os
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from datoso import ROOT_FOLDER
from datoso.checker import as_bool, as_int, as_path

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

ENV_PREFIX = 'DATOSO_'
SEED_OVERRIDABLE = ('PROCESS', 'DOWNLOAD')  # sections whose keys a seed section may set
FREE_SECTIONS = ('PREFIXES', 'UPDATE_URLS')  # any key is valid there


def config_files() -> list[Path]:
    """Return the settings files, from low to high priority (the same files and order as before 2.0)."""
    xdg = Path(os.environ.get('XDG_CONFIG_HOME', '~/.config')).expanduser()
    return [ROOT_FOLDER / 'datoso.ini', Path.home() / '.datosorc', xdg / 'datoso' / 'datoso.config',
            Path.cwd() / '.datosorc']


@dataclass(frozen=True)
class Settings:
    """All settings, read once and not changed afterwards. Section and key names are case-insensitive."""

    sections: Mapping[str, Mapping[str, str]]  # section (upper case) → {key (as first written): value}
    warnings: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()  # the warnings about keys that datoso does not know
    base: Path = field(default_factory=Path.cwd)  # relative paths are made absolute from here
    cli: Mapping[tuple[str, str], str] = field(default_factory=dict)  # the values of the flags

    def _section(self, section: str) -> Mapping[str, str]:
        return self.sections.get(section.upper(), MappingProxyType({}))

    @staticmethod
    def _lookup(values: Mapping[str, str], key: str) -> str | None:
        wanted = key.lower()
        return next((value for name, value in values.items() if name.lower() == wanted), None)

    def get(self, section: str, key: str, default: str | None = None, *, seed: str | None = None) -> str | None:
        """Return the value of ``section.key`` (``seed``'s section wins for PROCESS/DOWNLOAD keys), else ``default``."""
        if seed and section.upper() in SEED_OVERRIDABLE:
            value = self._lookup(self._section(seed), key)
            if value is not None:
                return value
        value = self._lookup(self._section(section), key)
        return default if value is None else value

    def has(self, section: str, key: str, *, seed: str | None = None) -> bool:
        """Whether ``section.key`` is set (in any source)."""
        return self.get(section, key, seed=seed) is not None

    def boolean(self, section: str, key: str, default: bool = False, *, seed: str | None = None) -> bool:  # noqa: FBT001, FBT002
        """``section.key`` as true/false (an empty value is ``default``)."""
        value = self.get(section, key, seed=seed)
        return default if value is None or not value.strip() else as_bool(value, f'{section}.{key}')

    def integer(self, section: str, key: str, default: int = 0, *, seed: str | None = None) -> int:
        """``section.key`` as a whole number (an empty value is ``default``)."""
        value = self.get(section, key, seed=seed)
        return default if value is None or not value.strip() else as_int(value, f'{section}.{key}')

    def path(
        self, section: str, key: str, default: str | Path | None = None, *, seed: str | None = None,
    ) -> Path | None:
        """``section.key`` as an absolute path, ``~`` expanded (an empty value is ``default``; ``None`` if neither)."""
        value = self.get(section, key, seed=seed)
        if value is None or not value.strip():
            if default is None:
                return None
            value = str(default)
        return as_path(value, f'{section}.{key}', base=self.base)

    def items(self, section: str) -> dict[str, str]:
        """Return a copy of one section."""
        return dict(self._section(section))


def _read_files(files: Iterable[Path]) -> dict[str, dict[str, str]]:
    merged: dict[str, dict[str, str]] = {}
    for path in files:
        if not path.is_file():
            continue
        parser = configparser.ConfigParser(allow_no_value=True, interpolation=None)
        parser.optionxform = str  # type: ignore[assignment,method-assign]
        parser.read(path, encoding='utf-8')
        for section in parser.sections():
            for key, value in parser.items(section):
                _set(merged, section, key, '' if value is None else value)
    return merged


def _set(sections: dict[str, dict[str, str]], section: str, key: str, value: str) -> None:
    """Set a value, keeping the key's first spelling (keys are case-insensitive)."""
    values = sections.setdefault(section.upper(), {})
    name = next((existing for existing in values if existing.lower() == key.lower()), key)
    values[name] = value


def _from_environment(environ: Mapping[str, str], known: Iterable[str]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(section, key, value) from DATOSO_SECTION__OPTION, and from the pre-2.0 SECTION.OPTION (with a warning)."""
    found, warnings = [], []
    sections = {name.upper() for name in known}
    for name, value in environ.items():
        if name.upper().startswith(ENV_PREFIX) and '__' in name[len(ENV_PREFIX):]:
            section, key = name[len(ENV_PREFIX):].split('__', 1)
            found.append((section, key, value))
        elif '.' in name and name.split('.', 1)[0].upper() in sections:
            section, key = name.split('.', 1)
            found.append((section, key, value))
            warnings.append(f'environment variable {name} is the pre-2.0 form; use '
                            f'{ENV_PREFIX}{section.upper()}__{key.upper()}')
    return found, warnings


def unknown_keys(file: Path) -> dict[str, list[str]]:
    """Return the keys of a file that its core sections do not know, and every key of the other sections."""
    known = _read_files(config_files()[:1])
    found = {}
    for section, keys in _read_files([file]).items():
        names = {key.lower() for key in known.get(section, {})}
        if section not in FREE_SECTIONS:
            found[section] = [key for key in keys if key.lower() not in names]
    return {section: keys for section, keys in found.items() if keys or section not in known}


def core_sections() -> set[str]:
    """Return the sections of datoso itself; the others are of the seeds."""
    return set(_read_files(config_files()[:1]))


def _unknown_warnings(files: Iterable[Path], known: Mapping[str, Mapping[str, str]]) -> list[str]:
    warnings = []
    _, home, _, local = config_files()
    for file in dict.fromkeys(files):
        for section, keys in unknown_keys(file).items():
            names = {key.lower(): key for key in known.get(section, {})}
            for key in keys if names else ():
                close = difflib.get_close_matches(key.lower(), names, n=1)
                hint = f'; did you mean {names[close[0]]}?' if close else ''
                flag = ' --local' if file == local else ''
                fix = 'remove its line' if file == home != local else \
                    f'"datoso config --unset {section}.{key}{flag}" removes it'
                warnings.append(f'unknown setting {section}.{key} in {file}{hint} ({fix})')
    return warnings


def load_settings(
    files: Iterable[Path] | None = None,
    environ: Mapping[str, str] | None = None,
    cli: Mapping[tuple[str, str], str] | None = None,
    *,
    base: Path | None = None,
) -> Settings:
    """Read the settings: files (``config_files()`` by default), then the environment, then CLI values."""
    files = list(config_files() if files is None else files)
    sections = _read_files(files)
    known = {section: dict(keys) for section, keys in _read_files(files[:1]).items()}  # the package defaults
    unknown = _unknown_warnings(files[1:], known)
    found, warnings = _from_environment(os.environ if environ is None else environ, known)
    for section, key, value in found:
        _set(sections, section, key, value)
    for (section, key), value in (cli or {}).items():
        _set(sections, section, key, value)
    frozen = MappingProxyType({name: MappingProxyType(dict(values)) for name, values in sections.items()})
    return Settings(frozen, tuple(warnings), tuple(unknown), base or Path.cwd(), dict(cli or {}))
