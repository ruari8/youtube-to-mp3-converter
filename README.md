# yt2mp3

Save audio, video and pictures from YouTube, TikTok, SoundCloud, X, Instagram and the 1,800+ other sites [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports. Comes as a command, a small local web page, and a Chrome side panel for cutting exact clips out of YouTube videos.

I mostly use it to turn YouTube concert clips into MP3s for Spotify's Local Files. MP3s are tagged with title, artist and cover art, so they look right in Spotify.

## What it does

| You give it | You get |
| --- | --- |
| A YouTube or SoundCloud link | MP3 (default), M4A, FLAC, WAV, or MP4 with `-f mp4` |
| A TikTok, X, Instagram or other video link | MP4 (default), or just the audio with `-f mp3` |
| An Instagram carousel or an X post | Every picture and video. Pick slots with `--items 1,5` |
| A picture post on Pinterest, Bluesky or [another site gallery-dl supports](https://github.com/mikf/gallery-dl/blob/master/docs/supportedsites.md) | The pictures |
| A TikTok slideshow (photo post) | Every image, plus the sound when TikTok offers it. Pick slides with `--slides 1,5`; skip the sound with `--no-sound` |
| An account, channel or playlist | Everything on it, the newest N with `-n N` (any number), or picked items with `--items 1,3-5` |
| The same account again with `--new-only` | Only posts you haven't downloaded yet |

What it can't do:

- Private posts, or posts that need a login, unless you pass `--cookies chrome` (or `safari`, `firefox`) to use your browser's session.
- Instagram without a login, mostly. When a site wants one, yt2mp3 retries with your Chrome cookies, so being logged in there is enough (macOS may ask for keychain access). Use `--cookies safari` or `--cookies firefox` for another browser.
- The music attached to an Instagram picture post.
- Live streams that are still live.
- DRM-protected services (Spotify, Netflix, Apple Music and similar).
- Make audio better than the source. FLAC and 320 kbps MP3 preserve what YouTube sent; they can't add back detail it never had.

## Install

Needs [uv](https://docs.astral.sh/uv/), FFmpeg, and Deno (YouTube's anti-bot challenges run in it).

```bash
brew install uv ffmpeg deno
git clone https://github.com/ruari8/youtube-to-mp3-converter.git yt2mp3
cd yt2mp3
uv tool install --force .
```

That puts `yt2mp3` on your PATH. Rerun the last line after pulling changes.

## Use

```bash
yt2mp3 "https://youtu.be/dQw4w9WgXcQ"                         # MP3
yt2mp3 "https://youtu.be/dQw4w9WgXcQ" -f flac                 # lossless
yt2mp3 "https://youtu.be/dQw4w9WgXcQ" -b 320 -o ~/Music/Local # 320 kbps, into a folder Spotify watches
yt2mp3 "https://www.tiktok.com/@user/video/123"               # MP4
yt2mp3 "https://www.tiktok.com/@user/video/123" -f mp3        # just the sound
yt2mp3 "https://www.tiktok.com/@user/photo/123"               # slideshow images (+ sound)
yt2mp3 "https://www.tiktok.com/@user/photo/123" --slides 1 --no-sound   # just the first image
yt2mp3 "https://www.tiktok.com/@user/photo/123" --slides 2-4,-1         # slides 2 to 4 and the last one
yt2mp3 "https://www.tiktok.com/@user" -n 10                   # newest 10 posts on an account
yt2mp3 "https://www.tiktok.com/@user" --new-only              # everything you don't already have
yt2mp3 "https://www.instagram.com/p/ABC/"                     # carousel: every picture and video
yt2mp3 "https://www.instagram.com/p/ABC/" --items 1,5         # just slots 1 and 5
yt2mp3 "https://x.com/user/status/123" "https://youtu.be/…"   # several links at once
```

Keep the quotes: without them the shell trips over the `?` in many links.

On a single post `--items` picks slots, counting from 1 in the order the post shows them, and `-1` is the last. On an account it picks posts, and `--slides` picks slots within each. Names of saved Instagram and X files end in the slot number. Pictures come with the default format; asking for `-f mp3` or `-f mp4` gets only audio or video.

Run `yt2mp3 --help` for every option. `--subs` (MP4 only) embeds English subtitles and also leaves an `.srt` file next to the video.

Files go to `~/Downloads/yt2mp3/<site>/`, with accounts and playlists in their own subfolder. Set `YT2MP3_DIR` to change the root, or use `-o` for a single run. Filenames include the post's ID, so the same title from two posts never collides. Pictures from sites other than TikTok, Instagram and X keep gallery-dl's own names and subfolders, inside the `-o` folder too.

## Web page

```bash
yt2mp3 web
```

Opens `http://127.0.0.1:8008/`: paste a link, pick a format, and download. It saves to the same folders as the command.

`yt2mp3 web --host 0.0.0.0` lets your phone use it over your network. Only do that on a network you trust: anyone on it can start downloads, including of posts only your browser's logins can see, and fetch what you've downloaded through the page.

## Chrome side panel (macOS)

Cut a clip out of the YouTube video you're watching, to the millisecond, and save it as MP3, FLAC or MP4 (optionally with English subtitles burned in).

1. Install yt2mp3 as above, then run `yt2mp3 chrome` once.
2. Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, and pick this repo's `extension/` folder.
3. Pin **yt2mp3 · Clip & save**, open a YouTube video and click it.

Chrome starts the helper itself when you download; nothing needs to stay running. Clips save to `~/Downloads/yt2mp3/YouTube/`. After changing the Python code, run `uv tool install --force .` again; after changing the extension, click **Reload** on its card.

## Changed in 2.0

- Downloads go to `~/Downloads/yt2mp3/<site>/` instead of `~/Downloads/YouTube_MP3` and friends. If Spotify watches an old folder, point it at the new one or pass `-o`.
- Filenames end with ` [<post id>]`. Spotify shows the embedded title tag, not the filename.
- `-f mp4` / `-f flac` / `-b 320` replace `--mp4` / `--flac` / `-q 320`; the old spellings still work.
- Instagram carousels download every item by default, pictures included since 2.1; pick with `--items`.
- `yt2mp3-web` still works; `yt2mp3 web` is the new spelling.

## When downloads break

Sites change constantly and yt-dlp keeps up. Update it first:

```bash
uv tool upgrade yt2mp3
```

If YouTube says "Sign in to confirm you're not a bot", yt2mp3 retries once with your Chrome cookies (macOS may ask for keychain access). If it still fails, turn off any VPN or try another network; YouTube blocks most VPN and cloud IPs.

## Development

```bash
uv sync                    # creates .venv with dev tools
uv run pytest              # offline suite: real yt-dlp + FFmpeg against a local server
uv run pytest -m live      # real downloads from YouTube and TikTok
node --test tests/extension.test.mjs   # extension time parsing
uv run ruff check .
```

| Path | What's there |
| --- | --- |
| `src/yt2mp3/engine.py` | Chooses yt-dlp or gallery-dl for a link, and the only code that talks to yt-dlp: a `Request` in, `Event`s while it runs, a `Result` listing the files written |
| `src/yt2mp3/gallery.py` | Posts with pictures, through gallery-dl run as a subprocess |
| `src/yt2mp3/slideshow.py` | TikTok photo posts, which yt-dlp lists but can't download |
| `src/yt2mp3/cli.py`, `web.py`, `chrome.py` | The three front ends |
| `src/yt2mp3/media.py` | FFmpeg clipping and subtitle burning for the Chrome panel |
| `extension/` | The Chrome side panel |
| `soundcut/` | Sound Cut, a separate trimmer/soundboard app hosted at soundeffect.ruari.dev ([its README](soundcut/README.md)) |

## Legal

For personal archiving of content you have the right to download. Respect each platform's terms and copyright law.
