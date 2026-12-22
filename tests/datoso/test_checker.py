"""The value checker (decision 3c): conversions, and errors that say where the value came from."""
from pathlib import Path

import pytest

from datoso.checker import CheckError, as_bool, as_choice, as_int, as_list, as_optional_str, as_path, as_str


@pytest.mark.parametrize(('value', 'expected'), [
    (True, True), (False, False), ('true', True), ('Yes', True), ('on', True), ('1', True),
    ('false', False), ('NO', False), ('off', False), ('0', False), ('', False), (' True ', True),
])
def test_as_bool(value, expected):
    assert as_bool(value, 'x') is expected


@pytest.mark.parametrize('value', ['ture', 2, None, []])
def test_as_bool_errors_say_where(value):
    with pytest.raises(CheckError, match=r'settings\.automerge must be true or false, not'):
        as_bool(value, 'settings.automerge')


def test_as_int():
    assert as_int('3', 'x') == 3
    assert as_int(4, 'x') == 4
    assert as_int(5.0, 'x') == 5
    with pytest.raises(CheckError, match='must be a whole number'):
        as_int('three', 'x')
    with pytest.raises(CheckError, match='must be a whole number'):
        as_int(True, 'x')
    with pytest.raises(CheckError, match='must be a whole number'):
        as_int(2.5, 'x')
    with pytest.raises(CheckError, match='must be 0 or more'):
        as_int(-1, 'x', minimum=0)


def test_as_str_and_optional():
    assert as_str('a', 'x') == 'a'
    assert as_optional_str(None, 'x') is None
    with pytest.raises(CheckError, match='must be a text'):
        as_str(1, 'x')


def test_as_list():
    assert as_list('a, b,,c', 'x') == ['a', 'b', 'c']
    assert as_list(['a', 'b'], 'x') == ['a', 'b']
    with pytest.raises(CheckError, match='must be a list of texts'):
        as_list([1], 'x')


def test_as_path(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    assert as_path('~/DatRoot', 'x') == tmp_path / 'DatRoot'
    assert as_path('rel', 'x', base=tmp_path) == tmp_path / 'rel'
    assert as_path(Path('/abs'), 'x') == Path('/abs')
    with pytest.raises(CheckError, match='must be a path'):
        as_path('  ', 'x')


def test_as_choice():
    assert as_choice('SKIP', 'x', ['skip', 'replace']) == 'skip'
    with pytest.raises(CheckError, match='must be one of skip, replace'):
        as_choice('maybe', 'x', ['skip', 'replace'])
