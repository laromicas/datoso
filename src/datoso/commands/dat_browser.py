"""Interactive ``datoso dat``: browse the DATs in the database, and edit a DAT's fields in a form."""
import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from rich.markup import escape
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Header, Input, Static
from tinydb.table import Document

from datoso.commands.helpers.dat import check_parents, dat_key, matches_find, parse_find
from datoso.configuration.logger import stream_handler
from datoso.database.models.dat import Dat, parents_of
from datoso.repositories import restore
from datoso.repositories.dedupe import Dedupe

DETAIL_FIELDS = ('seed', 'name', 'full_name', 'system_type', 'company', 'system', 'modifier', 'date', 'version',
                 'path', 'static_path', 'file', 'new_file', 'parent', 'status', 'automerge')


@dataclass(frozen=True)
class EditableField:
    """A DAT field the edit form can change.

    ``kind`` picks how it is edited: ``choice`` (one of ``choices``) and ``bool`` change in place with ←/→,
    ``text`` is typed (empty clears it) and ``dats`` is a list of DATs, checked in the DAT list (or typed, separated by
    ``;``). A missing value is shown as ``default``. ``hint`` explains what a new value does (shown after saving).
    ``check(value, dat, dats)`` returns an error, or ``None``.
    """

    name: str
    label: str
    kind: str
    choices: tuple = ()
    default: Any = None
    hint: dict = field(default_factory=dict)
    check: Callable[[Any, dict, dict], str | None] | None = None
    in_list: bool = True  # also a column of the DAT list

    def current(self, dat: dict) -> Any:  # noqa: ANN401
        """Return the field's value, a missing one read as the default (a list for ``dats``, even if stored pre-2.0)."""
        value = dat.get(self.name)
        if self.kind == 'dats':
            return parents_of(value)
        return self.default if value is None else value

    def hint_for(self, value: Any) -> str | None:  # noqa: ANN401
        """Return the hint for a new value (lists are looked up as tuples)."""
        return self.hint.get(tuple(value) if isinstance(value, list) else value)

    def as_text(self, value: Any) -> str:  # noqa: ANN401
        """Return the value as typed in the editor."""
        return '; '.join(value) if self.kind == 'dats' else (value or '')

    def from_text(self, text: str) -> Any:  # noqa: ANN401
        """Return the value typed in the editor (``dats``: separated by ``;``; empty clears it)."""
        if self.kind == 'dats':
            return [item.strip() for item in text.split(';') if item.strip()]
        return text.strip() or None

    def show(self, dat: dict) -> Text:
        """Return the table cell."""
        value = self.current(dat)
        if self.kind == 'bool':
            return Text('✓' if value else '', style='green')
        if self.kind == 'choice':
            return Text(str(value), style='green' if value == self.default else 'red')
        if self.kind == 'dats':
            return Text((value[0] + (f' +{len(value) - 1}' if len(value) > 1 else '')) if value else '')
        return Text('' if value is None else str(value))

    def display(self, value: Any) -> Text:  # noqa: ANN401
        """Return how the form shows ``value``."""
        if self.kind in ('choice', 'bool'):
            shown = ('yes' if value else 'no') if self.kind == 'bool' else str(value)
            return Text.assemble(('◀ ', 'dim'), (shown, 'bold'), (' ▶', 'dim'))
        if self.kind == 'dats':
            return Text('; '.join(value)) if value else Text('—', style='dim')
        return Text('—', style='dim') if value is None else Text(str(value))

    def step(self, value: Any, direction: int) -> Any:  # noqa: ANN401
        """Return the value before (-1) or after (+1) ``value`` (choice and bool fields only)."""
        options = (False, True) if self.kind == 'bool' else self.choices
        index = options.index(value) if value in options else 0
        return options[(index + direction) % len(options)]

    @property
    def cycles(self) -> bool:
        """Whether ←/→ change the value in place."""
        return self.kind in ('choice', 'bool')


EDITABLE_FIELDS = (
    EditableField('status', 'Status', 'choice', ('enabled', 'disabled'), 'enabled',
                  {'disabled': 'the next --process removes it from the DatRoot',
                   'enabled': 'the next --process copies it again'}),
    EditableField('automerge', 'Automerge', 'bool', default=False,
                  hint={True: 'its duplicate roms are removed when it is processed'}),
    EditableField('parent', 'Parents', 'dats', default=[], check=check_parents,
                  hint={(): 'no parents: no roms are removed by parent'}),
    EditableField('static_path', 'Static path', 'text', in_list=False,
                  hint={None: 'the seed decides the path again'}),
)


