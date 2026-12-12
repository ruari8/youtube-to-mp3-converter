"""Local web UI: `yt2mp3 web`. Standard library only."""

from __future__ import annotations

import argparse
import contextlib
import itertools
import json
import socket
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from yt2mp3 import __version__, engine

MAX_JOBS_KEPT = 50
MAX_BODY = 16 * 1024


@dataclass
class Job:
    id: str
    url: str
    status: str = "running"  # running | done | failed
    title: str | None = None
    message: str = "Starting…"
    percent: float | None = None
    files: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "url": self.url, "status": self.status, "title": self.title,
                "message": self.message, "percent": self.percent, "errors": self.errors,
                "files": [{"name": p.name, "url": f"/files/{self.id}/{i}/{quote(p.name)}"}
                          for i, p in enumerate(self.files)]}


class Jobs:
    def __init__(self, download=engine.download, parallel: int = 2) -> None:
        self.download, self.lock, self.slots = download, threading.Lock(), threading.Semaphore(parallel)
        self.jobs: dict[str, Job] = {}
        self.ids = itertools.count(1)

    def start(self, request: engine.Request) -> Job:
        with self.lock:
            job = Job(str(next(self.ids)), request.url)
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-MAX_JOBS_KEPT]:
                if self.jobs[old].status != "running":
                    del self.jobs[old]
        threading.Thread(target=self._run, args=(job, request), daemon=True).start()
        return job

    def _run(self, job: Job, request: engine.Request) -> None:
        def listen(event: engine.Event) -> None:
            kind = event["type"]
            if kind == "item":
                job.title, job.percent = event.get("title"), None
                job.message = "Downloading…"
            elif kind == "progress":
                job.percent = event.get("percent")
            elif kind == "processing":
                job.message, job.percent = "Converting…", None
            elif kind == "saved":
                job.files.append(Path(event["path"]))
            elif kind == "error" and event["message"] not in job.errors:
                job.errors.append(event["message"])

        with self.slots:
            try:
                result = self.download(request, listen)
                job.files, job.errors = result.files, result.errors
                job.status = "done"
                job.message = f"Saved {len(result.files)} file{'s' * (len(result.files) != 1)}" if result.files \
                    else "Nothing new to download"
            except Exception as error:  # Show any failure in the page rather than losing it in a thread.
                job.status, job.message = "failed", str(error)
            job.percent = None

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)


def make_handler(jobs: Jobs, allowed_hosts: set[str]) -> type[BaseHTTPRequestHandler]:
    page = files("yt2mp3").joinpath("static/index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        server_version = f"yt2mp3/{__version__}"

        def log_message(self, *args: Any) -> None:
            pass

        def host_ok(self) -> bool:
            # Rejects DNS-rebinding pages that point their own domain at this machine.
            return urlparse(f"//{self.headers.get('Host', '')}").hostname in allowed_hosts

        def send_json(self, status: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if not self.host_ok():
                return self.send_error(HTTPStatus.FORBIDDEN)
            path = urlparse(self.path).path
            if path == "/":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                                 "script-src 'unsafe-inline'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(page)
            elif path == "/api/info":
                self.send_json(200, {"version": __version__, "folder": str(engine.default_root()),
                                     "formats": engine.FORMATS, "bitrates": engine.BITRATES})
            elif path == "/api/jobs":
                self.send_json(200, [job.public() for job in jobs.jobs.copy().values()])
            elif path.startswith("/api/jobs/"):
                job = jobs.get(path.removeprefix("/api/jobs/"))
                self.send_json(200, job.public()) if job else self.send_json(404, {"error": "Unknown job."})
            elif path.startswith("/files/"):
                self.send_download(path.split("/"))
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def send_download(self, parts: list[str]) -> None:
            # /files/<job>/<index>/<name>: only files a job reported saving can be fetched.
            job = jobs.get(parts[2]) if len(parts) == 5 else None
            index = int(parts[3]) if job and parts[3].isdigit() else -1
            if not job or not 0 <= index < len(job.files) or not job.files[index].is_file():
                return self.send_error(HTTPStatus.NOT_FOUND)
            target = job.files[index]
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(target.stat().st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(target.name)}")
            self.end_headers()
            with target.open("rb") as source, contextlib.suppress(BrokenPipeError, ConnectionResetError):
                while chunk := source.read(1 << 16):
                    self.wfile.write(chunk)

        def do_POST(self) -> None:
            # JSON-only means a cross-site form or fetch cannot start a download without a CORS preflight.
            if not self.host_ok() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send_error(HTTPStatus.FORBIDDEN)
            if urlparse(self.path).path != "/api/jobs":
                return self.send_error(HTTPStatus.NOT_FOUND)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    raise ValueError("Empty or oversized request.")
                job = jobs.start(parse_job(json.loads(self.rfile.read(size))))
            except (ValueError, TypeError) as error:
                return self.send_json(400, {"error": str(error)})
            self.send_json(202, job.public())

    return Handler


def parse_job(body: Any) -> engine.Request:
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object.")
    url = str(body.get("url", "")).strip()
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Paste a link that starts with https://")
    limit = body.get("limit")
    return engine.Request(
        url, format=str(body.get("format", "auto")), bitrate=int(body.get("bitrate", 192)),
        limit=int(limit) if limit not in (None, "") else None, items=str(body.get("items") or "") or None,
        new_only=body.get("newOnly") is True, subtitles=body.get("subtitles") is True,
        slides=str(body.get("slides") or "") or None, sound=body.get("sound") is not False)


def local_names() -> set[str]:
    """Names and addresses other devices on the network can use to reach this machine."""
    names = {socket.gethostname().lower(), socket.gethostname().lower().removesuffix(".local") + ".local"}
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # No packet is sent; this just picks the LAN interface.
        names.add(probe.getsockname()[0])
    with contextlib.suppress(OSError):
        names.update(info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None))
    return names


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="yt2mp3 web", description="Open the local web UI.")
    parser.add_argument("--host", default="127.0.0.1",
                        help="use 0.0.0.0 to let other devices on your network use it (anyone on it can)")
    parser.add_argument("--port", type=int, default=8008)
    parser.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                        help="another hostname the page may be opened as")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    shared = args.host in ("0.0.0.0", "::")
    allowed = {args.host, "localhost", "127.0.0.1", *args.allow_host} | (local_names() if shared else set())
    server = ThreadingHTTPServer((args.host, args.port), make_handler(Jobs(), allowed))
    address = f"http://{'127.0.0.1' if shared else args.host}:{server.server_port}/"
    print(f"yt2mp3 web UI: {address}  (saving to {engine.default_root()}; Ctrl+C to stop)")
    if shared:
        lan = sorted(name for name in allowed if name[0].isdigit() and name != "127.0.0.1")
        print(f"On your network: {', '.join(f'http://{n}:{server.server_port}/' for n in lan)}")
    if not args.no_browser:
        webbrowser.open(address)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


def entry() -> None:
    """The `yt2mp3-web` command from yt2mp3 1.x."""
    main(sys.argv[1:])
