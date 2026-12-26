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


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("sources")
    ffmpeg(*VIDEO, *NOISE, *X264, *AAC, "-g", "60", str(root / "plain.mp4"))
    # One keyframe in the whole file, uneven frame times, and audio and video that start late and apart.
    ffmpeg("-itsoffset", "2.2", *VIDEO, "-itsoffset", "2.9", *NOISE, "-map", "0", "-map", "1", *X264, *AAC,
           "-g", "9999", "-sc_threshold", "0", "-vf", "select='mod(n,3)+gt(mod(n,17),9)'", "-fps_mode", "vfr",
           str(root / "awkward.mp4"))
    ffmpeg(*VIDEO, *X264, "-g", "60", str(root / "silent.mp4"))
    ffmpeg(*NOISE, str(root / "noise.flac"))
    # Without its keyframe table every frame claims to be one, so a seek lands where nothing can be decoded.
    data = (root / "awkward.mp4").read_bytes()
    assert data.count(b"stss") == 1
    (root / "bad_index.mp4").write_bytes(data.replace(b"stss", b"free"))
    (root / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:12,500\nFirst\n\n"
                                       "2\n00:00:12,700 --> 00:00:14,000\nSecond\n")
    return root


@pytest.fixture
def runs(monkeypatch) -> list[list[str]]:
    """Every ffmpeg command `render` runs."""
    commands, run = [], subprocess.run

    def spy(command, **options):
        if command[0] == "ffmpeg":
            commands.append(command)
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", spy)
    return commands


def assert_same_as_decoding_from_zero(monkeypatch, source, tmp_path, start, end, **options):
    suffix = ".flac" if source.suffix == ".flac" else ".mp4"
    near, zero = tmp_path / f"near{suffix}", tmp_path / f"zero{suffix}"
    media.render(source, near, clip=media.Clip(start, end), **options)
    with monkeypatch.context() as patch:
        patch.setattr(media, "PREROLL", 10**9)
        media.render(source, zero, clip=media.Clip(start, end), **options)
    assert near.read_bytes() == zero.read_bytes()


@pytest.mark.parametrize(("name", "captions"), [
    ("plain.mp4", False), ("awkward.mp4", True), ("silent.mp4", False), ("noise.flac", False)])
@pytest.mark.parametrize(("start", "end"), [
    (12.012, 13),  # On a keyframe of the plain video.
    (12.0119, 13),  # Just before it.
    (14.123, 15),  # Up to the end.
])
def test_far_clip_starts_decoding_nearby_and_changes_nothing(
        monkeypatch, runs, sources, tmp_path, name, captions, start, end):
    options = {"burn_subtitles": sources / "captions.srt"} if captions else {}
    assert_same_as_decoding_from_zero(monkeypatch, sources / name, tmp_path, start, end, **options)
    near, zero = runs
    assert float(near[near.index("-ss", 0, near.index("-i")) + 1]) >= 2
    assert "-ss" not in zero[:zero.index("-i")]


def test_bad_index_never_loses_the_start_of_the_clip(monkeypatch, runs, sources, tmp_path):
    assert_same_as_decoding_from_zero(monkeypatch, sources / "bad_index.mp4", tmp_path, 12.5, 13.5)
    assert len(runs) == 3  # The seek, the retry from 0:00, and the comparison.


def test_early_clips_and_other_containers_decode_from_zero(runs, sources, tmp_path):
    media.render(sources / "plain.mp4", tmp_path / "early.mp4", clip=media.Clip(10.9, 11.5))
    ffmpeg("-i", str(sources / "plain.mp4"), "-c", "copy", str(tmp_path / "source.mkv"))
    runs.clear()
    media.render(tmp_path / "source.mkv", tmp_path / "mkv.mp4", clip=media.Clip(12, 13))
    media.render(sources / "plain.mp4", tmp_path / "from_mp4.mp3", clip=media.Clip(12, 13))
    assert len(runs) == 2 and all("-ss" not in run[:run.index("-i")] for run in runs)


def test_render_never_replaces_a_file(sources, tmp_path):
    existing = tmp_path / "out.mp4"
    existing.write_text("keep me")
    with pytest.raises(RuntimeError, match="already exists"):
        media.render(sources / "plain.mp4", existing, clip=media.Clip(12, 13))
    assert existing.read_text() == "keep me"
