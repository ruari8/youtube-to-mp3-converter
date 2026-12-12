"""Shared paths and the saved Stream Deck sound pack, used by every Sound Cut script.

The pack is personal media and is not in git. Point SOUNDCUT_PACK at it if it
is not in the default place.
"""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

SOUNDCUT = Path(__file__).resolve().parents[1]
FRONTEND = SOUNDCUT / 'frontend'
SERVER = SOUNDCUT / 'server'
DIST = SOUNDCUT / 'dist'
PACK = Path(os.environ.get('SOUNDCUT_PACK') or SOUNDCUT.parent / 'downloads/stream-deck-sounds')

LABELS = {
    '01-proud-to-be-an-american': ('Proud to be an American', 'Lee Greenwood'),
    '02-jojo-leave-get-out': ('Leave (Get Out)', 'JoJo'),
    '03-lenny-kravitz-american-woman': ('American Woman', 'Lenny Kravitz'),
    '04-northern-ireland-wonderful-day': ('Days Like This', 'Northern Ireland'),
    '05-nigel-farage-boring': ('Boring, boring, boring', 'Nigel Farage'),
    '06-eagle': ('Eagle', 'Sound effect'),
    '07-air-horn': ('Air horn', 'Sound effect'),
    '08-soulja-boy-kiss-me-thru-the-phone': ('Kiss Me Thru the Phone', 'Soulja Boy'),
    '09-northern-irish-bouncer': ('Belfast bouncer', 'Northern Ireland'),
}
# Tracks with several original cuts name each one; others are just "Original cut".
CUT_LABELS = {'05-nigel-farage-boring': {1: 'Single boring', 5: 'Triple boring'}}


def media_path(url: str) -> Path:
    """The pack file behind a `/media/...` URL returned by `load`."""
    return PACK / unquote(url.removeprefix('/media/'))


def load(pack: Path = PACK) -> list[dict]:
    """The pack's tracks with presets. Audio and video URLs are `/media/<path inside the pack>`."""
    manifest = pack / 'sources-and-timestamps.json'
    if not manifest.exists():
        return []
    root = pack.resolve()
    library = []
    for record in json.loads(manifest.read_text()):
        audio = (pack / record['full_audio']).resolve()
        if not audio.is_relative_to(root) or not audio.is_file():
            continue
        name, category = LABELS.get(record['name'], (record['title'], 'Your audio'))
        labels = CUT_LABELS.get(record['name'], {})
        track = {
            'id': record['name'], 'name': name, 'category': category,
            'youtubeId': parse_qs(urlparse(record['url']).query).get('v', [None])[0],
            'duration': record['audio_duration_seconds'],
            'url': '/media/' + quote(audio.relative_to(root).as_posix()),
            'presets': [{'label': labels.get(clip['end_seconds'], 'Original cut'),
                         'start': clip['start_seconds'], 'end': clip['end_seconds']} for clip in record['clips']],
        }
        video = (pack / record['full_video']).resolve()
        if video.is_relative_to(root) and video.is_file():
            track['videoUrl'] = '/media/' + quote(video.relative_to(root).as_posix())
        library.append(track)
    return library
