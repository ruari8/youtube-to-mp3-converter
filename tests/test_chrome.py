import base64
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ffmpeg, needs_ffmpeg

from yt2mp3 import chrome, engine, media

ROOT = Path(__file__).resolve().parents[1]
REQUEST = {"action": "download", "url": "https://www.youtube.com/watch?v=BaW_jenozKc", "format": "mp3",
           "quality": "192"}


def test_extension_id_matches_the_manifest_key():
    key = json.loads((ROOT / "extension/manifest.json").read_text())["key"]
    digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) == chrome.EXTENSION_ID


def test_canonical_url_drops_playlists_and_timestamps():
    request, clip = chrome.parse_download({**REQUEST, "url": "https://youtu.be/BaW_jenozKc?list=PL123&t=20"})
    assert request.url == REQUEST["url"] and clip is None


@pytest.mark.parametrize("update", [
    {"url": "https://youtube.com.attacker.test/watch?v=BaW_jenozKc"}, {"url": "file:///etc/passwd"},
    {"url": "https://www.youtube.com/playlist?list=abc"}, {"url": "https://www.youtube.com:8443/watch?v=BaW_jenozKc"},
    {"format": "exe"}, {"format": "auto"}, {"quality": "192; open /tmp"}, {"quality": "999"},
    {"subtitles": "yes"}, {"subtitles": True}, {"clip": {"start": 2, "end": 1}}, {"clip": {"start": -1, "end": 1}},
    {"clip": {"start": 0, "end": float("inf")}}, {"clip": {"start": True, "end": 4}}, {"clip": [0, 1]},
])
def test_rejects_invalid_requests(update):
    with pytest.raises(ValueError):
        chrome.parse_download({**REQUEST, **update})


def test_reveal_only_works_inside_the_download_folder():
    with pytest.raises(ValueError):
        chrome.handle({"action": "reveal", "path": __file__}, lambda _: None)


def test_native_protocol_over_a_real_pipe():
    wire = b""
    for message in [{"action": "ping"}, {**REQUEST, "url": "https://invalid.test"}, ["not", "an", "object"]]:
        encoded = json.dumps(message).encode()
        wire += struct.pack("=I", len(encoded)) + encoded
    process = subprocess.run([sys.executable, "-m", "yt2mp3.chrome"], input=wire, capture_output=True, check=True)
    stream = io.BytesIO(process.stdout)
    ping = chrome.read_message(stream)
    assert ping["status"] in ("ready", "error") and ping["folder"].endswith("YouTube")
    assert chrome.read_message(stream)["status"] == "error"
    assert chrome.read_message(stream)["message"] == "Expected a message object."
    assert chrome.read_message(stream) is None


def test_installer_writes_a_launcher_and_a_locked_down_manifest(tmp_path):
    manifest = chrome.install(tmp_path / "hosts", tmp_path / "support/chrome-native-host")
    data = json.loads(manifest.read_text())
    assert data["allowed_origins"] == [f"chrome-extension://{chrome.EXTENSION_ID}/"]
    launcher = Path(data["path"])
    assert launcher.stat().st_mode & 0o111 and "-m yt2mp3.chrome" in launcher.read_text()


def fake_engine(monkeypatch, source: Path, captions: str | None = None):
    """Stand in for yt-dlp: 'download' by copying a fixture into the requested folder."""
    requests = []

    def download(request, listener):
        requests.append(request)
        listener({"type": "progress", "percent": 50.0})
        listener({"type": "processing"})
        print("stray output must not corrupt Chrome's protocol")
        target = request.output / f"My video [BaW_jenozKc].{request.resolved_format()}"
        shutil.copyfile(source.with_suffix(target.suffix), target)
        if captions:
            (request.output / "My video [BaW_jenozKc].en.srt").write_text(captions)
        return engine.Result(files=[target])

    monkeypatch.setattr(engine, "download", download)
    return requests


