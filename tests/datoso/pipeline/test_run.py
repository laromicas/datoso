"""A run of the pipeline: what each DAT gets, and what stays when something fails."""
import json
import shutil
from dataclasses import replace

import pytest

from datoso.errors import SeedProcessError
from datoso.pipeline import run as run_module
from datoso.pipeline.datroot import DatRoot
from datoso.seed import Source
from datoso.store.locks import LockHeld
from datoso.store.records import Location
from tests.datoso.pipeline.conftest import dat_text, namer

ON = {'PROCESS': {'AutoMergeEnabled': 'true', 'ParentMergeEnabled': 'true'}}


def record(work, key):
    return work.store.load().get(*key.split(':', 1))


def test_create_unchanged_update_older(work):
    one = dat_text('One')
    work.dats(one=one, sub='')
    assert work.run(dry_run=True) == {'One': 'Create', 'sub.dat': 'Error'}
    assert work.tree() == {}
    assert not work.store.manifest['runs']
    assert work.run() == {'One': 'Create', 'sub.dat': 'Error'}
    assert work.report.exit_code == 1
    assert work.tree() == {'One/one.dat': one}
    before = (work.root / 'One/one.dat').stat()
    work.dats(one=one)
    assert work.run() == {'One': 'Unchanged'}
    assert (work.root / 'One/one.dat').stat() == before
    newer = dat_text('One', 'ab', '2024-02-01')
    work.dats(newer=newer)
    assert work.run() == {'One': 'Update'}
    assert work.tree() == {'One/newer.dat': newer}
    work.dats(one=one)
    assert work.run() == {'One': 'SkipOlder'}
    assert work.tree() == {'One/newer.dat': newer}
    assert work.run(allow_older=True) == {'One': 'Update'}
    assert work.tree() == {'One/one.dat': one}
    work.more = {'older_policy': 'replace'}
    work.dats(newer=newer)
    work.run()
    work.dats(one=one)
    assert work.run() == {'One': 'Update'}
    processed = work.store.manifest['runs']['x']['processed']
    assert processed['complete'] is True
    assert processed['results'] == {'Update': 1}


def test_the_processed_download_is_saved_only_by_a_complete_run(work):
    work.store.load()
    work.store.update_run('x', 'fetched', {'download': 'sha1:1'})
    work.dats(one=dat_text('One'), two=dat_text('Two'))
    assert work.run(dat_filter='one') == {'One': 'Create'}
    assert 'download' not in work.store.manifest['runs']['x']['processed']
    assert work.run(stop=lambda: True) == {}
    assert work.report.stopped
    assert 'download' not in work.store.manifest['runs']['x']['processed']
    work.run()
    assert work.store.manifest['runs']['x']['processed']['download'] == 'sha1:1'


def test_move_when_the_place_changes(work):
    work.dats(one=dat_text('One'))
    work.run()
    work.change('x:One', path='Here/Now')
    assert work.run() == {'One': 'Move'}
    assert list(work.tree()) == ['Here/Now/one.dat']
    assert [path.name for path in work.root.iterdir()] == ['Here']
    work.change('x:One', path='There')
    work.dats(old=dat_text('One', version='2023-01-01'))
    assert work.run() == {'One': 'Move'}
    assert list(work.tree()) == ['There/one.dat']
    assert record(work, 'x:One').source.stamp.date == '2024-01-01'


def test_disabled_conflict_and_a_file_that_is_gone(work):
    work.dats(one=dat_text('One'))
    work.run()
    shutil.rmtree(work.root / 'One')
    assert work.run() == {'One': 'Update'}
    work.dats('y', one=dat_text('One'))
    assert work.run('y') == {'One': 'Conflict'}
    assert work.report.exit_code == 1
    work.change('x:One', status='disabled')
    assert work.run() == {'One': 'Disable'}
    assert work.tree() == {}
    assert work.run() == {'One': 'Skip'}
    assert work.run('y') == {'One': 'Create'}


def test_a_namer_error_does_not_stop_the_others(work):
    work.dats(bad=dat_text('Bad', version='crash'), one=dat_text('One'))
    assert work.run() == {'bad.dat': 'Error', 'One': 'Create'}


