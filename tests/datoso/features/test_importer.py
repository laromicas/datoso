"""The import of a DatRoot: records are written, files never move."""
from dataclasses import replace

import pytest

from datoso.features.importer import import_datroot
from datoso.seed import Source
from tests.datoso.pipeline.conftest import dat_text, namer, work  # noqa: F401 - a fixture

RULE = {'key': 'homepage', 'operator': 'contains', 'value': 'x.org'}


@pytest.fixture
def importing(work):  # noqa: F811
    work.more = {'rules': ({'name': 'x', 'rules': [RULE]},)}

    def place(**files):
        for name, text in files.items():
            path = work.root / (name.replace('__', '/') + '.dat')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def run(**options):
        results = import_datroot([work.definition()], work.workspace(), **options)
        work.store.load()
        return {result.place.removeprefix(f'{work.root}/'): result.result for result in results}
    work.place, work.imports = place, run
    return work


def test_import_keeps_every_file_where_it_is(importing):
    importing.place(One__one=dat_text('One'), Elsewhere__two=dat_text('Two'), Bad__no='text',
                    Else__who=dat_text('Who').replace('x.org', 'y.org'), Skip__this=dat_text('This'))
    files = importing.tree()
    want = {'One/one.dat': 'imported', 'Elsewhere/two.dat': 'imported', 'Bad/no.dat': 'skipped',
            'Else/who.dat': 'unknown'}
    assert importing.imports(ignore=['Skip/'], dry_run=True) == want
    assert not list(importing.store.records())
    assert importing.imports(ignore=['Skip/']) == want
    one, two = (importing.store.get('x', name) for name in ('One', 'Two'))
    assert (one.settings.path, one.placement.path, one.source.hash) == (None, 'One', None)
    assert (two.settings.path, two.calculated.path) == ('Elsewhere', 'Two')
    importing.dats(one=dat_text('One'), two=dat_text('Two'))
    assert importing.run() == {'One': 'Unchanged', 'Two': 'Unchanged'}
    assert importing.store.get('x', 'One').source.hash is not None
    assert importing.tree() == files
    assert importing.imports()['One/one.dat'] == 'known'


def test_a_record_with_another_file_is_an_error(importing):
    importing.place(One__one=dat_text('One'), Two__one=dat_text('One'))
    assert importing.imports() == {'One/one.dat': 'imported', 'Two/one.dat': 'error'}


def test_a_moved_file_updates_its_record(importing):
    importing.dats(one=dat_text('One'))
    importing.run()
    (importing.root / 'New').mkdir()
    (importing.root / 'One/one.dat').rename(importing.root / 'New/one.dat')
    assert importing.imports() == {'New/one.dat': 'imported'}
    assert importing.run() == {'One': 'Unchanged'}
    assert list(importing.tree()) == ['New/one.dat']


@pytest.mark.parametrize('contents', [False, True])
def test_a_folder_dat_is_imported_once(importing, contents):
    importing.source = Source('sets', namer, kind='folder', copy_contents=contents)
    importing.more = {'rules': ({**RULE, 'source': 'sets', 'root': lambda path: path.parents[
        len(path.relative_to(importing.root).parts) - 3]},)}
    importing.place(A__set__1=dat_text('Set'), A__set__sub__2=dat_text('Set'), top=dat_text('Set'))
    assert importing.imports() == {'A/set': 'imported', 'top.dat': 'error'}
    found = importing.store.get('x', 'set')
    assert (found.placement.path, found.placement.file) == ('A', 'set')
    assert importing.imports() == {'A/set': 'known', 'top.dat': 'error'}
    importing.dats(sets__set__1=dat_text('Set'), sets__set__sub__2=dat_text('Set'))
    assert importing.run() == {'set': 'Unchanged'}


def test_a_rule_with_an_unknown_source(importing):
    importing.more = {'rules': ({**RULE, 'source': 'no'},)}
    importing.place(One__one=dat_text('One'))
    assert importing.imports() == {'One/one.dat': 'error'}


def test_the_folder_of_a_recursive_source(importing):
    """A DAT where its folder puts it keeps a calculated place; one in another place keeps that one."""
    importing.source = Source('set', lambda info, ctx: replace(
        namer(info, ctx), suffixes=tuple(info.folder.split('/')) if info.folder else ()), recursive=True)
    importing.place(One__a__b__one=dat_text('One'), Far__two=dat_text('Two'), Three__three=dat_text('Three'))
    assert set(importing.imports().values()) == {'imported'}
    paths = {name: importing.store.get('x', name).settings.path for name in ('One', 'Two', 'Three')}
    assert paths == {'One': None, 'Two': 'Far', 'Three': None}
    importing.dats(set__a__b__one=dat_text('One'), set__c__two=dat_text('Two'), set__three=dat_text('Three'))
    assert set(importing.run().values()) == {'Unchanged'}


def test_a_folder_with_another_case_is_known(importing, monkeypatch):
    """On a disk that ignores case, the record and the disk can have a different one."""
    importing.dats(one=dat_text('One'))
    importing.run()
    importing.place(ONE__one=dat_text('One'))
    assert importing.imports()['ONE/one.dat'] == 'error'
    monkeypatch.setattr(type(importing.root), 'samefile', lambda one, other: str(one).lower() == str(other).lower())
    assert importing.imports()['ONE/one.dat'] == 'known'


def test_an_ignore_that_finds_nothing_is_a_warning(importing, caplog):
    importing.place(One__one=dat_text('One'))
    assert importing.imports(ignore=['one', 'nothing']) == {}
    assert ('--ignore nothing' in caplog.text, '--ignore one' in caplog.text) == (True, False)


@pytest.mark.parametrize('status', ['disabled', 'owned_by'])
def test_the_file_of_a_disabled_record_is_left_alone(importing, status):
    """The next process must not remove a DAT that the user put there."""
    importing.dats(one=dat_text('One'))
    importing.run()
    record = importing.store.get('x', 'One')
    (importing.root / 'One/one.dat').unlink()
    settings = replace(record.settings, status=status, owner='x:Two' if status == 'owned_by' else None)
    importing.store.save(replace(record, settings=settings, placement=type(record.placement)()))
    importing.place(One__mine=dat_text('One'))
    assert importing.imports() == {'One/mine.dat': 'skipped'}
    importing.run()
    assert list(importing.tree()) == ['One/mine.dat']
