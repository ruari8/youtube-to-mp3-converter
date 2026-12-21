"""Posts with pictures (Instagram, X, Pinterest, Bluesky…), saved by gallery-dl.

yt-dlp only downloads audio and video, so anything that can hold a picture goes
through gallery-dl, which handles a post's pictures and videos alike. It runs as
a subprocess because its configuration is global to a process, while the web UI
downloads several links at once.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import gallery_dl.extractor
from yt_dlp.utils import PlaylistEntries

from yt2mp3 import slideshow

if TYPE_CHECKING:
    from yt2mp3.engine import Request

COMMAND = [sys.executable, "-m", "gallery_dl"]
LOG_LINE = re.compile(r"\[([^\]]+)\]\[(warning|error)\] (.*)")
LOGIN_WALL = re.compile(r"\b(401|403)\b|Auth(Required|orization|entication)|(login|challenge|home) page|blocked by")

# Extractors that describe one post, where "item 5" means its fifth picture or video. On anything else
# (an account, a board…) it means the fifth post.
SINGLE_POSTS = {"post", "reel", "tweet", "pin", "submission", "status", "gallery", "album", "image", "photo", "set"}
# yt-dlp also covers these, but would leave the pictures behind.
PICTURE_SITES = {"instagram", "twitter", "pinterest", "tumblr"}
# TikTok has its own slideshow support, and YouTube has no pictures to offer.
NOT_OURS = {"tiktok", "youtube", "ytdl", "generic", "recursive", "test", "noop", "oauth"}


@dataclass(frozen=True)
class Naming:
    """How a site's files are named, in gallery-dl's format syntax. Matches how yt-dlp names the same posts.

    `!S:CW/` turns any value, even a missing one, into a single line of text.
    """
    site: str
    title: str
    post_id: str
    account: str


NAMING = {
    "instagram": Naming("Instagram", "Post by {username}", "{post_shortcode}", "{username}"),
    "twitter": Naming("X", "{author[nick]!S:CW/[b:60]}{content!S:CW/[b:90]? - //}", "{tweet_id}", "{user[name]}"),
}


@dataclass(frozen=True)
class Source:
    category: str
    kind: str

    @property
    def single(self) -> bool:
        return self.kind in SINGLE_POSTS


@dataclass
class Outcome:
    files: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    found: int = 0  # Files the post has, including any already downloaded.
    walled: bool = False  # The site wanted a login, and we have already said so.


_finding = threading.Lock()  # gallery-dl loads its extractors lazily, which isn't thread-safe.


def find(url: str) -> Source | None:
    """What gallery-dl would treat this link as, or None if it has nothing to add for it."""
    if not re.match(r"https?://", url):  # gallery-dl also has pseudo-URLs that read local files.
        return None
    with _finding:
        extractor = gallery_dl.extractor.find(url)
    if extractor is None or extractor.category in NOT_OURS:
        return None
    return Source(extractor.category, extractor.subcategory)


def goes_first(source: Source, yt_dlp_site: str) -> bool:
    """Whether to try gallery-dl before yt-dlp, rather than only when yt-dlp finds nothing."""
    if source.category in PICTURE_SITES:
        return source.kind != "reel"  # Always a lone video, which yt-dlp can often get without a login.
    return yt_dlp_site == "Generic" and source.category != "directlink"


def picks_slots(request: Request, source: Source) -> bool:
    return _selection(request, source)[1] is not None


def needs_login(source: Source, outcome: Outcome) -> bool:
    if outcome.found or not outcome.errors:
        return False
    # Without a login Instagram gives various misleading errors, such as "user could not be found".
    return source.category == "instagram" or any(map(LOGIN_WALL.search, outcome.errors))


def download(request: Request, source: Source, root: Path, listener: Callable[[dict[str, Any]], None]) -> Outcome:
    """Save the pictures and videos the request asks for. Errors are returned, not sent to the listener."""
    outcome = Outcome()
    posts, slots = _selection(request, source)
    options = ["--config-ignore", "--no-input", "--no-colors", "--no-mtime"]
    if request.cookies_from_browser:
        options += ["--cookies-from-browser", request.cookies_from_browser]
    if posts:
        options += ["--post-range", posts]
    if slots:
        chosen = _files_in_slots(options, request.url, slots, outcome)
        if not chosen:
            return outcome
        options += ["--range", ",".join(map(str, chosen))]
    # Starts each line we ask gallery-dl to print. Random, so that text from a post which ends up in gallery-dl's
    # own output can't pass for one of ours and name a file that was never downloaded.
    mark = f"@{secrets.token_hex(16)} "
    options += _saving_options(request, source, root, mark)

    title = source.category
    for line in _lines([*COMMAND, *options, "--", request.url], outcome):
        if line.startswith(mark):
            kind, _, value = line.removeprefix(mark).partition(" ")
            if kind == "title":
                title = value
            elif kind == "item":
                outcome.found += 1
                listener({"type": "item", "title": f"{title} #{value}" if value else title})
            # Like yt-dlp, report files that were already there.
            elif kind == "saved" or (kind == "had" and not request.new_only):
                path = Path(json.loads(value))
                if path not in outcome.files and path.is_file():
                    outcome.files.append(path)
                    listener({"type": "saved", "path": str(path)})
        elif match := LOG_LINE.match(line):
            if match[2] == "error":
                _record(outcome, match[3])
            else:
                listener({"type": "warning", "message": match[3]})
    return outcome


def _selection(request: Request, source: Source) -> tuple[str | None, str | None]:
    """Which posts, and which slots within each post, as (gallery-dl range, slide spec)."""
    if source.single:
        return None, request.slides or request.items or (f"1-{request.limit}" if request.limit else None)
    if not request.items:
        return (f"1-{request.limit}" if request.limit else None), request.slides
    ranges = []
    for part in PlaylistEntries.parse_playlist_items(request.items):
        first, last, step = (part.start, part.stop, part.step) if isinstance(part, slice) else (part, part, None)
        first, step = 1 if first is None else first, step or 1
        end = float("inf") if last is None else last
        if not 1 <= first <= end or step < 1:
            raise ValueError("Pick an account's posts by counting up from the newest, like 1,3-5.")
        ranges.append(f"{first}:{'' if end == float('inf') else int(end) + 1}:{step}")  # gallery-dl excludes the end.
    return ",".join(ranges), request.slides


def _files_in_slots(options: list[str], url: str, spec: str, outcome: Outcome) -> list[int]:
    """Positions, across every post, of the files in the chosen slots. Needs a listing, as -1 depends on the count."""
    slideshow.pick(spec, 1)  # Raises ValueError for a malformed spec before going online.
    messages = _listing(options, url, outcome)
    children = sum(message[0] == 6 for message in messages)
    if children > 1:  # Such as a Pinterest profile's boards. gallery-dl numbers the files of each one separately.
        _record(outcome, "This link holds several collections. To pick slots, use the link of one of them.")
        return []
    if children:
        messages = _listing(options, url, outcome, "--resolve-json")
    posts: list[list[int]] = []  # The slot number of each file, per post.
    for kind, *rest in messages:
        if kind == -1:
            _record(outcome, f"{rest[0]['error']}: {rest[0]['message']}")
        elif kind == 2:
            posts.append([])
        elif kind == 3:
            posts = posts or [[]]
            posts[-1].append(rest[1].get("num") or len(posts[-1]) + 1)
    outcome.found = sum(map(len, posts))
    chosen, position = [], 0
    for slots in posts:
        wanted = slideshow.pick(spec, max(slots, default=0))
        for slot in slots:
            position += 1
            if slot in wanted:
                chosen.append(position)
    if outcome.found and not chosen:
        _record(outcome, f"Nothing in slot {spec}: this has {max(max(s, default=0) for s in posts)} "
                         "pictures and videos.")
    elif chosen:
        outcome.found = 0  # The download counts them again.
    return chosen


def _listing(options: list[str], url: str, outcome: Outcome, how: str = "--dump-json") -> list[list[Any]]:
    listing = subprocess.run([*COMMAND, *options, how, "--", url], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        messages = json.loads(listing.stdout)
    except ValueError:
        messages = []
    if not messages:  # gallery-dl can log a problem and still print a valid, empty listing.
        for line in listing.stderr.splitlines():
            if (match := LOG_LINE.match(line)) and match[2] == "error":
                _record(outcome, match[3])
        if listing.returncode and not outcome.errors:
            _record(outcome, (listing.stderr.strip().splitlines() or ["Could not read this post."])[-1])
    return messages


def _saving_options(request: Request, source: Source, root: Path, mark: str) -> list[str]:
    options = ["--destination", str(request.output or root)]
    # The same preference as the yt-dlp path: an MP4 that plays everywhere, then whatever exists.
    options += ["--option", "downloader.ytdl.format=bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"]
    title = "{title|description|text|category!S:CW/[b:90]}"
    if naming := NAMING.get(source.category):
        folder = [] if request.output else [naming.site] if source.single else [naming.site, naming.account]
        options += ["--option", f"directory={json.dumps(folder)}"]
        if source.kind == "image":  # A link straight to an image file, which knows nothing about its post.
            title = "{filename}"
        else:
            title = naming.title
            # Always numbered by slot, so slot 5 stays "05" when it is picked alone.
            options += ["--filename", f"{title} [{naming.post_id}] {{num:>02}}.{{extension}}"]
    # Other sites keep gallery-dl's own folders and names: their names are only unique within those folders.
    if request.new_only:
        archive = (request.output or root) / ".yt2mp3-archive-pictures.sqlite3"
        archive.parent.mkdir(parents=True, exist_ok=True)
        options += ["--download-archive", str(archive)]
    for event, text in (("post", f"title {title}"), ("prepare", "item {num:?//}"),
                        ("after", "saved {_path!j}"), ("skip", "had {_path!j}")):
        options += ["--Print", f"{event}:{mark}{text}"]
    return options


def _lines(command: list[str], outcome: Outcome) -> Iterator[str]:
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as process:
        try:
            for line in process.stdout:
                yield line.rstrip("\n")
        except BaseException:  # Ctrl-C, or the caller failing: don't leave a download running behind us.
            process.kill()
            raise
    if process.returncode and not outcome.errors:
        _record(outcome, f"gallery-dl stopped unexpectedly (exit code {process.returncode}).")


def _record(outcome: Outcome, message: str) -> None:
    if message and message not in outcome.errors:
        outcome.errors.append(message)