def test_two_files_of_one_dat_the_newest_is_used(work):
    work.dats(a=dat_text('One', version='2024-02-01'), b=dat_text('One'))
    work.run()
    assert list(work.tree()) == ['One/a.dat']
    assert sorted(str(result.action) for result in work.report.results) == ['Create', 'Skip']


@pytest.mark.parametrize('placed', ['a', 'b'])
def test_two_files_with_the_same_date_the_placed_one_stays(work, placed):
    dats = {'a': dat_text('One', 'a', version='2024-07-25'), 'b': dat_text('One', 'b', version='25-07-2024')}
    work.dats(**{placed: dats[placed]})
    work.run()
    before = work.tree()
    work.dats(**dats)
    work.run()
    assert sorted(str(one.action) for one in work.report.results) == ['Skip', 'Unchanged']
    assert work.tree() == before


@pytest.mark.parametrize(('first', 'second'), [
    ('25-02-2024', '2024-03-01'), ('2024-02-25', '01-03-2024'), ('20240225', '1 March 2024')])
def test_a_new_release_with_another_date_format(work, first, second):
    old, new = dat_text('One', 'a', version=first), dat_text('One', 'b', version=second)
    work.dats(one=old)
    work.run()
    work.dats(one=new)
    assert work.run() == {'One': 'Update'}
    assert (work.tree(), work.report.results[0].warnings) == ({'One/one.dat': new}, ())
    work.dats(one=old)
    assert work.run() == {'One': 'SkipOlder'}
    assert work.tree() == {'One/one.dat': new}


def test_release_mode_sees_the_dats_that_the_filter_hides(work):
    work.dats(dated=dat_text('One'), release=dat_text('One', 'ab', '#1'))
    assert work.run(dat_filter='release') == {'One': 'Skip'}
    work.settings = {'PROCESS': {'ReleaseMode': 'both', 'ReleaseFolder': 'Rel'}}
    work.run()
    assert list(work.tree()) == ['One/Rel/release.dat', 'One/dated.dat']
    assert set(work.run().values()) == {'Unchanged'}


def test_a_dat_of_another_seed_goes_in_its_records(work):
    work.dats(o=dat_text('Other One'))
    work.run()
    assert record(work, 'other:Other One').placement.file == 'o.dat'
    assert work.run() == {'Other One': 'Unchanged'}


# ---------------------------------------------------------------------- automerge, dedupe, .bak


def test_bak_only_while_automerge_is_on(work):
    work.settings = ON
    one = dat_text('One', 'aab')
    work.dats(one=one)
    work.run()
    assert work.tree() == {'One/one.dat': one}
    work.change('x:One', automerge=True)
    assert work.run() == {'One': 'Reprocess'}
    assert work.tree() == {'One/one.dat': dat_text('One', 'ab'), 'One/one.dat.bak': one}
    assert work.report.results[0].merged.removed == ['a']
    assert work.run() == {'One': 'Unchanged'}
    work.change('x:One', path='Moved')
    work.run()
    assert list(work.tree()) == ['Moved/one.dat', 'Moved/one.dat.bak']
    newer = dat_text('One', 'cca', '2024-02-01')
    work.dats(newer=newer)
    assert work.run() == {'One': 'Update'}
    assert work.tree() == {'Moved/newer.dat': dat_text('One', 'ca', '2024-02-01'), 'Moved/newer.dat.bak': newer}
    work.change('x:One', automerge=None)
    work.dats(old=one)  # the .bak is the original, not the download
    assert work.run() == {'One': 'Reprocess'}
    assert work.tree() == {'Moved/newer.dat': newer}


def test_a_lost_original_is_an_error_and_the_dat_stays(work):
    work.settings = ON
    work.dats(one=dat_text('One', 'aab', '2024-02-01'))
    work.run()
    work.change('x:One', automerge=True)
    work.run()
    (work.root / 'One/one.dat.bak').write_text('broken')
    work.change('x:One', automerge=False)
    work.dats(old=dat_text('One'))
    before = work.tree()
    assert work.run() == {'One': 'Error'}
    assert work.tree() == before


