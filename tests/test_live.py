"""Real downloads from real sites. Sites change often, so these are opt-in: uv run pytest -m live"""

import pytest

from yt2mp3 import engine
from yt2mp3.engine import Request

pytestmark = pytest.mark.live

TIKTOK_VIDEO = "https://www.tiktok.com/@tiktok/video/7717801318034787615"
TIKTOK_SLIDESHOW = "https://www.tiktok.com/@tiktok/photo/7715589198731939103"


def suffixes(result):
    return sorted(path.suffix for path in result.files)


def test_youtube_mp3():
    assert suffixes(engine.download(Request("https://www.youtube.com/watch?v=jNQXAC9IVRw"))) == [".mp3"]


def test_tiktok_video_and_audio():
    assert suffixes(engine.download(Request(TIKTOK_VIDEO))) == [".mp4"]
    assert suffixes(engine.download(Request(TIKTOK_VIDEO, format="mp3"))) == [".mp3"]


def test_tiktok_slideshow_saves_every_image():
    result = engine.download(Request(TIKTOK_SLIDESHOW))
    assert suffixes(result).count(".jpg") >= 2


def test_tiktok_account_latest_and_new_only(isolated_downloads):
    first = engine.download(Request("https://www.tiktok.com/@tiktok", limit=2, new_only=True))
    assert len(first.files) >= 2 and all(p.is_relative_to(isolated_downloads / "TikTok") for p in first.files)
    assert engine.download(Request("https://www.tiktok.com/@tiktok", limit=2, new_only=True)).files == []


def test_tiktok_slideshow_single_slide_without_sound():
    url = "https://www.tiktok.com/@themazziehq/photo/7701048758796061975?is_from_webapp=1&sender_device=pc"
    result = engine.download(Request(url, slides="1", sound=False))
    assert [path.name[-7:] for path in result.files] == [" 01.jpg"]


def test_x_pictures_pick_slots_without_a_login():
    result = engine.download(Request("https://x.com/perrypumas/status/894001459754180609", items="1,-1"))
    assert [path.name[-7:] for path in result.files] == [" 01.jpg", " 04.jpg"]


def test_picture_only_post_on_a_site_yt_dlp_tries_first():
    assert suffixes(engine.download(Request("https://bsky.app/profile/bsky.app/post/3n4xmoj7k2c26"))) == [".jpg"]


def test_link_straight_to_an_x_image():
    [saved] = engine.download(Request("https://pbs.twimg.com/media/DGghkJwUwAAM42D?format=jpg&name=small")).files
    assert (saved.parent.name, saved.name) == ("X", "DGghkJwUwAAM42D.jpg")
