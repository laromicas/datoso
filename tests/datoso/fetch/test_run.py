"""The fetch of a seed (O5, O9): staging, coverage, failures, the manifest."""
from concurrent.futures import ThreadPoolExecutor
from types import MappingProxyType

import pytest

from datoso.errors import DownloadError, SeedFetchError
from datoso.fetch import Backups, Coverage, Staging, file_hashes, fingerprint, restore_backup, run_fetch
from datoso.fetch.staging import clean_folder
from datoso.seed import NameParts, SeedDefinition, Source
from datoso.settings import Settings
from datoso.store import Store
from tests.datoso.fetch.conftest import make_zip

SETTINGS = Settings(MappingProxyType({'DOWNLOAD': {'Retries': '0'}, 'X': {'site': 'here'}}))


@pytest.fixture
def run(tmp_path):
    store = Store(tmp_path / 'store')

    def run(fetch, **definition):
        seed = SeedDefinition('x', 'x', 'X', '1', fetch=fetch, sources=(Source('', lambda *_: NameParts()),),
                              **definition)
        result = run_fetch(seed, SETTINGS, store, tmp_path)
        run.fetched = Store(store.root).load().manifest['runs']['x']['fetched']
        return result
    run.store = store
    return run


def write(root, **files):
    for name, text in files.items():
        path = root / name.replace('__', '/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def tree(root):
    return {str(path.relative_to(root)): path.read_text() for path in root.rglob('*')
            if path.is_file() and path.suffix != '.zip'}


def test_a_good_fetch_replaces_the_download(site, run, tmp_path):
    write(tmp_path / 'x' / 'dats', old='1')
    archive = site.add('/all.zip', make_zip(**{'repo-main/dats/a.dat': 'A', 'repo-main/dats/sub/b.dat': 'B',
                                               'repo-main/README.md': 'no', 'repo-main/dats/skip.txt': 'no'}))
    single = site.add('/c.dat', b'C')

    def fetch(ctx):
        assert ctx.settings.get('site') == 'here'
        assert ctx.workers == 10
        files = ctx.extract(ctx.download(archive), 'main', lambda name: name.endswith('.dat'), strip='repo-main/dats')
        assert [path.name for path in files] == ['a.dat', 'b.dat']
        ctx.download(single, into='extra')
        (ctx.folder('own') / 'd.dat').write_text('D')
        (ctx.work / 'e.dat').write_text('E')
        ctx.keep(ctx.work / 'e.dat', 'own')
        ctx.progress('done', 1, 1)
        assert tree(tmp_path / 'x' / 'dats') == {'old': '1'}  # not touched while the fetch runs
    result = run(fetch)
    assert (result.result, result.exit_code, result.changed) == ('ok', 0, True)
    assert tree(tmp_path / 'x') == {'dats/main/a.dat': 'A', 'dats/main/sub/b.dat': 'B', 'dats/extra/c.dat': 'C',
                                    'dats/own/d.dat': 'D', 'dats/own/e.dat': 'E'}
    assert run.fetched['download'] == result.download == fingerprint(file_hashes(tmp_path / 'x' / 'dats'))
    assert run.fetched['coverage'] == {'folders': None, 'failed': {}}
    assert run(fetch).changed is False


@pytest.mark.parametrize('error', [DownloadError('site down'), SeedFetchError('captcha'), KeyError('a bug')])
def test_a_failed_fetch_changes_nothing(run, tmp_path, error):
    write(tmp_path / 'x' / 'dats', a='1')
    first = run(lambda ctx: write(ctx.folder(), a='1'))

    def fetch(ctx):
        write(ctx.folder(), a='2')
        raise error
    result = run(fetch)
    assert (result.result, result.exit_code, result.download) == ('failed', 2, first.download)
    assert tree(tmp_path / 'x') == {'dats/a': '1'}
    assert run.fetched['result'] == 'failed'
    assert run.fetched['error'] in str(error)
    assert run.fetched['download'] == first.download  # still what dats/ holds
    assert 'error' not in (run(lambda ctx: write(ctx.folder(), a='1')) and run.fetched)


def test_an_empty_fetch_is_a_failure(run, tmp_path):
    write(tmp_path / 'x' / 'dats', a='1')
    result = run(lambda ctx: ctx.failed('sub', DownloadError('gone')))
    assert result.error == 'nothing was downloaded: gone'
    assert tree(tmp_path / 'x') == {'dats/a': '1'}


def test_ctrl_c_leaves_no_temporary_folder(run, tmp_path):
    write(tmp_path / 'x' / 'dats', a='1')

    def fetch(ctx):
        write(ctx.folder(), a='2')
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run(fetch)
    assert tree(tmp_path / 'x') == {'dats/a': '1'}


def test_what_the_fetch_does_not_cover_stays(run, tmp_path):
    write(tmp_path / 'x' / 'dats', mame__old='1', fruit__old='1', nested__a__old='1', nested__b__old='1', top='1')

    def fetch(ctx):
        write(ctx.folder(), mame__new='2', nested__a__new='2')
        ctx.covered('mame', ['MAME', 'Bios'])
        ctx.covered('nested/a')
    result = run(fetch)
    assert result.result == 'ok'
    assert set(tree(tmp_path / 'x' / 'dats')) == {'mame/new', 'fruit/old', 'nested/a/new', 'nested/b/old', 'top'}
    assert run.fetched['coverage']['folders'] == {'mame': ['Bios', 'MAME'], 'nested/a': None}


def test_a_folder_that_failed_stays_as_it_was(site, run, tmp_path):
    write(tmp_path / 'x' / 'dats', main__psx='old', other__gone='old')
    good, bad = site.add('/good', b'new'), site.add('/bad', status=404)

    def fetch(ctx):
        def one(url):
            try:
                ctx.download(url, into='main')
            except DownloadError as exc:
                ctx.failed('main', exc)
        with ThreadPoolExecutor() as pool:
            list(pool.map(one, [good, bad]))
        write(ctx.folder(), other__new='new', first__new='new')
        ctx.failed('main', 'twice')
        ctx.failed('first', 'no old folder')
    result = run(fetch)
    assert (result.result, result.exit_code) == ('partial', 1)
    assert tree(tmp_path / 'x' / 'dats') == {'main/psx': 'old', 'other/new': 'new', 'first/new': 'new'}
    assert run.fetched['coverage']['failed']['main'].endswith('404 Not Found; twice')


def test_extract_takes_everything_or_nothing(run, tmp_path):
    good = tmp_path / 'good.zip'
    good.write_bytes(make_zip(a='A' * 5000, b='B' * 5000))
    data = bytearray(good.read_bytes())
    data[data.index(b'BBBB')] = 0  # the second file is damaged
    (tmp_path / 'bad.zip').write_bytes(data)
    (tmp_path / 'page.zip').write_bytes(b'<html>')
    (tmp_path / 'evil.zip').write_bytes(make_zip(**{'../../evil': 'x'}))

    def fetch(ctx):
        for name in ('bad', 'page', 'evil'):
            with pytest.raises(SeedFetchError):
                ctx.extract(tmp_path / f'{name}.zip')
        with pytest.raises(SeedFetchError, match='no file to extract in nowhere'):
            ctx.extract(tmp_path / 'good.zip', strip='nowhere')
        assert not list(ctx.folder().iterdir())
        ctx.extract(tmp_path / 'good.zip', members=['a'])
    assert run(fetch).result == 'ok'
    assert list(tree(tmp_path / 'x' / 'dats')) == ['a']
    assert not (tmp_path / 'evil').exists()


def test_a_stopped_swap_is_repaired(tmp_path):
    staging = Staging(tmp_path)
    write(staging.old, a='1')
    write(staging.new, a='2')
    staging.recover()
    assert tree(tmp_path) == {'dats/a': '1'}


def test_a_swap_that_fails_puts_the_old_download_back(tmp_path, monkeypatch):
    staging = Staging(tmp_path)
    write(staging.current, a='1')
    staging.begin()
    write(staging.new, a='2')
    replace = type(tmp_path).replace

    def locked(self, target):
        if self == staging.new:
            raise PermissionError(13, 'in use')
        return replace(self, target)
    monkeypatch.setattr(type(tmp_path), 'replace', locked)
    with pytest.raises(SeedFetchError, match='open in another program'):
        staging.commit(Coverage())
    assert tree(staging.current) == {'a': '1'}


def test_old_files_are_copied_where_links_do_not_work(tmp_path, monkeypatch):
    def no_links(*_args):
        raise OSError
    monkeypatch.setattr('datoso.fetch.staging.os.link', no_links)
    staging = Staging(tmp_path)
    write(staging.current, keep__a='1')
    staging.begin()
    write(staging.new, b='2')
    staging.commit(Coverage({'main': None}))
    assert tree(staging.current) == {'keep/a': '1', 'b': '2'}


@pytest.mark.parametrize('name', ['../x', '/x', 'a/../../b', 'C:/x', '..\\x'])
def test_folders_stay_inside(name):
    with pytest.raises(SeedFetchError):
        clean_folder(name)


def test_folder_names():
    assert [clean_folder(name) for name in ('', '.', 'a/', 'a\\b', 'Star: Wars/x')] == ['', '', 'a', 'a/b', 'Star: Wars/x']


def test_a_seed_without_fetch_and_a_seed_with_its_own_folder(run, tmp_path):
    with pytest.raises(SeedFetchError, match='no fetch'):
        run(None)
    run(lambda ctx: write(ctx.folder(), a='1'), folder='t_en')
    assert (tmp_path / 't_en' / 'dats' / 'a').exists()


def test_each_good_fetch_is_backed_up_and_can_be_put_back(run, tmp_path):
    run(lambda ctx: write(ctx.folder(), a__b='1'))
    backups = Backups(tmp_path / 'x' / 'backup', 'x')
    [day] = backups.dates()
    write(tmp_path / 'x' / 'dats', a__b='broken', c='3')
    seed = SeedDefinition('x', 'x', 'X', '1', fetch=None, sources=())
    assert restore_backup(seed, run.store, tmp_path, day).exit_code == 0
    assert tree(tmp_path / 'x') == {'dats/a/b': '1'}
    assert run.store.manifest['runs']['x']['fetched']['restored'] == day.isoformat()
    with pytest.raises(SeedFetchError, match='no backup of 1999-01-01'):
        restore_backup(seed, run.store, tmp_path, day.replace(1999, 1, 1))
    assert tree(tmp_path / 'x') == {'dats/a/b': '1'}


def test_a_failed_backup_does_not_lose_the_download(run, tmp_path):
    (tmp_path / 'x').mkdir()
    (tmp_path / 'x' / 'backup').write_text('not a folder')
    result = run(lambda ctx: write(ctx.folder(), a='1'))
    assert (result.result, result.exit_code) == ('partial', 1)
    assert run.fetched['error'].startswith('backup: ')
    assert tree(tmp_path / 'x' / 'dats') == {'a': '1'}


def test_runs_of_other_seeds_are_kept(tmp_path):
    one, two = Store(tmp_path), Store(tmp_path)
    one.update_run('a', 'fetched', {'n': 1})
    two.update_run('b', 'fetched', {'n': 2})
    one.update_run('a', 'processed', {'n': 3})
    assert Store(tmp_path).load().manifest['runs'] == {'a': {'fetched': {'n': 1}, 'processed': {'n': 3}},
                                                       'b': {'fetched': {'n': 2}}}


def test_a_folder_that_failed_in_part_can_use_its_new_files(run, tmp_path):
    write(tmp_path / 'x' / 'dats', many__a='old', many__b='old')

    def fetch(ctx):
        (ctx.folder('many') / 'a').write_text('new')
        ctx.failed('many', 'b: 404', keep_new=True)
        ctx.failed('many', 'c: 404', keep_new=True)
    result = run(fetch)
    assert (result.result, tree(tmp_path / 'x' / 'dats')) == ('partial', {'many/a': 'new'})
    assert run.fetched['coverage']['failed'] == {'many': 'b: 404; c: 404'}

    def worse(ctx):
        fetch(ctx)
        ctx.failed('many', 'broken')
    write(tmp_path / 'x' / 'dats', many__a='old')
    run(worse)
    assert tree(tmp_path / 'x' / 'dats') == {'many/a': 'old'}


def test_a_permanent_folder_stays(tmp_path):
    from datoso.fetch.context import Context  # noqa: PLC0415
    from datoso.fetch.staging import Staging  # noqa: PLC0415
    staging = Staging(tmp_path / 'x')
    for _ in range(2):
        staging.begin()
        ctx = Context('x', None, staging, None)
        folder = ctx.permanent('exe')
        with (folder / 'runs').open('a') as file:
            file.write('1')
        (ctx.folder() / 'a.dat').write_text('a')
        staging.commit(ctx.coverage)
        staging.finish()
    assert (tmp_path / 'x/exe/runs').read_text() == '11'
    assert sorted(path.name for path in (tmp_path / 'x').iterdir()) == ['dats', 'exe']
    for name in ('', 'dats', 'dats.new', 'dats.old', 'fetch.tmp', 'backup', '../y', 'a/b'):
        with pytest.raises(SeedFetchError):
            ctx.permanent(name)
