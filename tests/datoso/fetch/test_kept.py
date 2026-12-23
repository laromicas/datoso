"""The backup mode ``files``: the published files are kept, reused when the site did not change them, restored."""
import json
import os
from datetime import UTC, datetime, timedelta
from types import MappingProxyType

import pytest

from datoso.errors import SeedFetchError
from datoso.fetch import KeptFiles, NoBackupOfDayError, restore_backup, run_fetch
from datoso.fetch.backup import LIST, BackupError
from datoso.seed import SeedDefinition
from datoso.settings import Settings
from datoso.store import Store
from tests.datoso.fetch.conftest import make_zip

START = datetime(2026, 12, 1, 12, tzinfo=UTC)
OLD = START - timedelta(days=100)


class Seed:
    """A seed with two sets of versioned zips, and a readme that is not a DAT."""

    def __init__(self, tmp_path, site, monkeypatch):
        self.root, self.site, self.links, self.extracted = tmp_path, site, {}, []
        self.store, self.folder = Store(tmp_path / 'store'), tmp_path / 'x' / 'backup'
        self.day, self.sets = 0, ('mame', 'hbmame')
        seed = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return START + timedelta(days=seed.day)
        monkeypatch.setattr('datoso.fetch.run.datetime', Clock)

    def publish(self, group, name, body, **headers):
        path = f'/{group}/{name.replace(" ", "%20")}'
        self.site.pages.pop(path, None)
        self.links.setdefault(group, {})[name] = self.site.add(path, body, **headers)

    def fetch(self, day=None, version='1', settings=None, **options):
        def fetch(ctx):
            for group in self.sets:
                files = [ctx.download(url, group=group) for url in self.links[group].values()]
                ctx.covered(group)
                if ctx.unchanged(files, group):
                    continue
                self.extracted.append(group)
                for file in files:
                    if file.suffix == '.zip':
                        ctx.extract(file, group)
        self.day = self.day if day is None else day
        self.site.seen.clear()
        self.extracted.clear()
        definition = SeedDefinition('x', 'x', 'X', version, fetch=fetch, sources=(), backup='files')
        return run_fetch(definition, Settings(MappingProxyType({'DOWNLOAD': {'Retries': '0'} | (settings or {})})),
                         self.store, self.root, **options)

    def restore(self, day, pick=None):
        definition = SeedDefinition('x', 'x', 'X', '1', fetch=None, sources=())
        return restore_backup(definition, self.store, self.root, (START + timedelta(days=day)).date(), pick)

    def dats(self):
        dats = self.root / 'x' / 'dats'
        return {path.relative_to(dats).as_posix(): path.read_text() for path in dats.rglob('*') if path.is_file()}

    def kept(self):
        return sorted(path.relative_to(self.folder).as_posix() for path in self.folder.rglob('*')
                      if path.is_file() and path.name != LIST)


@pytest.fixture
def seed(tmp_path, site, monkeypatch):
    seed = Seed(tmp_path, site, monkeypatch)
    seed.publish('mame', 'MAME 0.1.zip', make_zip(**{'mame.xml': 'v1'}), ETag='"1"')
    seed.publish('hbmame', 'HB 0.1.zip', make_zip(**{'hb.xml': 'h1'}))
    seed.publish('hbmame', 'readme.txt', b'read me')
    return seed


FIRST = {'mame/mame.xml': 'v1', 'hbmame/hb.xml': 'h1'}
FILES = ['hbmame/HB 0.1.zip', 'hbmame/readme.txt', 'mame/MAME 0.1.zip']


def test_files_are_kept_as_published_and_used_again(seed):
    assert seed.fetch().result == 'ok'
    assert (seed.dats(), seed.kept()) == (FIRST, FILES)
    written = {name: (seed.folder / name).stat().st_mtime_ns for name in FILES}
    result = seed.fetch(1)
    assert (result.result, result.changed, seed.extracted) == ('ok', False, [])
    assert (seed.dats(), seed.kept()) == (FIRST, FILES)
    assert {name: (seed.folder / name).stat().st_mtime_ns for name in FILES} == written
    kept = KeptFiles(seed.folder, 'x')
    assert [day.day for day in kept.dates()] == [1, 2]
    assert len(kept.data['snapshots']) == 1
    assert kept.check() == []


