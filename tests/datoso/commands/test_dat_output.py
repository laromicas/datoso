"""Printed `datoso dat` output: names, table (short columns), json/csv (every field unless --fields)."""
import csv
import io
import json
from argparse import Namespace

import pytest
from datoso.commands.helpers.dat import TABLE_FIELDS, dat_fields, print_dats, wants_interactive

DATS = [
    {'seed': 'nointro', 'name': 'Nintendo - NES', 'system': 'NES', 'path': 'Consoles/Nintendo/NES'},
    {'seed': 'eggman', 'name': 'TeknoParrot', 'status': 'disabled', 'automerge': True, 'parent': 'x:y'},
]


def args(**given):
    return Namespace(**{'only_names': False, 'fields': None, 'output': None, 'details': False, 'interactive': None,
                        'set': None, 'unset': None, 'delete': False, 'mark_mias': False, **given})


@pytest.mark.parametrize(('given', 'terminal', 'expected'), [
    ({}, True, True), ({}, False, False),
    ({'details': True}, True, True),
    ({'only_names': True}, True, False), ({'fields': ['name']}, True, False), ({'output': 'json'}, True, False),
    ({'set': 'status=disabled'}, True, False), ({'mark_mias': True}, True, False),
    ({'interactive': False}, True, False), ({'interactive': True}, False, True),
])
def test_wants_interactive(given, terminal, expected):
    assert wants_interactive(args(**given), terminal=terminal) is expected


def test_table_shows_the_short_columns_unless_asked():
    assert dat_fields(args(), DATS) == TABLE_FIELDS
    assert 'full_name' in dat_fields(args(details=True), DATS)
    assert dat_fields(args(fields=['system']), DATS) == ['seed', 'name', 'system']


def test_json_and_csv_export_every_field_unless_fields():
    assert dat_fields(args(output='json'), DATS) == ['seed', 'name', 'system', 'path', 'status', 'automerge', 'parent']
    assert dat_fields(args(output='csv', fields=['system', 'path']), DATS) == ['system', 'path']


def test_json_output(capsys):
    print_dats(args(output='json'), DATS)
    out = json.loads(capsys.readouterr().out)
    assert out[0] == {'seed': 'nointro', 'name': 'Nintendo - NES', 'system': 'NES', 'path': 'Consoles/Nintendo/NES',
                      'status': None, 'automerge': None, 'parent': None}  # stored values, nothing filled in
    assert out[1]['automerge'] is True


def test_csv_output(capsys):
    print_dats(args(output='csv', fields=['name', 'status']), DATS)
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert rows == [{'name': 'Nintendo - NES', 'status': ''}, {'name': 'TeknoParrot', 'status': 'disabled'}]


def test_table_and_names_output(capsys):
    print_dats(args(), DATS)
    table = capsys.readouterr().out
    assert 'enabled' in table and 'disabled' in table and 'NES' not in table.replace('Nintendo - NES', '')
    print_dats(args(only_names=True), DATS)
    assert capsys.readouterr().out == 'nointro:Nintendo - NES\neggman:TeknoParrot\n'
