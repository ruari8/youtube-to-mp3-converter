import json
import subprocess
from pathlib import Path

import pytest
import yt_dlp
from conftest import ffmpeg, needs_ffmpeg

from yt2mp3 import engine, slideshow
from yt2mp3.engine import Request


def postprocessors(request: Request) -> list[str]:
    return [pp["key"] for pp in engine.yt_dlp_options(request)["postprocessors"]]


@pytest.mark.parametrize(("url", "expected"), [
    ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "mp3"),
    ("https://youtu.be/jNQXAC9IVRw", "mp3"),
    ("https://www.youtube.com/playlist?list=PL590L5WQmH8fJ54F369BLDSqIwcs-TCfs", "mp3"),
    ("https://soundcloud.com/artist/track", "mp3"),
    ("https://www.tiktok.com/@user/video/7717801318034787615", "mp4"),
    ("https://x.com/user/status/1234567890", "mp4"),
    ("https://www.instagram.com/p/ABC123/", "mp4"),
    ("https://example.com/video.mp4", "mp4"),
])
def test_auto_format_follows_the_site(url, expected):
    assert Request(url).resolved_format() == expected


def test_tiktok_photo_links_are_rewritten_to_the_equivalent_video_link():
    assert Request(" https://www.tiktok.com/@user/photo/7715589198731939103?lang=en ").url == \
        "https://www.tiktok.com/@user/video/7715589198731939103?lang=en"
    assert engine.site_of(Request("https://www.tiktok.com/@user/photo/7715589198731939103").url) == "TikTok"


def test_short_links_that_resolve_to_photo_posts_are_retried(monkeypatch):
    urls = []

    def fake_run(request, listener):
        urls.append(request.url)
        if "vm.tiktok" in request.url:
            return engine.Result(errors=["Unsupported URL: https://www.tiktok.com/@a/photo/123?x=1"])
        return engine.Result(files=[Path("/a 01.jpg")])

    monkeypatch.setattr(engine, "_run", fake_run)
    engine.download(Request("https://vm.tiktok.com/ZMabc/"))
    assert urls == ["https://vm.tiktok.com/ZMabc/", "https://www.tiktok.com/@a/video/123"]


def test_sites_are_matched_by_extractor_not_by_substring():
    # The old code sent anything containing "x.com" (dropbox.com, netflix.com…) to the Twitter path.
    assert engine.site_of("https://www.dropbox.com/s/abc/song.mp3") != "Twitter"
    assert engine.site_of("https://x.com/user/status/1234567890") == "Twitter"
    assert engine.site_of("https://www.tiktok.com/@tiktok") == "TikTokUser"


@pytest.mark.parametrize("bad", [
    {"format": "exe"}, {"bitrate": 999}, {"limit": 0}, {"format": "mp3", "subtitles": True},
    {"items": "abc"}, {"items": "1,,2"}, {"cookies_from_browser": "brave2"}, {"slides": "first"},
])
def test_invalid_requests_are_rejected(bad):
    with pytest.raises(ValueError):
        Request("https://youtu.be/jNQXAC9IVRw", **bad)


