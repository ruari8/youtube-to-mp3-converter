"""Command line: `yt2mp3 URL...`, plus the `web` and `chrome` helpers."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from yt2mp3 import __version__, engine

EXAMPLES = """\
examples:
  yt2mp3 https://youtu.be/dQw4w9WgXcQ                    MP3 (default for YouTube/SoundCloud)
  yt2mp3 https://youtu.be/dQw4w9WgXcQ -f flac            lossless FLAC
  yt2mp3 https://www.tiktok.com/@user/video/123          MP4 (default for everything else)
  yt2mp3 https://www.tiktok.com/@user/video/123 -f mp3   just the audio
  yt2mp3 https://www.tiktok.com/@user/photo/123          slideshow: every image + the sound
  yt2mp3 https://www.tiktok.com/@user/photo/123 --slides 1,5 --no-sound
  yt2mp3 "https://www.instagram.com/p/ABC/" --items 1,5  carousel: the picture in slot 1, the video in slot 5
  yt2mp3 https://x.com/user/status/123                   every picture and video in a post
  yt2mp3 https://www.tiktok.com/@user -n 10              latest 10 posts from an account
  yt2mp3 https://www.tiktok.com/@user --new-only         everything not already downloaded
  yt2mp3 "https://youtube.com/playlist?list=..." --items 1,3-5

other commands:
  yt2mp3 web            open the local web UI
  yt2mp3 chrome         set up the Chrome side panel helper (macOS)
"""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="yt2mp3", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Save audio, video and pictures from YouTube, TikTok, SoundCloud, X, Instagram "
                    "and 1,800+ other sites.")
    p.add_argument("urls", nargs="+", metavar="URL", help="a post, video, playlist, or account page")
    p.add_argument("-f", "--format", choices=engine.FORMATS, default="auto",
                   help="auto (default) picks mp3 for music sites, and pictures and mp4 for everything else")
    p.add_argument("-b", "--bitrate", type=int, choices=engine.BITRATES, default=192, help="MP3 bitrate in kbps")
    p.add_argument("-o", "--output", type=Path, help=f"save here (default: {engine.default_root()}/<site>)")
    p.add_argument("-n", "--limit", type=int, metavar="N", help="accounts/playlists: only the first N (newest) posts")
    p.add_argument("--items", metavar="SPEC",
                   help="accounts/playlists: which posts; carousels: which slots, e.g. 1,3-5")
    p.add_argument("--slides", metavar="SPEC", help="slideshows/carousels: which slots, e.g. 1,5 or 2-4 or -1 (last)")
    p.add_argument("--no-sound", action="store_true", help="slideshows: save the images only")
    p.add_argument("--new-only", action="store_true",
                   help="skip anything already downloaded with --new-only into the same folder")
    p.add_argument("--subs", action="store_true", help="MP4: embed English subtitles (and keep an .srt)")
    p.add_argument("--cookies", metavar="BROWSER",
                   help="use your browser's logins (chrome, safari, firefox…) for private or age-gated posts")
    p.add_argument("-V", "--version", action="version", version=f"yt2mp3 {__version__}")
    # Spellings from yt2mp3 1.x, kept working but out of --help.
    hidden = argparse.SUPPRESS
    p.add_argument("--mp4", dest="format", action="store_const", const="mp4", help=hidden)
    p.add_argument("--flac", dest="format", action="store_const", const="flac", help=hidden)
    p.add_argument("-q", "--quality", dest="bitrate", type=int, choices=engine.BITRATES, help=hidden)
    p.add_argument("--cookies-from-browser", dest="cookies", help=hidden)
    p.add_argument("--ig-index", dest="items", help=hidden)
    p.add_argument("--ig-all", action="store_true", help=hidden)  # Every carousel item is now the default.
    return p


class Printer:
    """Compact progress: one live line per item on a terminal, plain lines otherwise."""

    def __init__(self, stream=None) -> None:
        self.stream = stream or sys.stderr
        self.live = self.stream.isatty()
        self.title = ""
        self.errors: set[str] = set()

    def __call__(self, event: engine.Event) -> None:
        kind = event["type"]
        if kind == "item":
            self.title = _shorten(event.get("title") or "")
            position = f"[{event['index']}/{event['count']}] " if event.get("index") and event.get("count") else ""
            self._line(f"↓ {position}{self.title}", final=not self.live)
        elif kind == "progress" and self.live and event.get("percent") is not None:
            self._line(f"↓ {self.title}  {event['percent']:.0f}%")
        elif kind == "processing" and self.live:
            self._line(f"↓ {self.title}  converting…")
        elif kind == "saved":
            self._line(f"✓ {event['path']}", final=True)
        elif kind in ("warning", "error"):
            if kind == "error":
                self.errors.add(event["message"])
            self._line(f"{'!' if kind == 'warning' else '✗'} {event['message']}", final=True)

    def _line(self, text: str, final: bool = False) -> None:
        if self.live:
            width = shutil.get_terminal_size().columns - 1
            self.stream.write("\r\033[K" + text[:width] + ("\n" if final else ""))
        else:
            self.stream.write(text + "\n")
        self.stream.flush()


def _shorten(text: str, limit: int = 70) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["web"]:
        from yt2mp3 import web
        return web.main(argv[1:])
    if argv[:1] == ["chrome"]:
        from yt2mp3 import chrome
        return chrome.install_main(argv[1:])

    args = parser().parse_args(argv)
    show = Printer()
    failures = 0
    for url in args.urls:
        try:
            request = engine.Request(
                url, format=args.format, bitrate=args.bitrate, output=args.output, limit=args.limit,
                items=args.items, new_only=args.new_only, subtitles=args.subs, cookies_from_browser=args.cookies,
                slides=args.slides, sound=not args.no_sound)
            result = engine.download(request, show)
        except ValueError as error:
            show({"type": "error", "message": str(error)})
            failures += 1
        except engine.DownloadFailed as error:
            if str(error) not in show.errors:
                show({"type": "error", "message": str(error)})
            failures += 1
        else:
            if not result.files:
                show({"type": "warning", "message": "Nothing new to download."})
            elif result.errors:
                show({"type": "warning", "message": f"Saved {len(result.files)} file(s); {len(result.errors)} failed."})
                failures += 1
    sys.exit(1 if failures else 0)
