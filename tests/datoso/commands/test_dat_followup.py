"""The follow-up of a save in the dat browser: restore the original, dedupe now, or warn and mark for reprocessing."""
import asyncio

import pytest
from datoso.commands import dat_browser
from datoso.commands.dat_browser import DatBrowser, OptionsScreen, follow_up
from datoso.configuration import config
from datoso.database.models.dat import Dat
from datoso.repositories.dedupe import Dedupe
from tinydb import TinyDB
from tinydb.storages import MemoryStorage

ORIGINAL = ('<?xml version="1.0"?>\n<datafile>\n<header><name>Test</name><description>Test</description></header>\n'
            '<game name="A"><rom name="a" size="4" crc="00000000" sha1="{a}"/><rom name="s" size="4" crc="00000000" '
            'sha1="{c}"/></game>\n<game name="B"><rom name="s" size="4" crc="00000000" sha1="{c}"/></game>\n'
            '</datafile>\n').format(a='a' * 40, c='c' * 40)


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The downloaded original and its DatRoot copy (not deduped yet)."""
    downloads = tmp_path / 'downloads'
    monkeypatch.setitem(config['PATHS'], 'DownloadPath', str(downloads))
    download = downloads / 'myseed' / 'dats' / 'Test.xml'
    download.parent.mkdir(parents=True)
    download.write_text(ORIGINAL, encoding='utf-8')
    placed = tmp_path / 'DatRoot' / 'Test.xml'
    placed.parent.mkdir()
    placed.write_text(ORIGINAL, encoding='utf-8')
    return {'seed': 'myseed', 'name': 'Test', 'file': str(download), 'new_file': str(placed)}


def automerge(path):
    merged = Dedupe(str(path))
    assert merged.dedupe() == 1
    merged.save()


def test_turning_automerge_off_offers_the_restore(files):
    automerge(files['new_file'])
    follow = follow_up({**files, 'automerge': True}, {'automerge': False})
    assert follow.options == {'restore': ('Restore the original now', True)}
    assert 'the original was found' in follow.messages[0]


def test_original_gone_warns_and_offers_reprocessing(files):
    automerge(files['new_file'])
    with open(files['file'], 'a', encoding='utf-8') as file:
        file.write('<!-- newer -->\n')
    follow = follow_up({**files, 'automerge': True}, {'automerge': False})
    assert follow.options == {'reprocess': ('Copy it again on the next --process', True)}
    assert 'was not found' in follow.messages[0] and 'datoso myseed --fetch --process' in follow.messages[0]


def test_no_marker_warns_it_cannot_be_checked(files):
    follow = follow_up({**files, 'parent': 'x:y'}, {'parent': None})
    assert 'no datoso marker' in follow.messages[0]
    assert set(follow.options) == {'reprocess'}


def test_turning_on_offers_dedupe_now_and_unprocessed_dats_need_nothing(files):
    assert set(follow_up(files, {'automerge': True}).options) == {'dedupe'}
    assert follow_up({**files, 'new_file': None}, {'automerge': True}).options == {}
    assert follow_up(files, {'status': 'disabled'}).options == {}


def test_changing_the_parent_restores_then_dedupes(files):
    automerge(files['new_file'])
    follow = follow_up({**files, 'automerge': True}, {'automerge': False, 'parent': 'x:y'})
    assert set(follow.options) == {'restore', 'dedupe'}
    assert follow.options['dedupe'][0] == 'Dedupe now (after restoring)'


@pytest.fixture
def database(monkeypatch):
    """An in-memory dats table for the real Dat model."""
    db = TinyDB(storage=MemoryStorage)
    db.storage.flush = lambda: None
    table = db.table('dats')

    def db_init(self):
        self._DB, self._table = db, table
    monkeypatch.setattr(Dat, 'db_init', db_init)
    return table


def run(app, keys, inspect=lambda app: None):
    async def main():
        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.pause()
            for key in keys:
                await pilot.press(key)
                await pilot.pause()
            for job in list(app.jobs.values()):  # restores/dedupes run in background threads
                await asyncio.to_thread(job.join, 60)
            await pilot.pause()
            await pilot.pause()
            return inspect(app)
    return asyncio.run(main())


def test_the_form_restores_the_original(files, database):
    from pathlib import Path
    automerge(files['new_file'])
    database.insert({**files, 'automerge': True})
    screen = run(DatBrowser(database.all()), ['e', 'down', 'left', 'ctrl+s'], lambda app: type(app.screen))
    assert screen is OptionsScreen  # the follow-up is asked before anything is saved
    assert database.get(doc_id=1)['automerge'] is True
    run(DatBrowser(database.all()), ['e', 'down', 'left', 'ctrl+s', 'ctrl+s'])
    assert database.get(doc_id=1)['automerge'] is False
    assert Path(files['new_file']).read_text(encoding='utf-8') == ORIGINAL  # restored


def test_back_returns_to_the_form_and_reprocess_is_saved(files, database):
    automerge(files['new_file'])
    with open(files['file'], 'a', encoding='utf-8') as file:
        file.write('<!-- newer -->\n')
    database.insert({**files, 'automerge': True})
    screen = run(DatBrowser(database.all()), ['e', 'down', 'left', 'ctrl+s', 'escape'], lambda app: type(app.screen))
    assert screen is dat_browser.EditScreen
    run(DatBrowser(database.all()), ['e', 'down', 'left', 'ctrl+s', 'ctrl+s'])
    assert database.get(doc_id=1)['automerge'] is False
    assert database.get(doc_id=1)['reprocess'] is True


def test_dedupe_now_from_the_form(files, database):
    from pathlib import Path
    database.insert(files)
    run(DatBrowser(database.all()), ['e', 'down', 'right', 'ctrl+s', 'ctrl+s'])
    assert database.get(doc_id=1)['automerge'] is True
    assert '<automerged>yes</automerged>' in Path(files['new_file']).read_text(encoding='utf-8')


def test_enter_on_save_in_the_follow_up(files, database):
    from pathlib import Path
    automerge(files['new_file'])
    database.insert({**files, 'automerge': True})
    run(DatBrowser(database.all()), ['e', 'down', 'left', 'ctrl+s', 'down', 'enter'])  # ↓ to Save / Back, Enter
    assert database.get(doc_id=1)['automerge'] is False
    assert Path(files['new_file']).read_text(encoding='utf-8') == ORIGINAL


def test_enter_on_the_form_save_row_then_on_the_follow_up_save_row(files, database):
    """Both Saves by Enter: the follow-up's result must not hand Textual the form's dismiss() (it crashed)."""
    from pathlib import Path
    automerge(files['new_file'])
    database.insert({**files, 'automerge': True})
    run(DatBrowser(database.all()), ['e', 'down', 'left', *['down'] * 3, 'enter', 'down', 'enter'])
    assert database.get(doc_id=1)['automerge'] is False
    assert Path(files['new_file']).read_text(encoding='utf-8') == ORIGINAL


def test_removing_one_of_two_parents_restores_then_dedupes(files):
    automerge(files['new_file'])  # stands for any dedupe: the copy carries a marker
    follow = follow_up({**files, 'parent': ['a:1', 'b:2']}, {'parent': ['b:2']})
    assert set(follow.options) == {'restore', 'dedupe'}
    assert set(follow_up({**files, 'parent': 'a:1'}, {'parent': ['a:1', 'b:2']}).options) == {'dedupe'}  # added
    assert follow_up({**files, 'parent': 'a:1'}, {'parent': ['a:1']}).options == {}  # a pre-2.0 string, unchanged


def test_a_running_job_shows_marks_reprocess_and_quitting_warns_first(files, database, monkeypatch):
    import threading
    release = threading.Event()

    def slow(self, dat, follow, choices):  # stands for a long dedupe
        release.wait(30)
        self.call_from_thread(self.job_done, dat, 'done', ok=True, keep_mark=False)
    monkeypatch.setattr(DatBrowser, 'follow_through', slow)
    database.insert(files)

    async def main():
        app = DatBrowser(database.all())
        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.pause()
            for key in ['e', 'down', 'right', 'ctrl+s', 'ctrl+s']:  # automerge on, Dedupe now
                await pilot.press(key)
                await pilot.pause()
            running = ('⏳ working: myseed:Test' in app.sub_title, database.get(doc_id=1).get('reprocess'))
            await pilot.press('q')
            await pilot.pause()
            after_first_q = app.is_running
            release.set()
            await asyncio.to_thread(next(iter(app.jobs.values())).join, 10)
            await pilot.pause()
            await pilot.pause()
            return running, after_first_q, '⏳' in app.sub_title, database.get(doc_id=1).get('reprocess')
    assert asyncio.run(main()) == ((True, True), True, False, False)


def test_quitting_twice_does_not_wait_for_the_job(files, database, monkeypatch):
    import threading
    import time
    monkeypatch.setattr(DatBrowser, 'follow_through', lambda self, *args: threading.Event().wait(30))
    database.insert(files)

    async def main():
        app = DatBrowser(database.all())
        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.pause()
            for key in ['e', 'down', 'right', 'ctrl+s', 'ctrl+s', 'q', 'q']:
                await pilot.press(key)
                await pilot.pause()
            return app.is_running, all(job.daemon for job in app.jobs.values())
    started = time.monotonic()
    assert asyncio.run(main()) == (False, True)
    assert time.monotonic() - started < 10  # it quit without waiting 30 s for the job
    assert database.get(doc_id=1)['reprocess'] is True  # the next --process redoes the work
