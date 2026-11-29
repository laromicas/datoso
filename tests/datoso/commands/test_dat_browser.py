"""The interactive dat browser: filtering, and the edit form that saves fields (database writes faked)."""
import asyncio

import pytest
from datoso.commands import dat_browser
from datoso.commands.dat_browser import (
    EDITABLE_FIELDS,
    DatBrowser,
    EditScreen,
    PickScreen,
    matches,
)
from datoso.commands.helpers.dat import check_parent
from textual.widgets import DataTable, Input, Select, Switch
from tinydb.table import Document

STATUS, AUTOMERGE, PARENT, STATIC_PATH = EDITABLE_FIELDS


def dats():
    return [
        Document({'seed': 'nointro', 'name': 'Nintendo - NES', 'system': 'NES'}, doc_id=1),
        Document({'seed': 'nointro', 'name': 'Sega - Mega Drive', 'status': 'disabled'}, doc_id=2),
        Document({'seed': 'eggman', 'name': 'TeknoParrot Collection', 'automerge': True}, doc_id=3),
    ]


@pytest.fixture
def saved(monkeypatch):
    """Record database writes instead of making them."""
    writes = []

    class FakeDat:
        def __init__(self, seed, name):
            self.key = f'{seed}:{name}'

        def update(self, fields, doc_ids):
            writes.append((self.key, fields, doc_ids))

        def flush(self):
            pass

    monkeypatch.setattr(dat_browser, 'Dat', FakeDat)
    return writes


def run(app, steps, inspect=lambda app: None, size=(80, 24)):
    """Run ``steps`` (keys to press, or callables given the app) headless; return ``inspect(app)``."""
    async def main():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            for step in steps:
                if callable(step):
                    step(app)
                else:
                    await pilot.press(step)
                await pilot.pause()
            return inspect(app)
    return asyncio.run(main())


def rows(app):
    return app.query_one(DataTable).row_count


@pytest.mark.parametrize(('text', 'expected'), [
    ('', [1, 2, 3]), ('sega', [2]), ('NOINTRO:', [1, 2]), ('seed=eggman', [3]),
    ('status=disabled', [2]), ('seed!=nointro;name~=parrot', [3]), ('bad=filter=x;', []),
])
def test_matches(text, expected):
    assert [dat.doc_id for dat in dats() if matches(dat, text)] == expected


def test_missing_values_read_as_the_default():
    nes, mega, parrot = dats()
    assert (STATUS.current(nes), STATUS.current(mega)) == ('enabled', 'disabled')
    assert (AUTOMERGE.current(nes), AUTOMERGE.current(parrot)) == (False, True)
    assert (str(STATUS.show(mega)), str(AUTOMERGE.show(parrot)), str(AUTOMERGE.show(nes))) == ('disabled', '✓', '')


def test_initial_filter_and_typing_filter_the_rows(saved):
    assert run(DatBrowser(dats(), initial_filter='nointro'), [], rows) == 2
    assert run(DatBrowser(dats()), ['slash', *'parrot'], lambda app: (rows(app), app.sub_title)) == (1, '1 of 3')
    assert saved == []


def test_the_list_itself_changes_nothing(saved):
    run(DatBrowser(dats()), ['s', 'm', 'space'])
    assert saved == []


def title(app):
    return type(app.screen).__name__, str(app.screen.query_one('#title').content) \
        if isinstance(app.screen, EditScreen) else None


@pytest.mark.parametrize('key', ['e', 'enter'])
def test_edit_opens_the_field_list_with_the_current_values(saved, key):
    def shown(app):
        table = app.screen.query_one('#fields')
        return type(app.screen), [str(table.get_cell(name, 'value')) for name in ('status', 'automerge', 'parent')]
    assert run(DatBrowser(dats()), ['down', key], shown) == (EditScreen, ['◀ disabled ▶', '◀ no ▶', '—'])


def test_arrows_space_and_enter_change_values_in_place(saved):
    run(DatBrowser(dats()), ['e', 'right', 'down', 'space', 'ctrl+s'])
    assert saved == [('nointro:Nintendo - NES', {'status': 'disabled', 'automerge': True}, [1])]
    run(DatBrowser(dats()), ['e', 'left', 'left', 'enter', 'ctrl+s'])  # three steps from enabled: disabled
    assert saved[-1] == ('nointro:Nintendo - NES', {'status': 'disabled'}, [1])


