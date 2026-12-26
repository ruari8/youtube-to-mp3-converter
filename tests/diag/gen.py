# ruff: noqa
"""Writes the test sources (about 40 MB, 40 s each, 160x90) into ./src"""
import subprocess, sys
from pathlib import Path
R = Path(__file__).parent / 'src'; R.mkdir(exist_ok=True)
def ff(*a): subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *map(str, a)], check=True, cwd=R, stderr=subprocess.DEVNULL)
def V(rate='30'): return ['-f', 'lavfi', '-t', 40, '-i', f'testsrc2=size=160x90:rate={rate},noise=alls=12:allf=t:all_seed=1']
def A(sr=44100, d=40): return ['-f', 'lavfi', '-t', d, '-i', f'aevalsrc=0.2*sin(2*PI*(300+20*t)*t)+0.1*sin(2*PI*3100*t)|0.2*sin(2*PI*(500+13*t)*t):s={sr}[a];anoisesrc=r={sr}:a=0.05:seed=7:d={d}[n];[a][n]amix=2:duration=first:normalize=0']
Y = ['-pix_fmt', 'yuv420p']; AAC = ['-c:a', 'aac', '-b:a', '128k']; OPUS = ['-c:a', 'libopus']
def X(g=150, p='scenecut=0', bf=3): return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', 30, '-g', g, '-bf', bf, '-x264-params', p, *Y]
def H(p): return ['-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params', 'log-level=none:' + p, '-tag:v', 'hvc1', *Y]
def VP9(g, *a): return ['-c:v', 'libvpx-vp9', '-cpu-used', 8, '-deadline', 'realtime', '-b:v', '200k', '-g', g, *a, *Y]
def AV1(g): return ['-c:v', 'libsvtav1', '-preset', 10, '-crf', 50, '-g', g, *Y]
both = ['-map', 0, '-map', 1]
ff(*V(), *A(), *X(30), *AAC, 'h264_gop1s.mp4')
ff(*V(), *A(), *X(), *AAC, 'h264_gop5s.mp4')
ff(*V(), *A(), *X(9999), *AAC, 'h264_one_keyframe.mp4')
ff(*V(), *A(), *X(90, 'open-gop=1:scenecut=0'), *AAC, 'h264_open_gop3s.mp4')
ff(*V(), *X(360, 'open-gop=1:scenecut=0:min-keyint=360'), 'h264_open_gop12s.mp4')
ff(*V(), *X(100, 'intra-refresh=1:keyint=100'), 'h264_intra_refresh.mp4')
ff(*V('30000/1001'), *A(48000), *X(), *AAC, 'h264_29.97.mp4')
ff(*V(), *A(), *X(120), '-vf', "select='not(mod(n,3))+gt(mod(n,17),9)'", '-fps_mode', 'vfr', *AAC, 'h264_vfr.mp4')
ff('-itsoffset', 1.37, *V(), *A(), *both, *X(), *AAC, 'h264_video_late.mp4')
ff(*V(), '-itsoffset', 0.73, *A(), *both, *X(), *AAC, 'h264_audio_late.mp4')
ff('-itsoffset', 5.2, *V(), '-itsoffset', 5.9, *A(), *both, *X(), *AAC, 'h264_start5.mp4')
ff(*V(), *A(), *X(), *AAC, '-use_editlist', 0, 'h264_no_edit_list.mp4')
ff(*V(), *X(), 'h264_no_audio.mp4')
ff(*V(), *A(d=25), *X(), *AAC, 'h264_audio_ends_early.mp4')
ff('-i', 'h264_gop5s.mp4', '-c', 'copy', '-movflags', 'frag_keyframe+empty_moov+default_base_moof', 'h264_fragmented_no_index.mp4')
ff('-i', 'h264_gop5s.mp4', '-c', 'copy', '-movflags', '+dash+frag_keyframe+empty_moov', 'h264_fragmented_dash.mp4')
ff(*V(), *A(), *H('keyint=90:open-gop=1:bframes=3'), *AAC, 'hevc_open_gop.mp4')
ff(*V(), *H('keyint=9999'), 'hevc_one_keyframe.mp4')
ff(*V(), *A(), *AV1(150), *AAC, 'av1_aac.mp4')
ff(*V(), *AV1(9999), 'av1_one_keyframe.mp4')
ff(*V(), *A(48000), *VP9(150), *OPUS, 'vp9_opus.mp4')
ff(*V(), *A(48000), *VP9(150, '-cpu-used', 5, '-lag-in-frames', 25, '-auto-alt-ref', 1), *OPUS, 'vp9_altref_opus.mp4')
ff(*V(), *VP9(9999), 'vp9_one_keyframe.mp4')
# As yt-dlp leaves them: soft subtitles, cover art, chapters and tags.
(R / 'c.srt').write_text(''.join(f'{i+1}\n00:00:{i*3:02d},300 --> 00:00:{i*3+2:02d},{900 if i%2 else 100}\nCue number {i} here\n\n' for i in range(13)))
(R / 'meta.txt').write_text(';FFMETADATA1\ntitle=Hello\n' + ''.join(f'[CHAPTER]\nTIMEBASE=1/1000\nSTART={i*7000}\nEND={min(40,i*7+7)*1000}\ntitle=Ch{i}\n' for i in range(6)))
ff('-f', 'lavfi', '-i', 'color=red:s=64x64', '-frames:v', 1, 'cover.jpg')
ff('-i', 'h264_start5.mp4', '-i', 'c.srt', '-i', 'cover.jpg', '-i', 'meta.txt', '-map', '0:v', '-map', '0:a', '-map', 1, '-map', 2, '-map_metadata', 3, '-map_chapters', 3, '-c', 'copy', '-c:s', 'mov_text', '-disposition:v:1', 'attached_pic', 'h264_subs_cover_chapters.mp4')
# Audio only.
ff(*A(), 'a.flac')
subprocess.run('ffmpeg -nostdin -v error -i a.flac -c copy -f flac - > a_piped_no_seektable.flac', shell=True, check=True, cwd=R)
ff('-i', 'a.flac', '-i', 'cover.jpg', '-i', 'meta.txt', '-map', 0, '-map', 1, '-map_metadata', 2, '-map_chapters', 2, '-c', 'copy', '-disposition:v', 'attached_pic', 'a_cover_chapters.flac')
ff(*A(), *AAC, 'a.m4a'); ff(*A(48000), *OPUS, 'a.opus')
# Millisecond timestamps.
ff('-i', 'vp9_opus.mp4', '-c', 'copy', 'vp9_opus.webm'); ff('-i', 'h264_gop5s.mp4', '-c', 'copy', 'h264.mkv')
# AAC whose decoder makes up noise.
ff(*V(), '-f', 'lavfi', '-t', 40, '-i', 'anoisesrc=r=44100:a=0.3:seed=3', *X(), '-c:a', 'aac', '-aac_coder', 'twoloop', '-b:a', '96k', 'aac_noise_pns.mp4')
if sys.platform == 'darwin': ff(*V(), *A(), *X(), '-c:a', 'aac_at', '-profile:a', 4, '-b:a', '48k', 'aac_he.mp4')
# Lying indexes: no keyframe table means "every frame is a keyframe"; or a table that points 40 frames late.
for s in ('h264_gop5s', 'h264_one_keyframe', 'h264_open_gop12s', 'hevc_open_gop', 'hevc_one_keyframe', 'vp9_one_keyframe', 'av1_one_keyframe'):
    b = (R / f'{s}.mp4').read_bytes(); assert b.count(b'stss') == 1
    (R / f'bad_{s}.mp4').write_bytes(b.replace(b'stss', b'free'))
b = bytearray((R / 'h264_gop5s.mp4').read_bytes()); i = b.find(b'stss')
for k in range(1, int.from_bytes(b[i+8:i+12])):
    o = i + 12 + 4*k; b[o:o+4] = (int.from_bytes(b[o:o+4]) + 40).to_bytes(4)
(R / 'bad_table_40_frames_late.mp4').write_bytes(b)
