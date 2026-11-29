"""`datoso dat --set/--unset` grammar (repeatable, list fields with [index]) and --find on lists."""
import pytest
from datoso.commands.helpers.dat import matches_find, parse_find, set_changes, unset_changes

RECORD = {'seed': 's', 'name': 'n', 'parent': ['a:1', 'b:2']}
OLD = {'seed': 's', 'name': 'n', 'parent': 'a:1'}  # a pre-2.0 single parent


@pytest.mark.parametrize(('record', 'items', 'expected'), [
    (RECORD, ['status=disabled'], {'status': 'disabled'}),
    (RECORD, ['status=disabled', 'automerge=true'], {'status': 'disabled', 'automerge': True}),
    (RECORD, ['parent=x:9'], {'parent': ['x:9']}),  # one value replaces the list, as before
    (RECORD, ['parent=x:9', 'parent=y:8'], {'parent': ['x:9', 'y:8']}),
    (RECORD, ['parent[1]=c:3'], {'parent': ['a:1', 'c:3']}),
    (RECORD, ['parent[2]=c:3'], {'parent': ['a:1', 'b:2', 'c:3']}),  # the length appends
    (OLD, ['parent[1]=c:3'], {'parent': ['a:1', 'c:3']}),
])
def test_set(record, items, expected):
    assert set_changes(record, items) == expected


@pytest.mark.parametrize(('items', 'error'), [
    (['parent[3]=c:3'], 'out of range'),
    (['parent=x:9', 'parent[0]=y:8'], 'cannot be mixed'),
    (['status[0]=disabled'], 'not a list'),
    (['status=a', 'status=b'], 'more than once'),
    (['nonsense'], 'invalid --set'),
])
def test_set_errors(items, error):
    with pytest.raises(ValueError, match=error):
        set_changes(RECORD, items)


def test_unset():
    assert unset_changes(RECORD, ['parent[0]']) == {'parent': ['b:2']}
    assert unset_changes(RECORD, ['parent']) == {'parent': []}
    assert unset_changes(RECORD, ['static_path']) == {'static_path': None}
    with pytest.raises(ValueError, match='out of range'):
        unset_changes(OLD, ['parent[1]'])


def test_find_matches_any_parent():
    assert matches_find(RECORD, parse_find('parent=b:2'))
    assert matches_find(RECORD, parse_find('parent~=^a:'))
    assert not matches_find(RECORD, parse_find('parent!=a:1'))
    assert matches_find(OLD, parse_find('parent=a:1'))
    assert matches_find({'parent': []}, parse_find('parent='))
