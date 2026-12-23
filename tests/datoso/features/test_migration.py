"""The migration of a 1.x database: records are converted, files never move, an error writes nothing."""
import json
from dataclasses import replace

import pytest

from datoso.domain.resolve import Systems
from datoso.features.importer import import_datroot
from datoso.features.migration import MigrationError, migrate, needs_migration
from datoso.pipeline import process_seed
from datoso.seed import Source
from datoso.store import Store, StoreError
from tests.datoso.pipeline.conftest import dat_text, namer, work  # noqa: F401 - a fixture

SHEET = [{'company': None, 'system': 'Two', 'system_type': 'Console', 'override': {'system': 'New'}}]


@pytest.fixture
def old(work):  # noqa: F811
    """Return a workspace with a 1.x database: ``add`` puts a DAT in the DatRoot and its record."""
    work.rows, work.database, work.sheet = [], work.store.root / 'datoso.json', []
    work.store.root.mkdir()

    def add(name, place=None, text=None, seed='x', **fields):
        path = None
        if place:
            path = work.root / place
            if text is not False:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text or dat_text(name))
        work.rows.append({'name': name, 'seed': seed, 'new_file': path and str(path), 'status': None,
                          'path': place and place.rpartition('/')[0]} | fields)

    def run(**options):
        tables = {'systems': {}, 'dats': {str(number): row for number, row in enumerate(work.rows, 1)}}
        work.database.write_text(json.dumps(tables))
        done = migrate([work.definition()], replace(work.workspace(), systems=Systems(work.sheet)), work.database,
                       **options)
        if not options.get('dry_run'):
            work.store.load()
        return done
    work.add, work.migrate = add, run
    return work


def results(done):
    return {one.old: one.result for one in done.results}


def test_every_record_keeps_its_file_and_its_settings(old):
    old.add('One', 'One/one.dat', automerge=True, parent='x:Two', enabled=False, file='/gone/one.dat')
    old.add('Two', 'Mine/two.dat', static_path='Mine', status='enabled', reprocess=True)
    old.add('Three', status='disabled', path=None)
    old.add('Four', 'Four/four.dat', text=False, date='2020', parent=['x:One', 'x:Two'])
    files = old.tree()
    dry = old.migrate(dry_run=True)
    assert needs_migration(old.database)
    assert not (old.store.root / 'records').exists()
    done = old.migrate()
    assert results(done) == results(dry) == {'x:One': 'same', 'x:Two': 'same', 'x:Three': 'no file',
                                             'x:Four': 'no file'}
    assert (done.removed_keys, done.merged, done.renamed) == ({'enabled': 1}, ['x:One'], {})
    assert old.tree() == files
    one, two, three, four = (old.store.get('x', name) for name in ('One', 'Two', 'Three', 'Four'))
    assert one.to_json() == {
        'settings': {'automerge': True, 'parent': ['x:Two']},
        'source': {'file': '/gone/one.dat', 'stamp': {'date': '2024-01-01'}}, 'naming': {'system': 'One'},
        'calculated': {'path': 'One', 'file': 'one.dat', 'system': 'One'},
        'target': {'path': 'One', 'file': 'one.dat'}, 'placement': {'path': 'One', 'file': 'one.dat'}}
    assert (two.settings.path, two.calculated.path, two.target.path, two.status) == ('Mine', 'Two', 'Mine', 'enabled')
    assert two.state.reprocess
    assert (three.status, three.placement.file) == ('disabled', None)
    assert (four.placement.file, four.target.path, four.target.file) == (None, 'Four', 'four.dat')
    assert (four.source.stamp.date, four.settings.parent) == ('2020', ['x:One', 'x:Two'])


def test_the_first_run_after_it(old):
    old.add('One', 'One/one.dat')
    old.add('Two', 'Two/two.dat', text=False, automerge=True)
    old.migrate()
    old.dats(one=dat_text('One'), two=dat_text('Two'))
    assert old.run() == {'One': 'Unchanged', 'Two': 'Update'}
    assert old.store.get('x', 'One').source.hash
    assert old.store.get('x', 'Two').settings.automerge


def test_the_backup_brings_the_old_database_back(old):
    old.add('One', 'One/one.dat')
    done = old.migrate()
    assert not needs_migration(old.database)
    with pytest.raises(MigrationError, match='already'):
        migrate([old.definition()], old.workspace(), done.backup)
    before = done.backup.read_text()
    done.backup.replace(old.database)
    assert (needs_migration(old.database), old.database.read_text()) == (True, before)
    with pytest.raises(StoreError, match='run the migration'):
        old.store.load()
    old.migrate()  # records/ was not removed: it is kept with another name
    assert (old.store.root / 'records.old/x.json').is_file()