def matches(dat: dict, text: str) -> bool:
    """Plain text matches ``seed:name`` (any case); text with an operator is a ``--find`` filter."""
    text = text.strip()
    if not text:
        return True
    if any(operator in text for operator in ('=', '~=', '!=')):
        try:
            return matches_find(dat, parse_find(text))
        except ValueError:
            return False
    return text.lower() in f"{dat.get('seed', '')}:{dat.get('name', '')}".lower()


def save_fields(dat: Document, changes: dict) -> None:
    """Save changed fields of a DAT at once (``None`` clears a field)."""
    record = Dat(seed=dat['seed'], name=dat['name'])
    record.update(changes, doc_ids=[dat.doc_id])
    record.flush()
    dat.update(changes)


class PickFilter(Input):
    """The picker's filter; with ``pass_space`` space is left to the picker (it checks DATs) instead of typed."""

    pass_space = False

    def check_consume_key(self, key: str, character: str | None) -> bool:  # noqa: D102
        return not (self.pass_space and key == 'space') and super().check_consume_key(key, character)


class PickScreen(ModalScreen):
    """The DAT list with its filter: type to filter, up/down move the highlight, Enter picks it, Esc picks nothing.

    Focus stays in the filter; the keys that move through the list are forwarded to it. With ``multi``, space checks
    or unchecks the highlighted DAT (kept across filters) and Enter returns the checked ones as a list (the highlighted
    one if none is checked).
    """

    CSS = """
    PickScreen { align: center middle; }
    #picker { width: 90%; max-width: 110; height: 80%; border: thick $accent; background: $surface; }
    #pick-table { height: 1fr; }
    """
    BINDINGS: ClassVar[list] = [
        Binding('escape', 'cancel', 'Cancel'),
        *(Binding(key, f"move('{action}')", show=False, priority=True)
          for key, action in (('up', 'cursor_up'), ('down', 'cursor_down'), ('pageup', 'page_up'),
                              ('pagedown', 'page_down'))),
        Binding('space', 'check_row', 'Check', priority=True),
    ]

    def __init__(self, dats: dict, exclude: str, *, multi: bool = False, checked: Iterable[str] = ()) -> None:
        """Pick one of ``dats`` other than ``exclude`` (a ``seed:name``), or several with ``multi``."""
        super().__init__()
        self.dats = {key: dat for key, dat in dats.items() if dat_key(dat) != exclude}
        self.multi = multi
        self.checked = dict.fromkeys(checked)  # seed:name, in the order checked

    def check_action(self, action: str, parameters: tuple) -> bool | None:  # noqa: ARG002
        """Space checks only when picking several (else it types a space in the filter)."""
        return self.multi or action != 'check_row'

    def compose(self) -> ComposeResult:
        """Filter and table."""
        with Vertical(id='picker'):  # not scrollable: the table scrolls itself, so arrows reach it
            pick_filter = PickFilter(placeholder='Filter: text, or field=value;… like --find', id='pick-filter')
            pick_filter.pass_space = self.multi  # space checks DATs, so the filter takes no spaces
            yield pick_filter
            yield DataTable(cursor_type='row', zebra_stripes=True, id='pick-table')

    def on_mount(self) -> None:
        """Fill the table and focus the filter."""
        table = self.query_one(DataTable)
        if self.multi:
            table.add_column(' ', key='mark')
        table.add_column('seed', key='seed')
        table.add_column('name', key='name')
        self.refill('')
        self.query_one(Input).focus()

    def refill(self, text: str) -> None:
        """Show the DATs matching ``text``."""
        table = self.query_one(DataTable)
        table.clear()
        for key, dat in self.dats.items():
            if matches(dat, text):
                mark = (self.mark(dat),) if self.multi else ()
                table.add_row(*mark, dat.get('seed', ''), dat.get('name', ''), key=key)

    def mark(self, dat: dict) -> Text:
        """Return the check cell of a DAT."""
        return Text('✓', style='bold green') if dat_key(dat) in self.checked else Text(' ')

    def highlighted(self) -> str | None:
        """Return the key of the highlighted row."""
        table = self.query_one(DataTable)
        return str(table.coordinate_to_cell_key(table.cursor_coordinate)[0].value) if table.row_count else None

    def action_check_row(self) -> None:
        """Space: check or uncheck the highlighted DAT."""
        if (key := self.highlighted()) is None:
            return
        name = dat_key(self.dats[key])
        if self.checked.pop(name, False) is False and name not in self.checked:
            self.checked[name] = None
        self.query_one(DataTable).update_cell(key, 'mark', self.mark(self.dats[key]))

    def pick(self, key: str | None) -> None:
        """Close with the pick: ``seed:name``, or (``multi``) the checked ones, else the highlighted one."""
        if self.multi:
            picked = list(self.checked) or ([dat_key(self.dats[key])] if key else [])
            self.dismiss(picked or None)
        elif key is not None:
            self.dismiss(dat_key(self.dats[key]))

    def on_input_changed(self, event: Input.Changed) -> None:
        """Filter as you type."""
        event.stop()
        self.refill(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter picks the highlighted DAT (or the checked ones)."""
        event.stop()
        self.pick(self.highlighted())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter (or a click) on a row picks it (or the checked ones)."""
        event.stop()
        self.pick(str(event.row_key.value))

    def action_move(self, action: str) -> None:
        """Move the highlight in the list while typing in the filter."""
        getattr(self.query_one(DataTable), f'action_{action}')()

    def action_cancel(self) -> None:
        """Close without a pick."""
        self.dismiss(None)


class FieldTable(DataTable):
    """The form's list of editable fields; its keys act on the highlighted one."""

    BINDINGS: ClassVar[list] = [
        Binding('left', 'change(-1)', 'Change', show=False),
        Binding('right', 'change(1)', 'Change', key_display='←→'),
        Binding('space', 'change(1)', 'Change', show=False),
        Binding('e', 'edit_text', 'Type'),
        Binding('delete,backspace', 'clear', 'Clear'),
        Binding('ctrl+down,pagedown', 'walk(1)', 'Save+next'),
        Binding('ctrl+up,pageup', 'walk(-1)', 'Save+prev'),
    ]

    def action_change(self, direction: int) -> None:  # noqa: D102
        self.screen.change(direction)

    def action_edit_text(self) -> None:  # noqa: D102
        self.screen.edit_text()

    def action_clear(self) -> None:  # noqa: D102
        self.screen.clear()

    def action_walk(self, direction: int) -> None:  # noqa: D102
        self.screen.save(walk=direction)


ACTIONS = (('save', 'Save', 'green'), ('cancel', 'Cancel', 'red'))


@dataclass
class FollowUp:
    """What saving a DAT's automerge/parent change means for its DatRoot copy, and the options to offer."""

    messages: list = field(default_factory=list)
    options: dict = field(default_factory=dict)  # key: (label, default)
    found: list = field(default_factory=list)  # (Marked, Source) the originals to restore


def follow_up(dat: dict, changes: dict) -> FollowUp:
    """Work out the follow-up of a save.

    Turning automerge off or removing/changing the parent needs the original back (the DatRoot copy lost roms):
    restore it if its marker's fingerprint is found, else warn and mark it for reprocessing. Turning automerge on or
    setting a parent can be applied to the DatRoot copy at once ("Dedupe now").
    """
    result = FollowUp()
    if not dat.get('new_file') or not ({'automerge', 'parent'} & changes.keys()):
        return result  # never processed: the next --process does it all
    old_auto, old_parents = bool(dat.get('automerge')), parents_of(dat.get('parent'))
    new_auto = bool(changes.get('automerge', old_auto))
    new_parents = parents_of(changes['parent']) if 'parent' in changes else old_parents
    loosen = (old_auto and not new_auto) or bool(set(old_parents) - set(new_parents))  # roms must come back
    tighten = (new_auto and not old_auto) or bool(set(new_parents) - set(old_parents))
    if loosen:
        found, missing = restore.plan(dat)
        result.found = found
        if found:
            result.messages.append(f'Its DatRoot copy had roms removed; the original was found: {found[0][1]}')
            result.options['restore'] = ('Restore the original now', True)
        if missing:
            result.messages.append(
                f'⚠ The original of {", ".join(marked.path.name for marked in missing)} was not found in the download '
                f"or the seed's backups: the removed roms stay missing until it is fetched and processed again "
                f"(datoso {dat['seed']} --fetch --process).")
        elif not found:
            result.messages.append('⚠ Its DatRoot copy has no datoso marker: it may have been deduped before datoso '
                                   'marked DATs, so whether roms are missing (and its original) cannot be checked.')
        if missing or not found:
            result.options['reprocess'] = ('Copy it again on the next --process', True)
    if (tighten or result.found) and (new_auto or new_parents):
        result.options['dedupe'] = ('Dedupe now' + (' (after restoring)' if result.found else ''), True)
    return result


class OptionsScreen(ModalScreen):
    """The follow-up of a save: messages, yes/no options, then Save / Back. Dismisses with the choices, or ``None``."""

    CSS = """
    OptionsScreen { align: center middle; }
    #box { width: 90%; max-width: 110; height: auto; border: thick $warning; padding: 0 1; background: $surface; }
    #messages { margin-bottom: 1; }
    #options { height: auto; }
    """
    BINDINGS: ClassVar[list] = [Binding('ctrl+s', 'confirm', 'Save'), Binding('escape', 'back', 'Back')]

    def __init__(self, follow: FollowUp) -> None:
        """Ask about ``follow``'s options."""
        super().__init__()
        self.follow = follow
        self.values = {key: default for key, (_, default) in follow.options.items()}
        self.choice = 0

    def compose(self) -> ComposeResult:
        """Messages, options, Save / Back."""
        with Vertical(id='box'):
            yield Static(escape('\n'.join(self.follow.messages)), id='messages')
            yield FieldTable(cursor_type='row', show_header=False, id='options')
        yield Footer()

    def on_mount(self) -> None:
        """Fill the options."""
        table = self.query_one(FieldTable)
        for column in ('mark', 'label', 'value', 'how'):
            table.add_column(column, key=column)
        for key, (label, _) in self.follow.options.items():
            table.add_row(Text(' '), Text(label), self.shown(key), Text('←→', style='dim'), key=key)
        table.add_row(*self.action_cells(), key='actions')
        table.focus()

    def shown(self, key: str) -> Text:
        """Return the yes/no cell of an option."""
        return Text.assemble(('◀ ', 'dim'), ('yes' if self.values[key] else 'no', 'bold'), (' ▶', 'dim'))

    def action_cells(self) -> tuple:
        """Return the last row: Save and Back."""
        buttons = Text()
        for index, (label, style) in enumerate((('Save', 'green'), ('Back', 'red'))):
            chosen = index == self.choice
            buttons.append(f' {label} ' if chosen else f'  {label}  ',
                           style=f'bold reverse {style}' if chosen else 'dim')
            buttons.append('  ')
        return Text(' '), Text(''), buttons, Text('←→ choose · Enter', style='dim')

    def highlighted(self) -> str:
        """Return the key of the highlighted row."""
        table = self.query_one(FieldTable)
        return str(table.coordinate_to_cell_key(table.cursor_coordinate)[0].value)

    def change(self, direction: int) -> None:
        """←/→/space: toggle an option, or choose Save / Back."""
        key, table = self.highlighted(), self.query_one(FieldTable)
        if key == 'actions':
            self.choice = (self.choice + direction) % 2
            for column, cell in zip(('mark', 'label', 'value', 'how'), self.action_cells(), strict=True):
                table.update_cell('actions', column, cell)
        else:
            self.values[key] = not self.values[key]
            table.update_cell(key, 'value', self.shown(key))

    def edit_text(self) -> None:
        """Nothing to type here."""

    def clear(self) -> None:
        """Nothing to clear here."""

    def save(self, *, walk: int) -> None:  # noqa: ARG002
        """ctrl+↓/↑ also confirm."""
        self.action_confirm()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter: toggle an option, or run Save / Back."""
        event.stop()
        if self.highlighted() != 'actions':
            self.change(1)
        elif self.choice == 0:
            self.action_confirm()
        else:
            self.action_back()

    def action_confirm(self) -> None:
        """Save with these choices."""
        self.dismiss(dict(self.values))

    def action_back(self) -> None:
        """Back to the form."""
        self.dismiss(None)


class EditScreen(ModalScreen):
    """A DAT's stored fields, and a list of its editable ones to change from the keyboard.

    Dismisses with ``(changes, walk, follow)``: the changed fields (``None`` when cancelled), -1/0/1 to edit the
    previous/no/next DAT after saving, and ``(FollowUp, choices)`` when the save needs a follow-up (else ``None``).
    """

    CSS = """
    EditScreen { align: center middle; }
    #form { width: 90%; max-width: 110; height: auto; max-height: 85%; border: thick $accent; padding: 0 1;
            background: $surface; }
    #title { text-style: bold; }
    #info { color: $text-muted; margin-bottom: 1; }
    #fields { height: auto; max-height: 14; }
    #editor { display: none; }
    #editor.editing { display: block; }
    """
    BINDINGS: ClassVar[list] = [
        Binding('ctrl+s', 'save', 'Save'),
        Binding('escape', 'cancel', 'Cancel'),
    ]

    def __init__(self, dat: dict, fields: Iterable[EditableField], dats: dict | None = None) -> None:
        """Edit ``fields`` of ``dat``; ``dats`` (by key) are what the parent picker lists and checks use."""
        super().__init__()
        self.dat, self.fields, self.dats = dat, tuple(fields), dats or {}
        self.values = {item.name: item.current(dat) for item in self.fields}
        self.editing: EditableField | None = None
        self.discard_armed = False
        self.choice = 0  # which of ACTIONS the last row has chosen

    def compose(self) -> ComposeResult:
        """Title, read-only fields, the editable fields, the inline editor, key help."""
        editable = {item.name for item in self.fields}
        info = [f'[b]{name}[/b]: {escape(str(self.dat[name]))}' for name in DETAIL_FIELDS
                if name not in editable | {'seed', 'name'} and self.dat.get(name) is not None]
        with Vertical(id='form'):
            yield Static(escape(dat_key(self.dat)), id='title')
            yield Static('\n'.join(info), id='info')
            yield FieldTable(cursor_type='row', show_header=False, id='fields')
            yield Input(id='editor')
        yield Footer()

    def on_mount(self) -> None:
        """Fill the field list."""
        table = self.query_one(FieldTable)
        for column in ('mark', 'label', 'value', 'how'):
            table.add_column(column, key=column)
        for item in self.fields:
            table.add_row(*self.cells(item), key=item.name)
        table.add_row(*self.action_cells(), key='actions')  # Save / Cancel: ↓ to it, ←→ choose, Enter
        table.focus()

    def cells(self, item: EditableField) -> tuple:
        """Return the row of a field: changed mark, label, value, how to edit it."""
        value = self.values[item.name]
        changed = Text('●', style='yellow') if value != item.current(self.dat) else Text(' ')
        how = '←→' if item.cycles else 'Enter: pick · e: type' if item.kind == 'dats' else 'Enter: edit'
        if item.kind == 'dats' and len(value) > 1:
            how = f'{len(value)} · {how}'
        return changed, Text(item.label), item.display(value), Text(how, style='dim')

    def action_cells(self) -> tuple:
        """Return the last row: Save and Cancel, the chosen one highlighted."""
        buttons = Text()
        for index, (_, label, style) in enumerate(ACTIONS):
            chosen = index == self.choice
            buttons.append(f' {label} ' if chosen else f'  {label}  ',
                           style=f'bold reverse {style}' if chosen else 'dim')
            buttons.append('  ')
        return Text(' '), Text(''), buttons, Text('←→ choose · Enter', style='dim')

    def highlighted(self) -> EditableField | None:
        """Return the field under the cursor (``None`` on the Save/Cancel rows)."""
        row = self.query_one(FieldTable).cursor_row
        return self.fields[row] if row < len(self.fields) else None

    def set_value(self, item: EditableField, value: Any) -> None:  # noqa: ANN401
        """Change a field's pending value and its row."""
        self.values[item.name] = value
        self.discard_armed = False
        table = self.query_one(FieldTable)
        for column, cell in zip(('mark', 'label', 'value', 'how'), self.cells(item), strict=True):
            table.update_cell(item.name, column, cell)

    def changes(self) -> dict:
        """Return the fields whose value differs from the stored one."""
        return {item.name: self.values[item.name] for item in self.fields
                if self.values[item.name] != item.current(self.dat)}

    def change(self, direction: int) -> None:
        """←/→/space: step a choice or bool field, or choose Save / Cancel on the last row."""
        item = self.highlighted()
        if item is None:
            self.choice = (self.choice + direction) % len(ACTIONS)
            for column, cell in zip(('mark', 'label', 'value', 'how'), self.action_cells(), strict=True):
                self.query_one(FieldTable).update_cell('actions', column, cell)
        elif item.cycles:
            self.set_value(item, item.step(self.values[item.name], direction))

    def clear(self) -> None:
        """Delete/Backspace: back to the default (empty for text)."""
        item = self.highlighted()
        if item is not None:
            self.set_value(item, item.default)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter (or a click): next value, inline edit, the parent picker, or Save / Cancel."""
        event.stop()
        item = self.highlighted()
        if item is None:
            if ACTIONS[self.choice][0] == 'save':
                self.save(walk=0)
            else:
                self.dismiss((None, 0))  # choosing Cancel is deliberate, unlike a stray Esc
        elif item.cycles:
            self.change(1)
        elif item.kind == 'dats':
            self.app.push_screen(PickScreen(self.dats, dat_key(self.dat), multi=True, checked=self.values[item.name]),
                                 lambda picked: self.set_value(item, picked) if picked else None)
        else:
            self.edit_text()

    def edit_text(self) -> None:
        """E (or Enter on a text field): type the value in the editor below the list."""
        item = self.highlighted()
        if item is None or item.cycles:
            return
        editor = self.query_one('#editor', Input)
        self.editing = item
        editor.value = item.as_text(self.values[item.name])
        editor.placeholder = f'{item.label} (Enter keeps, Esc reverts, empty clears)'
        editor.add_class('editing')
        editor.focus()

    def stop_editing(self, *, keep: bool) -> None:
        """Close the editor, keeping or dropping what was typed."""
        editor = self.query_one('#editor', Input)
        if self.editing is not None and keep:
            self.set_value(self.editing, self.editing.from_text(editor.value))
        self.editing = None
        editor.remove_class('editing')
        self.query_one(FieldTable).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the editor keeps the value."""
        event.stop()
        self.stop_editing(keep=True)


    def action_save(self) -> None:
        """ctrl+s: save and close."""
        self.save(walk=0)

    def save(self, *, walk: int) -> None:
        """Close with the changes (and where to go next), unless a value is invalid."""
        if self.editing is not None:
            self.stop_editing(keep=True)
        changes = self.changes()
        for item in self.fields:
            error = item.check(changes[item.name], self.dat, self.dats) if item.check and item.name in changes else None
            if error:
                self.query_one(FieldTable).move_cursor(row=self.fields.index(item))
                self.notify(f'{item.label}: {error}', severity='error')
                return
        follow = follow_up(self.dat, changes)
        if not follow.options:
            self.dismiss((changes, walk, None))
            return
        def chosen(choices: dict | None) -> None:  # returns nothing: Textual would await a returned dismiss()
            if choices is not None:
                self.dismiss((changes, walk, (follow, choices)))
        self.app.push_screen(OptionsScreen(follow), chosen)

    def action_cancel(self) -> None:
        """Esc: close the editor; else close, asking again first if something changed."""
        if self.editing is not None:
            self.stop_editing(keep=False)
            return
        if self.changes() and not self.discard_armed:
            self.discard_armed = True
            self.notify('Unsaved changes: Esc again discards them, ctrl+s saves', severity='warning')
            return
        self.dismiss((None, 0, None))