def test_a_changed_parent_builds_its_children(work):
    work.settings = ON
    child = dat_text('Child', 'abc')
    work.dats(child=child, parent=dat_text('Parent', 'a'), top=dat_text('Top', 'f'))
    work.run()
    work.change('x:Child', parent=['x:Parent'])
    work.change('x:Parent', parent=['x:Top'])
    assert work.run() == {'Top': 'Unchanged', 'Parent': 'Reprocess', 'Child': 'Reprocess'}
    assert work.tree()['Child/child.dat'] == dat_text('Child', 'bc')
    work.dats(child=child, parent=dat_text('Parent', 'ab', '2024-02-01'), top=dat_text('Top', 'f'))
    assert work.run() == {'Top': 'Unchanged', 'Parent': 'Update', 'Child': 'Reprocess'}
    assert work.tree()['Child/child.dat'] == dat_text('Child', 'c')
    work.dats(parent=dat_text('Parent', 'b', '2024-03-01'))  # the child is not in the download
    assert work.run() == {'Parent': 'Update', 'Child': 'Reprocess'}
    assert work.tree()['Child/child.dat'] == dat_text('Child', 'ac')
    assert work.tree()['Child/child.dat.bak'] == child


def test_a_cycle_is_an_error_for_its_dats_only(work):
    work.settings = ON
    work.dats(a=dat_text('A'), b=dat_text('B'), c=dat_text('C'))
    work.run()
    work.change('x:A', parent=['x:B'])
    work.change('x:B', parent=['x:A'])
    assert work.run() == {'A': 'Error', 'B': 'Error', 'C': 'Unchanged'}


def test_a_child_of_another_seed_is_marked_and_built_at_its_next_run(work):
    work.settings = ON
    work.dats('y', child=dat_text('Child', 'abc'))
    work.run('y')
    work.change('y:Child', parent=['x:Parent'])
    work.run('y')
    assert 'not in the DatRoot' in work.report.results[0].warnings[0]
    work.dats(parent=dat_text('Parent', 'a'))
    work.run()
    assert work.report.marked == ['y:Child']
    assert record(work, 'y:Child').state.reprocess is True
    work.dats('y')
    assert work.run('y') == {'Child': 'Reprocess'}
    assert work.tree()['Child/child.dat'] == dat_text('Child', 'bc')
    assert record(work, 'y:Child').state.reprocess is None


def test_a_filtered_run_marks_the_children_it_does_not_build(work):
    work.settings = ON
    child, parent = dat_text('Child', 'abc'), dat_text('Parent', 'a')
    work.dats(child=child, parent=parent)
    work.run()
    work.change('x:Child', parent=['x:Parent'])
    work.run()
    work.dats(child=child, parent=dat_text('Parent', 'b', '2024-02-01'))
    assert work.run(dat_filter='parent') == {'Parent': 'Update'}
    assert work.report.marked == ['x:Child']
    assert work.run()['Child'] == 'Reprocess'


def test_a_record_with_no_hash_and_an_older_download(work):
    """A migrated DAT that was merged by 1.x: nothing to build it from until the download has it."""
    work.settings = ON
    work.dats(one=dat_text('One', 'aab', '2024-02-01'))
    work.run()
    migrated = record(work, 'x:One')
    migrated.source.hash, migrated.settings.automerge = None, True
    work.store.save(migrated)
    work.dats(old=dat_text('One'))
    assert work.run() == {'One': 'SkipOlder'}
    assert 'its original is not known' in work.report.results[0].warnings[0]
    work.dats(one=dat_text('One', 'aab', '2024-02-01'))
    assert work.run() == {'One': 'Reprocess'}
    assert work.tree()['One/one.dat'] == dat_text('One', 'ab', '2024-02-01')


def test_mia_marks_stay_when_a_dat_is_built_again_without_its_download(work):
    work.mias = work.root.parent / 'mia.json'
    work.mias.write_text(json.dumps({'1': {'sha1': 'c' * 40}}))
    work.source = Source('', namer, mia=True)
    work.settings = {'PROCESS': {**ON['PROCESS'], 'ProcessMissingInAction': 'true'}}
    work.dats(child=dat_text('Child', 'abc'), parent=dat_text('Parent', 'a'))
    work.run()
    assert work.tree()['Child/child.dat'].count('mia="yes"') == 1
    work.change('x:Child', parent=['x:Parent'])
    work.run()
    work.dats(parent=dat_text('Parent', 'b', '2024-02-01'))
    assert work.run()['Child'] == 'Reprocess'
    assert '<rom mia="yes" name="c"' in work.tree()['Child/child.dat']


