"""The resolver (O4b.3): the sheet wins, extra_configs, prefix, tags, collections, settings.path."""
import pytest

from datoso.domain.resolve import Systems, raw_naming, resolve, target_of
from datoso.seed import NameParts
from datoso.store.records import SettingsGroup

SYSTEMS = Systems([
    {'company': 'Sony', 'system': 'PlayStation', 'system_type': 'Console',
     'extra_configs': {'empty_suffix': {'redump': 'Discs'}, 'if_suffix': {
         'SBI Subchannels': {'suffix': 'SBI Subchannels'}, 'Dev Kit': {'modifier': 'Source Code'}, 'Off': {}}}},
    {'company': 'Sony', 'system': 'PlayStation', 'system_type': 'Handheld'},  # a duplicate: the first row wins
    {'company': None, 'system': 'Sega ALLS', 'system_type': 'Arcade',
     'override': {'company': 'Sega', 'system': 'Alls', 'suffix': 'DataCollective', 'modifier': ''}},
    {'company': None, 'system': 'By sheet', 'system_type': 'Arcade', 'override': {'collection': 'DataCollective'}},
    {'company': 'Audio CD', 'system': 'Tracks', 'system_type': 'Computer', 'override': {'company': '', 'system': 'Audio CD'}},
    {'company': 'Audio CD', 'system': 'Old', 'system_type': 'Computer', 'override': {'company': None, 'system': 'New'}},
    {'company': 'Acorn', 'system': 'Risc', 'system_type': 'Computer', 'extra_configs': {
        'additional_suffix': {'nointro': 'More'}}},
])
PREFIXES = {'Console': 'Consoles', 'Computer': 'Computer', 'Source Code': 'Other/Source Code', 'Arcade': 'Arcade/'}


def path(parts, key='redump', **options):
    return resolve(raw_naming(parts), 'x.dat', systems=SYSTEMS, prefixes=PREFIXES, systems_key=key, **options).path


@pytest.mark.parametrize(('parts', 'key', 'expected'), [
    (NameParts('Sony', 'PlayStation'), 'redump', 'Consoles/Sony/PlayStation/Discs'),
    (NameParts('Sony', 'PlayStation'), 'nointro', 'Consoles/Sony/PlayStation'),
    (NameParts('Sony', 'PlayStation', suffixes=('Demos', 'EU')), 'redump', 'Consoles/Sony/PlayStation/Demos/EU'),
    (NameParts('Sony', 'PlayStation', tags=('SBI Subchannels',)), 'redump', 'Consoles/Sony/PlayStation/SBI Subchannels'),
    (NameParts('Sony', 'PlayStation', tags=('Unknown', 'Off')), 'redump', 'Consoles/Sony/PlayStation/Discs'),
    (NameParts('Sony', 'PlayStation', suffixes=('Dev Kit',)), 'redump', 'Other/Source Code/Sony/PlayStation/Dev Kit'),
    (NameParts(None, 'Sega ALLS', suffixes=('x',)), 'eggman', 'Arcade/Sega/Alls/DataCollective'),  # the sheet replaces
    (NameParts(None, 'Sega ALLS', 'Lost Level', ('Extras',)), 'eggman', 'Arcade/Sega/Alls/Lost Level/DataCollective/Extras'),
    (NameParts('Sony', 'PlayStation', 'Lost Level'), 'nointro', 'Consoles/Sony/PlayStation/Lost Level'),
    (NameParts(None, 'By sheet', suffixes=('x',)), 'eggman', 'Arcade/By sheet/DataCollective/x'),
    (NameParts('Acorn', 'Risc', suffixes=('a',)), 'nointro', 'Computer/Acorn/Risc/a/More'),
    (NameParts('Audio CD', 'Tracks'), 'nointro', 'Computer/Audio CD'),  # '' in the sheet: no company folder
    (NameParts('Audio CD', 'Old'), 'nointro', 'Computer/Audio CD/New'),  # null: ignored, as in 1.x
    (NameParts('Not', 'Listed'), 'redump', 'Not/Listed'),
    (NameParts('Not', 'Listed', modifier='Source Code'), 'redump', 'Other/Source Code/Not/Listed'),
    (NameParts('Sony', 'PlayStation', prefix='Emulators'), 'nointro', 'Emulators/Sony/PlayStation'),
    (NameParts('Sony', 'PlayStation', prefix=None), 'nointro', 'Sony/PlayStation'),
    (NameParts('Sony', 'PlayStation', prefix='/abs'), 'nointro', '/abs/Sony/PlayStation'),
])
def test_paths(parts, key, expected):
    assert path(parts, key) == expected


def test_opt_out_and_last_folder():
    assert path(NameParts('Sony', 'PlayStation'), use_systems=False) == 'Sony/PlayStation'
    assert path(NameParts('Sony', 'PlayStation'), last_folder='release') == 'Consoles/Sony/PlayStation/Discs/release'


def test_always_discs_only_fills_an_empty_suffix():
    def discs(parts, key='nointro'):
        return path(parts, key, always_discs=True)
    assert discs(NameParts('Sony', 'PlayStation')) == 'Consoles/Sony/PlayStation/Discs'
    assert discs(NameParts('Not', 'Listed')) == 'Not/Listed/Discs'
    assert discs(NameParts('Sony', 'PlayStation'), 'redump') == 'Consoles/Sony/PlayStation/Discs'  # not twice
    assert discs(NameParts('Sony', 'PlayStation', suffixes=('Demos',))) == 'Consoles/Sony/PlayStation/Demos'
    assert discs(NameParts('Sony', 'PlayStation', 'Lost Level')) == 'Consoles/Sony/PlayStation/Lost Level'


def test_calculated_holds_the_resolved_names_and_naming_the_raw_ones():
    naming = raw_naming(NameParts(None, 'Sega ALLS', 'Mine', ('a',)))
    calculated = resolve(naming, 'f.dat', systems=SYSTEMS, prefixes=PREFIXES, systems_key='eggman')
    assert (calculated.company, calculated.system, calculated.system_type, calculated.collection) == \
        ('Sega', 'Alls', 'Arcade', 'Mine')
    assert (naming.company, naming.system, naming.prefix, naming.tags) == (None, 'Sega ALLS', 'AUTO', ['a'])


def test_settings_win_over_the_calculated_place():
    calculated = resolve(raw_naming(NameParts('A', 'B')), 'f.dat', systems=SYSTEMS, prefixes={}, systems_key='x')
    assert target_of(SettingsGroup(), calculated).to_json() == {'path': 'A/B', 'file': 'f.dat'}
    assert target_of(SettingsGroup(path='Mine'), calculated).to_json() == {'path': 'Mine', 'file': 'f.dat'}
    assert target_of(SettingsGroup(file='g.dat'), calculated).to_json() == {'path': 'A/B', 'file': 'g.dat'}