def test_a_new_version_touches_only_its_set(seed):
    seed.fetch()
    del seed.links['mame']['MAME 0.1.zip']
    seed.publish('mame', 'MAME 0.2.zip', make_zip(**{'mame.xml': 'v2'}))
    assert seed.fetch(1).changed
    assert seed.extracted == ['mame']
    assert seed.dats() == FIRST | {'mame/mame.xml': 'v2'}
    assert seed.kept() == [*FILES, 'mame/MAME 0.2.zip']
    assert seed.restore(0).result == 'ok'
    assert seed.dats() == FIRST
    seed.fetch(2)  # the restored files are not the ones of the last fetch
    assert seed.extracted == ['mame', 'hbmame']
    assert seed.dats() == FIRST | {'mame/mame.xml': 'v2'}


def test_a_file_replaced_under_the_same_name_keeps_both(seed):
    seed.fetch()
    os.utime(seed.folder / 'mame/MAME 0.1.zip', (OLD.timestamp(), OLD.timestamp()))
    seed.publish('mame', 'MAME 0.1.zip', make_zip(**{'mame.xml': 'V1'}), ETag='"2"')  # the same size
    seed.fetch(1)
    assert seed.dats() == FIRST | {'mame/mame.xml': 'V1'}
    assert seed.kept() == [*FILES[:2], 'mame/MAME 0.1 (2026-08-23).zip', 'mame/MAME 0.1.zip']
    assert KeptFiles(seed.folder, 'x').check() == []
    seed.restore(0)
    assert seed.dats() == FIRST


def test_redownload_ignores_what_is_kept(seed):
    seed.fetch()
    result = seed.fetch(1, redownload=True)
    assert seed.extracted == ['mame', 'hbmame']
    assert (result.result, result.changed) == ('ok', False)
    assert (seed.dats(), seed.kept()) == (FIRST, FILES)  # the same files: nothing is kept twice
    (seed.folder / 'mame/MAME 0.1.zip').write_bytes(b'x' * (seed.folder / 'mame/MAME 0.1.zip').stat().st_size)
    assert seed.fetch(2).result == 'ok'  # a damaged file of the same size is not seen...
    assert len(KeptFiles(seed.folder, 'x').check()) == 1
    assert seed.fetch(3, redownload=True).result == 'ok'  # ...and this repairs it
    assert 'mame/MAME 0.1.zip' in seed.kept()
    seed.fetch(4, version='2')
    assert seed.dats() == FIRST


def test_the_files_of_1x_are_used_and_never_removed(seed):
    (seed.folder / 'mame').mkdir(parents=True)
    old = make_zip(**{'mame.xml': 'v1'})
    (seed.folder / 'mame/MAME 0.1.zip').write_bytes(old)
    (seed.folder / 'mame/MAME 0.0.zip').write_bytes(b'older')
    seed.fetch(settings={'KeepBackups': '1'})
    assert KeptFiles(seed.folder, 'x').data['own'] == FILES[:2]
    del seed.links['mame']['MAME 0.1.zip']
    seed.publish('mame', 'MAME 0.2.zip', make_zip(**{'mame.xml': 'v2'}))
    del seed.links['hbmame']['HB 0.1.zip']
    seed.publish('hbmame', 'HB 0.2.zip', make_zip(**{'hb.xml': 'h2'}))
    seed.fetch(1, settings={'KeepBackups': '1'})
    assert seed.kept() == ['hbmame/HB 0.2.zip', 'hbmame/readme.txt', 'mame/MAME 0.0.zip', 'mame/MAME 0.1.zip',
                           'mame/MAME 0.2.zip']
    assert KeptFiles(seed.folder, 'x').check() == []
    assert len(KeptFiles(seed.folder, 'x').dates()) == 1


def test_a_seed_upgrade_or_a_missing_dat_extracts_again(seed):
    seed.fetch()
    seed.fetch(1, version='2')
    assert seed.extracted == ['mame', 'hbmame']
    (seed.root / 'x/dats/mame/mame.xml').unlink()
    seed.fetch(2, version='2')
    assert seed.extracted == ['mame']
    assert seed.dats() == FIRST


def test_a_set_that_is_not_selected_stays(seed):
    seed.fetch()
    seed.sets = ('mame',)
    seed.publish('mame', 'MAME 0.1b.zip', make_zip(**{'b.xml': 'b'}))
    seed.fetch(1)
    assert seed.dats() == FIRST | {'mame/b.xml': 'b'}
    seed.sets = ('hbmame',)
    seed.fetch(2)
    assert seed.extracted in ([], ['hbmame'])
    seed.restore(1)
    assert seed.dats() == FIRST | {'mame/b.xml': 'b'}


def test_the_last_fetch_of_a_day_wins(seed):
    seed.fetch()
    seed.publish('mame', 'MAME 0.1b.zip', make_zip(**{'b.xml': 'b'}))
    seed.fetch()
    kept = KeptFiles(seed.folder, 'x')
    assert len(kept.data['snapshots']) == 1
    seed.restore(0)
    assert seed.dats() == FIRST | {'mame/b.xml': 'b'}
    seed.day = -1
    assert 'clock' in seed.fetch().error


