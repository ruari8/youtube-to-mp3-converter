import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg required")


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> Path:
    """A 4-second test video with a tone, plus MP3 and FLAC copies."""
    root = tmp_path_factory.mktemp("fixtures")
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30", "-f", "lavfi",
           "-i", "sine=frequency=440:sample_rate=44100", "-t", "4", "-c:v", "libx264", "-c:a", "aac",
           str(root / "fixture.mp4"))
    for fmt in ("mp3", "flac"):
        ffmpeg("-i", str(root / "fixture.mp4"), "-vn", str(root / f"fixture.{fmt}"))
    return root


@pytest.fixture
def media_server(fixtures):
    """Serves the fixture folder over HTTP so yt-dlp can download it for real, offline."""
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(fixtures)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def isolated_downloads(tmp_path, monkeypatch) -> Path:
    """Never write into the real ~/Downloads during tests."""
    root = tmp_path / "downloads"
    monkeypatch.setenv("YT2MP3_DIR", str(root))
    return root
