"""Tests for datoso.mias.mia."""
from unittest import mock

from datoso.mias.mia import mark_mias

SHA1_MIA = 'da39a3ee5e6b4b0d3255bfef95601890afd80709'
SHA1_OK = '0000000000000000000000000000000000000000'
DAT = f'''<?xml version="1.0"?>
<datafile>
  <header><name>Nintendo - Game Boy</name><description>Nintendo - Game Boy</description></header>
  <game name="Lost Game"><description>Lost Game</description>
    <rom name="lost.gb" size="1" crc="00000000" sha1="{SHA1_MIA}"/></game>
  <game name="Dumped Game"><description>Dumped Game</description>
    <rom name="dumped.gb" size="1" crc="11111111" sha1="{SHA1_OK}"/></game>
</datafile>
'''


def test_mark_mias_marks_only_mia_roms(tmp_path):
    dat_file = tmp_path / 'test.dat'
    dat_file.write_text(DAT)
    with mock.patch('datoso.mias.mia.get_mias', return_value={SHA1_MIA: {}}):
        mark_mias(dat_file=str(dat_file))
    content = dat_file.read_text()
    assert f'sha1="{SHA1_MIA}" mia="yes"' in content
    assert f'sha1="{SHA1_OK}" mia="yes"' not in content
    assert 'Dumped Game' in content
