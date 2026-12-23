"""A local HTTP server: no test reads a real site."""
import io
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def make_zip(**files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


class Site:
    """``pages``: path → a list of (status, headers, body); the last one repeats."""

    def __init__(self):
        self.pages, self.seen = {}, []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                site.seen.append((self.path, self.headers['User-Agent']))
                answers = site.pages.get(self.path, [(404, {}, b'')])
                status, headers, body = answers.pop(0) if len(answers) > 1 else answers[0]
                self.send_response(status)
                for name, value in ({'Content-Length': str(len(body))} | headers).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()

    def add(self, path, body=b'', status=200, **headers):
        self.pages.setdefault(path, []).append(
            (status, {name.replace('_', '-'): value for name, value in headers.items()}, body))
        return f'http://127.0.0.1:{self.server.server_port}{path}'


@pytest.fixture
def site():
    site = Site()
    yield site
    site.server.shutdown()
    site.server.server_close()
