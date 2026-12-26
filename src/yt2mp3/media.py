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


def _first_frame(source: Path, seek: int = 0) -> tuple[str, bool, float, list[str]] | None:
    """The first video frame FFmpeg decodes from `seek`: codec, whether it's a keyframe, time, and size and colours."""
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-loglevel", "info", "-copyts", "-start_at_zero",
         "-noaccurate_seek", *(["-ss", str(seek)] if seek else []), "-i", str(source),
         "-map", "0:v:0", "-frames:v", "1", "-vf", "showinfo", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace")
    codec = re.search(r"^  Stream #0:\d+ -> #0:0 \((\w+)", result.stderr, re.M)
    info = "\n".join(re.findall(r"^\[Parsed_showinfo_0 @ \w+\] (.*)", result.stderr, re.M))
    frame = re.search(r"^n: *0 .* pts_time:(-?[\d.]+) .*(fmt:\S+ .*sar:\S+ s:\S+) .*iskey:(\d).*\n((?:(?!n:).*\n)*?)"
                      r"(color_range:\S+ color_space:\S+ color_primaries:\S+ color_trc:\S+)", info, re.M)
    if result.returncode or not codec or not frame:
        return None
    time, picture, key, details, colours = frame.groups()
    side_data = re.findall(r"^  side data - (?!H\.26).*", details, re.M)  # HDR metadata, but not encoder notes.
    return codec[1], key == "1", float(time), [picture, colours, *side_data]


def _seek_for(source: Path, start: float) -> int:
    """Where decoding can begin for a clip at `start`, in whole seconds. 0 unless the checks below pass."""
    seek = int(start) - PREROLL
    if seek <= 0 or not (first := _first_frame(source)) or not (landing := _first_frame(source, seek)):
        return 0
    codec, is_key, time, look = landing
    # With a bad index FFmpeg can land on a frame that depends on earlier ones, or past the clip. And it sizes and
    # colours the whole output like the first frame it sees, so that has to look like the file's first frame.
    return seek if codec in SEEKABLE_CODECS and is_key and time < start and look == first[3] else 0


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
    if clip and fmt == source.suffix[1:] == "mp4" and not burn_subtitles and (seek := _seek_for(source, clip.start)):
        # Add a first input that starts near the clip, with timestamps as if it had started at 0:00, for the video.
        # Audio stays on the whole file: AAC decoders make up noise that depends on everything decoded so far.
        # Stop on any error (-xerror): decoders patch damaged frames from earlier ones.
        near = ["-xerror", "-copyts", "-start_at_zero", "-ss", str(seek), "-i", str(source)]
        quick = [*command[:command.index("-i")], *near, *command[command.index("-i"):]]
        quick[quick.index("0:a:0?")] = "1:a:0?"
        with tempfile.TemporaryDirectory(prefix=".yt2mp3-", dir=destination.parent) as work:
            attempt = Path(work).resolve() / destination.name
            if not subprocess.run([*quick, str(attempt)], capture_output=True).returncode:
                try:
                    os.link(attempt, destination)  # Never replaces a file.
                    return
                except FileExistsError:
                    # Not left to the command below: some FFmpeg versions keep the file but report success.
                    raise RuntimeError(f"{destination} already exists.") from None
                except OSError:
                    pass  # This drive has no links.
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