def test_changed_fields_are_marked(saved):
    def mark(app):
        return str(app.screen.query_one('#fields').get_cell('status', 'mark'))
    assert run(DatBrowser(dats()), ['e'], mark) == ' '
    assert run(DatBrowser(dats()), ['e', 'right'], mark) == '●'
    assert run(DatBrowser(dats()), ['e', 'right', 'right'], mark) == ' '  # back to the stored value


def test_delete_clears_back_to_the_default(saved):
    run(DatBrowser(dats()), ['slash', *'parrot', 'enter', 'e', 'down', 'delete', 'ctrl+s'])
    assert saved == [('eggman:TeknoParrot Collection', {'automerge': False}, [3])]


def test_cancel_and_unchanged_saves_write_nothing(saved):
    run(DatBrowser(dats()), ['e', 'ctrl+s'])  # nothing changed
    run(DatBrowser(dats()), ['down', 'e', 'right', 'right', 'ctrl+s'])  # changed and back
    assert saved == []


def test_esc_asks_again_before_discarding(saved):
    assert run(DatBrowser(dats()), ['e', 'escape'], lambda app: type(app.screen)) is not EditScreen  # nothing changed
    assert run(DatBrowser(dats()), ['e', 'right', 'escape'], lambda app: type(app.screen)) is EditScreen
    assert run(DatBrowser(dats()), ['e', 'right', 'escape', 'escape'], lambda app: type(app.screen)) is not EditScreen
    assert saved == []


def test_static_path_is_typed_inline_and_kept_out_of_the_list(saved):
    columns = run(DatBrowser(dats()), ['e', 'down', 'down', 'down', 'enter', *' Consoles/Custom ', 'enter', 'ctrl+s'],
                  lambda app: [str(column.label) for column in app.query_one(DataTable).columns.values()])
    assert columns == ['seed', 'name', 'Status', 'Automerge', 'Parents']
    assert saved == [('nointro:Nintendo - NES', {'static_path': 'Consoles/Custom'}, [1])]
    one = [Document({'seed': 'x', 'name': 'y', 'static_path': 'a/b'}, doc_id=9)]
    run(DatBrowser(one), ['e', 'down', 'down', 'down', 'delete', 'ctrl+s'])
    assert saved[-1] == ('x:y', {'static_path': None}, [9])  # cleared
    run(DatBrowser(one), ['e', 'down', 'down', 'down', 'e', *'zz', 'escape', 'ctrl+s'])  # Esc reverts the typing
    assert len(saved) == 2


def test_check_parent(tmp_path):
    everything = {str(dat.doc_id): dat for dat in dats()}
    nes = everything['1']
    (tmp_path / 'parent.dat').write_text('')
    (tmp_path / 'notes.txt').write_text('')
    assert check_parent(None, nes, everything) is None
    assert check_parent('nointro:Sega - Mega Drive', nes, everything) is None
    assert check_parent(str(tmp_path / 'parent.dat'), nes, everything) is None
    assert check_parent(str(tmp_path), nes, everything) is None  # a DAT folder
    assert 'own parent' in check_parent('nointro:Nintendo - NES', nes, everything)
    assert 'no DAT redump:psx' in check_parent('redump:psx', nes, everything)
    assert 'not a .dat/.xml file' in check_parent(str(tmp_path / 'notes.txt'), nes, everything)


def test_parent_typed_with_e_and_an_invalid_one_keeps_the_form_open(saved):
    run(DatBrowser(dats()), ['e', 'down', 'down', 'e', *'eggman:TeknoParrot Collection', 'enter', 'ctrl+s'])
    assert saved == [('nointro:Nintendo - NES', {'parent': ['eggman:TeknoParrot Collection']}, [1])]
    screen = run(DatBrowser(dats()), ['e', 'down', 'down', 'e', *'redump:psx', 'ctrl+s'], lambda app: type(app.screen))
    assert screen is EditScreen
    assert len(saved) == 1


def test_enter_on_parent_picks_from_the_other_dats(saved):
    def listed(app):
        return type(app.screen), app.screen.query_one(DataTable).row_count
    assert run(DatBrowser(dats()), ['e', 'down', 'down', 'enter'], listed) == (PickScreen, 2)  # not the edited DAT
    steps = ['e', 'down', 'down', 'enter', *'parrot', 'enter']
    value = run(DatBrowser(dats()), steps, lambda app: str(app.screen.query_one('#fields').get_cell('parent', 'value')))
    assert value == 'eggman:TeknoParrot Collection'
    run(DatBrowser(dats()), [*steps, 'ctrl+s'])
    assert saved == [('nointro:Nintendo - NES', {'parent': ['eggman:TeknoParrot Collection']}, [1])]
    assert run(DatBrowser(dats()), ['e', 'down', 'down', 'enter', 'escape'],
               lambda app: str(app.screen.query_one('#fields').get_cell('parent', 'value'))) == '—'


