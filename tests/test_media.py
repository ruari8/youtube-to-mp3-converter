import contextlib
import errno
import os
import subprocess
from pathlib import Path

import pytest
from conftest import ffmpeg, needs_ffmpeg

from yt2mp3 import media

pytestmark = needs_ffmpeg
VIDEO = ["-f", "lavfi", "-t", "15", "-i", "testsrc2=size=160x90:rate=30000/1001"]
NOISE = ["-f", "lavfi", "-t", "15", "-i", "anoisesrc=r=44100:a=0.3:seed=3"]
# Settings that make FFmpeg's encoder replace noise with "make up some noise here" (PNS), so the decoded samples
# depend on everything decoded before them.
AAC = ["-c:a", "aac", "-aac_coder", "twoloop", "-b:a", "96k"]
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-bf", "3"]


def without_keyframe_table(path: Path) -> None:
    """Make every frame claim to be a keyframe, so a seek can land on one that depends on earlier frames."""
    data = path.read_bytes()
    assert data.count(b"stss") == 1
    path.with_stem(f"{path.stem}_bad_index").write_bytes(data.replace(b"stss", b"free"))


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("sources")
    ffmpeg(*VIDEO, *NOISE, *X264, *AAC, "-g", "60", str(root / "plain.mp4"))
    # One keyframe in the whole file, uneven frame times, and audio and video that start late and apart.
    ffmpeg("-itsoffset", "2.2", *VIDEO, "-itsoffset", "2.9", *NOISE, "-map", "0", "-map", "1", *X264, *AAC,
           "-g", "9999", "-sc_threshold", "0", "-vf", "select='mod(n,3)+gt(mod(n,17),9)'", "-fps_mode", "vfr",
           str(root / "awkward.mp4"))
    without_keyframe_table(root / "awkward.mp4")
    # Hard cuts get I-frames, but later frames may still depend on what came before those.
    ffmpeg(*VIDEO, *X264, "-x264-params", "keyint=9999:min-keyint=9999:scenecut=60:ref=5",
           "-vf", "negate=enable='mod(floor(t/3),2)'", str(root / "i_frames.mp4"))
    without_keyframe_table(root / "i_frames.mp4")
    ffmpeg(*VIDEO, "-c:v", "mpeg4", "-g", "9999", "-bf", "0", str(root / "mpeg4.mp4"))
    without_keyframe_table(root / "mpeg4.mp4")
    ffmpeg(*VIDEO, *X264, "-g", "60", str(root / "silent.mp4"))
    # Files whose picture changes after 1.5 s, without re-encoding.
    changes = {"start": ("160x90", "tv", "bt709"), "size": ("320x180", "tv", "bt709"),
               "range": ("160x90", "pc", "bt709"), "matrix": ("160x90", "tv", "smpte170m")}
    for name, (size, color_range, matrix) in changes.items():
        ffmpeg("-f", "lavfi", "-t", "1.5" if name == "start" else "13.5", "-i", f"testsrc2=size={size}:rate=30",
               *X264, "-g", "30", "-pix_fmt", "yuv420p", "-vf",
               f"setparams=range={color_range}:colorspace={matrix}:color_primaries=bt709:color_trc=bt709",
               str(root / f"part_{name}.mp4"))
        (root / "list.txt").write_text(f"file part_start.mp4\nfile part_{name}.mp4\n")
        ffmpeg("-f", "concat", "-i", str(root / "list.txt"), "-c", "copy", str(root / f"changes_{name}.mp4"))
    # A hole in the picture data around 12.5 s.
    data = bytearray((root / "silent.mp4").read_bytes())
    start, end = data.index(b"mdat") + 8, data.index(b"moov")
    hole = start + (end - start) * 83 // 100
    data[hole:hole + 4000] = bytes(4000)
    (root / "damaged.mp4").write_bytes(data)
    return root


@pytest.fixture
def cuts(monkeypatch) -> list[bool]:
    """For every cut `render` makes: whether it started decoding near the clip. Checks of single frames don't count."""
    starts, run = [], subprocess.run

    def spy(command, **options):
        if command[0] == "ffmpeg" and "showinfo" not in command:
            starts.append("-ss" in command[:command.index("-i")])
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", spy)
    return starts


def assert_same_as_decoding_from_zero(monkeypatch, source, tmp_path, start, end, **options):
    near, zero = tmp_path / "near.mp4", tmp_path / "zero.mp4"
    media.render(source, near, clip=media.Clip(start, end), **options)
    with monkeypatch.context() as patch:
        patch.setattr(media, "PREROLL", 10**9)
        media.render(source, zero, clip=media.Clip(start, end), **options)
    assert near.read_bytes() == zero.read_bytes()
    assert not list(tmp_path.glob(".yt2mp3-*"))


@pytest.mark.parametrize("name", ["plain.mp4", "awkward.mp4", "silent.mp4", "i_frames.mp4"])
@pytest.mark.parametrize(("start", "end"), [
    (12.012, 13),  # On a keyframe of the plain video.
    (12.0119, 13),  # Just before it.
    (14.123, 15),  # Up to the end.
])
def test_far_clip_starts_decoding_nearby_and_changes_nothing(monkeypatch, cuts, sources, tmp_path, name, start, end):
    assert_same_as_decoding_from_zero(monkeypatch, sources / name, tmp_path, start, end)
    assert cuts == [True, False]


