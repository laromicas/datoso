"""Filters and edits of records, dedupe, import, forget and the reference files."""
import json
from types import SimpleNamespace

import pytest
import requests

from datoso.api import DatosoError, FollowUpNeededError, QueryError
from datoso.api import app as app_module
from datoso.api.query import changes_from, checked, check_field, value_of
from datoso.seed import NameParts, Source
from tests.datoso.pipeline.conftest import dat_text

NEXT = {'follow_up': 'next'}


def keys(records):
    return [record.key for record in records]


def test_filters(work, placed):
    find = placed.records.find
    work.change('x:Top', status='disabled', parent=['x:Child', 'x:Parent'])
    placed.store.load()
    assert keys(find('settings.status=enabled;name!=Child')) == ['x:Parent']
    assert keys(find('settings.parent=x:Child')) == ['x:Top']
    assert keys(find('settings.parent=')) == ['x:Child', 'x:Parent']
    assert keys(find('name~=^(c|t)')) == ['x:Child', 'x:Top']
    assert keys(find(f'placement.full_path={work.root}/Child/child.dat')) == ['x:Child']
    assert value_of(placed.records.get('x:Child'), 'placement.full_path') == 'Child/child.dat'
    assert value_of(placed.records.get('x:Child'), 'source.stamp.date') == '2024-01-01'


@pytest.mark.parametrize(('text', 'error'), [
    ('status=disabled', 'use settings.status'), ('odd=1', 'no field odd'), ('name', 'invalid filter'),
    (';', 'empty'), ('name~=(', 'regular expression')])
def test_wrong_filters(placed, text, error):
    with pytest.raises(QueryError, match=error):
        placed.records.find(text)


def test_changes_as_text(placed):
    record = placed.records.get('x:Child')
    record.settings.parent = ['x:a', 'x:b', 'x:c']
    assert changes_from(record, ['settings.path=X/Y', 'settings.parent=x:d', 'settings.parent=x:e']) == {
        'settings.path': 'X/Y', 'settings.parent': ['x:d', 'x:e']}
    assert changes_from(record, ['settings.parent[1]=x:z', 'settings.parent[3]=x:n'], ['settings.parent[0]']) == {
        'settings.parent': ['x:z', 'x:c', 'x:n']}
    assert changes_from(record, unsets=['settings.parent', 'settings.path']) == {
        'settings.parent': [], 'settings.path': None}
    assert checked({'settings.automerge': 'yes', 'settings.parent': None}) == {'automerge': True, 'parent': []}


@pytest.mark.parametrize(('sets', 'unsets', 'error'), [
    (['parent=x:a'], [], 'use settings.parent'), (['naming.company=X'], [], 'can not be edited'),
    (['settings.path'], [], 'invalid'), (['settings.path[0]=x'], [], 'not a list'),
    (['settings.path=a', 'settings.path=b'], [], 'two times'), (['settings.path=a'], ['settings.path'], 'same time'),
    (['settings.parent=a', 'settings.parent[0]=b'], [], 'mixed'), ([], ['settings.parent[4]'], 'out of range')])
def test_wrong_changes(placed, sets, unsets, error):
    with pytest.raises(QueryError, match=error):
        changes_from(placed.records.get('x:Child'), sets, unsets)


def test_a_change_of_the_parents_needs_a_follow_up(work, placed):
    child, files = placed.records.get('x:Child'), work.tree()
    with pytest.raises(FollowUpNeededError):
        placed.records.set([child], {'settings.parent': ['x:Parent']})
    report = placed.records.set([child], {'settings.parent': ['x:Parent']}, **NEXT)
    assert (report.results[0].pending, report.exit_code, work.tree()) == (True, 0, files)
    assert placed.records.get('x:Child').state.reprocess
    assert str(next(one for one in placed.run('x', process=True).report.results if one.key == 'x:Child').action) \
        == 'Reprocess'
    assert 'name="a"' not in work.tree()['Child/child.dat']
    assert 'name="a"' in work.tree()['Child/child.dat.bak']


def test_a_follow_up_now(work, placed):
    files = work.tree()
    report = placed.records.set([placed.records.get('x:Child')], {'settings.parent': ['x:Parent']}, follow_up='now')
    assert (str(report.results[0].done), report.marked) == ('Reprocess', [])
    assert 'name="a"' not in work.tree()['Child/child.dat']
    placed.records.set([placed.records.get('x:Child')], {'settings.parent': []}, follow_up='now')
    assert work.tree() == files