# ---------------------------------------------------------------------- folder DATs


@pytest.fixture
def folder(work):
    work.source = Source('', namer, kind='folder')
    work.settings = ON
    return work


def test_folder_dat(folder):
    folder.dats(set__a=dat_text('Set', 'aab'), set__sub__b=dat_text('Set'))
    assert folder.run() == {'set': 'Create'}
    assert list(folder.tree()) == ['Set/set/a.dat', 'Set/set/sub/b.dat']
    assert folder.run() == {'set': 'Unchanged'}
    folder.change('x:set', automerge=True)
    assert folder.run() == {'set': 'Reprocess'}
    assert list(folder.tree()) == ['Set/set/a.dat', 'Set/set/a.dat.bak', 'Set/set/sub/b.dat', 'Set/set/sub/b.dat.bak']
    assert folder.run() == {'set': 'Unchanged'}
    folder.dats(set__a=dat_text('Set', 'c', '2024-02-01'))
    assert folder.run() == {'set': 'Update'}
    assert folder.tree() == {'Set/set/a.dat': dat_text('Set', 'c', '2024-02-01'),
                             'Set/set/a.dat.bak': dat_text('Set', 'c', '2024-02-01')}
    folder.change('x:set', automerge=None, path='Far')
    assert folder.run() == {'set': 'Reprocess'}
    assert list(folder.tree()) == ['Far/set/a.dat']


def test_a_folder_with_other_files_is_never_replaced(folder):
    (folder.root / 'Set/set').mkdir(parents=True)
    (folder.root / 'Set/set/mine.txt').write_text('mine')
    folder.dats(set__a=dat_text('Set'))
    assert folder.run() == {'set': 'Error'}
    assert folder.tree() == {'Set/set/mine.txt': 'mine'}


def test_copy_contents_needs_a_folder_of_its_own(folder):
    folder.source = Source('', namer, kind='folder', copy_contents=True, folder_files=('*',))
    folder.dats(set__a=dat_text('Set'))
    (folder.downloads / 'x/dats/set/readme.txt').write_text('read me')
    assert folder.run() == {'set': 'Error'}
    folder.source = replace(folder.source, defaults={'path': 'Arcade/Own', 'automerge': True})
    assert folder.run() == {'set': 'Create'}
    assert folder.tree()['Arcade/Own/readme.txt'] == 'read me'
    assert folder.run() == {'set': 'Unchanged'}


# ---------------------------------------------------------------------- stops, races and locks


def test_a_stop_in_the_middle_of_a_swap_is_repaired(folder):
    folder.dats(set__a=dat_text('Set'))
    folder.run()
    (folder.root / 'Set/set').rename(folder.root / 'Set/set.datoso-old')
    (folder.root / 'Set/set.datoso-tmp').mkdir()
    assert folder.run(dry_run=True) == {'set': 'Update'}
    assert folder.run() == {'set': 'Unchanged'}
    assert [path.name for path in (folder.root / 'Set').iterdir()] == ['set']


def test_an_error_while_building_leaves_the_dat(work, monkeypatch):
    one = dat_text('One')
    work.dats(one=one)
    work.run()
    work.dats(one=dat_text('One', 'ab', '2024-02-01'), two=dat_text('Two'))
    copy = shutil.copyfile
    monkeypatch.setattr(run_module.shutil, 'copyfile', lambda source, target: (_ for _ in ()).throw(OSError('full'))
                        if 'one.dat' in str(target) else copy(source, target))
    assert work.run() == {'One': 'Error', 'Two': 'Create'}
    assert work.tree() == {'One/one.dat': one, 'Two/two.dat': dat_text('Two')}


def test_a_file_or_record_that_changes_after_the_plan_is_planned_again(work):
    work.dats(one=dat_text('One'))
    newer = dat_text('One', 'ab', '2024-02-01')

    def touch():
        (work.downloads / 'x/dats/one.dat').write_text(newer)
        return False
    assert work.run(stop=touch) == {'One': 'Create'}
    assert work.tree() == {'One/one.dat': newer}
    assert record(work, 'x:One').source.stamp.date == '2024-02-01'

    def edit():
        work.change('x:One', path='Edited')
        return False
    assert work.run(stop=edit) == {'One': 'Move'}
    assert list(work.tree()) == ['Edited/one.dat']


