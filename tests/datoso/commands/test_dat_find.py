"""Tests for ``datoso dat --find`` filters."""
from argparse import Namespace
from unittest import mock

import pytest

from datoso.commands.helpers import dat as dat_helper
from datoso.commands.helpers.dat import matches_find, parse_find

DATS = [
    {'seed': 'nointro', 'name': 'Nintendo - Game Boy', 'enabled': True},
    {'seed': 'nointro', 'name': 'Nintendo - Game Boy Advance', 'enabled': False},
    {'seed': 'redump', 'name': 'Sony - PlayStation', 'enabled': True, 'parent': 'x=y'},
]


@pytest.mark.parametrize(('text', 'expected'), [
    ('seed=nointro', [('seed', '=', 'nointro')]),
    ('seed!=nointro', [('seed', '!=', 'nointro')]),
    ('name~=game boy', [('name', '~=', 'game boy')]),
    ('seed=redump;name~=play', [('seed', '=', 'redump'), ('name', '~=', 'play')]),
    ('parent=x=y', [('parent', '=', 'x=y')]),
    ('name=a!=b', [('name', '=', 'a!=b')]),
    (' seed = nointro ;', [('seed', '=', 'nointro')]),
])
def test_parse_find(text, expected):
    assert parse_find(text) == expected


@pytest.mark.parametrize(('text', 'message'), [
    ('seed', 'expected <field><operator><value>'),
    ('=nointro', 'expected <field><operator><value>'),
    ('name~=(', 'invalid regex'),
    (';', 'empty filter'),
])
def test_parse_find_errors(text, message):
    with pytest.raises(ValueError, match=message):
        parse_find(text)


@pytest.mark.parametrize(('text', 'names'), [
    ('seed=nointro', ['Nintendo - Game Boy', 'Nintendo - Game Boy Advance']),
    ('seed!=nointro', ['Sony - PlayStation']),
    ('name~=game boy', ['Nintendo - Game Boy', 'Nintendo - Game Boy Advance']),
    ('name~=^nintendo - game boy$', ['Nintendo - Game Boy']),
    ('seed=nointro;enabled=False', ['Nintendo - Game Boy Advance']),
    ('parent=x=y', ['Sony - PlayStation']),
    ('parent!=x=y', ['Nintendo - Game Boy', 'Nintendo - Game Boy Advance']),
    ('seed=NOINTRO', []),
])
def test_matches_find(text, names):
    conditions = parse_find(text)
    assert [dat['name'] for dat in DATS if matches_find(dat, conditions)] == names


def test_find_command_prints_matches(capsys):
    with mock.patch.object(dat_helper.Dat, 'all', return_value=DATS), \
         mock.patch.object(dat_helper, 'print_dats') as print_dats:
        dat_helper.helper_command_dat(Namespace(dat_name=None, all=False, find='seed!=nointro'))
    assert print_dats.call_args.args[1] == [DATS[2]]
    assert 'seed!=nointro' in capsys.readouterr().err


def test_find_command_rejects_bad_filter(capsys):
    with pytest.raises(SystemExit) as exc:
        dat_helper.helper_command_dat(Namespace(dat_name=None, all=False, find='seed'))
    assert exc.value.code == 1
    assert 'expected <field><operator><value>' in capsys.readouterr().err