def test_files_that_do_not_come_from_a_kept_file(site, tmp_path, monkeypatch):
    seed = Seed(tmp_path, site, monkeypatch)
    url, page = site.add('/single.dat', b'single'), site.add('/page', b'<a href>')

    def fetch(ctx):
        assert ctx.read(page) == b'<a href>'
        assert not ctx.unchanged([], '')
        ctx.download(url, into='one')
        own = ctx.work / 'own.zip'
        own.write_bytes(make_zip(**{'a.dat': 'a', 'b.dat': 'b'}))
        ctx.extract(own, 'own')
        (ctx.folder('own') / 'b.dat').write_text('changed by the seed')
        ctx.keep(ctx.download(url), 'copy')
    definition = SeedDefinition('x', 'x', 'X', '1', fetch=fetch, sources=(), backup='files')
    for day in (0, 1):
        seed.day = day
        assert run_fetch(definition, Settings(MappingProxyType({})), seed.store, tmp_path).result == 'ok'
        want = {'one/single.dat': 'single', 'copy/single.dat': 'single', 'own/a.dat': 'a',
                'own/b.dat': 'changed by the seed'}
        assert seed.dats() == want
        assert seed.kept() == ['own.zip', 'single.dat', 'x-2026-12-01 loose.zip']
    seed.restore(0)
    assert seed.dats() == want


def test_two_urls_with_the_same_name(seed):
    seed.fetch()
    other = seed.site.add('/other/MAME%200.1.zip', make_zip(**{'other.xml': 'other'}))
    seed.links['mame']['other'] = other
    seed.fetch(1)
    assert seed.dats() == FIRST | {'mame/other.xml': 'other'}
    assert 'mame/MAME 0.1 (2).zip' in seed.kept()
    seed.fetch(2)
    assert seed.extracted == []


def test_the_setting_wins_and_a_restore_finds_both_modes(seed):
    seed.fetch(settings={'BackupMode': 'daily'})
    assert seed.kept() == ['x-2026-12-01.zip']
    seed.fetch(1)
    assert seed.restore(0).result == seed.restore(1).result == 'ok'
    assert 'must be daily or files' in seed.fetch(2, settings={'BackupMode': 'none'}).error


def test_a_day_with_no_backup_offers_the_nearest_ones(seed):
    with pytest.raises(NoBackupOfDayError, match='it has no backups'):
        seed.restore(0)
    seed.fetch(4, settings={'BackupMode': 'daily'})  # the days of both modes count
    seed.publish('mame', 'MAME 0.1b.zip', make_zip(**{'b.xml': 'b'}))
    seed.fetch(11)
    after = seed.dats()
    with pytest.raises(NoBackupOfDayError, match='no backup of 2026-12-10; before: 2026-12-05, after: 2026-12-12') as error:
        seed.restore(9)
    assert (error.value.lower.day, error.value.upper.day) == (5, 12)
    assert seed.dats() == after
    assert seed.restore(9, 'lower').restored.day == 5
    assert seed.dats() == FIRST
    assert seed.restore(9, 'upper').restored.day == 12
    assert seed.dats() == after
    assert seed.restore(4, 'upper').restored.day == 5  # a day with a backup is always that one
    with pytest.raises(NoBackupOfDayError, match='2026-12-21; before: 2026-12-12$'):
        seed.restore(20, 'upper')


def test_a_restore_that_fails_changes_nothing(seed):
    seed.fetch()
    path = seed.folder / 'mame/MAME 0.1.zip'
    path.write_bytes(b'damaged')
    with pytest.raises(BackupError, match='is damaged'):
        seed.restore(0)
    path.unlink()
    with pytest.raises(BackupError, match='is missing'):
        seed.restore(0)
    assert seed.dats() == FIRST
    assert not (seed.root / 'x/dats.new').exists()


def test_a_list_that_cannot_be_used(seed):
    seed.fetch()
    path = seed.folder / LIST
    data = json.loads(path.read_text())
    path.write_text(json.dumps(data | {'schema': 99}))
    with pytest.raises(BackupError, match='newer'):
        KeptFiles(seed.folder, 'x')
    path.write_text('{')
    assert 'cannot be read' in seed.fetch(1).error
    assert seed.dats() == FIRST
    path.unlink()
    with pytest.raises(SeedFetchError, match='no backup of'):
        seed.restore(0)
    with pytest.raises(BackupError, match='no backup of'):
        list(KeptFiles(seed.folder, 'x').files(START.date()))
