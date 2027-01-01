"""The comments under a title on its source, for the title page of the UI (the comments patch in
ui/patches). Only Manga Demon (demonicscans.org) has them.

The site answers its own comments widget with JSON (API). It needs no login. Every discussion has an
id. The id of a title's discussion is in the HTML of its page. Nothing is fetched before the UI
asks, and an answer is kept for KEEP_SECONDS, so that the site gets few requests.
"""

import re
import time
import urllib.request
from typing import Literal
from urllib.parse import urlencode, urlsplit

import suwayomi
from datatypes import Comments, Struct

SITE = "https://demonicscans.org"
API = f"{SITE}/comments_api.php"
DISCUSSION_ID = re.compile(r'id="cw-comments"[^>]*\bdata-chapter="(\d+)"')
KEEP_SECONDS = 3600

type Sort = Literal["best", "newest"]


class Kept(Struct):
    """An answer of the site, and when it came."""

    fetched: float  # seconds since 1970
    comments: Comments


# Manga id -> the id of its discussion on the site. It never changes.
_discussions: dict[int, int] = {}
# URL -> the answer.
_kept: dict[str, Kept] = {}


class NoComments(Exception):
    """The title is not from a source with comments."""


class MangaUrl(Struct):
    real_url: str | None  # its page on the source


class MangaUrlAnswer(Struct):
    manga: MangaUrl


def threads(manga_id: int, sort: Sort, offset: int) -> Comments:
    """The comments of a title, without their replies. The site gives them in parts: offset 0 is
    the first part, and next_offset of a part starts the next one."""
    query = {"chapterid": discussion(manga_id), "sort": sort, "offset": offset}
    return get(f"{API}?{urlencode(query)}")


def replies(manga_id: int, comment_id: int, offset: int) -> Comments:
    """The replies to one comment, in parts like threads()."""
    query = {"chapterid": discussion(manga_id), "thread": comment_id, "offset": offset}
    return get(f"{API}?{urlencode(query)}")


def discussion(manga_id: int) -> int:
    """The id of the title's discussion, from the page of the title on the site."""
    if manga_id in _discussions:
        return _discussions[manga_id]
    data = suwayomi.gql("query($id: Int!) { manga(id: $id) { realUrl } }", {"id": manga_id})
    url = MangaUrlAnswer.model_validate(data).manga.real_url or ""
    if urlsplit(url).netloc != urlsplit(SITE).netloc:
        raise NoComments(f"no comments for titles from {urlsplit(url).netloc or 'this source'}")
    found = DISCUSSION_ID.search(fetch(url).decode(errors="replace"))
    if not found:
        raise RuntimeError(f"no comments section on {url}: the site changed")
    _discussions[manga_id] = int(found.group(1))
    return _discussions[manga_id]


def get(url: str) -> Comments:
    """An answer of the comments API: the kept one, or a new one when that is too old."""
    now = time.time()
    kept = _kept.get(url)
    if kept and now - kept.fetched < KEEP_SECONDS:
        return kept.comments
    comments = Comments.model_validate_json(fetch(url))
    # Forget the old answers, so that they do not collect in memory.
    for old_url, old in list(_kept.items()):
        if now - old.fetched >= KEEP_SECONDS:
            _kept.pop(old_url, None)
    _kept[url] = Kept(fetched=now, comments=comments)
    return comments


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        body: bytes = response.read()
        return body