def test_an_edit_that_can_not_be_done_saves_nothing(work, placed):
    child = placed.records.get('x:Child')
    child.source.hash = None  # as after the migration
    placed.store.save(child)
    report = placed.records.set([child], {'settings.automerge': True}, follow_up='now')
    assert (report.exit_code, 'original' in report.results[0].error) == (1, True)
    assert placed.store.load().get('x', 'Child').settings.automerge is None


def test_moves(work, placed):
    asked = []
    records = placed.records

    def change(path, answer=None, **options):
        def ask(question):
            asked.append(question.moves)
            return answer
        return records.set([records.get('x:Child')], {'settings.path': path}, ask=ask, **options).results[0]
    assert (change('New', answer=False).pending, 'Child/child.dat' in work.tree()) == (True, True)
    assert asked == [(('x:Child', 'Child/child.dat', 'New/child.dat'),)]
    placed.run('x', process=True)
    assert 'New/child.dat' in work.tree()
    assert str(change('Newer', answer=True).done) == 'Move'
    assert str(change(None, move=True).done) == 'Move'
    assert 'Child/child.dat' in work.tree()
    assert len(asked) == 2
    work.root.joinpath('Top/keep.txt').write_text('mine')
    result = records.set([records.get('x:Child')], {'settings.path': 'Top', 'settings.file': 'top.dat'}, move=True)
    assert 'belongs to' in result.results[0].error


def test_a_rebuild_now_with_the_move_left_for_later(work, placed):
    records = placed.records
    result = records.set([records.get('x:Child')], {'settings.path': 'New', 'settings.automerge': True},
                         follow_up='now', move=False).results[0]
    assert (str(result.done), result.pending) == ('Reprocess', True)
    record = records.get('x:Child')
    assert (record.placement.path, record.target.path) == ('Child', 'New')
    placed.run('x', process=True)
    assert 'New/child.dat' in work.tree()


def test_a_folder_dat_whose_contents_are_in_its_path(work, make):
    work.source = Source('sets', lambda _info, _ctx: NameParts(system='S', suffixes=('set',), prefix=None, date='1'),
                         kind='folder', copy_contents=True)
    work.dats(sets__set__1=dat_text('Set'))
    app = make()
    app.run('x', process=True)
    app.records.set([app.records.get('x:set')], {'settings.path': 'Mine/here'}, move=True)
    assert list(work.tree()) == ['Mine/here/1.dat']


@pytest.mark.parametrize(('changes', 'error'), [
    ({'settings.parent': ['x:no']}, 'no DAT x:no'), ({'settings.parent': ['x:Child']}, 'own parent'),
    ({'settings.automerge': 'odd'}, 'true or false'), ({'settings.status': 'odd'}, 'one of'),
    ({'settings.status': 'replaced_by'}, 'needs settings.replaced_by')])
def test_wrong_values(placed, changes, error):
    with pytest.raises(QueryError, match=error):
        placed.records.set([placed.records.get('x:Child')], changes, **NEXT)


def test_status_and_the_records_that_do_not_change(placed):
    records = placed.records
    assert records.set(records.all(), {'settings.status': 'enabled'}).results == []
    records.set([records.get('x:Child')], {'settings.status': 'disabled'})
    assert records.get('x:Child').status == 'disabled'
    record = records.get('x:Child')
    record.placement.path = record.placement.file = None
    record.target.path, record.target.file = 'Top', 'top.dat'
    record.calculated.path, record.calculated.file = 'Top', 'top.dat'
    placed.store.save(record)
    records.set([record], {'settings.status': 'owned_by'})
    assert records.get('x:Child').settings.owner == 'x:Top'


def test_a_record_that_changed_meanwhile(make, placed):
    child = placed.records.get('x:Child')
    other = make()
    other.records.set([other.records.get('x:Child')], {'settings.automerge': True}, **NEXT)
    report = placed.records.set([child], {'settings.status': 'disabled'})
    assert 'changed since it was read' in report.results[0].error


def test_delete_and_forget(work, placed):
    files = work.tree()
    assert placed.records.delete(['x:Top']) == 1
    assert work.tree() == files
    for key in ('x:Top', 'odd'):
        with pytest.raises(QueryError):
            placed.records.get(key)
    assert placed.forget('x', remove_files=True) == 2
    assert list(work.tree()) == ['Top/top.dat']
    assert (list(placed.store.load().records()), placed.store.manifest['runs']) == ([], {})
    with pytest.raises(QueryError, match='nothing'):
        placed.forget('x')


