"""Chrome side panel helper: a native messaging host, started by Chrome on demand.

Chrome talks to this process over stdin/stdout with length-prefixed JSON.
`yt2mp3 chrome` registers it; nothing needs to stay running.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import parse_qs, urlparse

from yt2mp3 import __version__, engine, media

HOST = "local.yt2mp3"
# Derived from the public key in extension/manifest.json (tests keep them in sync).
EXTENSION_ID = "dpjcideigdamhlfnphmfikdodficiadg"
PANEL_FORMATS = ("mp3", "flac", "mp4")
YOUTUBE_HOSTS = {"www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}

Send = Any  # Callable[[dict], None]


def output_folder() -> Path:
    return engine.default_root() / "YouTube"


def youtube_id(url: str) -> str:
    parsed = urlparse(str(url))
    if parsed.scheme != "https" or parsed.hostname not in YOUTUBE_HOSTS or parsed.port or parsed.username:
        raise ValueError("Open a YouTube video first.")
    if parsed.hostname == "youtu.be":
        video_id = parsed.path.strip("/")
    elif parsed.path.startswith(("/shorts/", "/live/")):
        video_id = parsed.path.split("/")[2]
    elif parsed.path == "/watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        video_id = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("This page does not contain a YouTube video.")
    return video_id


def parse_download(body: dict[str, Any]) -> tuple[engine.Request, media.Clip | None]:
    url = f"https://www.youtube.com/watch?v={youtube_id(body.get('url', ''))}"
    fmt = body.get("format")
    if fmt not in PANEL_FORMATS:
        raise ValueError("Choose MP3, FLAC or MP4.")
    try:
        bitrate = int(str(body.get("quality", "192")))
    except ValueError:
        bitrate = 0
    if bitrate not in engine.BITRATES:
        raise ValueError("Choose a supported MP3 bitrate.")
    subtitles = body.get("subtitles", False)
    if type(subtitles) is not bool or (subtitles and fmt != "mp4"):
        raise ValueError("Subtitles are available for MP4 video downloads only.")
    clip = body.get("clip")
    if clip is not None:
        if not isinstance(clip, dict):
            raise ValueError("Invalid clip times.")
        start, end = clip.get("start"), clip.get("end")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end)):
            raise ValueError("Enter valid start and end times.")
        clip = media.Clip(start, end)
    return engine.Request(url, format=fmt, bitrate=bitrate, subtitles=subtitles), clip


def download(body: dict[str, Any], send: Send) -> None:
    request, clip = parse_download(body)
    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        raise RuntimeError("FFmpeg is missing. Install it with: brew install ffmpeg")
    target = request.format
    folder = output_folder()
    folder.mkdir(parents=True, exist_ok=True)

    def relay(event: engine.Event) -> None:
        if event["type"] == "progress":
            percent = event.get("percent")
            send({"status": "working", "message": "Downloading source…",
                  "percent": None if percent is None else round(percent)})
        elif event["type"] == "processing":
            send({"status": "working", "message": "Converting media…"})

    send({"status": "working", "message": "Getting video…"})
    # A private work folder on the same disk: nothing half-finished is ever visible, and moves are atomic.
    with tempfile.TemporaryDirectory(prefix=".yt2mp3-", dir=folder) as work:
        work = Path(work)
        # Clip audio from a lossless intermediate so the cut is encoded once, not twice.
        fetch = request if not clip or target == "mp4" else engine.Request(request.url, format="flac")
        result = engine.download(replace(fetch, output=work), relay)
        source = next(p for p in result.files if p.suffix != ".srt")
        name = source.stem
        captions = None
        if request.subtitles:
            found = sorted(work.glob("*.srt"))
            if not found:
                raise RuntimeError("English subtitles could not be downloaded. Try again or turn off subtitles.")
            captions = found[0].replace(work / "captions.srt")
        if clip or captions or source.suffix != f".{target}":
            send({"status": "working",
                  "message": "Adding subtitles and exporting…" if captions else "Trimming your clip…"})
            rendered = work / f"rendered.{target}"
            media.render(source, rendered, clip=clip, bitrate=request.bitrate, burn_subtitles=captions)
            source = rendered
            name += f" {clip.label()}" if clip else ""
            name += " [subtitles]" if captions else ""
        destination = media.move_without_overwriting(source, folder, f"{name}.{target}")
    send({"status": "done", "message": "Saved", "path": str(destination), "filename": destination.name})


def handle(body: Any, send: Send) -> None:
    if not isinstance(body, dict):
        raise ValueError("Expected a message object.")
    action = body.get("action")
    if action == "ping":
        missing = [tool for tool in ("ffmpeg", "ffprobe", "deno") if not shutil.which(tool)]
        send({"status": "error" if missing else "ready", "version": __version__,
              "message": f"Missing: {', '.join(missing)}" if missing else "Ready on this Mac",
              "folder": str(output_folder())})
    elif action == "download":
        download(body, send)
    elif action == "reveal":
        target = Path(str(body.get("path", ""))).resolve()
        if target.parent != output_folder().resolve() or not target.is_file():
            raise ValueError("This download no longer exists.")
        subprocess.run(["/usr/bin/open", "-R", str(target)], check=True)
        send({"status": "revealed"})
    else:
        raise ValueError("Unknown action.")


def read_message(stream: BinaryIO) -> Any:
    header = stream.read(4)
    if not header:
        return None
    if len(header) != 4:
        raise ValueError("Incomplete message header.")
    (length,) = struct.unpack("=I", header)
    if length > 65536:
        raise ValueError("Message is too large.")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("Incomplete message.")
    return json.loads(data)


def serve() -> None:
    wire = sys.stdout.buffer
    sys.stdout = sys.stderr  # Only framed JSON may reach Chrome; stray prints would corrupt the stream.

    def send(message: dict[str, Any]) -> None:
        data = json.dumps(message, ensure_ascii=False).encode()
        wire.write(struct.pack("=I", len(data)) + data)
        wire.flush()

    while True:
        try:
            body = read_message(sys.stdin.buffer)
            if body is None:
                return
            handle(body, send)
        except BrokenPipeError:
            return
        except Exception as error:  # Report every failure to the panel instead of dying silently.
            with contextlib.suppress(BrokenPipeError):
                send({"status": "error", "message": str(error)[-6000:]})


def install(manifest_dir: Path, launcher: Path) -> Path:
    python = Path(sys.executable)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    # Chrome launched from the Dock does not inherit the shell PATH, so give FFmpeg/Deno lookups one.
    launcher.write_text("#!/bin/sh\nexport PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin\n"
                        f"exec {shlex.quote(str(python))} -m yt2mp3.chrome \"$@\"\n")
    launcher.chmod(0o755)
    manifest = {"name": HOST, "description": "yt2mp3 local downloader", "path": str(launcher), "type": "stdio",
                "allowed_origins": [f"chrome-extension://{EXTENSION_ID}/"]}
    manifest_dir.mkdir(parents=True, exist_ok=True)
    target = manifest_dir / f"{HOST}.json"
    target.write_text(json.dumps(manifest, indent=2) + "\n")
    return target


def install_main(argv: list[str]) -> None:
    support = Path.home() / "Library/Application Support"
    parser = argparse.ArgumentParser(prog="yt2mp3 chrome", description="Register the Chrome side panel helper.")
    parser.add_argument("--manifest-dir", type=Path, default=support / "Google/Chrome/NativeMessagingHosts")
    parser.add_argument("--launcher", type=Path, default=support / "yt2mp3/chrome-native-host")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        parser.error("The Chrome helper currently supports macOS only.")
    if Path.home() / "Documents" in Path(sys.executable).parents:
        print("! This Python lives in ~/Documents, which macOS blocks Chrome from launching.\n"
              "  Install yt2mp3 as a tool first:  uv tool install --force .   then run: yt2mp3 chrome",
              file=sys.stderr)
        sys.exit(1)
    print(f"Registered helper: {install(args.manifest_dir, args.launcher)}")
    print("Next: open chrome://extensions, turn on Developer mode, Load unpacked → the repo's extension/ folder.")


if __name__ == "__main__":
    serve()
