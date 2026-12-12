"""TikTok photo posts ("slideshows"), which yt-dlp lists but cannot download.

yt-dlp reports a photo post as an item with no formats. Its TikTok extractor
already solves TikTok's bot challenge and reads the page data, so we reuse that
to find the images and soundtrack, then fetch them through yt-dlp's own network
stack (same cookies, proxy and browser impersonation).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp

AUDIO_TYPES = {"audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".aac"}


def media_urls(post: dict[str, Any]) -> tuple[list[str], str | None]:
    """Image URLs in slide order and the soundtrack URL, from TikTok's itemStruct."""
    images = []
    for image in (post.get("imagePost") or {}).get("images") or []:
        candidates = (image.get("imageURL") or {}).get("urlList") or []
        if candidates:
            images.append(candidates[0])
    return images, (post.get("music") or {}).get("playUrl") or None


def save(ydl: yt_dlp.YoutubeDL, info: dict[str, Any], stem: Path) -> list[Path]:
    """Write every slide (and the soundtrack, when TikTok offers one) next to `stem`."""
    extractor = ydl.get_info_extractor("TikTok")
    post, status = extractor._extract_web_data_and_status(info["webpage_url"], info["id"])
    images, audio = media_urls(post or {})
    if status or not images:
        raise yt_dlp.utils.ExtractorError("This TikTok post has no video or images to download.", expected=True)
    stem.parent.mkdir(parents=True, exist_ok=True)
    saved = []
    for index, url in enumerate(images, 1):
        name = f"{stem.name} {index:02d}.jpg" if len(images) > 1 else f"{stem.name}.jpg"
        saved.append(_fetch(ydl, url, stem.with_name(name)))
    if audio:
        with ydl.urlopen(audio) as response:
            kind = response.headers.get("Content-Type", "").split(";")[0]
            suffix = AUDIO_TYPES.get(kind) or Path(urlparse(audio).path).suffix or ".mp3"
            saved.append(_write(stem.with_name(stem.name + suffix), response.read()))
    return saved


def _fetch(ydl: yt_dlp.YoutubeDL, url: str, path: Path) -> Path:
    with ydl.urlopen(url) as response:
        return _write(path, response.read())


def _write(path: Path, data: bytes) -> Path:
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(data)
    partial.replace(path)
    return path
