"""Turn a URL into files on disk.

The CLI, the local web UI and the Chrome helper all describe what they want as a
`Request` and receive `Event`s while it runs, then a `Result` that lists exactly
the files that were written. Audio and video come from yt-dlp, which only this
module talks to; posts that can hold pictures go through `gallery`.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.cookies import SUPPORTED_BROWSERS
from yt_dlp.extractor import gen_extractor_classes
from yt_dlp.postprocessor import PostProcessor
from yt_dlp.utils import PlaylistEntries

from yt2mp3 import gallery, slideshow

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
    slides: str | None = None  # Slideshows and carousels: which slots, e.g. "1,5" or "2-4" or "-1" (last).
    sound: bool = True  # Slideshows: also save the soundtrack.

    def __post_init__(self) -> None:
        object.__setattr__(self, "url", normalize_url(self.url.strip()))
        if self.format not in FORMATS:
            raise ValueError(f"Format must be one of: {', '.join(FORMATS)}.")
        if self.bitrate not in BITRATES:
            raise ValueError(f"MP3 bitrate must be one of: {', '.join(map(str, BITRATES))}.")
        if self.limit is not None and self.limit < 1:
            raise ValueError("Limit must be at least 1.")
        if self.items:
            try:
                list(PlaylistEntries.parse_playlist_items(self.items))
            except ValueError:
                raise ValueError("Pick items like 1,3-5 or 2:10.") from None
        if self.items and not self.slides and site_of(self.url) == "TikTok":
            # A single post has no "items" to pick from, so for a TikTok post they mean slides.
            object.__setattr__(self, "slides", self.items)
            object.__setattr__(self, "items", None)
        if self.slides:
            slideshow.pick(self.slides, 1)  # Raises ValueError for a malformed spec.
        if self.cookies_from_browser:
            browser = re.split(r"[:+]", self.cookies_from_browser)[0].lower()
            if browser not in SUPPORTED_BROWSERS:
                raise ValueError(f"Cookies can come from: {', '.join(sorted(SUPPORTED_BROWSERS))}.")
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
        "--ignore-config", "--color", "never", "--no-playlist", "--js-runtimes", "deno", "--js-runtimes", "node",
        "--embed-metadata", "--embed-thumbnail", "--output", template,
    ]
    if fmt in AUDIO_FORMATS:
        args += ["--extract-audio", "--audio-format", fmt]
        if fmt == "mp3":
            args += ["--audio-quality", f"{request.bitrate}K"]
        if fmt == "wav":
            args.remove("--embed-thumbnail")  # WAV has no cover-art slot.
    else:
        # The final /ba keeps a slideshow's soundtrack (an audio-only post) when video was asked for.
        args += ["--format", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b/ba", "--merge-output-format", "mp4"]
    if request.subtitles:
        # Every English track is fetched, then _Prepare keeps the best one.
        args += ["--write-subs", "--write-auto-subs", "--sub-langs", "en.*", "--convert-subs", "srt", "--embed-subs"]
    if request.items:
        args += ["--playlist-items", request.items]
    elif request.limit:
        args += ["--playlist-items", f"1:{request.limit}"]
    if request.new_only:
        # One archive per format, so having the MP3 doesn't stop you fetching the MP4 later.
        archive = (request.output or default_root()) / f".yt2mp3-archive-{fmt}.txt"
        args += ["--download-archive", str(archive)]
    if request.cookies_from_browser:
        args += ["--cookies-from-browser", request.cookies_from_browser]
    options = yt_dlp.parse_options(args).ydl_opts
    # "only_download" (yt-dlp's CLI default) skips failed posts in a batch but, unlike True, never reports a
    # file whose conversion failed as saved.
    options.update(quiet=True, noprogress=True, ignore_no_formats_error=True, ignoreerrors="only_download")
    return options


def is_bot_check(message: str) -> bool:
    text = message.lower()
    return "confirm you're not a bot" in text or "sign in to confirm" in text


def download(request: Request, listener: Listener = lambda event: None) -> Result:
    """Download everything the request describes. Raises DownloadFailed if nothing was saved."""
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise DownloadFailed(f"{' and '.join(missing)} not found. Install FFmpeg: brew install ffmpeg")
    # Pictures only make sense when no particular audio or video format was asked for.
    source = gallery.find(request.url) if request.format == "auto" else None
    if source is None or request.subtitles:
        return _download_media(request, listener)
    if gallery.goes_first(source, site_of(request.url)):
        return _pictures_then_media(request, source, listener)
    return _media_then_pictures(request, source, listener)


def _pictures_then_media(request: Request, source: gallery.Source, listener: Listener) -> Result:
    outcome = _download_pictures(request, source, listener)
    # yt-dlp may skip pictures when it counts, so it can't be trusted to find the slot that was asked for.
    if outcome.found or gallery.picks_slots(request, source):
        return _pictures_result(request, outcome, listener)
    held: list[Event] = []
    try:
        result = _download_media(request, lambda event: _hold_problems(event, held, listener))
    except DownloadFailed as error:
        if not outcome.errors:
            raise
        raise DownloadFailed(outcome.errors[0]) from error
    for event in held:
        listener(event)
    for message in outcome.errors:
        listener({"type": "warning", "message": f"Any pictures were skipped. {message}"})
    return result


def _hold_problems(event: Event, held: list[Event], listener: Listener) -> None:
    """Keep back complaints from one downloader that won't matter if the other can handle the link."""
    held.append(event) if event["type"] in ("warning", "error") else listener(event)


