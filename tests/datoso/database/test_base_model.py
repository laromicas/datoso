"""Models connect to the database on first use, even dataclass ones (``Dat``) that skip ``Base.__init__``."""
import pytest
from datoso.database.models.dat import Dat
from tinydb import TinyDB
from tinydb.storages import MemoryStorage


@pytest.fixture
def table(monkeypatch):
    """An in-memory dats table instead of the user's database."""
    db = TinyDB(storage=MemoryStorage)
    db.storage.flush = lambda: None  # CachingMiddleware's flush, which the real database has

    def db_init(self):
        self._DB, self._table = db, db.table('dats')
    monkeypatch.setattr(Dat, 'db_init', db_init)
    return db.table('dats')


def test_update_flush_and_remove_work_on_a_fresh_record(table):
    doc_id = table.insert({'seed': 'eggman', 'name': 'Linux Loader Collection'})
    record = Dat(seed='eggman', name='Linux Loader Collection')  # no get_one() first
    record.update({'parent': 'eggman:TeknoParrot Collection'}, doc_ids=[doc_id])
    record.flush()
    assert table.get(doc_id=doc_id)['parent'] == 'eggman:TeknoParrot Collection'
    Dat(seed='eggman', name='Linux Loader Collection').remove(doc_ids=[doc_id])
    assert len(table) == 0


def test_saving_twice_updates_the_record(table):
    record = Dat(seed='redump', name='Sony - PlayStation')
    record.save()
    record.date = '2026-12-19'
    record.save()
    assert len(table) == 1
    assert table.all()[0]['date'] == '2026-12-19'


def test_save_stores_paths_as_text_and_none_clears_a_field(table):
    from pathlib import Path
    record = Dat(seed='redump', name='Sony - PlayStation', new_file=Path('/DatRoot/x.dat'))
    record.save()
    assert table.all()[0]['new_file'] == '/DatRoot/x.dat'
    record.new_file = None
    record.save()
    assert table.all()[0]['new_file'] is None
