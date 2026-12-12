#!/usr/bin/env python3
"""Run the Sound Cut editor locally: python3 soundcut/scripts/serve.py, then open http://127.0.0.1:8009/

Serves the editor, the saved sound pack (with byte ranges so video can seek) and
accepts audio files dropped into the page. Nothing is uploaded anywhere.
"""
import argparse
import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import pack


def safe_join(base: Path, relative: str) -> Path | None:
    target = (base / relative.lstrip('/')).resolve()
    return target if target.is_relative_to(base.resolve()) and target.is_file() else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path in ('/', '/index.html'):
            target = pack.FRONTEND / 'index.html'
        elif path.startswith('/assets/trimmer/'):
            target = safe_join(pack.FRONTEND / 'assets', path.removeprefix('/assets/trimmer/'))
        elif path.startswith('/media/'):
            target = safe_join(pack.PACK, path.removeprefix('/media/'))
        elif path == '/api/audio-library':
            data = json.dumps(pack.load()).encode()
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)
            return
        else:
            target = None
        if not target:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.serve_file(target)

    do_HEAD = do_GET

    def serve_file(self, file_path: Path):
        size = file_path.stat().st_size
        start, end = 0, size - 1
        byte_range = self.headers.get('Range') if self.command == 'GET' else None
        if byte_range:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', byte_range)
            try:
                if not match or not any(match.groups()) or size == 0:
                    raise ValueError
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    if int(last) <= 0:
                        raise ValueError
                    start = max(0, size - int(last))
                if start > end or start >= size:
                    raise ValueError
            except ValueError:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
        self.send_response(HTTPStatus.PARTIAL_CONTENT if byte_range else HTTPStatus.OK)
        self.send_header('Content-Type', mimetypes.guess_type(file_path.name)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Accept-Ranges', 'bytes')
        if byte_range:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command == 'HEAD':
            return
        try:
            with file_path.open('rb') as source:
                source.seek(start)
                remaining = end - start + 1
                while remaining and (chunk := source.read(min(65536, remaining))):
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Seeking or switching videos cancels the previous request.


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8009)
    args = parser.parse_args()
    print(f'Sound Cut: http://127.0.0.1:{args.port}/  (pack: {pack.PACK})')
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