def _pictures_result(request: Request, outcome: gallery.Outcome, listener: Listener) -> Result:
    for message in outcome.errors:
        listener({"type": "error", "message": message})
    if not outcome.files and (outcome.errors or not request.new_only):
        raise DownloadFailed((outcome.errors or ["Nothing was downloaded."])[0])
    return Result(outcome.files, outcome.errors)


def _media_then_pictures(request: Request, source: gallery.Source, listener: Listener) -> Result:
    held: list[Event] = []
    try:
        result = _download_media(request, lambda event: _hold_problems(event, held, listener))
    except DownloadFailed:
        outcome = _download_pictures(request, source, listener)
        if outcome.found or outcome.walled:
            return _pictures_result(request, outcome, listener)
        for event in held:
            listener(event)
        raise
    for event in held:
        listener(event)
    return result


def _download_pictures(request: Request, source: gallery.Source, listener: Listener) -> gallery.Outcome:
    try:
        outcome = gallery.download(request, source, default_root(), listener)
        if not gallery.needs_login(source, outcome):
            return outcome
        name = SITE_NAMES.get(source.category.capitalize(), source.category.capitalize())
        browser = request.cookies_from_browser
        if not browser:
            browser = "chrome"
            listener({"type": "warning", "message": f"{name} wants a login. Retrying with your Chrome cookies…"})
            outcome = gallery.download(replace(request, cookies_from_browser=browser), source, default_root(), listener)
    except ValueError as error:
        raise DownloadFailed(str(error)) from None
    if gallery.needs_login(source, outcome):
        outcome.walled = True
        outcome.errors = [f"{name} wouldn't show this post. Check you're logged in to {name} in "
                          f"{browser.capitalize()} and can open the link there, or name another browser with "
                          f"--cookies. ({outcome.errors[0]})"]
    return outcome


def _download_media(request: Request, listener: Listener) -> Result:
    """Audio and video, plus TikTok slideshows, through yt-dlp."""
    result = _run(request, listener)
    if not result.files and (unsupported := _unsupported_photo_link(result.errors)):
        # A short link (vm.tiktok.com/…) resolved to a /photo/ URL inside yt-dlp.
        result = _run(replace(request, url=unsupported), listener)
    if any(map(is_bot_check, result.errors)) and not request.cookies_from_browser:
        listener({"type": "warning", "message": "YouTube wants proof you're human. Retrying with your Chrome cookies…"})
        retry = _run(replace(request, cookies_from_browser="chrome"), listener)
        files = list(dict.fromkeys(result.files + retry.files))  # yt-dlp re-reports files it already had.
        # If the retry got nowhere (e.g. Chrome's cookies were unreadable), the bot check is the real problem.
        result = Result(files, retry.errors if retry.files else result.errors + retry.errors)
    if not result.files and not (request.new_only and not result.errors):
        bot_checks = [error for error in result.errors if is_bot_check(error)]
        message = (bot_checks or result.errors or ["Nothing was downloaded."])[0 if bot_checks else -1]
        if bot_checks:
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
        match_filter=_match_filter(result, listener),
    )
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.add_post_processor(_Prepare(ydl, request, saved, listener), when="pre_process")
            ydl.extract_info(request.url, download=True)
    except yt_dlp.utils.YoutubeDLError as error:  # Includes unreadable browser cookies.
        _record(result.errors, str(error))
        listener({"type": "error", "message": result.errors[-1]})
    return result


def _match_filter(result: Result, listener: Listener) -> Callable[..., str | None]:
    def check(info: dict[str, Any], incomplete: bool = False) -> str | None:
        if info.get("_yt2mp3_done"):
            return "Saved as a slideshow"
        if info.get("is_live") or info.get("live_status") == "is_live":
            message = f"{info.get('title') or 'This stream'} is live. Download it once the stream has ended."
            if message not in result.errors:
                result.errors.append(message)
                listener({"type": "error", "message": message})
            return message
        return None

    return check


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
        self.listener({"type": "error", "message": message.removeprefix("ERROR: ").strip()})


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
        formats = info.get("formats") or []
        if key == "TikTok" and all(f.get("vcodec") == "none" for f in formats):
            # A photo post. yt-dlp may still offer its soundtrack as an audio-only format, which it then
            # downloads and converts as usual; we add the images it can't see.
            stem = Path(self._downloader.prepare_filename(info)).with_suffix("")
            slideshow.save(self._downloader, info, stem, self.saved, self.request.slides)
            if not formats or not self.request.sound:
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