def test_an_edit_during_the_run_keeps_the_rebuild(work):
    work.settings = ON
    child = dat_text('Child', 'abc').replace('sha1="' + 'b' * 40, 'crc="0000000b')
    work.dats(child=child, parent=dat_text('Parent', 'a'))
    work.run()
    work.change('x:Child', parent=['x:Parent'])
    work.run()
    parent = dat_text('Parent', 'ab', '2024-02-01').replace('sha1="' + 'b' * 40, 'crc="0000000b')
    work.dats(child=child, parent=parent)

    def edit():
        work.change('x:Child', path='Edited')
        return False
    assert work.run(stop=edit) == {'Parent': 'Update', 'Child': 'Reprocess'}
    assert '1 roms match a parent by CRC32 and size only: kept' in work.report.results[1].warnings[0]
    assert sorted(work.tree()) == ['Edited/child.dat', 'Edited/child.dat.bak', 'Parent/parent.dat']


def test_a_place_that_is_not_free_yet_is_an_error(work):
    """A goes where B is, and B is built after its parent A: B must not be lost."""
    work.settings = ON
    b, a = dat_text('B', 'c'), dat_text('A', 'ab')
    work.dats(one=b, two=a)
    work.run()
    work.change('x:B', parent=['x:A'], path='New')
    work.change('x:A', path='B', file='one.dat')
    assert work.run() == {'A': 'Error', 'B': 'Reprocess'}
    assert 'still belongs to x:B' in work.report.results[0].reason
    assert work.tree() == {'A/two.dat': a, 'New/one.dat': b, 'New/one.dat.bak': b}
    assert work.run() == {'A': 'Move', 'B': 'Unchanged'}
    assert work.tree() == {'B/one.dat': a, 'New/one.dat': b, 'New/one.dat.bak': b}


def test_a_place_that_differs_only_in_case(work):
    """On a disk that ignores case the old and the new place are one file (here: a link to the folder)."""
    work.dats(one=dat_text('One'))
    work.run()
    work.change('x:One', path='ONE')
    (work.root / 'ONE').symlink_to(work.root / 'One')
    newer = dat_text('One', 'ab', '2024-02-01')
    work.dats(one=newer)
    assert work.run() == {'One': 'Update'}
    assert (work.root / 'ONE/one.dat').read_text() == newer


def test_locks(work):
    work.dats(one=dat_text('One'))
    with work.store.locks.seed('x'), pytest.raises(LockHeld):
        work.run(wait=False)
    with work.store.locks.store(shared=False), pytest.raises(LockHeld):
        work.run(wait=False)
    assert work.run(wait=False) == {'One': 'Create'}


def test_datroot_refuses_to_lose_files(tmp_path):
    root = DatRoot(tmp_path)
    for name in ('A/a.dat', 'B/a.dat/c.dat', 'D/a.dat/c.dat'):
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_text(name)
    file, folder, other = (Location(name, 'a.dat') for name in 'ABD')
    for old, new in ((file, folder), (folder, file), (folder, other), (Location('E', 'a.dat'), folder),
                     (file, Location())):
        with pytest.raises(SeedProcessError):
            root.move(old, new)
    for place in (folder, Location()):
        with pytest.raises(SeedProcessError):
            root.place({'': tmp_path / 'A/a.dat'}, place, shutil.copyfile, keep=False)
    root.remove(Location())
    root.clean(Location())
    assert root.files(Location()) == root.originals(Location()) == {}
    assert sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob('*') if path.is_file()) \
        == ['A/a.dat', 'B/a.dat/c.dat', 'D/a.dat/c.dat']


def test_datroot_places(tmp_path):
    root = DatRoot(tmp_path / 'root')
    assert root.location(tmp_path / 'root/A/b.dat').path == 'A'
    assert root.location(tmp_path / 'else/b.dat').path == str(tmp_path / 'else')
    assert root.path(root.location(tmp_path / 'else/b.dat')) == tmp_path / 'else/b.dat'