class DatBrowser(App):
    """Table of DATs with a filter; ``e`` opens the edit form of the selected one."""

    TITLE = 'datoso dats'
    CSS = """
    #details { dock: bottom; height: auto; max-height: 14; padding: 0 1; border-top: solid $accent; }
    """
    BINDINGS: ClassVar[list] = [
        Binding('slash', 'focus_filter', 'Filter'),
        Binding('escape', 'back_or_quit', 'Quit', show=False),
        Binding('e', 'edit', 'Edit'),
        Binding('q', 'quit', 'Quit', key_display='q/esc'),
    ]

    def __init__(self, dats: Iterable[Document], initial_filter: str = '', *, select: str | None = None,
                 open_form: bool = False) -> None:
        """Browse ``dats``, starting with ``initial_filter``.

        ``select`` (``seed:name``) highlights that DAT; ``open_form`` opens the edit form when one DAT matches.
        """
        super().__init__()
        self.dats = {str(dat.doc_id): dat for dat in dats}
        self.initial_filter = initial_filter
        self.select, self.open_form = select, open_form
        self.fields = {item.name: item for item in EDITABLE_FIELDS}
        self.columns = [item for item in EDITABLE_FIELDS if item.in_list]
        self.jobs: dict[str, threading.Thread] = {}  # seed:name → its running restore/dedupe
        self.quit_armed = False
        self.shown_count = ''

    def compose(self) -> ComposeResult:
        """Filter on top, the table, details of the selected DAT, key help."""
        yield Header()
        yield Input(value=self.initial_filter, placeholder='Filter: text, or field=value;… like --find', id='filter')
        yield DataTable(cursor_type='row', zebra_stripes=True, id='dats')
        yield Static(id='details')
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table."""
        table = self.query_one(DataTable)
        table.add_column('seed', key='seed')
        table.add_column('name', key='name')
        for item in self.columns:
            table.add_column(item.label, key=item.name)
        self.refill(self.initial_filter)
        table.focus()
        keys = [str(row.value) for row in table.rows]
        exact = next((key for key in keys if dat_key(self.dats[key]) == self.select), None)
        if exact is not None:
            table.move_cursor(row=keys.index(exact))
        if self.open_form and (exact is not None or len(keys) == 1):
            self.call_after_refresh(self.action_edit)

    def refill(self, text: str) -> None:
        """Show the DATs matching ``text``."""
        self.filter_text = text
        table = self.query_one(DataTable)
        table.clear()
        for key, dat in self.dats.items():
            if matches(dat, text):
                table.add_row(dat.get('seed', ''), dat.get('name', ''),
                              *(item.show(dat) for item in self.columns), key=key)
        self.shown_count = f'{table.row_count} of {len(self.dats)}'
        self.show_status()
        self.show_details()

    def show_status(self) -> None:
        """Title bar: how many DATs are shown, and the restores/dedupes still running."""
        self.jobs = {key: job for key, job in self.jobs.items() if job.is_alive()}
        working = f" · ⏳ working: {', '.join(self.jobs)}" if self.jobs else ''
        self.sub_title = self.shown_count + working

    def selected(self) -> Document | None:
        """Return the DAT under the cursor."""
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return self.dats.get(row_key.value)

    def show_details(self) -> None:
        """Every stored field of the selected DAT."""
        dat = self.selected()
        lines = [f'[b]{name}[/b]: {escape(str(dat[name]))}' for name in DETAIL_FIELDS
                 if dat and dat.get(name) is not None]
        self.query_one('#details', Static).update('\n'.join(lines) or 'No DAT matches the filter')

    def on_input_changed(self, event: Input.Changed) -> None:
        """Filter as you type (the initial value's change event is not a change)."""
        if event.input.id == 'filter' and event.value != self.filter_text:
            self.refill(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the filter goes back to the table."""
        if event.input.id == 'filter':
            self.query_one(DataTable).focus()

    def on_data_table_row_highlighted(self, _: DataTable.RowHighlighted) -> None:
        """Follow the cursor."""
        self.show_details()

    def on_data_table_row_selected(self, _: DataTable.RowSelected) -> None:
        """Enter on a row edits it."""
        self.action_edit()

    def check_action(self, action: str, parameters: tuple) -> bool | None:  # noqa: ARG002
        """Turn off the list's keys (q, e, /, Esc) while the form or the picker is open."""
        return not (action in ('quit', 'edit', 'focus_filter', 'back_or_quit') and isinstance(self.screen, ModalScreen))

    def action_focus_filter(self) -> None:
        """Jump to the filter."""
        self.query_one('#filter', Input).focus()

    def action_back_or_quit(self) -> None:
        """Esc: from the filter back to the table; from the table, quit."""
        if self.focused is self.query_one('#filter', Input):
            self.query_one(DataTable).focus()
        else:
            self.leave()

    async def action_quit(self) -> None:
        """Q: quit (asking again while a restore/dedupe is running)."""
        self.leave()

    def leave(self) -> None:
        """Quit; while a restore/dedupe runs, warn first, and quit at once on the second try (stopping it)."""
        self.show_status()
        if self.jobs and not self.quit_armed:
            self.quit_armed = True
            self.notify(f"Still working on {', '.join(self.jobs)}: quitting now stops it. The DAT keeps its last "
                        'complete state (saves are atomic) and is marked to be processed again on the next '
                        '--process. Press q (or Esc) again to quit anyway, or wait for it to finish.',
                        severity='warning', timeout=15)
            return
        self.exit()

    def action_edit(self) -> None:
        """Open the edit form of the selected DAT."""
        dat = self.selected()
        if dat is not None:
            self.push_screen(EditScreen(dat, EDITABLE_FIELDS, self.dats), lambda result: self.apply(dat, *result))

    def apply(self, dat: Document, changes: dict | None, walk: int = 0, follow: tuple | None = None) -> None:
        """Save what the form changed and show it, run its follow-up; then edit the next/previous DAT if asked."""
        if changes:
            follow, choices = follow or (None, {})
            if choices.get('reprocess'):
                changes = {**changes, 'reprocess': True}
            self.save_and_show(dat, changes)
            if choices.get('restore') or choices.get('dedupe'):
                self.start_job(dat, follow, choices)
        if walk:
            table = self.query_one(DataTable)
            row = table.cursor_row + walk
            if 0 <= row < table.row_count:
                table.move_cursor(row=row)
                self.action_edit()
            else:
                self.notify('No more DATs in this list')

    def start_job(self, dat: Document, follow: FollowUp, choices: dict) -> None:
        """Run the restore/dedupe in a background thread; until it finishes the DAT stays marked for reprocessing.

        The thread is a daemon: quitting (after the warning) stops it instead of waiting, and the mark makes the next
        --process redo the work.
        """
        if not dat.get('reprocess'):
            save_fields(dat, {'reprocess': True})
        key = dat_key(dat)
        job = threading.Thread(target=self.follow_through, args=(dat, follow, choices), daemon=True,
                               name=f'datoso {key}')
        self.jobs[key] = job
        job.start()
        self.show_status()
        self.notify(f'Working on {key} in the background…')

    def job_done(self, dat: Document, message: str, *, ok: bool, keep_mark: bool) -> None:
        """Finish a restore/dedupe: clear its reprocess mark (if it worked) and report it."""
        if ok and not keep_mark:
            save_fields(dat, {'reprocess': False})
        self.jobs.pop(dat_key(dat), None)
        self.quit_armed = False
        self.show_status()
        self.notify(message, severity='information' if ok else 'error')

    def follow_through(self, dat: Document, follow: FollowUp, choices: dict) -> None:
        """Restore the originals and/or dedupe now (in a background thread); report the outcome."""
        notes, key = [], dat_key(dat)
        try:
            if choices.get('restore'):
                for marked, source in follow.found:
                    restore.restore(marked.path, source)
                    notes.append(f'restored {marked.path.name}')
            if choices.get('dedupe'):
                record = Dat(seed=dat['seed'], name=dat['name'])
                record.load()
                parents = parents_of(record.parent)
                for against in ([None] if record.automerge else []) + ([parents] if parents else []):
                    merged = Dedupe(record, against) if against else Dedupe(record)  # all parents in one pass
                    if removed := merged.dedupe():
                        merged.save()
                    notes.append(f'{removed} roms removed' + (f" (parents {', '.join(against)})" if against
                                                               else ' (automerge)'))
        except Exception as exc:  # noqa: BLE001
            self.call_from_thread(self.job_done, dat, f'{key}: {type(exc).__name__}: {exc}', ok=False, keep_mark=True)
            return
        self.call_from_thread(self.job_done, dat, f"{key}: {'; '.join(notes) or 'nothing changed'}", ok=True,
                              keep_mark=bool(choices.get('reprocess')))

    def save_and_show(self, dat: Document, changes: dict) -> None:
        """Save the changes and update the list."""
        save_fields(dat, changes)
        table = self.query_one(DataTable)
        for item in self.columns:
            if item.name in changes:
                table.update_cell(str(dat.doc_id), item.name, item.show(dat))
        notes = []
        for name, value in changes.items():
            if name not in self.fields:  # e.g. reprocess, set by the follow-up
                notes.append('marked to be copied again on the next --process')
                continue
            hint = self.fields[name].hint_for(value)
            notes.append(f'{self.fields[name].label.lower()} {value}' + (f' ({hint})' if hint else ''))
        self.notify(f"{dat['seed']}:{dat['name']}: " + '; '.join(notes))
        self.show_details()


def browse(initial_filter: str = '', *, select: str | None = None, open_form: bool = False) -> None:
    """Open the browser over every DAT in the database (see ``DatBrowser`` for the options)."""
    level = stream_handler.level
    stream_handler.setLevel(logging.CRITICAL + 1)  # console log lines would garble the screen; the log file keeps them
    try:
        DatBrowser(Dat.all(), initial_filter, select=select, open_form=open_form).run()
    finally:
        stream_handler.setLevel(level)