def test_import(work, make):
    rule = {'name': 'x', 'rules': [{'key': 'homepage', 'operator': 'contains', 'value': 'x.org'}]}
    (work.root / 'One').mkdir()
    (work.root / 'One/one.dat').write_text(dat_text('One'))
    app = make(rules=(rule,), seeds={'y': lambda: None})
    assert [one.result for one in app.import_dats()] == ['imported']


def test_dedupe(work, placed, tmp_path):
    child, folder = tmp_path / 'child.dat', tmp_path / 'folder'
    folder.mkdir()
    for path in (child, folder / 'one.dat'):
        path.write_text(dat_text('Child', 'aab'))
    assert placed.dedupe(str(child), ['x:Parent'], dry_run=True).removed == ['a', 'a']
    assert child.read_text() == dat_text('Child', 'aab')
    assert placed.dedupe(str(child), ['x:Parent']).games == 2
    assert 'name="a"' not in child.read_text()
    assert placed.dedupe(str(folder), automerge=True, output=tmp_path / 'out').removed == ['a']
    assert (tmp_path / 'out/one.dat').read_text() == dat_text('Child', 'ab')
    assert placed.dedupe('x:Child', ['x:Parent'], output=tmp_path / 'new.dat').removed == ['a']
    (tmp_path / 'empty').mkdir()
    for args, error in ((('x:Child', ['x:Parent']), '--set settings.parent=x:Parent --follow-up now'), ((str(child),), 'give a parent'),
                        ((str(tmp_path / 'empty'), ['x:Parent']), 'no DAT files')):
        with pytest.raises(QueryError, match=error):
            placed.dedupe(*args)


def test_reference_files(monkeypatch, make, work):
    def answer(content, status=200):
        def get(_url, timeout):
            def check():
                if status != 200:
                    raise requests.HTTPError(str(status))
            assert timeout
            return SimpleNamespace(content=content, raise_for_status=check)
        monkeypatch.setattr(app_module.requests, 'get', get)
    app = make()
    assert app.paths.reference('systems-v2.json').parent.name == 'datoso'
    answer(json.dumps([{'company': None, 'system': 'One', 'system_type': 'X', 'override': {'system': 'New'}}]).encode())
    path = app.update_reference('systems')
    assert (path, app.paths.reference('systems-v2.json')) == (work.store.root / 'systems-v2.json', path)
    work.dats(one=dat_text('One'))
    app.run('x', process=True)
    assert list(work.tree()) == ['New/one.dat']
    before = path.read_text()
    for content, status in ((b'{}', 200), (b'no', 200), (b'[1]', 500)):
        answer(content, status)
        with pytest.raises(DatosoError):
            app.update_reference('systems')
    assert path.read_text() == before
    with pytest.raises(QueryError, match='not set'):
        make({'UPDATE_URLS.SystemsUrl': ''}).update_reference('systems')


def test_field_names():
    assert check_field('naming.company') == 'naming.company'


def test_a_preview_saves_nothing(work, placed):
    record = placed.records.get('x:Child')
    needs = placed.records.preview([record], {'settings.parent': ['x:Parent'], 'settings.path': 'Mine'})
    assert (needs.changed, needs.rebuild) == (('x:Child',), ('x:Child',))
    assert needs.moves == (('x:Child', 'Child/child.dat', 'Mine/child.dat'),)
    assert placed.records.preview([record], {}).changed == ()
    with pytest.raises(QueryError, match='no DAT x:Nobody'):
        placed.records.preview([record], {'settings.parent': ['x:Nobody']})
    assert work.store.load().get('x', 'Child').settings.parent == []


@pytest.mark.parametrize('changes', [{'settings.automerge': True}, {'settings.status': 'disabled'}])
def test_a_conflict_gives_the_new_record(work, placed, changes):
    """The record of the disk is in memory after it."""
    record = placed.records.get('x:Child')
    work.change('x:Child', path='Theirs')
    result = placed.records.set([record], changes, follow_up='now').results[0]
    assert (result.saved, result.conflict) == (False, True)
    current = placed.records.get('x:Child')
    assert (current.settings.path, current.settings.automerge) == ('Theirs', None)
    assert placed.records.set([current], changes, follow_up='next').results[0].saved
