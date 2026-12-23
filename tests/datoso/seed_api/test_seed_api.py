"""The public seed API (O4a-O4c): helpers, settings view, definition."""
import dataclasses
from types import MappingProxyType

import pytest

from datoso import seed
from datoso.seed import (
    AUTO,
    NameParts,
    SeedDefinition,
    SeedSettings,
    Source,
    groups,
    last_group,
    remove_extra_spaces,
    split_name,
)
from datoso.settings import Settings


def settings(**sections):
    return Settings(MappingProxyType(sections))


def test_naming_helpers():
    assert groups('Sony - PlayStation (10992) (2026-12-21)') == ['10992', '2026-12-21']
    assert last_group('Sony - PlayStation (10992) (2026-12-21)') == '2026-12-21'
    assert last_group('no groups') is None
    assert last_group(None) is None
    assert split_name('Sony - PlayStation - Extra') == ['Sony', 'PlayStation', 'Extra']
    assert remove_extra_spaces(' MAME   ROMs  (split) ') == 'MAME ROMs (split)'


def test_seed_settings_reads_its_section_and_general_only():
    view = SeedSettings(settings(REDUMP={'SerialVersion': 'false', 'X': 'y'}, GENERAL={'UnionCharacter': '-'}), 'redump')
    assert view.get('x') == 'y'
    assert view.get('missing', 'z') == 'z'
    assert view.boolean('SerialVersion', default=True) is False
    assert view.general('UnionCharacter') == '-'


def test_definition_sources_can_depend_on_the_settings():
    def namer(dat, ctx):
        return NameParts()

    def sources(view):
        return [Source(folder, namer) for folder in (view.get('folders') or '').split(',')]
    fixed = SeedDefinition('x', 'x', 'X', '1', fetch=lambda: None, sources=(Source('', namer),))
    dynamic = dataclasses.replace(fixed, sources=sources)
    view = SeedSettings(settings(X={'folders': 'a,b'}), 'x')
    assert [s.folder for s in fixed.sources_for(view)] == ['']
    assert [s.folder for s in dynamic.sources_for(view)] == ['a', 'b']


def test_types_are_frozen_and_default_as_decided():
    parts = NameParts('Sony', 'PlayStation')
    assert (parts.prefix, parts.suffixes, parts.tags, parts.seed) == (AUTO, (), None, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        parts.company = 'x'
    assert all(hasattr(seed, name) for name in seed.__all__)
