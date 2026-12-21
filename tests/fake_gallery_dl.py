"""Runs the real gallery-dl against a canned Instagram post. Usage: fake_gallery_dl.py MEDIA_SERVER [gallery-dl args]

The post is a carousel of picture, picture, video, picture, video, with music attached.
"""
import sys

from gallery_dl import main
from gallery_dl.exception import HttpError
from gallery_dl.extractor.instagram import InstagramAPI

server = sys.argv.pop(1)
logged_in = "--cookies-from-browser" in sys.argv
if logged_in:  # Never read the real browser's cookies.
    at = sys.argv.index("--cookies-from-browser")
    del sys.argv[at:at + 2]


def slot(number, video):
    media = {"pk": str(100 + number), "original_width": 32, "original_height": 32,
             "image_versions2": {"candidates": [{"url": f"{server}/slide.jpg", "width": 32, "height": 32}]}}
    if video:
        media["video_versions"] = [{"url": f"{server}/fixture.mp4", "width": 160, "height": 90, "type": 101}]
    return media


def post(self, shortcode):
    if not logged_in:
        raise HttpError("'401 Unauthorized' for 'https://www.instagram.com/api/'")
    return [{"pk": "99", "code": shortcode, "caption": {"text": "A caption"}, "taken_at": 1700000000,
             "user": {"pk": "7", "username": "someone", "full_name": "Some One"},
             "carousel_media": [slot(n, video=n in (3, 5)) for n in range(1, 6)],
             "music_metadata": {"music_info": {"music_asset_info": {
                 "id": "5", "title": "Song", "display_artist": "Band", "duration_in_ms": 1000,
                 "highlight_start_times_in_ms": [], "cover_artwork_uri": f"{server}/slide.jpg",
                 "progressive_download_url": f"{server}/fixture.mp3"}}}}]


InstagramAPI.media = post
sys.exit(main())