@needs_ffmpeg
@pytest.mark.parametrize("fmt", ["mp3", "flac", "mp4"])
def test_full_clip_and_repeat_downloads(monkeypatch, fixtures, fmt):
    requests = fake_engine(monkeypatch, fixtures / "fixture.mp4")
    sent = []
    chrome.handle({**REQUEST, "format": fmt}, sent.append)
    full = Path(sent[-1]["path"])
    assert full.read_bytes() == (fixtures / f"fixture.{fmt}").read_bytes()
    assert {"status": "working", "message": "Downloading source…", "percent": 50} in sent

    chrome.handle({**REQUEST, "format": fmt, "clip": {"start": 1.456, "end": 2.789}}, sent.append)
    clip = Path(sent[-1]["path"])
    assert clip.name == f"My video [BaW_jenozKc] [1.456-2.789s].{fmt}"
    assert media.duration(clip) == pytest.approx(1.333, abs=0.0001 if fmt == "flac" else 0.1)
    # Audio clips are cut from a lossless download so they are only encoded once.
    assert requests[-1].format == ("mp4" if fmt == "mp4" else "flac")

    chrome.handle({**REQUEST, "format": fmt}, sent.append)
    duplicate = Path(sent[-1]["path"])
    assert duplicate.name == f"My video [BaW_jenozKc] (2).{fmt}" and duplicate.read_bytes() == full.read_bytes()
    assert not list(chrome.output_folder().glob(".yt2mp3-*"))


@needs_ffmpeg
def test_clip_beyond_source_fails(fixtures, tmp_path):
    with pytest.raises(ValueError, match="must fit"):
        media.render(fixtures / "fixture.mp4", tmp_path / "out.mp4", clip=media.Clip(1, 20))


@needs_ffmpeg
def test_burned_subtitles_stay_in_sync_in_full_video_and_clip(monkeypatch, tmp_path):
    black = tmp_path / "black.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=black:size=480x270:rate=30", "-t", "4", "-c:v", "libx264", str(black))
    captions = ("1\n00:00:00,200 --> 00:00:01,500\nAcross the cut\n\n2\n00:00:02,200 --> 00:00:02,600\n"
                "Inside the clip\n\n3\n00:00:03,200 --> 00:00:03,700\nAfter the clip\n")
    fake_engine(monkeypatch, black, captions)

    def has_text(path, seconds):
        frame = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(path), "-frames:v", "1",
                                "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        assert len(frame) == 480 * 270
        return sum(pixel > 180 for pixel in frame) > 20

    for clip, expected in [(None, [(0.4, True), (1.8, False), (2.4, True), (3.4, True)]),
                           ({"start": 1, "end": 3}, [(0.1, True), (0.8, False), (1.4, True), (1.8, False)])]:
        sent = []
        chrome.handle({**REQUEST, "format": "mp4", "subtitles": True, "clip": clip}, sent.append)
        saved = Path(sent[-1]["path"])
        assert "[subtitles]" in saved.name
        assert [has_text(saved, s) for s, _ in expected] == [visible for _, visible in expected]
        assert media.duration(saved) == pytest.approx(2 if clip else 4, abs=0.1)


@needs_ffmpeg
def test_missing_subtitles_never_save_an_uncaptioned_video(monkeypatch, fixtures):
    fake_engine(monkeypatch, fixtures / "fixture.mp4")
    with pytest.raises(RuntimeError, match="subtitles could not be downloaded"):
        chrome.handle({**REQUEST, "format": "mp4", "subtitles": True}, lambda _: None)
    assert list(chrome.output_folder().iterdir()) == []


@needs_ffmpeg
def test_failed_download_leaves_nothing_behind(monkeypatch):
    def fail(request, listener):
        raise engine.DownloadFailed("Source unavailable")
    monkeypatch.setattr(engine, "download", fail)
    with pytest.raises(engine.DownloadFailed, match="Source unavailable"):
        chrome.handle(REQUEST, lambda _: None)
    assert list(chrome.output_folder().iterdir()) == []
