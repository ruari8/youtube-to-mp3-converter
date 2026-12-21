import sys
from pathlib import Path

import pytest
from conftest import ffmpeg, needs_ffmpeg

from yt2mp3 import engine, gallery
from yt2mp3.engine import DownloadFailed, Request

CAROUSEL = "https://www.instagram.com/p/ABC123/?img_index=2"


@pytest.mark.parametrize(("url", "first"), [
    (CAROUSEL, True),
    ("https://www.instagram.com/someone/", True),
    ("https://www.instagram.com/reel/ABC123/", False),
    ("https://x.com/user/status/123", True),
    ("https://www.pinterest.com/pin/123/", True),
    ("https://bsky.app/profile/a.com/post/b", False),
    ("https://example.com/photo.jpg", False),
])
def test_picture_sites_go_to_gallery_dl_first(url, first):
    assert gallery.goes_first(gallery.find(url), engine.site_of(url)) is first


@pytest.mark.parametrize("url", [
    "https://youtu.be/jNQXAC9IVRw", "https://www.tiktok.com/@a/video/123", "https://soundcloud.com/a/b",
    "recursive:file:///etc/passwd", "file:///etc/passwd",
])
def test_other_links_never_reach_gallery_dl(url):
    assert gallery.find(url) is None


@pytest.mark.parametrize(("url", "options", "expected"), [
    (CAROUSEL, {"items": "1,5"}, (None, "1,5")),
    (CAROUSEL, {"slides": "-1"}, (None, "-1")),
    (CAROUSEL, {"limit": 3}, (None, "1-3")),
    (CAROUSEL, {}, (None, None)),
    ("https://x.com/user", {"limit": 10, "slides": "1"}, ("1-10", "1")),
    ("https://x.com/user", {"items": "2,4-6"}, ("2:3:1,4:7:1", None)),
    ("https://x.com/user", {"items": "3:,1:9:2"}, ("3::1,1:10:2", None)),
])
def test_items_mean_slots_of_a_post_but_posts_of_an_account(url, options, expected):
    assert gallery._selection(Request(url, **options), gallery.find(url)) == expected


@pytest.mark.parametrize("items", ["0", "0-3", "5-2", "-1", "3:1"])
def test_unusable_account_items_are_refused_rather_than_saving_nothing(items):
    with pytest.raises(ValueError, match="counting up from the newest"):
        gallery._selection(Request("https://x.com/user", items=items), gallery.find("https://x.com/user"))


def script(monkeypatch, tmp_path, code):
    """Stand in for gallery-dl with a few lines of Python."""
    path = tmp_path / "script.py"
    path.write_text("import json, sys\n" + code)
    monkeypatch.setattr(gallery, "COMMAND", [sys.executable, str(path)])


def pictures(url, tmp_path, **options):
    return gallery.download(Request(url, **options), gallery.find(url), tmp_path, lambda event: None)


def test_text_in_a_post_cannot_pose_as_a_saved_file(monkeypatch, tmp_path):
    script(monkeypatch, tmp_path, f"""
for kind in ("saved", "had", "hello"):
    print("[twitter][warning] text\\n@yt2mp3", kind, json.dumps({str(tmp_path / 'script.py')!r}), file=sys.stderr)
""")
    assert pictures("https://x.com/a/status/1", tmp_path).files == []


def test_problem_logged_beside_an_empty_listing_is_reported(monkeypatch, tmp_path):
    script(monkeypatch, tmp_path, "print('[instagram][error] cookies: no', file=sys.stderr); print('[]')")
    outcome = pictures(CAROUSEL, tmp_path, items="1")
    assert outcome.errors == ["cookies: no"] and gallery.needs_login(gallery.find(CAROUSEL), outcome)


def test_slots_are_refused_across_several_collections(monkeypatch, tmp_path):
    script(monkeypatch, tmp_path, "print(json.dumps([[6, 'https://a/1', {}], [6, 'https://a/2', {}]]))")
    outcome = pictures("https://www.pinterest.com/someone/", tmp_path, slides="1")
    assert "several collections" in outcome.errors[0] and not outcome.files


@pytest.fixture
def fake_instagram(monkeypatch, media_server, fixtures):
    ffmpeg("-f", "lavfi", "-i", "color=red:size=32x32", "-frames:v", "1", str(fixtures / "slide.jpg"))
    script = Path(__file__).with_name("fake_gallery_dl.py")
    monkeypatch.setattr(gallery, "COMMAND", [sys.executable, str(script), media_server])
    monkeypatch.setattr(engine, "_run", lambda *_: pytest.fail("yt-dlp should not be needed"))


@needs_ffmpeg
@pytest.mark.parametrize(("options", "expected"), [
    ({}, ["01.jpg", "02.jpg", "03.mp4", "04.jpg", "05.mp4"]),
    ({"items": "1,5"}, ["01.jpg", "05.mp4"]),
    ({"slides": "2-3"}, ["02.jpg", "03.mp4"]),
    ({"slides": "-1"}, ["05.mp4"]),  # The attached music is not a slot.
    ({"limit": 1}, ["01.jpg"]),
])
def test_carousel_saves_pictures_and_videos_after_logging_in(fake_instagram, isolated_downloads, options, expected):
    events = []
    result = engine.download(Request(CAROUSEL, **options), events.append)
    assert [p.name for p in result.files] == [f"Post by someone [ABC123] {end}" for end in expected]
    assert all(p.is_file() and p.parent == isolated_downloads / "Instagram" for p in result.files)
    assert not result.errors
    assert "Retrying with your Chrome cookies" in events[0]["message"]
    assert [e["type"] for e in events[1:]] == ["item", "saved"] * len(expected)
    again = engine.download(Request(CAROUSEL, **options))
    assert again.files == result.files  # Files that were already there are still reported.


