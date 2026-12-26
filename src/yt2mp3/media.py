"""Local FFmpeg work on files that have already been downloaded."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# Seconds decoded before a clip, so the decoder has settled by its first frame.
PREROLL = 10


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
    if destination.exists():
        raise RuntimeError(f"{destination} already exists.")
    fmt = destination.suffix[1:]
    seek = 0
    if clip:
        length = duration(source)
        if clip.start >= length or clip.end > length + 0.25:
            raise ValueError(f"The clip must fit within the video ({length:.1f} seconds).")
        if source.suffix == (".mp4" if fmt == "mp4" else ".flac"):
            seek = max(0, int(clip.start) - PREROLL)
    command = ["-ss", str(clip.start), "-t", str(clip.end - clip.start)] if clip else []
    if fmt == "mp4":
        command += ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        if burn_subtitles:
            # A fixed relative name (run from its folder) avoids FFmpeg filter escaping for any title.
            # The filter sees source timestamps (-copyts below keeps them), so clipped captions stay in sync.
            command += ["-vf", f"subtitles={burn_subtitles.name}"]
    else:
        codec = {"mp3": "libmp3lame", "flac": "flac", "m4a": "aac", "wav": "pcm_s16le"}[fmt]
        command += ["-vn", "-map_metadata", "0", "-c:a", codec]
        if fmt == "mp3":
            command += ["-b:a", f"{bitrate}k"]
    command += [str(destination.resolve())]

    def ffmpeg(inputs: Sequence[str], after: Sequence[str] = ()) -> subprocess.CompletedProcess[str]:
        # Audio comes from the last input.
        maps = ["-map", "0:v:0", "-map", f"{inputs.count('-i') - 1}:a:0?"] if fmt == "mp4" else []
        return subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *inputs, *maps, *command,
                               *after], capture_output=True, text=True,
                              cwd=burn_subtitles.parent if burn_subtitles else None)

    whole = ["-i", str(source)]
    if seek:
        # Start decoding near the clip instead of at 0:00, with timestamps as if it had started there.
        inputs = ["-copyts", "-start_at_zero", "-ss", str(seek), *whole]
        if fmt == "mp4":
            # A second, unseeked input for the audio: AAC decoders make up noise that depends on everything decoded
            # so far, so seeking would change it. Decoding audio is cheap. FLAC has no such state.
            inputs += whole
        # The extra output lists one frame from before the clip: proof that the seek did not land too late.
        stream = "v" if fmt == "mp4" else "a"
        result = ffmpeg(inputs, ["-map", f"0:{stream}:0", "-to", str(clip.start), f"-frames:{stream}", "1",
                                 "-f", "framecrc", "-"])
        if not result.returncode and "\n0," in result.stdout:
            return
        # A file with a bad index can lose the start of the clip without FFmpeg failing, so do it from 0:00.
        destination.unlink(missing_ok=True)
    result = ffmpeg(whole)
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
