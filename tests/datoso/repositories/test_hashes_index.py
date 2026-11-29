"""Tests for HashesIndex duplicate matching."""
import pytest

from datoso.repositories.hashes_index import HashesIndex

SHA1_A, SHA1_B = 'a' * 40, 'b' * 40
MD5_A = 'c' * 32


def index_of(*roms: dict) -> HashesIndex:
    index = HashesIndex()
    for rom in roms:
        index.add_rom(rom)
    return index


@pytest.mark.parametrize(('indexed', 'rom', 'expected'), [
    ({'sha1': SHA1_A, 'size': '4'}, {'sha1': SHA1_A, 'size': '4'}, 'sha1'),
    ({'md5': MD5_A, 'size': '4'}, {'md5': MD5_A, 'size': '4'}, 'md5'),
    ({'crc': '1234abcd', 'size': '4'}, {'crc': '1234abcd', 'size': '4'}, 'crc'),
    # A child without SHA1 still matches a fuller parent rom, on its strongest shared hash
    ({'sha1': SHA1_A, 'md5': MD5_A, 'crc': '1234abcd', 'size': '4'}, {'crc': '1234abcd', 'size': '4'}, 'crc'),
    ({'sha1': SHA1_A, 'md5': MD5_A, 'size': '4'}, {'md5': MD5_A, 'size': '4'}, 'md5'),
    # Same CRC but a different SHA1 is a collision, not a duplicate
    ({'sha1': SHA1_A, 'crc': '00000000', 'size': '4'}, {'sha1': SHA1_B, 'crc': '00000000', 'size': '4'}, None),
    ({'crc': '1234abcd', 'size': '4'}, {'crc': '1234abcd', 'size': '5'}, None),
    # Normalization: @ keys, case, int sizes, empty values, missing size
    ({'@sha1': SHA1_A.upper(), '@size': 4}, {'sha1': SHA1_A, 'size': '4'}, 'sha1'),
    ({'sha1': SHA1_A, 'md5': None, 'crc': ''}, {'sha1': SHA1_A}, 'sha1'),
    ({'sha1': SHA1_A}, {'sha1': SHA1_A, 'size': '4'}, 'sha1'),
    ({'name': 'x.bin', 'size': '4'}, {'name': 'x.bin', 'size': '4'}, None),
])
def test_match(indexed, rom, expected):
    index = index_of(indexed)
    assert index.match(rom) == expected
    assert index.has_rom(rom) is (expected is not None)


def test_match_restricted_to_one_hash():
    index = index_of({'sha1': SHA1_A, 'crc': '1234abcd', 'size': '4'})
    assert index.has_rom({'crc': '1234abcd', 'size': '4'}, 'crc')
    assert not index.has_rom({'crc': '1234abcd', 'size': '4'}, 'sha1')