def test_pick_keeps_typing_in_the_filter_while_arrows_move_the_highlight(saved):
    def state(app):
        table = app.screen.query_one(DataTable)
        return type(app.focused).__name__, app.screen.query_one(Input).value, table.cursor_row
    open_picker = ['e', 'down', 'down', 'enter']
    assert run(DatBrowser(dats()), [*open_picker, 'down'], state) == ('PickFilter', '', 1)
    assert run(DatBrowser(dats()), [*open_picker, 'down', 'up', *'eg'], state) == ('PickFilter', 'eg', 0)
    value = run(DatBrowser(dats()), [*open_picker, 'down', 'enter'],
                lambda app: str(app.screen.query_one('#fields').get_cell('parent', 'value')))
    assert value == 'eggman:TeknoParrot Collection'  # the second of the two other DATs, picked with one Enter


def test_save_and_next_walks_the_filtered_list(saved):
    assert run(DatBrowser(dats()), ['e', 'right', 'ctrl+down'], title) == ('EditScreen', 'nointro:Sega - Mega Drive')
    assert saved == [('nointro:Nintendo - NES', {'status': 'disabled'}, [1])]
    assert run(DatBrowser(dats()), ['down', 'e', 'pageup'], title) == ('EditScreen', 'nointro:Nintendo - NES')
    assert run(DatBrowser(dats(), initial_filter='sega'), ['e', 'ctrl+down'], title)[0] == 'Screen'  # last one
    assert len(saved) == 1  # walking without changes saves nothing


def test_list_keys_are_off_in_the_form(saved):
    assert run(DatBrowser(dats()), ['e', 'q', 'slash'], lambda app: (app.is_running, type(app.screen))) == \
        (True, EditScreen)


def test_typing_in_the_filter_does_not_trigger_keys(saved):
    assert run(DatBrowser(dats()), ['slash', 'e', 'q'], lambda app: app.query_one(Input).value) == 'eq'
    assert saved == []


def test_pick_arrows_move_the_highlight_in_a_long_list(saved):
    many = [Document({'seed': 's', 'name': f'Dat {number:03}'}, doc_id=number) for number in range(1, 201)]

    def state(app):
        table = app.screen.query_one(DataTable)
        return type(app.focused).__name__, table.cursor_row, table.scroll_y > 0
    open_picker = ['e', 'down', 'down', 'enter']
    assert run(DatBrowser(many), [*open_picker, *['down'] * 30, 'up'], state, size=(100, 30)) == ('PickFilter', 29, True)
    value = run(DatBrowser(many), [*open_picker, *['down'] * 30, 'enter'],
                lambda app: str(app.screen.query_one('#fields').get_cell('parent', 'value')), size=(100, 30))
    assert value == 's:Dat 032'  # row 30 of the list without the edited 'Dat 001'


def test_save_and_cancel_share_the_last_row(saved):
    def last_row(app):
        return str(app.screen.query_one('#fields').get_cell('actions', 'value')).split()
    assert run(DatBrowser(dats()), ['e'], last_row) == ['Save', 'Cancel']
    run(DatBrowser(dats()), ['e', 'right', *['down'] * 4, 'enter'])  # ↓ past the 4 fields; Save is chosen first
    assert saved == [('nointro:Nintendo - NES', {'status': 'disabled'}, [1])]
    screen = run(DatBrowser(dats()), ['e', 'right', *['down'] * 4, 'right', 'enter'], lambda app: type(app.screen))
    assert screen is not EditScreen  # → chose Cancel, which discards without asking
    run(DatBrowser(dats()), ['e', 'right', *['down'] * 4, 'left', 'left', 'enter'])  # ← twice: Save again
    assert saved[-1] == ('nointro:Nintendo - NES', {'status': 'disabled'}, [1])
    assert len(saved) == 2
    run(DatBrowser(dats()), ['e', *['down'] * 4, 'delete', 'e'])  # field keys do nothing there
    assert len(saved) == 2


def test_esc_quits_the_list_but_first_leaves_the_filter(saved):
    assert run(DatBrowser(dats()), ['escape'], lambda app: app.is_running) is False
    assert run(DatBrowser(dats()), ['slash', *'sega', 'escape'],
               lambda app: (app.is_running, type(app.focused).__name__, rows(app))) == (True, 'DataTable', 1)
    assert run(DatBrowser(dats()), ['slash', 'escape', 'escape'], lambda app: app.is_running) is False
    state = run(DatBrowser(dats()), ['e', 'escape'], lambda app: (app.is_running, type(app.screen) is EditScreen))
    assert state == (True, False)  # in the form, Esc closes the form, not the app