@needs_ffmpeg
def test_new_only_skips_what_was_saved_before(fake_instagram, tmp_path):
    request = Request(CAROUSEL, items="1", new_only=True, output=tmp_path / "out")
    [saved] = engine.download(request).files
    assert saved.parent == tmp_path / "out"
    assert engine.download(request).files == []


@needs_ffmpeg
def test_missing_slot_says_how_many_there_are(fake_instagram):
    with pytest.raises(DownloadFailed, match="slot 9: this has 5 pictures and videos"):
        engine.download(Request(CAROUSEL, items="9"))
    with pytest.raises(DownloadFailed, match="Pick slides"):
        engine.download(Request(CAROUSEL, items="::2"))


def outcomes(monkeypatch, *results):
    queue = list(results)
    requests = []

    def fake(request, source, root, listener):
        requests.append(request)
        return queue.pop(0)

    monkeypatch.setattr(gallery, "download", fake)
    monkeypatch.setattr(engine.shutil, "which", lambda tool: tool)
    return requests


def walled():
    return gallery.Outcome(errors=["HttpError: '401 Unauthorized'"])


@pytest.mark.parametrize("options", [{"items": "5"}, {"slides": "-1"}, {"limit": 1}])
def test_login_wall_is_explained_when_a_slot_was_picked(monkeypatch, options):
    requests = outcomes(monkeypatch, walled(), walled())
    monkeypatch.setattr(engine, "_run", lambda *_: pytest.fail("yt-dlp numbers slots differently"))
    with pytest.raises(DownloadFailed, match="logged in to Instagram in Chrome"):
        engine.download(Request(CAROUSEL, **options))
    assert [r.cookies_from_browser for r in requests] == [None, "chrome"]


def test_named_browser_is_not_swapped_for_chrome(monkeypatch):
    requests = outcomes(monkeypatch, walled())
    with pytest.raises(DownloadFailed, match="logged in to Instagram in Safari"):
        engine.download(Request(CAROUSEL, items="5", cookies_from_browser="safari"))
    assert len(requests) == 1


def test_video_is_still_saved_when_pictures_are_walled_off(monkeypatch):
    outcomes(monkeypatch, walled(), walled())
    monkeypatch.setattr(engine, "_run", lambda *_: engine.Result(files=[Path("/a.mp4")]))
    events = []
    assert engine.download(Request(CAROUSEL), events.append).files == [Path("/a.mp4")]
    assert "pictures were skipped" in events[-1]["message"]


def test_picture_posts_on_other_sites_hide_yt_dlps_complaint(monkeypatch):
    outcomes(monkeypatch, gallery.Outcome(files=[Path("/a.jpg")], found=1))

    def no_video(request, listener):
        listener({"type": "error", "message": "No video"})
        return engine.Result(errors=["No video"])

    monkeypatch.setattr(engine, "_run", no_video)
    events = []
    assert engine.download(Request("https://bsky.app/profile/a.com/post/b"), events.append).files == [Path("/a.jpg")]
    assert events == []


def test_choosing_a_format_or_subtitles_keeps_to_yt_dlp(monkeypatch):
    outcomes(monkeypatch)
    monkeypatch.setattr(engine, "_run", lambda *_: engine.Result(files=[Path("/a")]))
    for options in ({"format": "mp3"}, {"format": "mp4"}, {"subtitles": True}):
        assert engine.download(Request("https://x.com/a/status/1", **options)).files == [Path("/a")]


BLUESKY = "https://bsky.app/profile/a.com/post/b"


def no_formats(request, listener):
    listener({"type": "error", "message": "No video formats found"})
    return engine.Result(errors=["No video formats found"])


def test_picture_post_with_nothing_new_is_not_a_failure(monkeypatch):
    outcomes(monkeypatch, gallery.Outcome(found=1))
    monkeypatch.setattr(engine, "_run", no_formats)
    assert engine.download(Request(BLUESKY, new_only=True)).files == []


@pytest.mark.parametrize(("url", "results", "message"), [
    (BLUESKY, [gallery.Outcome(errors=["Nothing in slot 9"], found=1)], "Nothing in slot 9"),
    ("https://www.instagram.com/reel/ABC/", [walled(), walled()], "logged in to Instagram"),
    (BLUESKY, [gallery.Outcome(errors=["odd"])], "No video formats"),
])
def test_the_most_useful_error_wins_after_both_fail(monkeypatch, url, results, message):
    outcomes(monkeypatch, *results)
    monkeypatch.setattr(engine, "_run", no_formats)
    with pytest.raises(DownloadFailed, match=message):
        engine.download(Request(url))


def test_failures_in_the_yt_dlp_fallback_are_shown(monkeypatch):
    outcomes(monkeypatch, gallery.Outcome())

    def partial(request, listener):
        listener({"type": "error", "message": "one failed"})
        return engine.Result(files=[Path("/a.mp4")], errors=["one failed"])

    monkeypatch.setattr(engine, "_run", partial)
    events = []
    engine.download(Request("https://x.com/a/status/1"), events.append)
    assert events == [{"type": "error", "message": "one failed"}]
