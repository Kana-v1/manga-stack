"""
python dataset.py items          manga from MangaBaka -> data/items.pkl
python dataset.py seeds          mangas from my library. AniList does not provide list of all users, we have to ask for the readers of a specific manga
python dataset.py me             what I have read, from my Suwayomi server -> data/my_interactions.csv (the server must be running)
python dataset.py interactions   get users data (what they're reading and their interactions with those items), from AniList -> data/interactions.csv (about 3 hours)
"""

import io
import json
import sqlite3
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pandas as pd

DATA = Path(__file__).resolve().parent / "data"
MANGABAKA = "https://api.mangabaka.org/v2/database/"
ANILIST = "https://graphql.anilist.co"
SUWAYOMI = "http://127.0.0.1:4567/api/graphql"
MY_ID = 0  # my user_id in interactions
HEADERS = {"User-Agent": "python-client/1.0", "Content-Type": "application/json"}


class Items(pd.DataFrame):
    """One row per manga"""

    item_id: pd.Series  # 105398 (AniList id)
    title: pd.Series  # "Solo Leveling"
    titles: pd.Series  # ["나 혼자만 레벨업", "I Level Up Alone", ...]
    type: pd.Series  # "manga", "manhwa", "manhua", "oel" (made in English) or "other"
    genres: pd.Series  # ["Drama", "Fantasy", "Action", ...]
    # {"Based on a Novel": "core", "Handsome Male Lead": "recurrent", ...}
    # weights: core, defining, recurrent, incidental, unweighted
    tags: pd.Series
    description: pd.Series  # "In a world where awakened beings called..." ("" = none)
    popularity_rank: pd.Series  # 1.0 = most popular (NaN = unknown)
    rating: pd.Series  # 86.1, average of all readers, 0 to 100 (NaN = not rated)


class Interactions(pd.DataFrame):
    """One row per person and manga."""

    user_id: pd.Series  # 7 (AniList id)
    item_id: pd.Series  # 105398 (same as in Items)
    # "CURRENT", "COMPLETED", "DROPPED", "PAUSED", "REPEATING"
    # or "PLANNING" (wants to read, so not a read)
    status: pd.Series
    chapters_read: pd.Series  # 179
    score: pd.Series  # 90.0, this person's own, 1 to 100 (NaN = not scored)
    timestamp: pd.Series  # 1798298203, last change, seconds since 1970
    downloaded: pd.Series  # "2026-12-28", when we got it from AniList


def load() -> tuple[Items, Interactions]:
    items = pd.read_pickle(DATA / "items.pkl")
    interactions = pd.read_csv(DATA / "interactions.csv")
    # the file keeps every download of a person, use only the newest one
    newest = interactions.groupby("user_id")["downloaded"].transform("max")
    interactions = interactions[interactions["downloaded"] == newest]
    if (DATA / "my_interactions.csv").exists():
        mine = pd.read_csv(DATA / "my_interactions.csv")
        # ignore_index: both files number their rows from 0, and row numbers must not repeat
        interactions = pd.concat([interactions, mine], ignore_index=True)
    # only titles that are in items (AniList lists also contain novels)
    interactions = interactions[interactions["item_id"].isin(items["item_id"])]
    # cast changes nothing in the data, it only tells the editor which columns there are
    return cast(Items, items), cast(Interactions, interactions)


def dump_items() -> None:
    def download(name: str) -> bytes:
        return urllib.request.urlopen(urllib.request.Request(MANGABAKA + name, headers=HEADERS)).read()

    newest = json.loads(download("manifest.json"))["days"][0]["date"]
    archive = download(f"series.v2.{newest}.tar.zst")

    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extract("series.sqlite", folder, filter="data")
        db = sqlite3.connect(f"{folder}/series.sqlite")
        items = pd.read_sql(ITEMS_QUERY, db)
        db.close()

    items = items.drop_duplicates("item_id", ignore_index=True)
    items["titles"] = items["titles"].map(json.loads)  # every known title, in all languages
    items["genres"] = items["genres"].map(json.loads)  # ["Action", "Fantasy"]
    items["tags"] = items["tags"].map(json.loads)  # {"Dungeon": "core", "Dragons": "recurrent"}
    items.to_pickle(DATA / "items.pkl")
    print(f"{len(items):,} items")
    
    
