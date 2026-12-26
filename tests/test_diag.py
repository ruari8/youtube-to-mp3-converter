# ruff: noqa
import array
import collections
import hashlib
import subprocess

from test_media import *  # noqa: F403


def out(*a):
    return subprocess.run([str(x) for x in a], capture_output=True, check=True).stdout


def test_diag(sources, tmp_path):
    print(out("ffmpeg", "-version").decode().splitlines()[0])
    src = sources / "plain.mp4"
    enc = ("-map 0:v:0 -map 0:a:0? -c:v libx264 -preset fast -crf 18 -pix_fmt yuv420p -c:a aac -b:a 192k "
           "-movflags +faststart").split()
    probe = "-map 0:v:0 -to 14.123 -frames:v 1 -f framecrc -".split()
    cut = ["-ss", "14.123", "-t", str(15 - 14.123)]
    near = ["-copyts", "-start_at_zero", "-ss", "4"]
    variants = {"old": ([], []), "new": (near, probe), "new_noprobe": (near, []),
                "input_only": (["-ss", "4"], None)}
    keep = {}
    for name, (before, after) in variants.items():
        seen = collections.Counter()
        for _ in range(25):
            p = tmp_path / f"{name}.mp4"
            c = cut if after is not None else ["-ss", "10.123", "-t", str(15 - 14.123)]
            out("ffmpeg", "-nostdin", "-y", "-v", "error", *before, "-i", src, *c, *enc, p, *(after or []))
            h = hashlib.md5(p.read_bytes()).hexdigest()[:8]
            v = out("ffmpeg", "-v", "error", "-i", p, "-map", "0:v", "-f", "framemd5", "-")
            a = out("ffmpeg", "-v", "error", "-i", p, "-map", "0:a", "-f", "s16le", "-")
            sizes = out("ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts,dts,duration,size,flags",
                        "-of", "csv=p=0", p).decode().splitlines()
            key = (h, hashlib.md5(v).hexdigest()[:8], hashlib.md5(a).hexdigest()[:8])
            seen[key] += 1
            keep.setdefault(name, {})[key] = (v.decode().splitlines(), array.array("h", a), sizes)
        print(name, "file/video/audio hashes", dict(seen))
    ref = next(iter(keep["old"].values()))
    for name, group in keep.items():
        for key, (v, a, sizes) in group.items():
            dv = [(x, y) for x, y in zip(ref[0], v, strict=False) if x != y]
            da = [i for i, (x, y) in enumerate(zip(ref[1], a, strict=False)) if x != y]
            ds = [(x, y) for x, y in zip(ref[2], sizes, strict=False) if x != y]
            print(name, key[0], "frames", len(ref[0]), len(v), "video diffs", len(dv), dv[:4], "samples", len(ref[1]),
                  len(a), "audio diffs", len(da), da[:3], da[-3:],
                  "max", max((abs(ref[1][i] - a[i]) for i in da), default=0),
                  "packets", len(ref[2]), len(sizes), "packet diffs", len(ds), ds[:6])
    # What reaches the encoders, before any encoding.
    for stream, fmt in (("v", ["-f", "framemd5"]), ("a", ["-c:a", "pcm_f32le", "-f", "framemd5"])):
        got = {}
        for name, before in (("old", []), ("new", near)):
            runs = {out("ffmpeg", "-nostdin", "-v", "error", *before, "-i", src, *cut, "-map", f"0:{stream}:0",
                        *fmt, "-").decode() for _ in range(25)}
            got[name] = sorted(runs)
            print("decoded", stream, name, "distinct results", len(runs))
        a, b = (got[n][0].splitlines() for n in ("old", "new"))
        diff = [(i, x, y) for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y]
        print("decoded", stream, "lines", len(a), len(b), "diffs", len(diff), diff[:6])
    raw = [array.array("f", out("ffmpeg", "-nostdin", "-v", "error", *b, "-i", src, *cut, "-map", "0:a:0",
                                "-f", "f32le", "-")) for b in ([], near)]
    d = [i for i, (x, y) in enumerate(zip(*raw, strict=False)) if x != y]
    print("float samples", len(raw[0]), len(raw[1]), "diffs", len(d), d[:5], d[-3:],
          "max", max((abs(raw[0][i] - raw[1][i]) for i in d), default=0))
    raise AssertionError("diagnostic only")