def test_audio_is_converted_tagged_and_given_cover_art():
    options = engine.yt_dlp_options(Request("https://youtu.be/jNQXAC9IVRw", format="mp3", bitrate=320))
    extract = options["postprocessors"][0]
    assert extract == {**extract, "key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}
    assert postprocessors(Request("https://youtu.be/x", format="mp3"))[1:3] == ["FFmpegMetadata", "EmbedThumbnail"]
    assert "EmbedThumbnail" not in postprocessors(Request("https://youtu.be/x", format="wav"))
    assert options["noplaylist"] and options["ignoreerrors"] and options["final_ext"] == "mp3"


def test_video_merges_to_mp4_with_optional_subtitles():
    options = engine.yt_dlp_options(Request("https://x.com/a/status/1", format="mp4", subtitles=True))
    assert options["merge_output_format"] == "mp4"
    assert options["writesubtitles"] and options["writeautomaticsub"]
    assert {"FFmpegSubtitlesConvertor", "FFmpegEmbedSubtitle"} <= set(postprocessors(
        Request("https://x.com/a/status/1", format="mp4", subtitles=True)))


def test_collections_limit_pick_and_archive(tmp_path):
    url = "https://www.tiktok.com/@tiktok"
    assert engine.yt_dlp_options(Request(url, limit=10))["playlist_items"] == "1:10"
    assert engine.yt_dlp_options(Request(url, limit=10, items="2,4-6"))["playlist_items"] == "2,4-6"
    options = engine.yt_dlp_options(Request(url, new_only=True, output=tmp_path))
    assert options["download_archive"] == str(tmp_path / ".yt2mp3-archive-mp4.txt")
    assert Request(url, cookies_from_browser="chrome:Profile 1").cookies_from_browser == "chrome:Profile 1"
    assert options["outtmpl"]["default"].startswith(str(tmp_path))


def test_default_location_groups_by_site_and_collection(isolated_downloads):
    template = engine.yt_dlp_options(Request("https://youtu.be/x"))["outtmpl"]["default"]
    assert template == str(isolated_downloads / "%(yt2mp3_site)s/%(playlist_title|)s/%(title).150B [%(id)s].%(ext)s")


def test_best_english_subtitle_prefers_creator_then_original_english():
    tracks = {"en": [{}], "en-GB": [{}], "en-orig": [{}]}
    info = {"subtitles": {"en-GB": [{}]}, "automatic_captions": tracks,
            "requested_subtitles": {lang: {"ext": "srt"} for lang in tracks}}
    engine._keep_best_english_subtitle(info)
    assert list(info["requested_subtitles"]) == ["en-GB"]
    info = {"automatic_captions": tracks, "requested_subtitles": {lang: {"ext": "srt"} for lang in tracks}}
    engine._keep_best_english_subtitle(info)
    assert list(info["requested_subtitles"]) == ["en-orig"]
    with pytest.raises(yt_dlp.utils.ExtractorError, match="no English subtitles"):
        engine._keep_best_english_subtitle({"subtitles": {"es": [{}]}, "requested_subtitles": {}})


def test_bot_check_retries_once_with_browser_cookies(monkeypatch):
    calls = []

    def fake_run(request, listener):
        calls.append(request.cookies_from_browser)
        if request.cookies_from_browser:
            return engine.Result(files=[Path("/tmp/a.mp3")])
        return engine.Result(errors=["Sign in to confirm you're not a bot"])

    monkeypatch.setattr(engine, "_run", fake_run)
    events = []
    result = engine.download(Request("https://youtu.be/x"), events.append)
    assert calls == [None, "chrome"]
    assert result.files == [Path("/tmp/a.mp3")] and not result.errors
    assert events[0]["type"] == "warning"


def test_bot_check_failure_explains_vpns(monkeypatch):
    bot = engine.Result(errors=["Sign in to confirm you're not a bot"])
    monkeypatch.setattr(engine, "_run", lambda _r, _listener: bot)
    with pytest.raises(engine.DownloadFailed, match="VPN"):
        engine.download(Request("https://youtu.be/x", cookies_from_browser="safari"))


def test_new_only_with_nothing_new_is_not_a_failure(monkeypatch):
    monkeypatch.setattr(engine, "_run", lambda _r, _listener: engine.Result())
    assert engine.download(Request("https://www.tiktok.com/@tiktok", new_only=True)).files == []
    with pytest.raises(engine.DownloadFailed, match="Nothing was downloaded"):
        engine.download(Request("https://www.tiktok.com/@tiktok"))


def test_slideshow_image_urls_keep_slide_order_and_mirrors():
    post = {"imagePost": {"images": [{"imageURL": {"urlList": ["https://a/1.jpeg", "https://b/1.jpeg"]}},
                                     {"imageURL": {"urlList": []}},
                                     {"imageURL": {"urlList": ["https://a/2.jpeg"]}}]}}
    assert slideshow.image_urls(post) == [["https://a/1.jpeg", "https://b/1.jpeg"], ["https://a/2.jpeg"]]
    assert slideshow.image_urls({}) == []


def test_errors_are_plain_text_even_in_a_colour_terminal():
    assert engine.yt_dlp_options(Request("https://youtu.be/x"))["color"] == {"stdout": "never", "stderr": "never"}


def test_missing_ffmpeg_is_explained(monkeypatch):
    monkeypatch.setattr(engine.shutil, "which", lambda tool: None)
    with pytest.raises(engine.DownloadFailed, match="brew install ffmpeg"):
        engine.download(Request("https://youtu.be/x"))


def test_failed_cookie_retry_keeps_the_bot_check_advice(monkeypatch):
    def fake_run(request, listener):
        if request.cookies_from_browser:
            return engine.Result(errors=["Could not copy Chrome cookie database"])
        return engine.Result(errors=["Sign in to confirm you're not a bot"])

    monkeypatch.setattr(engine, "_run", fake_run)
    with pytest.raises(engine.DownloadFailed, match="(?s)not a bot.*VPN"):
        engine.download(Request("https://youtu.be/x"))


def test_retry_does_not_list_a_file_twice(monkeypatch):
    first = engine.Result(files=[Path("/a.mp3")], errors=["Sign in to confirm you're not a bot"])
    second = engine.Result(files=[Path("/a.mp3"), Path("/b.mp3")])
    monkeypatch.setattr(engine, "_run", lambda request, _l: second if request.cookies_from_browser else first)
    assert engine.download(Request("https://youtu.be/x")).files == [Path("/a.mp3"), Path("/b.mp3")]


def test_live_streams_are_refused_with_a_reason():
    result = engine.Result()
    check = engine._match_filter(result, lambda event: None)
    assert check({"title": "Launch", "is_live": True})
    assert check({"title": "Launch", "live_status": "is_live"}, incomplete=True)
    assert result.errors == ["Launch is live. Download it once the stream has ended."]
    assert check({"title": "VOD", "live_status": "was_live"}) is None


@pytest.fixture
def fake_tiktok(monkeypatch, media_server, fixtures):
    """A TikTok photo post served from the local test server, so the real yt-dlp pipeline runs offline."""
    ffmpeg("-f", "lavfi", "-i", "color=red:size=32x32", "-frames:v", "1", str(fixtures / "slide.jpg"))
    from yt_dlp.extractor.tiktok import TikTokIE

    slides = [{"imageURL": {"urlList": [f"{media_server}/missing.jpg", f"{media_server}/slide.jpg"]}},
              {"imageURL": {"urlList": [f"{media_server}/slide.jpg"]}}]

    def post(with_sound, count=2):
        def extract(self, url):
            formats = [{"format_id": "audio", "url": f"{media_server}/fixture.mp3", "ext": "mp3",
                        "vcodec": "none", "acodec": "mp3"}] if with_sound else []
            # The cover yt-dlp embeds into the soundtrack; as a .jpg it is named <stem>.jpg on disk.
            return {"id": "7700000000000000001", "title": "Slides", "formats": formats,
                    "thumbnail": f"{media_server}/slide.jpg"}
        monkeypatch.setattr(TikTokIE, "_real_extract", extract)
        images = {"imagePost": {"images": slides[:count]}}
        monkeypatch.setattr(TikTokIE, "_extract_web_data_and_status", lambda *_: (images, 0), raising=False)

    return post


@pytest.mark.parametrize(("spec", "expected"), [
    (None, [1, 2, 3, 4, 5]), ("1,5", [1, 5]), ("2-4", [2, 3, 4]), ("4-", [4, 5]), ("-1", [5]),
    ("1, 1, 9", [1]), ("5,1", [5, 1]),
])
def test_slide_picking(spec, expected):
    assert slideshow.pick(spec, 5) == expected


def test_items_on_a_single_tiktok_post_mean_slides():
    request = Request("https://www.tiktok.com/@a/photo/7700000000000000001", items="1,5")
    assert (request.slides, request.items) == ("1,5", None)
    with pytest.raises(ValueError, match="Pick slides"):
        Request("https://www.tiktok.com/@a/photo/7700000000000000001", items="2:10")
    assert Request("https://www.tiktok.com/@a", items="1,5").items == "1,5"


@needs_ffmpeg
@pytest.mark.parametrize(("with_sound", "options", "expected"), [
    (True, {}, [" 01.jpg", " 02.jpg", ".mp3"]),
    (True, {"format": "mp3"}, [" 01.jpg", " 02.jpg", ".mp3"]),
    (True, {"slides": "-1", "sound": False}, [" 02.jpg"]),
    (False, {}, [" 01.jpg", " 02.jpg"]),
    (True, {"count": 1}, [" 01.jpg", ".mp3"]),  # A lone slide must not collide with the soundtrack's cover.
])
def test_slideshow_saves_images_and_sound_offline(fake_tiktok, with_sound, options, expected):
    options = dict(options)
    fake_tiktok(with_sound, options.pop("count", 2))
    fmt = options.get("format", "auto")
    url = "https://www.tiktok.com/@a/photo/7700000000000000001"
    result = engine.download(Request(url, new_only=True, **options))
    names = sorted(path.name for path in result.files)
    assert names == sorted(f"Slides [7700000000000000001]{end}" for end in expected)
    assert all(path.is_file() for path in result.files)
    again = engine.download(Request("https://www.tiktok.com/@a/video/7700000000000000001", format=fmt, new_only=True))
    assert again.files == []


@needs_ffmpeg
@pytest.mark.parametrize("fmt", ["mp3", "flac", "mp4"])
def test_real_download_and_conversion_offline(media_server, isolated_downloads, fmt):
    events = []
    result = engine.download(Request(f"{media_server}/fixture.mp4", format=fmt), events.append)
    [saved] = result.files
    assert saved.suffix == f".{fmt}" and saved.parent == isolated_downloads / "Web"
    assert saved.is_relative_to(isolated_downloads)
    codecs = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(saved)]))["streams"]
    assert {"mp3": "mp3", "flac": "flac", "mp4": "h264"}[fmt] in {s["codec_name"] for s in codecs}
    assert [e["type"] for e in events if e["type"] in ("item", "saved")] == ["item", "saved"]


@needs_ffmpeg
def test_missing_media_raises_a_readable_error(media_server):
    with pytest.raises(engine.DownloadFailed, match="404"):
        engine.download(Request(f"{media_server}/missing.mp4", format="mp3"))