def test_select_highlights_and_details_opens_the_form(saved):
    selected = run(DatBrowser(dats(), 'nointro', select='nointro:Sega - Mega Drive'),
                   [], lambda app: app.selected()['name'])
    assert selected == 'Sega - Mega Drive'
    assert run(DatBrowser(dats(), 'nointro:Sega - Mega Drive', select='nointro:Sega - Mega Drive', open_form=True),
               [], title) == ('EditScreen', 'nointro:Sega - Mega Drive')
    assert run(DatBrowser(dats(), 'parrot', open_form=True), [], title) == ('EditScreen', 'eggman:TeknoParrot Collection')
    assert run(DatBrowser(dats(), 'nointro', open_form=True), [], title)[0] != 'EditScreen'  # two match: the list


def test_saving_goes_through_the_real_dat_model(monkeypatch):
    """Not faked: a fresh Dat record must connect itself before update/flush (it used to crash)."""
    from datoso.database.models.dat import Dat
    from tinydb import TinyDB
    from tinydb.storages import MemoryStorage
    db = TinyDB(storage=MemoryStorage)
    db.storage.flush = lambda: None
    table = db.table('dats')

    def db_init(self):
        self._DB, self._table = db, table
    monkeypatch.setattr(Dat, 'db_init', db_init)
    for dat in dats():
        table.insert(dict(dat))
    run(DatBrowser(table.all(), 'Linux'), [])  # nothing matches: no crash either
    run(DatBrowser(table.all(), 'nointro:Nintendo'), ['e', 'down', 'down', 'enter', *'parrot', 'enter', 'ctrl+s'])
    assert table.get(doc_id=1)['parent'] == ['eggman:TeknoParrot Collection']


def parents_value(app):
    return str(app.screen.query_one('#fields').get_cell('parent', 'value'))


def test_picker_checks_several_parents(saved):
    steps = ['e', 'down', 'down', 'enter', 'space', 'down', 'space', 'enter', 'ctrl+s']
    run(DatBrowser(dats()), steps)
    assert saved == [('nointro:Nintendo - NES',
                      {'parent': ['nointro:Sega - Mega Drive', 'eggman:TeknoParrot Collection']}, [1])]


def test_current_parents_start_checked_and_unchecking_removes_one(saved):
    two = [Document({'seed': 'x', 'name': 'child', 'parent': ['nointro:Nintendo - NES', 'eggman:TeknoParrot Collection']},
                    doc_id=9), *dats()]

    def checks(app):
        table = app.screen.query_one(DataTable)
        return sorted(str(row.key.value) for row in table.ordered_rows if str(table.get_cell(row.key, 'mark')) == '✓')
    assert run(DatBrowser(two), ['e', 'down', 'down', 'enter'], checks) == ['1', '3']
    run(DatBrowser(two), ['e', 'down', 'down', 'enter', 'space', 'enter', 'ctrl+s'])  # uncheck NES (first row)
    assert saved[-1] == ('x:child', {'parent': ['eggman:TeknoParrot Collection']}, [9])


def test_typing_several_parents_and_clearing(saved):
    run(DatBrowser(dats()), ['e', 'down', 'down', 'e', *'nointro:Sega - Mega Drive; eggman:TeknoParrot Collection',
                             'enter', 'ctrl+s'])
    assert saved[-1][1] == {'parent': ['nointro:Sega - Mega Drive', 'eggman:TeknoParrot Collection']}
    one = [Document({'seed': 'x', 'name': 'y', 'parent': ['nointro:Nintendo - NES']}, doc_id=9), *dats()]
    run(DatBrowser(one), ['e', 'down', 'down', 'delete', 'ctrl+s'])
    assert saved[-1] == ('x:y', {'parent': []}, [9])


def test_an_old_string_parent_shows_as_one(saved):
    old = [Document({'seed': 'x', 'name': 'y', 'parent': 'nointro:Nintendo - NES'}, doc_id=9), *dats()]
    assert run(DatBrowser(old), ['e'], parents_value) == 'nointro:Nintendo - NES'
    run(DatBrowser(old), ['e', 'down', 'down', 'enter', 'down', 'space', 'enter', 'ctrl+s'])  # add Mega Drive
    assert saved[-1][1] == {'parent': ['nointro:Nintendo - NES', 'nointro:Sega - Mega Drive']}
