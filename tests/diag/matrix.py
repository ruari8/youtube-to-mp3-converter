# ruff: noqa
"""media.render from origin/main (old/media_old.py) against this branch's: whole-file bytes, else decoded frames and samples.
PYTHONPATH=<branch>/src python matrix.py <mp4|flac|mp3> src/<files>"""
import collections, importlib.util, shutil, subprocess, sys, tempfile
from pathlib import Path
from yt2mp3 import media as new
B = Path(__file__).parent; O = Path(tempfile.mkdtemp(dir=B))
spec = importlib.util.spec_from_file_location('media_old', B / 'old/media_old.py')
old = importlib.util.module_from_spec(spec); sys.modules['media_old'] = old; spec.loader.exec_module(old)
runs, real, ext = [], subprocess.run, sys.argv[1]
def spy(c, **k):
    if c[0] == 'ffmpeg': runs.append(c)
    return real(c, **k)
def raw(p, *a): return real(['ffmpeg', '-v', 'error', '-i', str(p), *a], capture_output=True, check=True).stdout
for src in map(Path, sys.argv[2:]):
    d = new.duration(src); count = collections.Counter()
    clips = [(0, 1), (5, 6), (10, 11), (11, 12), (20, 21), (19.99, 21), (20-1/30, 21), (20.001, 21), (25.0, 26.2),
             (23.4567, 24.6789), (33.3, 34.3), (d-1, d), (d-.4, d+.2)]
    for captions in ([None, (B / 'src/c.srt').resolve()] if ext == 'mp4' else [None]):
        for s, e in clips:
            a, b = O / f'old.{ext}', O / f'new.{ext}'
            for m, p in ((old, a), (new, b)):
                p.unlink(missing_ok=True); runs.clear(); subprocess.run = spy
                try: m.render(src.resolve(), p, clip=m.Clip(s, e), burn_subtitles=captions)
                finally: subprocess.run = real
            path = 'retried from 0' if len(runs) == 2 else 'seek' if '-copyts' in runs[0] else 'from 0'
            if a.read_bytes() == b.read_bytes(): r = 'same bytes'
            else:
                same = [raw(a, *x) == raw(b, *x) for x in (['-map', '0:v?', '-f', 'framemd5', '-'], ['-map', '0:a?', '-f', 's16le', '-'])]
                r = f'frames {"same" if same[0] else "DIFFER"}, audio {"same" if same[1] else "DIFFERS"}'
            count[f'{path}: {r}'] += 1
    print(f'{src.name:34}', '; '.join(f'{v} {k}' for k, v in sorted(count.items())), flush=True)
shutil.rmtree(O)
