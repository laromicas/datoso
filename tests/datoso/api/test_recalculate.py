"""``Datoso.recalculate``: the DATs move with the systems sheet and the settings; the download is not needed."""
import json
import shutil

import pytest

from datoso.api import MoveQuestion, SeedLoadError, events
from datoso.pipeline.planner import Workspace
from tests.datoso.pipeline.conftest import dat_text


def change(app, name, **settings):
    """Change the settings of a record by hand."""
    record = app.store.get('x', name)
    for key, value in settings.items():
        setattr(record.settings, key, value)
    app.store.save(record)


def test_it_asks_then_moves(work, placed):
    """No download is needed; a second time there is nothing to do."""
    shutil.rmtree(work.downloads)
    change(placed, 'Top', path='New/Place')
    assert placed.pending_moves() == 1
    asked = []
    reports = placed.recalculate(['x'], ask=lambda question: asked.append(question) or False)
    assert (asked, reports[0].planned_only) == (
        [MoveQuestion((('x:Top', 'Top/top.dat', 'New/Place/top.dat'),))], True)
    assert 'Top/top.dat' in work.tree()
    plans = []
    placed.on(events.PlanReady, plans.append)
    assert placed.recalculate(['x'])[0].planned_only  # nobody can answer
    assert (plans[0].only_plan, len(plans[0].plan)) == (True, 1)
    assert [str(one.action) for one in placed.recalculate(['x'], ask=lambda _question: True)[0].results] == ['Move']
    assert 'New/Place/top.dat' in work.tree()
    assert placed.store.get('x', 'Top').placement.path == 'New/Place'
    assert (placed.pending_moves(), placed.recalculate(['x'], apply=True)[0].results) == (0, [])


def test_two_dats_change_their_places(work, placed):
    """One that must wait for the place of another moves after it."""
    change(placed, 'Child', path='Parent', file='parent.dat')
    change(placed, 'Parent', path='Far')
    report = placed.recalculate(['x'], apply=True)[0]
    assert report.exit_code == 0
    assert sorted(work.tree()) == ['Far/parent.dat', 'Parent/parent.dat', 'Top/top.dat']


def test_a_place_that_is_taken_is_an_error(work, placed):
    """The DAT stays."""
    change(placed, 'Child', path='Parent', file='parent.dat')
    report = placed.recalculate(['x'], apply=True)[0]
    assert (report.exit_code, len(report.results)) == (1, 1)
    assert 'still belongs to x:Parent' in report.results[0].reason
    assert 'Child/child.dat' in work.tree()


def test_a_new_sheet_moves_a_dat(work, make, tmp_path):
    """The names of the seed are in the record; a mark for the next run stays."""
    work.dats(a=dat_text('A', 'a'))
    make().run('x', process=True)
    app = make()
    record = app.store.get('x', 'A')
    record.state.reprocess, record.state.missing_runs = True, 2
    app.store.save(record)
    (tmp_path / 'store' / 'systems-v2.json').write_text(json.dumps(
        [{'company': None, 'system': 'A', 'override': {'x': {'system': 'B'}}}]))
    app = make()
    before = app.store.get('x', 'A')
    before.naming.system = 'Z'  # as if the sheet had another name for it
    app.store.save(before)
    app.recalculate(['x'], apply=True)
    after = app.store.get('x', 'A')
    assert (list(work.tree()), after.state.reprocess, after.state.missing_runs) == (['Z/a.dat'], True, 2)


def test_what_is_not_moved(work, placed):
    """A DAT of no known source, one that is off, and one with no file."""
    for name in ('Child', 'Parent', 'Top'):
        change(placed, name, path='Else')
    change(placed, 'Child', status='disabled')
    (work.root / 'Parent' / 'parent.dat').unlink()
    record = placed.store.get('x', 'Top')
    record.source.file = None  # its seed has only one source: it is known
    placed.store.save(record)
    assert [one.key for one in placed.recalculate(['x'], apply=False)[0].results] == ['x:Top']
    assert placed.recalculate(['gone'], apply=True) == []


def test_a_seed_that_is_broken_is_a_warning(placed, make):
    """The others are recalculated."""
    app = make(seeds={'bad': lambda: (_ for _ in ()).throw(ImportError('gone'))})
    warned = []
    app.on(events.Warned, warned.append)
    assert app.pending_moves() == 0
    assert len(app.recalculate(['bad', 'x'], apply=True)) == 1
    assert 'bad' in warned[0].text
    with pytest.raises(SeedLoadError):
        app.seeds.load('bad')
    assert isinstance(placed.work, Workspace)


def test_there_are_no_records(make):
    """Nothing is made for a store that does not exist."""
    assert make().pending_moves() == 0
