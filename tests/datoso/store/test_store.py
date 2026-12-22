"""The 2.0 store (decisions 2a, 2c, 2d.2): manifest and seed files, atomic writes, edit conflicts."""
import json

import pytest

from datoso.store import SCHEMA, EditConflictError, Record, Store, StoreError, write_atomic


def record(seed, name, **settings):
    item = Record(seed, name)
    for key, value in settings.items():
        setattr(item.settings, key, value)
    return item


def test_new_store_is_empty_then_saves_and_reloads(tmp_path):
    store = Store(tmp_path).load()
    assert (store.seeds(), list(store.records()), store.exists()) == ([], [], False)
    store.save(record('redump', 'B', automerge=True))
    store.save(record('redump', 'A'))
    store.save(record('nointro', 'N', status='disabled'))
    store.write_manifest()
    assert json.loads((tmp_path / 'records' / 'redump.json').read_text()) == {'A': {}, 'B': {'settings': {'automerge': True}}}
    again = Store(tmp_path).load()
    assert again.exists()
    assert again.seeds() == ['nointro', 'redump']
    assert [r.key for r in again.records()] == ['nointro:N', 'redump:A', 'redump:B']
    assert [r.name for r in again.records('redump')] == ['A', 'B']
    assert again.get('redump', 'B').settings.automerge is True
    assert again.get('redump', 'Z') is None
    assert [r.key for r in again.find(lambda r: r.status == 'disabled')] == ['nointro:N']


def test_delete(tmp_path):
    store = Store(tmp_path).load()
    store.save(record('redump', 'A'))
    store.delete('redump', 'A')
    store.delete('redump', 'missing')
    assert json.loads(store.seed_path('redump').read_text()) == {}


def test_write_is_atomic_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / 'f.json'
    write_atomic(path, 'old')

    def broken(self, target):
        raise OSError('disk full')
    monkeypatch.setattr(type(path), 'replace', broken)
    with pytest.raises(OSError, match='disk full'):
        write_atomic(path, 'new')
    assert path.read_text() == 'old'
    assert [p.name for p in tmp_path.iterdir()] == ['f.json']


def test_wrong_schema_or_broken_files_are_errors(tmp_path):
    (tmp_path / 'datoso.json').write_text(json.dumps({'_default': {}}))  # a pre-2.0 TinyDB file
    with pytest.raises(StoreError, match='schema none .a pre-2.0 database., expected 2; run the migration'):
        Store(tmp_path).load()
    (tmp_path / 'datoso.json').write_text('{broken')
    with pytest.raises(StoreError, match='cannot be read'):
        Store(tmp_path).load()
    (tmp_path / 'datoso.json').write_text('[]')
    with pytest.raises(StoreError, match='must be a JSON object'):
        Store(tmp_path).load()


def test_a_bad_record_names_the_file(tmp_path):
    (tmp_path / 'datoso.json').write_text(json.dumps({'schema': SCHEMA}))
    (tmp_path / 'records').mkdir()
    (tmp_path / 'records' / 'eggman.json').write_text(json.dumps({'Sega Elefun': {'settings': {'automerge': 'ture'}}}))
    with pytest.raises(StoreError, match=r'records/eggman.json: "Sega Elefun": settings.automerge must be true or false'):
        Store(tmp_path).load()


def test_manifest_keeps_runs(tmp_path):
    store = Store(tmp_path).load()
    store.manifest['runs']['redump'] = {'complete': True}
    store.write_manifest()
    assert Store(tmp_path).load().manifest == {'schema': SCHEMA, 'runs': {'redump': {'complete': True}}}


def test_edit_saves_when_unchanged(tmp_path):
    store = Store(tmp_path).load()
    store.save(record('redump', 'A'))
    original = Store(tmp_path).load().get('redump', 'A')
    edited = record('redump', 'A', automerge=True)
    store.save_if_unchanged(edited, original)
    assert Store(tmp_path).load().get('redump', 'A').settings.automerge is True


def test_edit_conflict_when_another_process_changed_it(tmp_path):
    mine = Store(tmp_path).load()
    mine.save(record('redump', 'A'))
    mine.save(record('redump', 'B'))
    original = mine.get('redump', 'A')
    theirs = Store(tmp_path).load()
    theirs.save(record('redump', 'A', status='disabled'))
    with pytest.raises(EditConflictError, match='redump:A changed since it was read; nothing was saved') as conflict:
        mine.save_if_unchanged(record('redump', 'A', automerge=True), original)
    assert conflict.value.current.settings.status == 'disabled'
    assert Store(tmp_path).load().get('redump', 'A').settings.status == 'disabled'  # nothing written


def test_edit_conflict_when_the_record_was_deleted(tmp_path):
    store = Store(tmp_path).load()
    store.save(record('redump', 'A'))
    original = store.get('redump', 'A')
    Store(tmp_path).load().delete('redump', 'A')
    with pytest.raises(EditConflictError, match='was deleted'):
        store.save_if_unchanged(record('redump', 'A'), original)


def test_edit_of_a_new_record(tmp_path):
    store = Store(tmp_path).load()
    store.save_if_unchanged(record('redump', 'New'), None)
    assert Store(tmp_path).load().get('redump', 'New') is not None
