"""Turn a URL into files on disk.

This is the only module that talks to yt-dlp. The CLI, the local web UI and the
Chrome helper all describe what they want as a `Request` and receive `Event`s
while it runs, then a `Result` that lists exactly the files that were written.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.extractor import gen_extractor_classes
from yt_dlp.postprocessor import PostProcessor

from yt2mp3 import slideshow

AUDIO_FORMATS = ("mp3", "m4a", "flac", "wav")
FORMATS = ("auto", *AUDIO_FORMATS, "mp4")
BITRATES = (128, 192, 256, 320)

# Sites whose links are usually wanted as music. Everything else defaults to video.
AUDIO_FIRST_SITES = ("Youtube", "Soundcloud", "Bandcamp", "Mixcloud", "Audiomack")
SITE_NAMES = {"Youtube": "YouTube", "Soundcloud": "SoundCloud", "Twitter": "X", "Generic": "Web"}

Event = dict[str, Any]
Listener = Callable[[Event], None]


class DownloadFailed(Exception):
    """Nothing could be saved. The message is safe to show to a person."""


@dataclass(frozen=True)
class Request:
    url: str
    format: str = "auto"
    bitrate: int = 192
    output: Path | None = None
    limit: int | None = None
    items: str | None = None
    new_only: bool = False
    subtitles: bool = False
    cookies_from_browser: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "url", normalize_url(self.url.strip()))
        if self.format not in FORMATS:
            raise ValueError(f"Format must be one of: {', '.join(FORMATS)}.")
        if self.bitrate not in BITRATES:
            raise ValueError(f"MP3 bitrate must be one of: {', '.join(map(str, BITRATES))}.")
        if self.limit is not None and self.limit < 1:
            raise ValueError("Limit must be at least 1.")
        if self.subtitles and self.resolved_format() != "mp4":
            raise ValueError("Subtitles are only available for MP4 video.")

    def resolved_format(self) -> str:
        if self.format != "auto":
            return self.format
        return "mp3" if site_of(self.url).startswith(AUDIO_FIRST_SITES) else "mp4"


@dataclass
class Result:
    files: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def default_root() -> Path:
    return Path(os.environ.get("YT2MP3_DIR") or Path.home() / "Downloads" / "yt2mp3").expanduser()


TIKTOK_PHOTO = re.compile(r"(https?://(?:www\.|m\.)?tiktok\.com/@[^/?#]*)/photo/(\d+)")


def normalize_url(url: str) -> str:
    """Rewrite links yt-dlp doesn't recognise into equivalent ones it does.

    TikTok shares slideshows as /@user/photo/<id>; the same post is served at /@user/video/<id>.
    """
    return TIKTOK_PHOTO.sub(r"\1/video/\2", url)


def site_of(url: str) -> str:
    """The yt-dlp extractor that claims this URL, e.g. 'Youtube', 'TikTokUser' or 'Generic'."""
    for extractor in gen_extractor_classes():
        if extractor.ie_key() != "Generic" and extractor.suitable(url):
            return extractor.ie_key()
    return "Generic"


def yt_dlp_options(request: Request) -> dict[str, Any]:
    """Express the request as yt-dlp CLI flags and let yt-dlp build its own option dict.

    Going through yt-dlp's parser keeps postprocessor order and interactions
    (e.g. --embed-thumbnail with --extract-audio) exactly as upstream intends.
    """
    fmt = request.resolved_format()
    if request.output:
        template = str(request.output / "%(title).150B [%(id)s].%(ext)s")
    else:
        template = str(default_root() / "%(yt2mp3_site)s" / "%(playlist_title|)s" / "%(title).150B [%(id)s].%(ext)s")
    args = [
        "--ignore-config", "--no-playlist", "--js-runtimes", "deno", "--js-runtimes", "node",
        "--embed-metadata", "--embed-thumbnail", "--output", template,
    ]
    if fmt in AUDIO_FORMATS:
        args += ["--extract-audio", "--audio-format", fmt]
        if fmt == "mp3":
            args += ["--audio-quality", f"{request.bitrate}K"]
        if fmt == "wav":
            args.remove("--embed-thumbnail")  # WAV has no cover-art slot.
    else:
        args += ["--format", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b", "--merge-output-format", "mp4"]
    if request.subtitles:
        # Every English track is fetched, then _Prepare keeps the best one.
        args += ["--write-subs", "--write-auto-subs", "--sub-langs", "en.*", "--convert-subs", "srt", "--embed-subs"]
    if request.items:
        args += ["--playlist-items", request.items]
    elif request.limit:
        args += ["--playlist-items", f"1:{request.limit}"]
    if request.new_only:
        archive = request.output or default_root()
        args += ["--download-archive", str(archive / ".yt2mp3-archive.txt")]
    if request.cookies_from_browser:
        args += ["--cookies-from-browser", request.cookies_from_browser]
    options = yt_dlp.parse_options(args).ydl_opts
    options.update(quiet=True, noprogress=True, ignore_no_formats_error=True, ignoreerrors=True)
    return options


def is_bot_check(message: str) -> bool:
    text = message.lower()
    return "confirm you're not a bot" in text or "sign in to confirm" in text


def download(request: Request, listener: Listener = lambda event: None) -> Result:
    """Download everything the request describes. Raises DownloadFailed if nothing was saved."""
    result = _run(request, listener)
    if not result.files and (unsupported := _unsupported_photo_link(result.errors)):
        # A short link (vm.tiktok.com/…) resolved to a /photo/ URL inside yt-dlp.
        result = _run(replace(request, url=unsupported), listener)
    if any(map(is_bot_check, result.errors)) and not request.cookies_from_browser:
        listener({"type": "warning", "message": "YouTube wants proof you're human. Retrying with your Chrome cookies…"})
        retry = _run(replace(request, cookies_from_browser="chrome"), listener)
        result = Result(result.files + retry.files, retry.errors)
    if not result.files and not (request.new_only and not result.errors):
        message = result.errors[-1] if result.errors else "Nothing was downloaded."
        if is_bot_check(message):
            message += "\nVPNs and cloud IPs trigger this. Turn off the VPN or try another network."
        raise DownloadFailed(message)
    return result


def _unsupported_photo_link(errors: list[str]) -> str | None:
    for error in errors:
        if error.startswith("Unsupported URL:") and TIKTOK_PHOTO.search(error):
            return normalize_url(TIKTOK_PHOTO.search(error).group(0))
    return None


def _run(request: Request, listener: Listener) -> Result:
    result = Result()

    def saved(path: str | Path) -> None:
        path = Path(path)
        if path not in result.files:
            result.files.append(path)
            listener({"type": "saved", "path": str(path)})

    last_progress = 0.0

    def progress(status: dict[str, Any]) -> None:
        nonlocal last_progress
        title = (status.get("info_dict") or {}).get("title")
        if status["status"] == "finished":
            listener({"type": "processing", "title": title})
        elif status["status"] == "downloading" and time.monotonic() - last_progress > 0.25:
            last_progress = time.monotonic()
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            percent = min(100.0, status.get("downloaded_bytes", 0) / total * 100) if total else None
            listener({"type": "progress", "title": title, "percent": percent})

    options = yt_dlp_options(request)
    options.update(
        logger=_Logger(result.errors, listener),
        progress_hooks=[progress],
        post_hooks=[saved],
        match_filter=lambda info, incomplete=False: "Saved as a slideshow" if info.get("_yt2mp3_done") else None,
    )
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.add_post_processor(_Prepare(ydl, request, saved, listener), when="pre_process")
            ydl.extract_info(request.url, download=True)
    except yt_dlp.utils.DownloadError as error:
        _record(result.errors, str(error))
    return result


def _record(errors: list[str], message: str) -> None:
    message = message.removeprefix("ERROR: ").strip()
    if message and message not in errors:
        errors.append(message)


class _Logger:
    def __init__(self, errors: list[str], listener: Listener) -> None:
        self.errors, self.listener = errors, listener

    def debug(self, message: str) -> None:
        pass

    info = debug

    def warning(self, message: str) -> None:
        # Formatless posts are expected: _Prepare handles slideshows, anything else errors later.
        if "No video formats found" not in message and "Requested format is not available" not in message:
            self.listener({"type": "warning", "message": message})

    def error(self, message: str) -> None:
        _record(self.errors, message)
        self.listener({"type": "error", "message": message.removeprefix("ERROR: ")})


class _Prepare(PostProcessor):
    """Runs once per item, after extraction and before format selection."""

    def __init__(self, ydl: yt_dlp.YoutubeDL, request: Request, saved: Callable, listener: Listener) -> None:
        super().__init__(ydl)
        self.request, self.saved, self.listener = request, saved, listener

    def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        key = info.get("extractor_key") or "Web"
        info["yt2mp3_site"] = SITE_NAMES.get(key, key)
        self.listener({"type": "item", "title": info.get("title"), "index": info.get("playlist_index"),
                       "count": info.get("n_entries")})
        if self.request.subtitles:
            _keep_best_english_subtitle(info)
        if key == "TikTok" and not info.get("formats"):
            stem = Path(self._downloader.prepare_filename(info)).with_suffix("")
            for path in slideshow.save(self._downloader, info, stem):
                self.saved(path)
            if self.request.new_only:
                self._downloader.record_download_archive(info)
            info["_yt2mp3_done"] = True  # The match_filter stops yt-dlp looking for a video.
        return [], info


def _keep_best_english_subtitle(info: dict[str, Any]) -> None:
    """Prefer creator captions over automatic ones, and the original English over translations."""
    requested = info.get("requested_subtitles") or {}
    for tracks in (info.get("subtitles") or {}, info.get("automatic_captions") or {}):
        candidates = [lang for lang in ("en-orig", "en", "en-US", "en-GB") if lang in tracks]
        candidates += sorted(lang for lang in tracks if lang.startswith("en-") and lang not in candidates)
        for lang in candidates:
            if lang in requested:
                info["requested_subtitles"] = {lang: requested[lang]}
                return
    raise yt_dlp.utils.ExtractorError(
        "This video has no English subtitles. Turn subtitles off to download it without them.", expected=True)
