# ruff: noqa
import os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
D = Path(__file__).parent / "diag"

def out(*a):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True)
    return r.stdout + (r.stderr[-1500:] if r.returncode else "")

def test_diag(tmp_path):
    print(out("ffmpeg", "-version").splitlines()[0])
    # The fixture that failed, with the encoder's noise substitution on (its default) and off.
    for pns in ("1", "0"):
        src = tmp_path / f"pns{pns}.mp4"
        out("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", "15", "-i", "testsrc2=size=160x90:rate=30000/1001", "-f", "lavfi", "-t", "15",
            "-i", "aevalsrc=0.3*sin(2*PI*(300+40*t)*t):s=44100", "-c:v", "libx264", "-preset", "veryfast", "-bf", "3", "-g", "60",
            "-c:a", "aac", "-aac_pns", pns, src)
        near = ["-copyts", "-start_at_zero", "-ss", "4", "-i", src]
        md5 = {}
        for name, a in (("old", ["-i", src]), ("audio seeked", near), ("audio from 0", [*near, "-i", src])):
            md5[name] = out("ffmpeg", "-nostdin", "-v", "error", *a, "-ss", "14.123", "-t", "0.877", "-map", f"{a.count('-i') - 1}:a:0", "-f", "framemd5", "-").splitlines()
        for name, m in md5.items():
            print(f"aac_pns={pns} {name}: {len(m)} lines, {sum(x != y for x, y in zip(md5['old'], m))} audio frames differ from old")
    print(out(sys.executable, D / "gen.py"))
    env_src = str(Path(__file__).parents[1] / "src"); os.environ["PYTHONPATH"] = env_src
    files = sorted(p for p in (D / "src").iterdir() if p.suffix in (".mp4", ".webm", ".mkv", ".flac", ".m4a", ".opus"))
    jobs = [("mp4", f) for f in files if f.suffix in (".mp4", ".webm", ".mkv")] + [(e, f) for e in ("flac", "mp3") for f in files if f.name.startswith("a.") or f.suffix == ".flac"]
    with ThreadPoolExecutor(4) as pool:
        for (e, f), r in zip(jobs, pool.map(lambda j: out(sys.executable, D / "matrix.py", *j), jobs)):
            print(e, r.rstrip() or f"{f.name} NOTHING")
    raise AssertionError("diagnostic only")
