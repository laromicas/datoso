"""Tests for datoso.seeds.unknown_seed rule matching."""
import pytest

from datoso.seeds.unknown_seed import comparator, detect_from_rules


@pytest.mark.parametrize(('key', 'value', 'operator', 'expected'), [
    ('a', 'a', 'eq', True),
    ('a', 'b', 'eq', False),
    ('a', 'b', 'ne', True),
    ('a', 'a', 'ne', False),
    ('Game.dat', '.dat', 'ne', True),  # ne is not-equals, never not-ends-with
    (2, 1, 'gt', True),
    (1, 2, 'lt', True),
    (2, 2, 'ge', True),
    (2, 2, 'le', True),
    ('a', ['a', 'b'], 'in', True),
    ('a', None, 'in', False),
    ('c', ['a', 'b'], 'ni', True),
    ('a', None, 'ni', True),
    ('abc', 'b', 're', True),
    ('abc', 'x', 're', False),
    (None, 'x', 're', False),
    ('abc', 'x', 'nr', True),
    (None, 'x', 'nr', True),
    ('Game.dat', 'Game', 'sw', True),
    (None, 'Game', 'sw', False),
    ('Game.dat', '.dat', 'ew', True),
    ('Game.dat', 'x', 'ns', True),
    (None, 'x', 'ns', True),
    ('Game.dat', '.dat', 'nw', False),
    ('Game.dat', '.zip', 'nw', True),
    ('Game.dat', '.dat', 'not_ends_with', False),
    (None, 'x', 'nw', True),
    ('redump.org', 'dump', 'contains', True),
    (None, 'dump', 'contains', False),
    ('redump.org', 'x', 'not_contains', True),
    (None, 'x', 'not_contains', True),
    ('x', None, 'exists', True),
    ('', None, 'exists', False),
    (None, None, 'not_exists', True),
    (5, (1, 10), 'between', True),
    (50, (1, 10), 'not_between', True),
    (None, None, 'is', True),
    ('a', None, 'is_not', True),
    ('a', 'a', 'unknown_operator', False),
])
def test_comparator(key, value, operator, expected):
    assert comparator(key, value, operator) is expected


@pytest.mark.parametrize(('key', 'value', 'operator'), [
    ('Sony - bios images', 'BIOS Images', 'contains'),
    ('REDUMP.ORG', 'redump.org', 'eq'),
    ('Game.DAT', '.dat', 'ew'),
    ('Abc', ['abc'], 'in'),
    ('ABC', r'^a\w', 're'),
])
def test_comparator_case_insensitive(key, value, operator):
    assert comparator(key, value, operator) is False
    assert comparator(key, value, operator, case_sensitive=False) is True


def test_comparator_case_insensitive_negations():
    assert comparator('DoM VERSION', 'DoM Version', 'not_contains', case_sensitive=False) is False
    assert comparator('ABC', r'^a', 'nr', case_sensitive=False) is False


def test_detect_from_rules_honours_case_sensitive():
    class Header:
        header = {'description': 'Sony - PlayStation - bios images'}
    rule = {'seed': 'redump', '_class': 'BiosDat', 'rules': [
        {'key': 'description', 'operator': 'contains', 'value': 'BIOS Images', 'case_sensitive': False},
    ]}
    assert detect_from_rules(Header(), [rule]) == ('redump', 'BiosDat')
    rule['rules'][0]['case_sensitive'] = True
    assert detect_from_rules(Header(), [rule]) == (None, None)
