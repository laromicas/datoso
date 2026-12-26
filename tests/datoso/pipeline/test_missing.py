"""DATs that are not in the download any more: a new name, missing, vanished (decision 4, O5.v)."""
from dataclasses import replace
from datetime import date
from pathlib import PurePosixPath

import pytest
from datoso.checker import CheckError
from datoso.domain.rename import Candidate, best_first, normalized, same_names
from datoso.features import rename
from datoso.fetch.backup import Backups
from datoso.fetch.staging import file_hashes
from datoso.pipeline import missing
from datoso.seed import NameParts, Source

from tests.datoso.pipeline.conftest import dat_text, namer


AUTO = {'RenameMode': 'auto', 'AutoMergeEnabled': 'true', 'ParentMergeEnabled': 'true'}


@pytest.fixture
def day(monkeypatch):
    """Set the day of the run."""
    def set_day(text):
        monkeypatch.setattr(missing, 'today', lambda: date.fromisoformat(text))
    set_day('2026-01-01')
    return set_day


@pytest.fixture(autouse=True)
def fetched_once(work):
    """Say that each seed had a good fetch."""
    for seed in ('x', 'y', 'other'):
        work.store.load().update_run(seed, 'fetched', {'result': 'ok'})


def fetched(work, download, **more):
    """Say what the last fetch did."""
    work.store.load().update_run('x', 'fetched', {'result': 'ok', 'download': download} | more)


def record(work, key):
    """Return a record as it is on disk."""
    return work.store.load().get(*key.split(':', 1))


def warnings(work):
    """Return the warnings of the last run."""
    return ' '.join(text for result in work.report.results for text in result.warnings)


# ---------------------------------------------------------------------- the rules


def test_names():
    """Case and punctuation do not matter; a + does, and a name that is not unique is not used."""
    assert normalized('Sony - PlayStation (2)') == normalized('sony  playstation 2')
    assert normalized('MD+') != normalized('MD')
    assert same_names(['A b', 'C', 'D-1', 'd1'], ['a-B', 'c.', 'C,', 'D 1']) == {'a-B': 'A b'}


def test_the_best_candidate_is_first():
    """The share, then the most similar name; a small share is another DAT."""
    found = list(best_first([Candidate('Old', 'zzz', 0.95), Candidate('Old', 'Old 2', 0.95), Candidate('Old', 'q', 1.0),
                             Candidate('Old', 'Other', 0.2)]))
    assert [one.new for one in found] == ['q', 'Old 2', 'zzz']


# ---------------------------------------------------------------------- new names


def test_a_name_with_other_punctuation_is_the_same_dat(work):
    """It needs no question; the settings stay, and the old file goes."""
    work.dats(old=dat_text('Game Boy', 'ab', system='GB'))
    work.run()
    work.change('x:Game Boy', path='Mine')
    work.run()
    assert list(work.tree()) == ['Mine/old.dat']
    work.dats(new=dat_text('Game-Boy', 'cd', '2024-02-01', system='GB'))
    assert work.run() == {'Game-Boy': 'Rename'}
    assert list(work.tree()) == ['Mine/new.dat']
    old, new = record(work, 'x:Game Boy'), record(work, 'x:Game-Boy')
    assert (old.status, old.settings.replaced_by, old.placement.file) == ('replaced_by', 'x:Game-Boy', None)
    assert (new.status, new.settings.path, new.placement.file) == ('enabled', 'Mine', 'new.dat')
    assert work.run() == {'Game-Boy': 'Unchanged'}


@pytest.mark.parametrize(('mode', 'answer', 'action'), [
    ('auto', None, 'Rename'), ('confirm', True, 'Rename'), ('confirm', False, 'Create'), ('confirm', None, 'Create'),
    ('off', True, 'Create')])
def test_a_new_name_by_content(work, mode, answer, action):
    """``auto`` needs no answer; ``confirm`` asks, and with nobody to ask it only warns."""
    work.settings['PROCESS'] = {'RenameMode': mode}
    work.dats(old=dat_text('Old', 'abc'))
    work.run()
    work.dats(new=dat_text('New', 'abcd', '2024-02-01'))
    asked = []

    def ask(question):
        asked.append(question)
        return answer
    result = work.run(ask=None if answer is None else ask)
    assert result == {'New': action} | ({} if action == 'Rename' else {'Old': 'Missing'})
    assert [(one.old, one.new, one.share, one.certain) for one in asked] == (
        [('x:Old', 'x:New', 1.0, True)] if mode == 'confirm' and answer is not None else [])
    assert ('may be the new name of x:Old (100% of its roms' in warnings(work)) is (mode == 'confirm' and answer is None)
    assert len(work.tree()) == (1 if action == 'Rename' else 2)