@pytest.mark.parametrize("name", [
    "changes_size.mp4", "changes_range.mp4", "changes_matrix.mp4",  # The output takes after the file's first frame.
    "awkward_bad_index.mp4", "i_frames_bad_index.mp4", "mpeg4_bad_index.mp4",  # Nothing to start from near the clip.
    "mpeg4.mp4",  # Its decoder can't be trusted to notice.
])
def test_clips_that_need_the_start_of_the_file_decode_from_zero(monkeypatch, cuts, sources, tmp_path, name):
    assert_same_as_decoding_from_zero(monkeypatch, sources / name, tmp_path, 13.5, 14.5)
    assert cuts == [False, False]


def test_captioned_clips_decode_from_zero(monkeypatch, cuts, tmp_path):
    """The renderer keeps a caption where it first put it, so one that once overlapped another stays higher up."""
    ffmpeg("-f", "lavfi", "-t", "25", "-i", "color=black:size=640x360:rate=10", *X264, str(tmp_path / "black.mp4"))
    captions = tmp_path / "captions.srt"
    captions.write_text("1\n00:00:06,000 --> 00:00:09,500\nFirst cue\n\n"
                        "2\n00:00:08,000 --> 00:00:23,000\nSecond cue\n")
    cuts.clear()
    assert_same_as_decoding_from_zero(monkeypatch, tmp_path / "black.mp4", tmp_path, 20, 22, burn_subtitles=captions)
    assert cuts == [False, False]


@pytest.mark.parametrize("change", [
    lambda probe: setattr(probe, "stderr", probe.stderr.replace("color_range:", "range=")),
    lambda probe: setattr(probe, "returncode", 1),
])
def test_unreadable_check_decodes_from_zero(monkeypatch, cuts, sources, tmp_path, change):
    run = subprocess.run

    def newer_ffmpeg(command, **options):
        result = run(command, **options)
        if "showinfo" in command:
            assert "color_range:" in result.stderr
            change(result)
        return result

    monkeypatch.setattr(subprocess, "run", newer_ffmpeg)
    media.render(sources / "plain.mp4", tmp_path / "out.mp4", clip=media.Clip(12, 13))
    assert cuts == [False]


def test_drive_without_links_decodes_from_zero(monkeypatch, cuts, sources, tmp_path):
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(os, "link", unsupported)
    assert_same_as_decoding_from_zero(monkeypatch, sources / "plain.mp4", tmp_path, 12, 13)
    assert cuts == [True, False, False]


def test_damaged_video_is_redone_from_zero(monkeypatch, cuts, sources, tmp_path):
    assert_same_as_decoding_from_zero(monkeypatch, sources / "damaged.mp4", tmp_path, 12, 13.5)
    assert cuts == [True, False, False]


def test_early_clips_other_containers_and_audio_decode_from_zero(cuts, sources, tmp_path):
    media.render(sources / "plain.mp4", tmp_path / "early.mp4", clip=media.Clip(10.9, 11.5))
    ffmpeg("-i", str(sources / "plain.mp4"), "-c", "copy", str(tmp_path / "source.mkv"))
    ffmpeg(*NOISE, str(tmp_path / "source.flac"))
    cuts.clear()
    media.render(tmp_path / "source.mkv", tmp_path / "mkv.mp4", clip=media.Clip(12, 13))
    media.render(tmp_path / "source.flac", tmp_path / "flac.mp3", clip=media.Clip(12, 13))
    media.render(sources / "plain.mp4", tmp_path / "plain.mp3", clip=media.Clip(12, 13))
    assert cuts == [False, False, False]


@pytest.mark.parametrize("moment", ["before", "while measuring", "while cutting", "while saving"])
def test_render_never_replaces_a_file(monkeypatch, sources, tmp_path, moment):
    existing, run, link, seen = tmp_path / "out.mp4", subprocess.run, os.link, []
    if moment == "before":
        existing.write_text("keep me")

    def spy(command, **options):
        now = "while measuring" if command[0] == "ffprobe" else "while cutting"
        if now == moment and "showinfo" not in command and not seen:
            seen.append(existing.write_text("keep me"))
        return run(command, **options)

    def late(*args):
        if moment == "while saving":
            existing.write_text("keep me")
        link(*args)

    monkeypatch.setattr(subprocess, "run", spy)
    monkeypatch.setattr(os, "link", late)
    with pytest.raises(RuntimeError, match="exists"):
        media.render(sources / "plain.mp4", existing, clip=media.Clip(12, 13))
    assert existing.read_text() == "keep me"
    assert list(tmp_path.iterdir()) == [existing]


def test_original_command_keeps_an_existing_file(sources, tmp_path):
    existing = tmp_path / "out.mp4"
    existing.write_text("keep me")
    with contextlib.suppress(RuntimeError):  # FFmpeg 9.1 fails here; 8.0.1 exits as if all went well.
        media.render(sources / "plain.mp4", existing, clip=media.Clip(1, 2))
    assert existing.read_text() == "keep me"
