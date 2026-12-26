"""Local FFmpeg work on files that have already been downloaded."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Seconds of video decoded before a clip when it doesn't start from 0:00.
PREROLL = 10
# Decoders tested to output nothing until they have every frame they depend on. MPEG-4, for one, shows garbage.
SEEKABLE_CODECS = {"h264", "hevc", "av1", "vp9"}


@dataclass(frozen=True)
class Clip:
    start: float
    end: float

    def __post_init__(self) -> None:
        if not 0 <= self.start < self.end:
            raise ValueError("The end must be after the start.")

    def label(self) -> str:
        return f"[{self.start:g}-{self.end:g}s]"


def duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


@dataclass(frozen=True)
class _Frame:
    codec: str
    seconds: float
    is_key: bool
    look: tuple[str, ...]  # Size, pixel format, colours, HDR metadata: what FFmpeg sets its output up from.


def _first_frame(source: Path, seek: int = 0) -> _Frame | None:
    """The first video frame FFmpeg can decode when it starts `seek` seconds in."""
    log = subprocess.run(
        ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-loglevel", "info", "-copyts", "-start_at_zero",
         "-noaccurate_seek", *(["-ss", str(seek)] if seek else []), "-i", str(source),
         "-map", "0:v:0", "-frames:v", "1", "-vf", "showinfo", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace").stderr
    codec = re.search(r"^  Stream #0:\d+ -> #0:0 \((\w+)", log, re.M)
    lines = re.findall(r"^\[Parsed_showinfo_0 @ \w+\] (.*)", log, re.M)
    frames = [i for i, line in enumerate(lines) if re.match(r"n: *\d", line)]
    if not codec or not frames:
        return None
    first = lines[frames[0]:(frames + [None])[1]]
    match = re.search(r" pts_time:(-?[\d.]+) .*(fmt:.* s:\S+) .*iskey:(\d)", first[0])
    if not match:
        return None
    look = [line for line in first[1:] if re.match(r"color_range:|  side data - (?!H\.26)", line)]
    return _Frame(codec[1], float(match[1]), match[3] == "1", (match[2], *look))


def _can_start_at(source: Path, seek: int, clip: Clip) -> bool:
    """Whether decoding the video from `seek` gives the same clip as decoding it from 0:00."""
    first, landing = _first_frame(source), _first_frame(source, seek)
    return bool(first and landing and landing.codec in SEEKABLE_CODECS
                # A file with a bad index can send FFmpeg to a frame that depends on earlier ones, or past the clip.
                and landing.is_key and landing.seconds < clip.start
                # FFmpeg sizes and colours the whole output like the first frame it sees.
                and landing.look == first.look)


def render(source: Path, destination: Path, *, clip: Clip | None = None, bitrate: int = 192,
           burn_subtitles: Path | None = None) -> None:
    """Re-encode `source` into `destination`, optionally cut to `clip` and with captions burned in.

    Decoding before cutting keeps cuts sample/frame accurate; stream-copy cuts snap to keyframes.
    """
    fmt = destination.suffix[1:]
    seek = 0
    if clip:
        length = duration(source)
        if clip.start >= length or clip.end > length + 0.25:
            raise ValueError(f"The clip must fit within the video ({length:.1f} seconds).")
        if fmt == "mp4" and source.suffix == ".mp4" and clip.start >= PREROLL + 1:
            seek = int(clip.start) - PREROLL
    options = ["-ss", str(clip.start), "-t", str(clip.end - clip.start)] if clip else []
    if fmt == "mp4":
        options += ["-c:v", "libx264", "-preset", "fast", "-crf", "18",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        if burn_subtitles:
            # A fixed relative name (run from its folder) avoids FFmpeg filter escaping for any title.
            # The filter sees source timestamps (-copyts below keeps them), so clipped captions stay in sync.
            options += ["-vf", f"subtitles={burn_subtitles.name}"]
    else:
        codec = {"mp3": "libmp3lame", "flac": "flac", "m4a": "aac", "wav": "pcm_s16le"}[fmt]
        options += ["-vn", "-map_metadata", "0", "-c:a", codec]
        if fmt == "mp3":
            options += ["-b:a", f"{bitrate}k"]

    def ffmpeg(output: Path, *inputs: str, audio: int = 0) -> subprocess.CompletedProcess[str]:
        maps = ["-map", "0:v:0", "-map", f"{audio}:a:0?"] if fmt == "mp4" else []
        return subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *inputs, *maps, *options,
                               str(output.resolve())], capture_output=True, text=True,
                              cwd=burn_subtitles.parent if burn_subtitles else None)

    whole = ["-i", str(source)]
    if seek and _can_start_at(source, seek, clip):
        with tempfile.TemporaryDirectory(prefix=".yt2mp3-", dir=destination.parent) as work:
            attempt = Path(work) / destination.name
            # Start decoding the video near the clip, with timestamps as if it had started at 0:00. The audio still
            # does: AAC decoders make up noise that depends on everything decoded so far, and it is cheap to decode.
            # Decoders patch damaged frames from earlier ones, so on any error (-xerror) leave it to the command below.
            result = ffmpeg(attempt, "-xerror", "-copyts", "-start_at_zero", "-ss", str(seek), *whole, *whole, audio=1)
            if not result.returncode:
                try:
                    _move_to_new(attempt, destination)
                except FileExistsError:
                    raise RuntimeError(f"{destination} already exists.") from None
                return
    result = ffmpeg(destination, *whole)
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:] or "FFmpeg could not process the file.")


def _move_to_new(source: Path, destination: Path) -> None:
    """Move `source` to `destination`, raising FileExistsError instead of replacing a file."""
    os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))  # Reserve the name.
    try:
        os.replace(source, destination)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def move_without_overwriting(source: Path, folder: Path, name: str) -> Path:
    """Move `source` into `folder` as `name`, adding ' (2)', ' (3)'… instead of replacing a file."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = Path(name).stem[:160], Path(name).suffix
    index = 1
    while True:
        destination = folder / f"{stem}{'' if index == 1 else f' ({index})'}{suffix}"
        try:
            _move_to_new(source, destination)
            return destination
        except FileExistsError:
            index += 1