@pytest.mark.parametrize(('roms', 'share'), [('ab', 0.5), ('e', None)])
def test_an_uncertain_name_is_never_automatic(work, roms, share):
    """Half of the roms: a warning, or a question. Few of them: another DAT."""
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(old=dat_text('Old', 'abcd'))
    work.run()
    work.dats(new=dat_text('New', roms))
    assert work.run(dry_run=True) == {'New': 'Create', 'Old': 'Missing'}
    assert ('50%' in warnings(work)) is bool(share)
    work.settings['PROCESS'] = {'RenameMode': 'confirm'}
    asked = []
    work.run(ask=asked.append)
    assert [(one.share, one.certain) for one in asked] == ([(share, False)] if share else [])


def test_the_children_follow_the_new_name(work):
    """The parents of other DATs change to the new name, and they are built again, once."""
    work.settings['PROCESS'] = AUTO
    work.dats(parent=dat_text('Parent', 'ab'), child=dat_text('Child', 'abc'))
    work.run()
    work.change('x:Child', parent=['x:Parent'])
    work.run()
    work.dats(mother=dat_text('Mother', 'abd', '2024-02-01'), child=dat_text('Child', 'abc'))
    assert work.run() == {'Mother': 'Rename', 'Child': 'Reprocess'}
    assert record(work, 'x:Child').settings.parent == ['x:Mother']
    assert 'name="c"' in work.tree()['Child/child.dat']
    assert 'name="a"' not in work.tree()['Child/child.dat']
    assert work.run() == {'Mother': 'Unchanged', 'Child': 'Unchanged'}


def test_a_child_with_a_new_name_keeps_its_parent(work):
    """A parent and its child can have a new name in the same run."""
    work.settings['PROCESS'] = AUTO
    work.dats(parent=dat_text('Parent', 'ab'), child=dat_text('Child', 'abc'))
    work.run()
    work.change('x:Child', parent=['x:Parent'])
    work.run()
    work.dats(mother=dat_text('Mother', 'ab', '2024-02-01'), kid=dat_text('Kid', 'abc', '2024-02-01'))
    assert work.run() == {'Mother': 'Rename', 'Kid': 'Rename'}
    assert record(work, 'x:Kid').settings.parent == ['x:Mother']
    assert 'name="a"' not in work.tree()['Kid/kid.dat']
    assert record(work, 'x:Child').status == 'replaced_by'


def test_the_old_name_comes_back(work):
    """The source uses the old name again: the settings go back with it."""
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(one=dat_text('One', 'ab'))
    work.run()
    work.dats(two=dat_text('Two', 'ab', '2024-02-01'))
    work.run()
    work.change('x:Two', path='Mine')
    work.dats(one=dat_text('One', 'ab', '2024-03-01'))
    assert work.run() == {'One': 'Rename'}
    assert list(work.tree()) == ['Mine/one.dat']
    assert (record(work, 'x:One').status, record(work, 'x:Two').settings.replaced_by) == ('enabled', 'x:One')


def test_the_same_file_name_is_not_a_conflict(work):
    """The new DAT can have the place of the old one."""
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(file=dat_text('Old', 'ab', system='S'))
    work.run()
    work.dats(file=dat_text('New', 'ab', '2024-02-01', system='S'))
    assert work.run() == {'New': 'Rename'}
    assert '<name>New</name>' in work.tree()['S/file.dat']


def test_the_place_of_the_new_name_is_taken(work):
    """The old DAT stays as it is."""
    work.dats(old=dat_text('Old Name', 'ab'), other=dat_text('Other', 'c', system='S'))
    work.run()
    work.dats(other=dat_text('OLD-NAME', 'ab', system='S'))
    assert work.run() == {'OLD-NAME': 'Conflict', 'Other': 'Missing', 'Old Name': 'Missing'}
    assert sorted(work.tree()) == ['Old Name/old.dat', 'S/other.dat']


def test_a_failed_rename_changes_nothing(work, monkeypatch):
    """The old DAT, its record and its children stay; the next run does it."""
    work.settings['PROCESS'] = AUTO
    work.dats(old=dat_text('Old', 'ab'), child=dat_text('Child', 'abc'))
    work.run()
    work.change('x:Child', parent=['x:Old'])
    work.run()
    before = work.tree()
    work.dats(new=dat_text('New', 'ab', '2024-02-01'), child=dat_text('Child', 'abc'))

    def broken(_file, _key):
        if 'New' in _key:
            raise OSError('disk')
    assert work.run(transforms=(broken,)) == {'New': 'Error', 'Child': 'Reprocess'}
    assert work.tree() == before
    assert record(work, 'x:Child').settings.parent == ['x:Old']
    assert record(work, 'x:Old').status == 'enabled'
    assert work.run() == {'New': 'Rename', 'Child': 'Reprocess'}


