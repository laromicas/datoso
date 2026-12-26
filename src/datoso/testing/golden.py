"""Golden files (O16 i): the header of real DATs and where each one must go, with no ROM data."""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from datoso.seed.api import DatInfo
from datoso.testing.kit import describe, name_info, test_settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from datoso.domain.resolve import Systems
    from datoso.seed.api import SeedDefinition


def _info(entry: Mapping[str, Any]) -> DatInfo:
    header = {key: value for key, value in entry['header'].items() if value is not None}
    if entry.get('kind') != 'folder':
        return DatInfo(header.get('name'), header.get('description'), header, Path(entry['file']),
                       folder=entry.get('folder', ''))
    members = tuple(_info({'kind': 'file', **member}) for member in entry.get('members', ()))
    return DatInfo(Path(entry['file']).name, None, {}, Path(entry['file']), 'folder', members)


def golden(seed: SeedDefinition, folder: str | Path, *, update: bool = False,
           systems: Systems | None = None) -> list[str]:
    """Return the DATs of ``folder``'s golden files whose name, seed or path is different.

    ``update`` saves the new ones; then only the DATs whose namer fails are returned.
    """
    problems = []
    for file in sorted(Path(folder).glob('*.json')):
        data = json.loads(file.read_text(encoding='utf-8'))
        prefixes = data.get('generated', {}).get('settings', {}).get('PREFIXES', {})
        settings = test_settings({('PREFIXES', key): value for key, value in prefixes.items()})
        for entry in data['dats']:
            if 'expected' not in entry:
                continue
            try:
                parts, calculated = name_info(seed, _info(entry), data['source'], systems=systems, settings=settings)
            except Exception as exc:  # noqa: BLE001 - whatever the namer raises is the result
                problems.append(f'{file.name}: {entry["file"]}: {type(exc).__name__}: {exc}')
                continue
            now = {'name': parts.name or _info(entry).name, 'seed': parts.seed or seed.name, 'path': calculated.path}
            before = {'name': entry['name'], 'seed': entry['seed'], 'path': entry['expected']['path']}
            if now == before:
                continue
            if update:
                entry.update(name=now['name'], seed=now['seed'],
                             expected={'path': now['path'], 'target': f'{now["path"]}/{calculated.file}'})
                continue
            different = ', '.join(f'{key} {before[key]!r} → {now[key]!r}' for key in now if now[key] != before[key])
            problems.append(f'{file.name}: {entry["file"]}: {different} ({describe(parts)})')
        if update:
            file.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    return problems
