"""2.0 records (decision 2b): groups by owner, no empty values written, checked when read."""
import pytest

from datoso.store.records import Record, RecordError

ELEFUN = {
    'settings': {'automerge': True, 'parent': ['eggman:TeknoParrot Collection']},
    'source': {'file': 'Sega ALL.Net Collection - Sega Elefun (2024-05-13_RomVault).dat',
               'full_name': 'Sega ALL.Net collection - Elefun', 'hash': 'sha1:abc', 'stamp': {'date': '2024-05-13'}},
    'naming': {'company': 'Sega', 'system': 'Elefun', 'suffixes': ['DataCollective'], 'prefix': 'AUTO'},
    'calculated': {'path': 'Arcade/Sega/Elefun', 'file': 'x.dat', 'company': 'Sega', 'system': 'Elefun',
                   'system_type': 'Arcade', 'prefix': 'Arcade'},
    'target': {'path': 'Arcade/Sega/Elefun', 'file': 'x.dat'},
    'placement': {'path': 'Arcade/Sega/Elefun', 'file': 'x.dat'},
    'state': {'reprocess': True, 'missing_runs': 2, 'missing_since': '2026-12-18'},
}


def test_round_trip():
    record = Record.from_json('eggman', 'Sega Elefun', ELEFUN, 'records/eggman.json')
    assert record.to_json() == ELEFUN
    assert (record.key, record.status) == ('eggman:Sega Elefun', 'enabled')
    assert record.settings.automerge is True
    assert record.source.stamp.date == '2024-05-13'


def test_empty_values_and_groups_are_not_written():
    record = Record('redump', 'Sony - PlayStation')
    assert record.to_json() == {}
    record.settings.status = 'disabled'
    record.source.stamp.version = None
    assert record.to_json() == {'settings': {'status': 'disabled'}}
    assert record.status == 'disabled'


def test_missing_groups_and_stamp_read_as_empty():
    record = Record.from_json('tdc', 'TDC', {'source': {'file': 'TDC.dat'}})
    assert record.source.stamp.to_json() == {}
    assert record.to_json() == {'source': {'file': 'TDC.dat'}}
    assert Record.from_json('tdc', 'TDC', {'source': {'stamp': None}}).to_json() == {}


def test_text_values_are_converted():
    record = Record.from_json('x', 'y', {'settings': {'automerge': 'yes', 'parent': 'a:b, c:d', 'status': 'Disabled'},
                                         'state': {'missing_runs': '3'}})
    assert (record.settings.automerge, record.settings.parent) == (True, ['a:b', 'c:d'])
    assert (record.settings.status, record.state.missing_runs) == ('disabled', 3)


@pytest.mark.parametrize(('data', 'message'), [
    ({'settings': {'automerge': 'ture'}},
     'records/eggman.json: "Sega Elefun": settings.automerge must be true or false, not \'ture\''),
    ({'settings': {'status': 'gone'}}, 'settings.status must be one of enabled, disabled, owned_by'),
    ({'settings': {'colour': 'red'}}, 'settings: unknown field(s) colour'),
    ({'extras': {}}, 'unknown group(s) extras'),
    ({'state': {'missing_runs': -1}}, 'state.missing_runs must be 0 or more'),
    ({'source': {'stamp': 'today'}}, 'source.stamp must be an object'),
    ({'placement': {'file': 7}}, 'placement.file must be a text'),
    ({'naming': ['Sega']}, 'naming must be an object'),
    ('broken', '"Sega Elefun" must be an object'),
])
def test_errors_name_the_file_record_and_field(data, message):
    with pytest.raises(RecordError) as error:
        Record.from_json('eggman', 'Sega Elefun', data, 'records/eggman.json')
    assert message in str(error.value)
