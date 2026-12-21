"""compare_dates: True when the first date is later; never raises (B7)."""
import logging

import pytest

from datoso.helpers import compare_dates


@pytest.mark.parametrize(('date1', 'date2', 'expected'), [
    ('2024-05-13', '2024-05-12', True),
    ('2024-05-12', '2024-05-13', False),
    ('20250402', '20250308', True),
    ('20130318-035538', '20120223-000000', True),
    ('13-05-2024', '12-06-2024', False),
    ('Saturday, December 12, 2026@00:01', 'Saturday, December 5, 2026@00:01', True),
    ('2026-11-14 21-05-33', '2026-11-14 21-05-30', True),
    ('2026-11-14 21-05-30', '2026-11-14 21-05-33', False),
    ('2026-11-14 21-05-33', '2026-11-14 21-05-33', False),
])
def test_compares_the_date_formats_in_use(date1, date2, expected):
    assert compare_dates(date1, date2) is expected


@pytest.mark.parametrize(('date1', 'date2'), [('v2', 'v1'), ('20', '3'), ('', '2024-05-12')])
def test_short_dates_do_not_crash(date1, date2):
    assert compare_dates(date1, date2) in (True, False)


@pytest.mark.parametrize(('date1', 'date2'), [('-insert date-', '20080525'), ('2024-05-13+25:00', '2024-05-12')])
def test_unreadable_dates_are_logged_and_not_newer(date1, date2, caplog):
    with caplog.at_level(logging.ERROR, logger='datoso.helpers'):
        assert compare_dates(date1, date2) is False
    assert f'Cannot compare the dates {date1!r} and {date2!r}' in caplog.text


def test_a_missing_date_is_not_newer():
    assert compare_dates(None, '2024-05-12') is False
    assert compare_dates('2024-05-12', None) is False


@pytest.mark.parametrize(('date1', 'date2'), [('20261212-094657', '#3325 + x506 + z014'), ('#3452 + z1757', '#3451')])
def test_release_numbers_are_not_compared_and_not_errors(date1, date2, caplog):
    with caplog.at_level(logging.DEBUG, logger='datoso.helpers'):
        assert compare_dates(date1, date2) is False
    assert 'a release number is not a date' in caplog.text
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