def update_seeds() -> None:
    """Add library titles that seeds.csv does not have yet. Rows already there stay as they are."""

    library_titles = [manga["title"] for manga in _ask_suwayomi("{ mangas(condition: {inLibrary: true}) { nodes { title } } }")]
    manga_by_title = _manga_by_title()

    # item_id: 187602, title: "Emperor of Steel", mangabaka_title: "Iron Emperor"
    seeds = pd.read_csv(DATA / "seeds.csv")
    titles_in_seeds = set(seeds["title"])
    new_seeds = []
    for library_title in library_titles:
        if library_title in titles_in_seeds:
            continue

        manga = manga_by_title.get(_simplify(library_title))
        if manga:
            new_seeds.append({"item_id": manga.item_id, "title": library_title, "mangabaka_title": manga.title})
            print(f"added: {library_title} -> {manga.title} (anilist.co/manga/{manga.item_id})")
        else:
            print(f"NOT FOUND, add it to seeds.csv by hand: {library_title}")
    pd.concat([seeds, pd.DataFrame(new_seeds)]).to_csv(DATA / "seeds.csv", index=False)
    print(f"{len(new_seeds)} new seeds")


def dump_my_interactions(min_chapters: int = 5) -> None:
    """
    Save what I have read as rows of the user MY_ID. The file is written from scratch every time.

    Titles outside the library count only from min_chapters read, and without adult ones:
    most of them were opened once and say nothing about what to recommend.
    """
    update_seeds()  # so new library titles have an item_id
    seeds = pd.read_csv(DATA / "seeds.csv")
    id_by_title = dict(zip(seeds["title"], seeds["item_id"]))  # "Emperor of Steel" -> 187602
    manga_by_title = _manga_by_title()

    rows = []
    for manga in _ask_suwayomi("{ mangas { nodes { title inLibrary lastReadChapter { chapterNumber lastReadAt } } } }"):
        last_read = manga["lastReadChapter"] or {"chapterNumber": 0, "lastReadAt": 0}  # not started
        chapters_read = max(0, int(last_read["chapterNumber"]))  # 112.8 -> 112, and -1 = no number
        item_id = id_by_title.get(manga["title"])

        if not manga["inLibrary"]:
            if chapters_read < min_chapters:
                continue
            match = manga_by_title.get(_simplify(manga["title"]))
            if not match or {"Adult", "Hentai"} & set(match.genres):
                continue
            item_id = item_id or match.item_id
        if not item_id:
            continue  # update_seeds has already printed it as NOT FOUND

        rows.append(
            {
                "user_id": MY_ID,
                "item_id": item_id,
                "status": "CURRENT" if chapters_read else "PLANNING",
                "chapters_read": chapters_read,
                "score": None,  # Suwayomi has no scores
                "timestamp": int(last_read["lastReadAt"]),
                "downloaded": str(date.today()),
            }
        )

    # the same manga can be there twice, from two sources: keep the one I read further
    table = pd.DataFrame(rows).sort_values("chapters_read", ascending=False).drop_duplicates("item_id")
    table.to_csv(DATA / "my_interactions.csv", index=False)
    print(f"{len(table)} manga of mine, {(table['chapters_read'] > 0).sum()} of them started")


def dump_interactions(max_age_days: int = 30) -> None:
    """Download the lists of people we don't have yet, or got more than max_age_days ago."""
    users_file, out = DATA / "users.csv", DATA / "interactions.csv"
    if not users_file.exists():
        seeds = pd.read_csv(DATA / "seeds.csv")["item_id"].tolist()
        pd.DataFrame({"user_id": _pick_users(seeds)}).to_csv(users_file, index=False)

    users = pd.read_csv(users_file)["user_id"]  # one column of AniList user ids: 7, 12, ...
    if out.exists():
        # drop users who's data is fresher than `max_age_days` from downloading again
        saved = pd.read_csv(out)
        threshold = str(date.today() - timedelta(days=max_age_days))
        fresh = saved[saved["downloaded"] >= threshold]
        users = users[~users.isin(fresh["user_id"])]

    query = """query ($id: Int) { MediaListCollection(userId: $id, type: MANGA) { lists { entries {
      mediaId status progress score(format: POINT_100) updatedAt } } } }"""
    print(f"{len(users):,} people to download, each is saved right away: stop with Ctrl+C at any time")
    start = time.monotonic()
    for n, user_id in enumerate(users, start=1):
        answer = _ask_anilist(query, id=user_id)
        if n % 10 == 0 or n == len(users):
            minutes_left = (time.monotonic() - start) / n * (len(users) - n) / 60
            print(f"{n:,} of {len(users):,} people, about {minutes_left:.0f} min left", flush=True)
        if not answer:
            continue
        rows = [
            {
                "user_id": user_id,
                "item_id": entry["mediaId"],
                "status": entry["status"],  # PLANNING = wants to read, so not a read
                "chapters_read": entry["progress"],
                "score": entry["score"] or None,  # 0 = not scored
                "timestamp": entry["updatedAt"],
                "downloaded": str(date.today()),
            }
            for group in answer["MediaListCollection"]["lists"]
            for entry in group["entries"]
        ]
        if rows:  # a title can be in several of a reader's lists
            table = pd.DataFrame(rows).drop_duplicates("item_id")
            text = table.to_csv(header=not out.exists(), index=False)
            # one unbuffered write, so stopping the script can't leave half a person in the file
            with open(out, "ab", buffering=0) as file:
                file.write(text.encode())


