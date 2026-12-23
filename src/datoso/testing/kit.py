"""Check a seed's definition and its namers."""
from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso import ROOT_FOLDER
from datoso.domain.resolve import raw_naming, resolve
from datoso.pipeline.sources import Found, folder_files
from datoso.reference import load_systems
from datoso.seed.api import AUTO, NameContext, NameParts, SeedDefinition, SeedSettings
from datoso.settings import load_settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from datoso.domain.resolve import Systems
    from datoso.seed.api import DatInfo, Source
    from datoso.settings import Settings
    from datoso.store.records import Calculated


def test_settings(values: Mapping[tuple[str, str], str] | None = None) -> Settings:  # noqa: PT028
    """Return the package's default settings with some ``(section, key)`` changed: never the user's."""
    return load_settings([ROOT_FOLDER / 'datoso.ini'], {}, values)


test_settings.__test__ = False  # not a test, whatever its name says to pytest
_systems = cache(load_systems)


def _source(seed: SeedDefinition, folder: str | None, settings: Settings) -> Source:
    sources = seed.sources_for(SeedSettings(settings, seed.name))
    found = [source for source in sources if folder is None or source.folder == folder]
    if not found or (folder is None and len(found) > 1):
        msg = f'{seed.name}: say which source: {[source.folder for source in sources]}, not {folder!r}'
        raise LookupError(msg)
    return found[0]


def name_info(seed: SeedDefinition, info: DatInfo, source: str | None = None, *, systems: Systems | None = None,
              settings: Settings | None = None) -> tuple[NameParts, Calculated]:
    """Name and resolve a DAT from its header alone; ``source``: the folder of its source."""
    settings = settings or test_settings()
    origin = _source(seed, source, settings)
    parts = origin.namer(info, NameContext(seed.name, SeedSettings(settings, seed.name)))
    file = parts.name or info.name or info.file.name if info.format == 'folder' else info.file.name
    return parts, resolve(
        raw_naming(parts), file, systems=systems or _systems(), prefixes=settings.items('PREFIXES'),
        systems_key=origin.systems_key or seed.name, use_systems=origin.resolve,
        always_discs=origin.discs and settings.boolean('PROCESS', 'AlwaysDiscs', seed=seed.name))


def name_dat(seed: SeedDefinition, path: str | Path, source: str | None = None, *, systems: Systems | None = None,
             settings: Settings | None = None) -> Calculated:
    """Name and resolve a DAT file or folder: the namer and the resolver, with the real systems sheet by default."""
    path, settings = Path(path), settings or test_settings()
    origin = _source(seed, source, settings)
    found = Found(origin, path, folder_files(path, origin.folder_files) if origin.kind == 'folder' else {'': path})
    return name_info(seed, found.info(), origin.folder, systems=systems, settings=settings)[1]


def check_namer_stable(seed: SeedDefinition, path: str | Path, source: str | None = None) -> list[str]:
    """Name a DAT twice: the result must be the same."""
    first, second = (name_dat(seed, path, source) for _ in range(2))
    return [] if first == second else [f'{Path(path).name}: {first} and then {second}']


def check_definition(seed: Any) -> list[str]:  # noqa: ANN401 - whatever the seed gives
    """Return what is wrong in a definition."""
    if not isinstance(seed, SeedDefinition):
        return [f'SEED must be a SeedDefinition, not {type(seed).__name__}']
    needed = ('name', 'prefix', 'description', 'version')
    problems = [f'{field} is empty' for field in needed if not getattr(seed, field)]
    if seed.fetch is not None and not callable(seed.fetch):
        problems.append('fetch is not a function')
    sources = seed.sources_for(SeedSettings(test_settings(), seed.name))
    folders = [source.folder for source in sources]
    if not folders:
        problems.append('it has no source')
    twice = sorted({folder for folder in folders if folders.count(folder) > 1})
    problems += [f'two sources have the folder {folder!r}' for folder in twice]
    for number, rule in enumerate(seed.rules, 1):
        name = rule.get('name') or f'number {number}'
        if not (conditions := rule.get('rules') or ([rule] if 'key' in rule else [])):
            problems.append(f'rule {name}: it has no condition')
        if any('key' not in one for one in conditions):
            problems.append(f'rule {name}: a condition has no key')
        if 'source' in rule and rule['source'] not in folders:
            problems.append(f'rule {name}: no source has the folder {rule["source"]!r}')
    return problems


def describe(parts: NameParts) -> str:
    """Return the parts that are set, for a message."""
    return ', '.join(f'{key}={value!r}' for key, value in vars(parts).items() if value not in (None, (), AUTO))