def test_the_backup_knows_a_dat_that_is_not_in_the_datroot(work):
    """The roms of the old name are read from the last backup that has it."""
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(old=dat_text('Old', 'ab'))
    work.run()
    folder = work.downloads / 'x'
    Backups(folder / 'backup', 'x').add(folder / 'dats', file_hashes(folder / 'dats'), date(2026, 1, 1))
    (work.root / 'Old' / 'old.dat').unlink()
    work.dats(new=dat_text('New', 'ab', '2024-02-01'))
    assert work.run() == {'New': 'Rename'}


def test_a_wrong_mode_is_a_settings_error(work):
    """The run does not start."""
    work.dats(old=dat_text('Old'))
    work.run()
    work.dats(new=dat_text('New'))
    work.settings['PROCESS'] = {'RenameMode': 'maybe'}
    with pytest.raises(CheckError, match=r'PROCESS\.RenameMode'):
        work.run()


def test_a_name_of_another_seed_is_a_warning(work):
    """The DAT is placed."""
    work.dats(one=dat_text('Same Name', system='A'))
    work.run()
    work.dats('y', one=dat_text('same name', system='B'))
    assert work.run('y') == {'same name': 'Create'}
    assert 'x:Same Name' in warnings(work)


# ---------------------------------------------------------------------- missing and vanished


def test_vanished_needs_downloads_and_days(work, day):
    """Each different download counts, and the file must be gone too."""
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b'))
    fetched(work, 'one')
    work.run()
    work.dats(a=dat_text('A', 'a'))
    (work.root / 'B' / 'b.dat').unlink()
    for download, now, runs in (('two', '2026-01-02', 1), ('two', '2026-01-05', 1), ('three', '2026-01-06', 2),
                                ('four', '2026-01-07', 3)):
        day(now)
        fetched(work, download)
        assert work.run() == {'A': 'Unchanged', 'B': 'Missing'}
        assert (record(work, 'x:B').state.missing_runs, record(work, 'x:B').state.missing_since) == (runs, '2026-01-02')
    day('2026-01-09')
    assert work.run() == {'A': 'Unchanged', 'B': 'Vanished'}
    assert work.run() == {'A': 'Unchanged'}
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b'))
    assert work.run() == {'A': 'Unchanged', 'B': 'Update'}
    assert (record(work, 'x:B').status, record(work, 'x:B').state.missing_runs) == ('enabled', None)


def test_a_dat_in_the_datroot_never_vanishes(work, day):
    """It is only counted; 0 turns the status off."""
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b'))
    work.run()
    work.dats(a=dat_text('A', 'a'))
    work.settings['PROCESS'] = {'VanishedAfter': '1', 'VanishedAfterDays': '0'}
    fetched(work, 'two')
    day('2026-02-01')
    assert work.run()['B'] == 'Missing'
    work.settings['PROCESS']['VanishedAfter'] = '0'
    (work.root / 'B' / 'b.dat').unlink()
    assert work.run()['B'] == 'Missing'
    work.settings['PROCESS']['VanishedAfter'] = '1'
    assert work.run()['B'] == 'Vanished'


@pytest.mark.parametrize('last', [
    {'result': 'failed'}, {'result': None}, {'restored': '2025-01-01'}, {'coverage': {'folders': {'other': None}, 'failed': {}}},
    {'coverage': {'folders': None, 'failed': {'': 'timeout'}}}, {'coverage': {'folders': {'': ['A']}, 'failed': {}}}])
def test_a_download_that_is_not_whole_says_nothing(work, last):
    """No fetch, a failed one, an old backup, or a folder that was not brought."""
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b'))
    work.run()
    work.dats(a=dat_text('A', 'a'))
    fetched(work, 'two', **last)
    assert work.run() == {'A': 'Unchanged'}


def test_a_dat_with_no_name_may_be_the_missing_one(work):
    """Nor does a filtered run, a stopped one, or a DAT that the user ignores."""
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b'))
    work.run()
    work.dats(a=dat_text('A', 'a'), b=dat_text('B', 'b', 'crash'))
    assert work.run() == {'A': 'Unchanged', 'b.dat': 'Error'}
    work.dats(a=dat_text('A', 'a'))
    assert work.run(dat_filter='a.dat') == {'A': 'Unchanged'}
    work.settings['PROCESS'] = {'DatIgnoreRegEx': '.*b.dat'}
    assert work.run() == {'A': 'Unchanged'}


