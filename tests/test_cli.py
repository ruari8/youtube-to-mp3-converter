import io
from pathlib import Path

import pytest

from yt2mp3 import cli, engine


def run(monkeypatch, argv, outcome):
    seen = []

    def fake_download(request, listener):
        seen.append(request)
        return outcome(request, listener)

    monkeypatch.setattr(engine, "download", fake_download)
    stderr = io.StringIO()
    monkeypatch.setattr("sys.stderr", stderr)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    return exit_info.value.code, seen, stderr.getvalue()


def test_flags_become_a_request(monkeypatch, tmp_path):
    def ok(request, listener):
        listener({"type": "item", "title": "Song", "index": 1, "count": 2})
        listener({"type": "saved", "path": "/x/Song.mp3"})
        return engine.Result(files=[Path("/x/Song.mp3")])

    code, [request], output = run(monkeypatch, [
        "https://www.tiktok.com/@user", "-f", "mp3", "-b", "320", "-n", "10", "--new-only", "-o", str(tmp_path),
        "--cookies", "safari"], ok)
    assert code == 0
    assert request == engine.Request("https://www.tiktok.com/@user", format="mp3", bitrate=320, limit=10,
                                     new_only=True, output=tmp_path, cookies_from_browser="safari")
    assert "↓ [1/2] Song" in output and "✓ /x/Song.mp3" in output


def test_one_failure_among_several_urls_exits_nonzero_and_shows_each_error_once(monkeypatch):
    def outcome(request, listener):
        if "bad" in request.url:
            listener({"type": "error", "message": "Private video"})
            raise engine.DownloadFailed("Private video")
        return engine.Result(files=[Path("/x/a.mp3")])

    code, seen, output = run(monkeypatch, ["https://youtu.be/good", "https://youtu.be/bad"], outcome)
    assert code == 1 and len(seen) == 2 and output.count("Private video") == 1


def test_partial_collection_failures_are_summarised(monkeypatch):
    code, _, output = run(monkeypatch, ["https://www.tiktok.com/@user"],
                          lambda _r, _listener: engine.Result(files=[Path("/a.mp4")], errors=["one failed"]))
    assert code == 1 and "Saved 1 file(s); 1 failed." in output


def test_invalid_combination_is_explained(monkeypatch):
    code, seen, output = run(monkeypatch, ["https://youtu.be/x", "--subs", "-f", "mp3"], lambda _r, _listener: None)
    assert code == 1 and not seen and "Subtitles are only available for MP4" in output


def test_unknown_format_is_rejected_by_argparse(monkeypatch):
    code, _, output = run(monkeypatch, ["https://youtu.be/x", "-f", "ogg"], lambda _r, _listener: None)
    assert code == 2 and "invalid choice" in output


def test_version_1_flags_still_work(monkeypatch):
    ok = lambda _r, _listener: engine.Result(files=[Path("/a")])  # noqa: E731
    _, [mp4], _ = run(monkeypatch, ["https://youtu.be/x", "--mp4", "--cookies-from-browser", "safari"], ok)
    assert (mp4.format, mp4.cookies_from_browser) == ("mp4", "safari")
    _, [mp3], _ = run(monkeypatch, ["https://youtu.be/x", "-q", "320"], ok)
    assert (mp3.format, mp3.bitrate) == ("auto", 320)
    _, [ig], _ = run(monkeypatch, ["https://www.instagram.com/p/x/", "--ig-index", "1,3"], ok)
    assert ig.items == "1,3"
