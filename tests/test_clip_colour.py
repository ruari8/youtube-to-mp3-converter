"""A late clip must look like the same frames in a full export."""

import subprocess

from conftest import ffmpeg, needs_ffmpeg

from yt2mp3 import media


def _segment(seconds, colour_range):
    # A keyframe every second. Keep the H.264 sequence settings only at the
    # start of this segment, as a file needn't repeat them at each keyframe.
    stream = subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=0x303030:size=160x90:rate=10:d={seconds}",
        "-color_range", colour_range, "-c:v", "libx264", "-bf", "0", "-g", "10", "-f", "h264", "-",
    ])
    start = b"\x00\x00\x00\x01"
    units = stream.split(start)
    kept = []
    have_settings = False
    for unit in units:
        if unit and unit[0] & 31 == 7:  # Sequence parameter set
            if have_settings:
                continue
            have_settings = True
        kept.append(unit)
    assert have_settings
    return start.join(kept)


def _pixels(video):
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(video), "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])


@needs_ffmpeg
def test_late_clip_keeps_colour_change_before_seek(tmp_path):
    # The MP4 starts with limited range. A decoder seeking straight to a
    # later keyframe can miss the switch to full range at the one-second mark.
    raw = tmp_path / "range.h264"
    raw.write_bytes(_segment(1, "tv") + _segment(14, "pc"))
    source = tmp_path / "range.mp4"
    ffmpeg("-r", "10", "-i", str(raw), "-c", "copy", str(source))

    full, clip = tmp_path / "full.mp4", tmp_path / "clip.mp4"
    media.render(source, full)
    media.render(source, clip, clip=media.Clip(13, 15))
    frames = _pixels(clip)
    assert len(frames) == 20 * 160 * 90 * 3
    assert frames == _pixels(full)[-len(frames):]
