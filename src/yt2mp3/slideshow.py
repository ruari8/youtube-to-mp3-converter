"""TikTok photo posts ("slideshows"), whose images yt-dlp cannot download.

yt-dlp reports a photo post with no video formats (at most an audio-only one
for the soundtrack, which it handles itself). Its TikTok extractor already
solves TikTok's bot challenge and reads the page data, so we reuse that to find
the images, then fetch them through yt-dlp's own network stack (same cookies,
proxy and browser impersonation).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yt_dlp

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}


def image_urls(post: dict[str, Any]) -> list[list[str]]:
    """For each slide, in order, every CDN URL TikTok offers for it."""
    slides = []
    for image in (post.get("imagePost") or {}).get("images") or []:
        candidates = (image.get("imageURL") or {}).get("urlList") or []
        if candidates:
            slides.append(candidates)
    return slides


def pick(spec: str | None, count: int) -> list[int]:
    """1-based slide numbers chosen by `spec`: "1,5", "2-4" or "2:4", "3-" (3 to the end), "-1" (the last)."""
    if not spec:
        return list(range(1, count + 1))
    chosen: list[int] = []
    for part in spec.replace(" ", "").split(","):
        match = re.fullmatch(r"(-?\d+)|(\d+)[-:](\d*)", part)
        if not match:
            raise ValueError(f"Pick slides like 1,5 or 2-4 or -1 (not {part!r}).")
        if match[1]:
            number = int(match[1])
            numbers = [count + 1 + number if number < 0 else number]
        else:
            numbers = list(range(int(match[2]), (int(match[3]) if match[3] else count) + 1))
        chosen += [n for n in numbers if 1 <= n <= count and n not in chosen]
    return chosen


def save(ydl: yt_dlp.YoutubeDL, info: dict[str, Any], stem: Path, saved: Callable[[Path], None],
         slides_spec: str | None = None) -> None:
    """Write the chosen slides next to `stem`, reporting each file as soon as it exists."""
    extractor = ydl.get_info_extractor("TikTok")
    try:
        post, status = extractor._extract_web_data_and_status(info["webpage_url"], info["id"])
    except AttributeError:  # A private yt-dlp helper; if it moves, say what to do rather than crash.
        raise yt_dlp.utils.ExtractorError(
            "This yt-dlp version changed how TikTok slideshows are read. Update yt2mp3.", expected=True) from None
    urls = image_urls(post or {})
    if status or not urls:
        raise yt_dlp.utils.ExtractorError("This TikTok post has no video or images to download.", expected=True)
    chosen = pick(slides_spec, len(urls))
    if not chosen:
        raise yt_dlp.utils.ExtractorError(f"This slideshow has {len(urls)} slides; none match {slides_spec!r}.",
                                          expected=True)
    stem.parent.mkdir(parents=True, exist_ok=True)
    for number in chosen:
        # Always numbered: slide 5 stays "05" when picked alone, and no slide can share a name with the
        # cover yt-dlp writes for the soundtrack (<stem>.jpg), which it embeds and then deletes.
        saved(_fetch_first(ydl, urls[number - 1], stem.with_name(f"{stem.name} {number:02d}")))


def _fetch_first(ydl: yt_dlp.YoutubeDL, urls: list[str], stem: Path) -> Path:
    error: Exception | None = None
    for url in urls:
        try:
            with ydl.urlopen(url) as response:
                kind = response.headers.get("Content-Type", "").split(";")[0].strip()
                path = stem.with_name(stem.name + IMAGE_TYPES.get(kind, ".jpg"))
                partial = path.with_name(path.name + ".part")
                partial.write_bytes(response.read())
                partial.replace(path)
                return path
        except yt_dlp.utils.YoutubeDLError as exc:  # Try the next CDN mirror.
            error = exc
    raise yt_dlp.utils.ExtractorError(f"Could not download a slideshow image: {error}", expected=True)
