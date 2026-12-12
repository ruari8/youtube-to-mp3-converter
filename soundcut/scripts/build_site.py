#!/usr/bin/env python3
"""Build a complete VPS release in soundcut/dist/release: public/, library.json and the server code."""
import json
import shutil
import subprocess

import pack


def build():
    output = pack.DIST / 'release'
    public = output / 'public'
    media = public / 'media'
    media.mkdir(parents=True, exist_ok=True)
    tracks = pack.load()
    if len(tracks) != 9 or not all(track.get('videoUrl') for track in tracks):
        raise SystemExit('All nine original MP4 videos are required.')
    for track in tracks:
        source = pack.media_path(track['videoUrl'])
        video = media / (track['id'] + '.mp4')
        audio = media / (track['id'] + '.m4a')
        if not video.exists() or video.stat().st_mtime < source.stat().st_mtime:
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-map', '0:v:0', '-map', '0:a:0',
                            '-c', 'copy', '-movflags', '+faststart', str(video)], check=True)
        if not audio.exists() or audio.stat().st_mtime < source.stat().st_mtime:
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-map', '0:a:0', '-vn',
                            '-c:a', 'copy', '-movflags', '+faststart', str(audio)], check=True)
        track['videoUrl'] = '/media/' + video.name
        track['url'] = '/media/' + audio.name
        print(f'Prepared {track["name"]}', flush=True)
    shutil.copytree(pack.FRONTEND / 'assets', public / 'assets/trimmer', dirs_exist_ok=True)
    html = (pack.FRONTEND / 'index.html').read_text()
    html = html.replace('<html lang="en">', '<html lang="en" data-library="fixed" data-shared="true">')
    html = html.replace('Runs on your computer', 'Private sound library')
    html = html.replace('Full tracks. Any cut you like.', 'Full videos. Any cut you like.')
    html = html.replace('No uploads. No account. Just your sounds.', 'Full videos in. Your own MP3 cuts out.')
    html = html.replace('<option value="wav">WAV · lossless PCM</option>', '')
    html = html.replace('↓ Download cut', '↓ Download MP3')
    html = html.replace('Choose a full track,', 'Choose a video,')
    html = html.replace(' Added files must be selected again after reopening.', '')
    html = html.replace(' WAV exports preserve the decoded audio without further lossy compression.', '')
    html = html.replace('<script id="bundled-library" type="application/json">null</script>',
                        '<script id="bundled-library" type="application/json">' +
                        json.dumps(tracks).replace('<', '\\u003c') + '</script>')
    (public / 'index.html').write_text(html)
    (output / 'library.json').write_text(json.dumps(tracks, indent=2) + '\n')
    for name in ('auth.py', 'library.py'):
        shutil.copyfile(pack.SERVER / name, output / name)
    print(f'Release ready: {output}')


if __name__ == '__main__':
    build()
