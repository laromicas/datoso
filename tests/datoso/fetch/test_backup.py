"""Backups (O9 iii): every day can be restored whole, whatever the zips leave out."""
import random
import zipfile
from datetime import date, timedelta

import pytest

from datoso.fetch.backup import LIST, BackupError, Backups
from datoso.fetch.staging import Origin, file_hashes

DAY = date(2026, 12, 1)


@pytest.fixture
def seed(tmp_path):
    backups = Backups(tmp_path / 'backup', 'x')

    def add(day, keep=0, **files):
        dats = tmp_path / f'dats-{random.random()}'
        for name, text in files.items():
            path = dats / name.replace('__', '/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        backups.add(dats, file_hashes(dats), DAY + timedelta(days=day), keep=keep)

    def restored(day):
        folder = tmp_path / f'restored-{random.random()}'
        backups.restore(DAY + timedelta(days=day), folder)
        return {str(p.relative_to(folder)).replace('/', '__'): p.read_text() for p in folder.rglob('*') if p.is_file()}

    def inside(day):
        with zipfile.ZipFile(backups._path((DAY + timedelta(days=day)).isoformat())) as archive:
            assert archive.testzip() is None
            return set(archive.namelist()) - {LIST}
    backups.save, backups.restored, backups.inside = add, restored, inside
    return backups


def test_an_older_zip_leaves_out_what_the_next_one_has(seed):
    seed.save(0, same='s' * 999, d__changed='1', gone='g')
    assert seed.inside(0) == {'same', 'd/changed', 'gone'}
    seed.save(1, same='s' * 999, d__changed='2')
    seed.save(2, same='s' * 999, d__changed='2', new='n')
    assert [seed.inside(day) for day in range(3)] == [{'d/changed', 'gone'}, set(), {'same', 'd/changed', 'new'}]
    assert seed.restored(0) == {'same': 's' * 999, 'd__changed': '1', 'gone': 'g'}  # through two newer zips
    assert seed.restored(1) == {'same': 's' * 999, 'd__changed': '2'}
    assert seed.check() == []


def test_the_same_download_adds_only_its_date(seed):
    seed.save(0, a='1')
    seed.save(1, a='1')
    seed.save(1, a='1')
    assert [path.name for path in seed.folder.iterdir()] == ['x-2026-12-01.zip']
    assert seed.dates() == [DAY, DAY + timedelta(days=1)]
    assert seed.restored(1) == {'a': '1'}


def test_a_day_is_in_one_zip_only(seed):
    seed.save(0, a='1')
    seed.save(1, a='1')
    seed.save(1, a='2')
    assert seed.dates() == [DAY, DAY + timedelta(days=1)]
    assert (seed.restored(0), seed.restored(1)) == ({'a': '1'}, {'a': '2'})
    with pytest.raises(BackupError, match='is the clock right'):
        seed.save(0, a='3')


def test_a_second_fetch_the_same_day_loses_nothing(seed):
    seed.save(0, a='1', b='1', c='1')
    seed.save(1, a='1', b='1', c='2')
    assert seed.inside(0) == {'c'}
    seed.save(1, a='1', b='2', c='1')  # b=1 was only in the zip that is replaced
    assert seed.inside(0) == {'b'}
    assert seed.restored(0) == {'a': '1', 'b': '1', 'c': '1'}
    assert seed.restored(1) == {'a': '1', 'b': '2', 'c': '1'}


@pytest.mark.parametrize('stop_at', range(4))
def test_a_stop_at_any_moment_loses_nothing(seed, monkeypatch, stop_at):
    """Stop after each file replaced while a second fetch of the day is saved."""
    first, second = {'a': '1', 'b': '1', 'c': '1'}, {'a': '1', 'b': '1', 'c': '2'}
    seed.save(0, **first)
    seed.save(1, **second)
    path_type, done = type(seed.folder), []
    replace = path_type.replace

    def stopping(self, target):
        if len(done) == stop_at:
            raise KeyboardInterrupt
        done.append(target)
        return replace(self, target)
    with monkeypatch.context() as patch:
        patch.setattr(path_type, 'replace', stopping)
        try:
            seed.save(1, a='1', b='2', c='1')
        except KeyboardInterrupt:
            assert len(done) == stop_at
    assert seed.restored(0) == first
    assert seed.restored(1) in (second, {'a': '1', 'b': '2', 'c': '1'})
    assert seed.check() == []


@pytest.mark.parametrize('start', range(4))
def test_random_histories(seed, start):
    choice = random.Random(start)
    expected, day = {}, 0
    for _ in range(15):
        day += choice.choice([0, 1, 1])
        files = {name: choice.choice('12') for name in 'abc' if choice.random() > 0.2} or {'a': '1'}
        seed.save(day, **files)
        expected[day] = files
    assert {when: seed.restored(when) for when in expected} == expected
    assert [(when - DAY).days for when in seed.dates()] == sorted(expected)
    assert seed.check() == []


def test_keep_backups_counts_fetch_days_and_removes_the_oldest(seed):
    for day, text in enumerate('11234'):
        seed.save(day, same='s', a=text)
    assert len(seed.dates()) == 5
    seed.save(5, keep=3, same='s', a='5')
    assert seed.dates() == [DAY + timedelta(days=day) for day in (3, 4, 5)]
    assert seed.restored(3) == {'same': 's', 'a': '3'}
    seed.save(6, keep=1, same='s', a='6')
    assert seed.dates() == [DAY + timedelta(days=6)]


def test_other_zips_are_not_touched(seed):
    seed.folder.mkdir()
    for name in ('x-2026-11-30.zip', 'x-2026-12-01.zip', 'other.zip'):
        with zipfile.ZipFile(seed.folder / name, 'w') as archive:
            archive.writestr('old', name)
    before = (seed.folder / 'x-2026-11-30.zip').read_bytes()
    seed.save(0, a='1')
    seed.save(1, keep=1, a='2')
    assert (seed.folder / 'x-2026-11-30.zip').read_bytes() == before
    assert sorted(path.name for path in seed.folder.iterdir()) == [
        'other.zip', 'x-2026-11-30.zip', 'x-2026-12-01 (before 2.0).zip', 'x-2026-12-02.zip']


def test_a_downloaded_zip_is_not_compressed_again(seed, tmp_path):
    text, archive = 'line of a dat\n' * 500, tmp_path / 'all.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as opened:
        opened.writestr('repo/a.dat', text)
        opened.writestr('repo/edited.dat', text)
        opened.writestr(zipfile.ZipInfo('repo/stored.dat'), text)  # not compressed
    size = zipfile.ZipFile(archive).getinfo('repo/a.dat').compress_size
    dats = tmp_path / 'dats'
    dats.mkdir()
    for name in ('a.dat', 'edited.dat', 'stored.dat', 'other.dat'):
        (dats / name).write_text(text)
    hashes = file_hashes(dats)
    origins = {name: Origin(archive, f'repo/{name}', hashes[name]) for name in hashes if name != 'other.dat'}
    origins['edited.dat'] = Origin(archive, 'repo/edited.dat', 'before the seed changed it')
    seed.add(dats, hashes, DAY, origins=origins)
    with zipfile.ZipFile(seed._path('2026-12-01')) as opened:
        sizes = {name: opened.getinfo(name).compress_size for name in hashes}
        assert opened.testzip() is None
    assert sizes['a.dat'] == size
    assert all(sizes[name] < size for name in ('edited.dat', 'stored.dat', 'other.dat'))
    (dats / 'new.dat').write_text(text)
    seed.add(dats, file_hashes(dats), DAY + timedelta(days=1))
    with zipfile.ZipFile(seed._path('2026-12-02')) as opened:
        assert opened.getinfo('a.dat').compress_size == size  # copied from the previous backup
    seed.restore(DAY, tmp_path / 'back')
    assert file_hashes(tmp_path / 'back') == hashes
    assert seed.check() == []


def test_export_is_one_complete_zip(seed, tmp_path):
    seed.save(0, a='1', b='1')
    seed.save(1, a='1', b='2')
    seed.export(DAY, tmp_path / 'day.zip')
    with zipfile.ZipFile(tmp_path / 'day.zip') as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == {'a': b'1', 'b': b'1'}


def test_damage_is_found(seed):
    seed.save(0, a='1', b='x' * 5000)
    seed.save(1, a='1', b='y')
    zip_0, zip_1 = seed._path('2026-12-01'), seed._path('2026-12-02')
    data = zip_1.read_bytes()
    zip_1.unlink()
    assert seed.check() == ['x-2026-12-01.zip: a is missing: the zip that has it is not there']
    with pytest.raises(BackupError, match='a is missing'):
        seed.restored(0)
    zip_1.write_bytes(data)
    damaged = bytearray(zip_0.read_bytes())
    damaged[40] ^= 0xFF
    zip_0.write_bytes(damaged)
    assert len(seed.check()) == 1
    with pytest.raises(BackupError):
        seed.restored(0)
    zip_0.write_bytes(b'PK')
    with pytest.raises(BackupError, match='cannot be read'):
        seed.dates()