def test_the_records_of_another_seed(work):
    """A DAT that this download gave to another seed is missing here, not there."""
    work.dats(a=dat_text('A', 'a'), o=dat_text('Other DAT', 'b'))
    assert work.run() == {'A': 'Create', 'Other DAT': 'Create'}
    work.dats('other', o=dat_text('Other 2', 'c'))
    assert work.run('other') == {'Other 2': 'Create'}
    work.dats(a=dat_text('A', 'a'))
    assert work.run() == {'A': 'Unchanged', 'Other DAT': 'Missing'}


def test_a_dat_that_is_back_but_older_is_not_missing(work, day):
    """The count starts again also if the download is not used."""
    work.dats(a=dat_text('A', 'a', '2024-05-01'))
    work.run()
    work.dats(b=dat_text('B', 'b'))
    fetched(work, 'two')
    work.run()
    assert record(work, 'x:A').state.missing_runs == 1
    work.dats(a=dat_text('A', 'b', '2024-01-01'))
    assert work.run()['A'] == 'SkipOlder'
    assert record(work, 'x:A').state.missing_runs is None


def test_the_sample_is_even_and_small(tmp_path, monkeypatch):
    """A big DAT gives roms from all of it."""
    monkeypatch.setattr(rename, 'SAMPLE', 10)
    games = ''.join(f'<game name="{n}"><rom name="{n}" size="1" crc="{n:08x}"/></game>' for n in range(1, 100))
    path = tmp_path / 'big.dat'
    path.write_text(f'<?xml version="1.0"?>\n<datafile><header><name>B</name></header>{games}</datafile>')
    (tmp_path / 'read.me').write_text('text')
    names = [int(rom.name) for rom in rename.sample([path, tmp_path / 'read.me'])]
    assert 10 <= len(names) < 20
    assert (names[0], names[-1] > 85) == (1, True)
    assert rename.share([], rename.index([path])) == 0


def test_a_damaged_backup_is_not_used(work):
    """The run goes on; the DAT is new."""
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(old=dat_text('Old', 'ab'))
    work.run()
    folder = work.downloads / 'x'
    Backups(folder / 'backup', 'x').add(folder / 'dats', file_hashes(folder / 'dats'), date(2026, 1, 1))
    for path in (folder / 'backup').rglob('*.zip'):
        path.write_bytes(path.read_bytes()[:40])
    (work.root / 'Old' / 'old.dat').unlink()
    work.dats(new=dat_text('New', 'ab', '2024-02-01'))
    assert work.run()['New'] == 'Create'


def test_a_folder_dat_with_a_new_name(work):
    """All of its files count, and the old folder goes."""
    work.source = Source('', lambda info, _ctx: NameParts(company='Co', system=info.name, date=info.name[-1]),
                         kind='folder')
    work.settings['PROCESS'] = {'RenameMode': 'auto'}
    work.dats(Set1__a=dat_text('A', 'ab'), Set1__b=dat_text('B', 'cd'))
    assert work.run() == {'Set1': 'Create'}
    work.dats(Set2__a=dat_text('A', 'ab'), Set2__c=dat_text('B', 'cd'))
    (work.downloads / 'x' / 'dats' / 'Set1').rmdir()
    assert work.run() == {'Set2': 'Rename'}
    assert [path.rsplit('/', 2)[-2:] for path in work.tree()] == [['Set2', 'a.dat'], ['Set2', 'c.dat']]


def test_a_recursive_source_reads_its_sub_folders(work):
    """The namer gets the folder of each DAT; one that is gone from a sub-folder is missing."""
    def in_folder(info, ctx):
        return replace(namer(info, ctx), suffixes=tuple(PurePosixPath(info.folder).parts))
    work.source = Source('set', in_folder, recursive=True)
    work.dats(set__top=dat_text('Top'), set__a__b__one=dat_text('One'), set__a__two=dat_text('Two', 'b'))
    fetched(work, 'one')
    assert work.run() == {'Top': 'Create', 'One': 'Create', 'Two': 'Create'}
    assert list(work.tree()) == ['One/a/b/one.dat', 'Top/top.dat', 'Two/a/two.dat']
    work.dats(set__top=dat_text('Top'), set__a__two=dat_text('Two', 'b'))
    assert work.run() == {'Top': 'Unchanged', 'One': 'Missing', 'Two': 'Unchanged'}


def test_a_source_that_is_not_processed_is_left_alone(work):
    """Its DATs stay in the DatRoot, are not missing, and its new ones wait."""
    work.source = Source('', namer)
    work.dats(one=dat_text('One'))
    fetched(work, 'one')
    work.run()
    work.source = replace(work.source, process=False)
    work.dats(two=dat_text('Two'))
    assert work.run() == {}
    assert list(work.tree()) == ['One/one.dat']
    assert not work.store.get('x', 'One').state.missing_runs
