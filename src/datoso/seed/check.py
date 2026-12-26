"""Check a seed definition: for the test kit and ``datoso doctor``."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from datoso.seed.api import SeedDefinition, SeedSettings

if TYPE_CHECKING:
    from datoso.settings import Settings


def definition_problems(seed: Any, settings: Settings) -> list[str]:  # noqa: ANN401 - whatever the seed gives
    """Return what is wrong in a definition."""
    if not isinstance(seed, SeedDefinition):
        return [f'SEED must be a SeedDefinition, not {type(seed).__name__}']
    needed = ('name', 'prefix', 'description', 'version')
    problems = [f'{field} is empty' for field in needed if not getattr(seed, field)]
    if seed.fetch is not None and not callable(seed.fetch):
        problems.append('fetch is not a function')
    sources = seed.sources_for(SeedSettings(settings, seed.name))
    folders = [source.folder for source in sources]
    if not folders:
        problems.append('it has no source')
    twice = sorted({folder for folder in folders if folders.count(folder) > 1})
    problems += [f'two sources have the folder {folder!r}' for folder in twice]
    problems += [f'the source {source.folder!r} has folder DATs, so it can not be recursive'
                 for source in sources if source.recursive and source.kind == 'folder']
    for number, rule in enumerate(seed.rules, 1):
        name = rule.get('name') or f'number {number}'
        if not (conditions := rule.get('rules') or ([rule] if 'key' in rule else [])):
            problems.append(f'rule {name}: it has no condition')
        if any('key' not in one for one in conditions):
            problems.append(f'rule {name}: a condition has no key')
        if 'source' in rule and rule['source'] not in folders:
            problems.append(f'rule {name}: no source has the folder {rule["source"]!r}')
    return problems