def test_a_move_of_the_new_sheet_waits_for_the_next_run(old):
    old.sheet = SHEET
    old.add('Two', 'Two/two.dat')
    assert results(old.migrate()) == {'x:Two': 'move'}
    record = old.store.get('x', 'Two')
    assert (record.placement.path, record.target.path) == ('Two', 'New')
    assert list(old.tree()) == ['Two/two.dat']
    old.dats(two=dat_text('Two'))
    report = process_seed(old.definition(), replace(old.workspace(), systems=Systems(SHEET)))
    assert [str(one.action) for one in report.results] == ['Move']
    assert list(old.tree()) == ['New/two.dat']


@pytest.mark.parametrize(('place', 'fields'), [
    ('Else/one.dat', {}), ('One/one.dat', {'static_path': 'Else'}), ('One/one.dat', {'status': 'odd'})])
def test_an_error_writes_nothing(old, place, fields):
    old.add('One', place, **fields)
    with pytest.raises(MigrationError, match='1 records') as error:
        old.migrate()
    assert results(error.value.migration) == {'x:One': 'error'}
    assert needs_migration(old.database)
    assert not (old.store.root / 'records').exists()


def test_two_files_of_one_dat_are_an_error(old):
    old.add('One', 'One/one.dat')
    old.add('one', 'One/two.dat', text=dat_text('One'))
    assert results(old.migrate(dry_run=True)) == {'x:One': 'same', 'x:one': 'error'}


def test_doubles_and_the_records_that_are_not_for_datoso(old):
    old.add('one', 'One/one.dat', text=dat_text('One'), automerge=True)
    old.add('One', 'One/one.dat')
    old.add('O.N.E', 'Gone/one.dat', text=False)
    old.add('Lost', 'Gone/lost.dat', text=False)
    old.add('LOST', 'Gone/lost2.dat', text=False)
    old.add('T', 'T/t.dat', seed='t_en')
    old.add('fix_One', 'FixDats/fix_One.dat')
    old.add('Kid', 'Kid/kid.dat', parent='x:one')
    files, done = old.tree(), old.migrate()
    assert results(done) == {'x:one': 'removed', 'x:One': 'same', 'x:O.N.E': 'removed', 'x:Lost': 'no file',
                             'x:LOST': 'removed', 't_en:T': 'removed', 'x:fix_One': 'removed', 'x:Kid': 'same'}
    assert [record.key for record in old.store.records()] == ['x:Kid', 'x:Lost', 'x:One']
    assert old.store.get('x', 'One').settings.automerge
    assert old.store.get('x', 'Kid').settings.parent == ['x:One']
    assert old.tree() == files


def test_a_record_of_another_seed(old):
    old.add('Other', 'Other/other.dat')
    done = old.migrate()
    assert done.renamed == {'x:Other': 'other:Other'}
    assert [record.key for record in old.store.records()] == ['other:Other']


def test_what_can_not_be_named_stays_as_it_is(old):
    old.add('No', 'No/no.dat', seed='gone')
    old.add('Bad', 'Bad/bad.dat', text='text')
    old.add('Crash', 'Crash/c.dat', text=dat_text('Crash', version='crash'))
    done = old.migrate()
    assert set(results(done).values()) == {'unchecked'}
    assert 'not installed' in done.results[0].reason
    assert 'KeyError' in done.results[2].reason
    assert old.store.get('gone', 'No').placement.path == 'No'


@pytest.mark.parametrize('contents', [False, True])
def test_a_folder_dat(old, contents):
    old.source = Source('sets', namer, kind='folder', copy_contents=contents)
    old.add('set', 'Set/set/1.dat', text=dat_text('Set'), file=str(old.root / 'Set/set'))
    old.rows[0]['new_file'] = str(old.root / 'Set/set')
    if contents:
        old.source = replace(old.source, namer=lambda info, ctx: replace(namer(info, ctx), suffixes=('set',)))
    assert results(old.migrate()) == {'x:set': 'same'}
    record = old.store.get('x', 'set')
    assert (record.placement.path, record.placement.file, record.source.file) == ('Set', 'set', None)


def test_a_datroot_that_is_not_there(old):
    old.add('One', 'One/one.dat', text=False)
    with pytest.raises(MigrationError, match='disk'):
        old.migrate()


@pytest.mark.parametrize('text', ['no', '[]'])
def test_a_broken_database(old, text):
    old.database.write_text(text)
    with pytest.raises(StoreError):
        migrate([], old.workspace(), old.database)


def test_fix_dats_are_never_processed(old):
    old.more = {'rules': ({'name': 'x', 'rules': [{'key': 'homepage', 'operator': 'contains', 'value': 'x.org'}]},)}
    old.dats(fix_one=dat_text('One'), two=dat_text('Two'))
    assert old.run() == {'Two': 'Create'}
    (old.root / 'fix_one.dat').write_text(dat_text('One'))
    assert [one.result for one in import_datroot([old.definition()], old.workspace())] == ['known']


def test_a_database_with_another_name(old):
    old.add('One', 'One/one.dat')
    old.migrate(dry_run=True)
    other = old.store.root / 'mine.json'
    old.database.replace(other)
    done = migrate([old.definition()], old.workspace(), other)
    assert (done.backup, other.exists()) == (other, True)
    assert Store(old.store.root).load().get('x', 'One')
