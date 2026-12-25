"""Stamps (decision 6, O20): the real formats, versions as numbers, release numbers with no part ignored."""
from datetime import datetime

import pytest

from datoso.domain.release import Use, record_name, uses
from datoso.domain.stamp import Order, compare, parse_date, parse_release, parse_version
from datoso.store.records import Stamp


@pytest.mark.parametrize(('text', 'expected'), [
    ('2026-12-18', datetime(2026, 12, 18)),
    ('20261208', datetime(2026, 12, 8)),
    ('25-02-2024', datetime(2024, 2, 25)),
    ('03-09-2022', datetime(2022, 9, 3)),
    ('02-25-2024', None),
    ('20250115-113934', datetime(2025, 1, 15, 11, 39, 34)),
    ('2024-05-01 05-24-00', datetime(2024, 5, 1, 5, 24)),
    ('2024-05-01 05:24:00', datetime(2024, 5, 1, 5, 24)),
    ('Monday, December 21, 2026@00:01', datetime(2026, 12, 21, 0, 1)),
    ('December 5, 2026', datetime(2026, 12, 5)),
    ('2026-13-40', None), ('Foo 5, 2026', None), ('-insert date-', None), ('#0005', None), ('', None), (None, None),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


def test_a_seed_can_declare_its_format():
    assert parse_date('21.12.2026', '%d.%m.%Y') == datetime(2026, 12, 21)
    assert parse_date('2026', '%d.%m.%Y') is None


def test_parse_release_and_version():
    assert parse_release('#3325 + x506 + z014') == {'#': 3325, 'x': 506, 'z': 14}
    assert parse_release('#0005') == {'#': 5}
    assert parse_release('3452') is None
    assert parse_version('3.6 Beta 483') == (3, 6, 483)
    assert parse_version('-insert version-') is None
    assert parse_version('#5') is None
    assert parse_version('none') is None


def d(date=None, version=None):
    return Stamp(date=date, version=version)


@pytest.mark.parametrize(('old', 'new', 'order'), [
    (d('2026-12-01'), d('20261202'), Order.NEWER),
    (d('2026-12-02'), d('2026-12-01'), Order.OLDER),
    (d('2026-12-02'), d('20261202'), Order.EQUAL),
    (d(version='0.99'), d(version='0.282'), Order.NEWER),  # numbers, not text
    (d(version='0.282'), d(version='0.282.1'), Order.NEWER),
    (d('2026-01-01', '0.289'), d('2026-01-01', '0.288'), Order.OLDER),  # same date: the version
    (d('2026-01-02', '0.1'), d('2026-01-01', '0.9'), Order.OLDER),  # the date goes first
    (d('#3452 + z1757'), d('#3452 + z1758'), Order.NEWER),
    (d('#3452 + z1757'), d('#3453'), Order.NEWER),  # the # part goes first
    (d('#3452 + z014'), d('#3452 + x506 + z014'), Order.NEWER),
    (d('#3452 + z1757'), d('#3452 + z1757'), Order.EQUAL),
    (d('#3452'), d('2026-12-01'), Order.UNKNOWN),
    (d('-insert date-'), d('2026-12-01'), Order.UNKNOWN),
    (d(), d(), Order.UNKNOWN),
])
def test_compare(old, new, order):
    assert compare(old, new) is order


@pytest.mark.parametrize(('old', 'new', 'order'), [
    ('2026-10-29', '25-02-2024', Order.OLDER), ('25-02-2024', '2026-10-29', Order.NEWER),
    ('2024-07-25', '25-07-2024', Order.EQUAL), ('25-07-2024', '2024-07-25', Order.EQUAL),
])
def test_a_date_with_the_day_first(old, new, order):
    assert compare(d(old, version=old), d(new, version=new)) is order


DATED, RELEASE = d('20261217-063752'), d('#3452 + z1757')


@pytest.mark.parametrize(('mode', 'expected'), [
    ('dated', [Use.NORMAL, Use.SKIP]), ('release', [Use.SKIP, Use.NORMAL]), ('both', [Use.NORMAL, Use.OWN_RECORD]),
])
def test_release_mode_chooses_between_both_kinds(mode, expected):
    assert uses([DATED, RELEASE], mode) == expected


@pytest.mark.parametrize('mode', ['dated', 'release'])
def test_a_kind_that_is_alone_is_used(mode):
    assert uses([DATED], mode) == uses([RELEASE], mode) == uses([d(version='#114')], mode) == [Use.NORMAL]


def test_both_always_gives_a_release_dat_its_own_record():
    assert uses([RELEASE], 'both') == [Use.OWN_RECORD]
    assert record_name('Nintendo - Nintendo Switch') == 'Nintendo - Nintendo Switch (release)'
