"""The plan for one DAT (O6, decision 6), the owner check (2d.3) and the parent graph (O6 iii)."""
import pytest

from datoso.domain.owner import Owners
from datoso.domain.parents import ParentGraph
from datoso.domain.plan import Action, Policy, plan_dat
from datoso.store.records import Record


def rec(seed='redump', name='PSX', *, path='Consoles/Sony', file='PSX.dat', date='2026-12-01', digest='sha1:a',
        placed=True, **settings):
    record = Record(seed, name)
    record.source.hash, record.source.stamp.date = digest, date
    record.target.path, record.target.file = path, file
    if placed:
        record.placement.path, record.placement.file = path, file
    for key, value in settings.items():
        setattr(record.settings, key, value)
    return record


def act(record, new, policy=None, **kwargs):
    plan = plan_dat(record, new, policy or Policy(), **kwargs)
    return plan.action


def test_create_and_unchanged():
    assert act(None, rec()) is Action.CREATE
    assert act(rec(), rec()) is Action.UNCHANGED


def test_update_older_and_policies():
    newer = rec(digest='sha1:b', date='2026-12-02', file='PSX2.dat')
    older = rec(digest='sha1:b', date='2026-11-02', file='PSX0.dat')
    same_day = rec(digest='sha1:b')
    assert plan_dat(rec(), newer, Policy()).reason == 'newer'
    assert act(rec(), same_day) is Action.UPDATE  # a re-release on the same date
    assert act(rec(), older) is Action.SKIP_OLDER  # a nointro rollback, its older file name is not a move
    assert act(rec(), older, Policy(older='replace')) is Action.UPDATE
    assert act(rec(), older, Policy(allow_older=True)) is Action.UPDATE
    unknown = plan_dat(rec(), rec(digest='sha1:b', date='-insert date-'), Policy())
    assert (unknown.action, unknown.warning) == (Action.UPDATE, 'can not tell which DAT is newer: replaced')


def test_migrated_records_without_a_hash_use_the_stamp():
    assert act(rec(digest=None), rec()) is Action.UNCHANGED
    assert act(rec(digest=None), rec(date='2026-12-05')) is Action.UPDATE


def test_the_other_kind_replaces_without_a_warning():
    plan = plan_dat(rec(), rec(digest='sha1:b', date='#3452'), Policy())
    assert (plan.action, plan.reason, plan.warning) == (Action.UPDATE, 'the other kind (dated or release number)', None)


def test_move_reprocess_and_both():
    moved = rec(path='Other/Sony')
    assert act(rec(), moved) is Action.MOVE
    assert act(rec(), rec(), rebuild='parent changed') is Action.REPROCESS
    assert act(rec(), rec(), Policy(overwrite=True)) is Action.REPROCESS
    marked = rec()
    marked.state.reprocess = True
    assert act(marked, moved) is Action.REPROCESS  # Move + Reprocess: built again at the new target
    older_and_moved = rec(path='Other/Sony', digest='sha1:b', date='2026-11-02')
    assert act(rec(), older_and_moved) is Action.MOVE  # the placed DAT still follows the sheet


def test_a_record_with_no_file_is_placed_even_if_older_unless_disabled():
    older = rec(digest='sha1:b', date='2026-11-02')
    assert plan_dat(rec(placed=False), older, Policy()).reason == 'not placed yet'
    assert act(rec(placed=False, status='disabled'), older) is Action.SKIP


@pytest.mark.parametrize(('settings', 'placed', 'action'), [
    ({'status': 'disabled'}, True, Action.DISABLE),
    ({'status': 'disabled'}, False, Action.SKIP),
    ({'status': 'owned_by', 'owner': 'nointro:PSX'}, True, Action.SKIP),
    ({'status': 'replaced_by', 'replaced_by': 'redump:New'}, True, Action.SKIP),
    ({'status': 'vanished'}, True, Action.UNCHANGED),  # it came back
])
def test_statuses(settings, placed, action):
    assert act(rec(placed=placed, **settings), rec(), conflict='x:y' if action is Action.SKIP else None) is action


def test_owner_conflicts():
    owners = Owners([rec('nointro'), rec('tdc', 'Off', path='Off', status='disabled')])
    assert owners.conflict(rec('redump')) == 'nointro:PSX'  # same folder and DAT name
    assert owners.conflict(rec('redump', 'Other')) == 'nointro:PSX'  # same final file
    assert owners.conflict(rec('redump', 'Other', file='o.dat')) is None
    assert owners.conflict(rec('nointro')) is None  # itself
    assert owners.conflict(rec('redump', 'Off', path='Off')) is None  # a disabled record owns nothing
    assert owners.conflict(Record('x', 'no target')) is None
    assert act(None, rec(), conflict='nointro:PSX') is Action.CONFLICT
    owners.remove(rec('nointro'))
    assert owners.conflict(rec('redump')) is None


def test_parent_graph():
    graph = ParentGraph({'c': ['b'], 'b': ['a'], 'x': ['y'], 'y': ['x'], 'z': ['y']})
    assert graph.order(['c', 'x', 'b', 'a', 'other']) == ['a', 'b', 'c', 'x', 'other']
    assert graph.order(['c', 'a']) == ['a', 'c']  # b is not in the run, the order still holds
    assert graph.children(['a']) == {'b', 'c'}
    assert graph.children(['c']) == set()
    assert graph.cycles == {'x', 'y'}  # z only hangs from a cycle
    assert ParentGraph({'s': ['s']}).cycles == {'s'}
