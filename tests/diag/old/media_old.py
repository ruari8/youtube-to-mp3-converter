# ruff: noqa
"""Local FFmpeg work on files that have already been downloaded."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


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


def render(source: Path, destination: Path, *, clip: Clip | None = None, bitrate: int = 192,
           burn_subtitles: Path | None = None) -> None:
    """Re-encode `source` into `destination`, optionally cut to `clip` and with captions burned in.

    Decoding before cutting keeps cuts sample/frame accurate; stream-copy cuts snap to keyframes.
    """
    if clip:
        length = duration(source)
        if clip.start >= length or clip.end > length + 0.25:
            raise ValueError(f"The clip must fit within the video ({length:.1f} seconds).")
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source)]
    if clip:
        command += ["-ss", str(clip.start), "-t", str(clip.end - clip.start)]
    fmt = destination.suffix[1:]
    if fmt == "mp4":
        command += ["-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        if burn_subtitles:
            # A fixed relative name (run from its folder) avoids FFmpeg filter escaping for any title.
            # The filter sees source timestamps before the output seek, so clipped captions stay in sync.
            command += ["-vf", f"subtitles={burn_subtitles.name}"]
    else:
        codec = {"mp3": "libmp3lame", "flac": "flac", "m4a": "aac", "wav": "pcm_s16le"}[fmt]
        command += ["-vn", "-map_metadata", "0", "-c:a", codec]
        if fmt == "mp3":
            command += ["-b:a", f"{bitrate}k"]
    result = subprocess.run(command + [str(destination.resolve())], capture_output=True, text=True,
                            cwd=burn_subtitles.parent if burn_subtitles else None)
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:] or "FFmpeg could not process the file.")


def move_without_overwriting(source: Path, folder: Path, name: str) -> Path:
    """Move `source` into `folder` as `name`, adding ' (2)', ' (3)'… instead of replacing a file."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = Path(name).stem[:160], Path(name).suffix
    index = 1
    while True:
        destination = folder / f"{stem}{'' if index == 1 else f' ({index})'}{suffix}"
        try:
            os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))  # Reserve the name.
            break
        except FileExistsError:
            index += 1
    try:
        os.replace(source, destination)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination
