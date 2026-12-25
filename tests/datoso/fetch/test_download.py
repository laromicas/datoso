"""Downloads (3b): names, retries, failures that leave no file, the optional tools."""
import subprocess
from pathlib import Path

import pytest

from datoso.errors import DownloadError
from datoso.fetch.download import Downloader, base_name, header_name


@pytest.fixture
def downloader():
    return Downloader(retries=2, pause=0, timeout=5)


@pytest.mark.parametrize(('header', 'expected'), [
    ('attachment; filename="Sony - PlayStation (2026).zip"', 'Sony - PlayStation (2026).zip'),
    ("attachment; filename*=UTF-8''Pok%C3%A9mon.dat", 'Pokémon.dat'),
    ('attachment; filename="Pok\xc3\xa9mon.dat"', 'Pokémon.dat'),  # UTF-8 sent raw, read as latin-1
    ('attachment; filename="../../etc/passwd"', 'passwd'),
    ('attachment; filename="C:\\\\temp\\\\x.dat"', 'x.dat'),
    ('attachment; filename=".."', None),
    ('inline', None),
])
def test_header_name(header, expected):
    assert header_name({'Content-Disposition': header}) == expected


def test_names(site, downloader, tmp_path):
    named = site.add('/datfile/psx/', b'x', Content_Disposition='attachment; filename="psx.zip"')
    plain = site.add('/files/A%20B.dat?x=1', b'y')
    assert downloader.get(named, tmp_path).name == 'psx.zip'
    assert downloader.get(plain, tmp_path).name == 'A B.dat'
    assert downloader.get(named, tmp_path, 'mine.zip').read_bytes() == b'x'
    assert base_name('a/') is None
    assert site.seen[0][1].startswith('datoso/')
    with pytest.raises(DownloadError, match='no file name'):
        downloader.get(site.add('/', b'x'), tmp_path)


def test_progress(site, tmp_path):
    seen = []
    Downloader(report=seen.append).get(site.add('/a.dat', b'x' * 10), tmp_path)
    assert [(p.label, p.done, p.total, p.finished, p.state) for p in seen] == [
        ('a.dat', 0, 10, False, 'Downloading'), ('a.dat', 10, 10, False, 'Downloading'),
        ('a.dat', 10, 10, True, 'Downloading'), ('a.dat', 10, 10, True, 'Done')]


def test_a_busy_or_broken_server_is_tried_again(site, downloader, tmp_path):
    url = site.add('/a.dat', status=503, Retry_After='0')
    site.add('/a.dat', b'half', Content_Length='100')
    site.add('/a.dat', b'whole')
    assert downloader.get(url, tmp_path).read_bytes() == b'whole'
    assert len(site.seen) == 3


@pytest.mark.parametrize(('answer', 'tries', 'error'), [
    ({'status': 404}, 1, 'HTTP 404'),
    ({'status': 500}, 3, 'HTTP 500'),
    ({'body': b''}, 1, 'empty'),
    ({'body': b'half', 'Content_Length': '100'}, 3, 'IncompleteRead'),
])
def test_a_failure_is_a_download_error_and_leaves_no_file(site, downloader, tmp_path, answer, tries, error):
    with pytest.raises(DownloadError, match=error):
        downloader.get(site.add('/a.dat', **answer), tmp_path)
    assert len(site.seen) == tries
    assert not list(tmp_path.iterdir())


def test_no_server_and_no_http(downloader, tmp_path):
    with pytest.raises(DownloadError):
        Downloader(retries=1, pause=0, timeout=0.2).get('http://127.0.0.1:1/a.dat', tmp_path)
    with pytest.raises(DownloadError, match='not an http'):
        downloader.get('file:///etc/passwd', tmp_path)


@pytest.mark.parametrize('tool', ['wget', 'curl', 'aria2c'])
def test_tools(site, tmp_path, monkeypatch, tool):
    calls = []

    def run(args, **_kwargs):
        calls.append(args)
        name = args[args.index('-o' if tool != 'wget' else '-O') + 1]
        (tmp_path / Path(name).name).write_bytes(b'z')
        return subprocess.CompletedProcess(args, 0, '', '')
    monkeypatch.setattr('datoso.fetch.download.shutil.which', lambda name: name)
    monkeypatch.setattr('datoso.fetch.download.subprocess.run', run)
    url = site.add('/x/', b'z', Content_Disposition='attachment; filename="x.zip"')
    assert Downloader(tool).get(url, tmp_path).read_bytes() == b'z'  # the name comes from the server
    assert [path.name for path in tmp_path.iterdir()] == ['x.zip']
    assert calls[0][0] == tool
    assert calls[0][-1] == url


def test_a_tool_that_fails_or_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr('datoso.fetch.download.shutil.which', lambda _name: None)
    with pytest.raises(DownloadError, match='not installed'):
        Downloader('curl').get('http://x/a', tmp_path, 'a')
    monkeypatch.setattr('datoso.fetch.download.shutil.which', lambda name: name)
    monkeypatch.setattr('datoso.fetch.download.subprocess.run',
                        lambda args, **_kwargs: subprocess.CompletedProcess(args, 22, '', 'curl: (22) 404\n'))
    with pytest.raises(DownloadError, match=r'code 22: curl: \(22\) 404'):
        Downloader('curl', retries=1, pause=0).get('http://x/a', tmp_path, 'a')