ITEMS_QUERY = """
SELECT CAST(anilist.id AS INTEGER) AS item_id,
       (SELECT title FROM series_titles WHERE series_id = series.id
        ORDER BY language = 'en' DESC, language LIKE '%-Latn' DESC, is_primary DESC,
                 traits LIKE '%official%' DESC, position LIMIT 1) AS title,
       (SELECT json_group_array(title) FROM series_titles WHERE series_id = series.id) AS titles,
       type,
       (SELECT json_group_array(name) FROM series_tags JOIN tags ON tags.id = tag_id
        WHERE series_id = series.id AND is_genre) AS genres,
       (SELECT json_group_object(name, weight) FROM series_tags JOIN tags ON tags.id = tag_id
        WHERE series_id = series.id AND NOT is_genre) AS tags,
       coalesce(series.description, '') AS description,
       popularity_global_current AS popularity_rank,  -- 1 = most popular
       stats.rating  -- average, 0 to 100
FROM series
JOIN series_sources AS anilist ON anilist.series_id = series.id AND provider = 'anilist'
LEFT JOIN series_stats AS stats ON stats.series_id = series.id
WHERE type != 'novel'
ORDER BY popularity_rank IS NULL, popularity_rank
"""


def _simplify(title: str) -> str:
    """The Extra's Academy Survival Guide -> theextrasacademysurvivalguide"""
    return "".join(char for char in title.lower() if char.isalnum())


def _manga_by_title() -> dict:
    """ironemperor -> its row in items, for every known title of every manga"""
    all_manga = pd.read_pickle(DATA / "items.pkl")
    manga_by_title = {}
    for manga in all_manga[["item_id", "title", "titles", "genres"]].itertuples():
        for any_title in manga.titles:
            # different manga can share a title: keep the first one
            manga_by_title.setdefault(_simplify(any_title), manga)
            
    return manga_by_title


def _ask_suwayomi(query: str) -> list[dict]:
    """The manga that the query finds on my server. Only reads."""
    request = urllib.request.Request(SUWAYOMI, json.dumps({"query": query}).encode(), HEADERS)
    return json.load(urllib.request.urlopen(request, timeout=60))["data"]["mangas"]["nodes"]


def _ask_anilist(query: str, **variables: int) -> dict | None:
    """The answer, or None if AniList has no such user or title."""
    body = json.dumps({"query": query, "variables": variables}).encode()
    while True:
        time.sleep(2)  # AniList allows 30 requests per minute
        try:
            request = urllib.request.Request(ANILIST, body, HEADERS)
            return json.load(urllib.request.urlopen(request, timeout=60))["data"]
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            if error.code != 429 and error.code < 500:  # 429 = too many requests
                raise
        except OSError:  # no connection
            pass
        print("AniList is busy or unreachable, trying again in a minute")
        time.sleep(60)


def _pick_users(seeds: list[int], pages: int = 3) -> list[int]:
    """The most recently active readers of each title, 50 per page."""
    query = """query ($id: Int, $page: Int) { Page(page: $page, perPage: 50) {
      mediaList(mediaId: $id, type: MANGA, status_not: PLANNING, sort: UPDATED_TIME_DESC) { userId } } }"""
    users = set()
    for n, item_id in enumerate(seeds, start=1):
        for page in range(1, pages + 1):
            answer = _ask_anilist(query, id=item_id, page=page)
            if answer:
                users.update(reader["userId"] for reader in answer["Page"]["mediaList"])
        print(f"looking for readers: {n} of {len(seeds)} manga, {len(users):,} people", flush=True)
    return sorted(users)


if __name__ == "__main__":
    if sys.argv[1:] == ["items"]:
        dump_items()
    elif sys.argv[1:] == ["seeds"]:
        update_seeds()
    elif sys.argv[1:] == ["me"]:
        dump_my_interactions()
    elif sys.argv[1:] == ["interactions"]:
        dump_interactions()
    else:
        print(__doc__)
