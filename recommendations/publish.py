"""
python publish.py              train on what I have read, save new recommendations on the Suwayomi server
python publish.py --dry-run    the same, but only print them

The library page of the UI shows one list of recommendations, its button switches to the next one.
Suwayomi can only show manga that it knows from a source, so every recommendation is searched there.
The found manga appear in the server's database, but not in the library.
"""

import json
import sys
import time
import urllib.request

import dataset
import main

META_KEY = "manga_stack_recommendations"  # the UI reads this key (ui/patches, recommendations patch)
SOURCES = {  # the first source that has the manga wins
    "Manga Demon": "2900023289777642714",
    "Asura Scans": "6247824327199706550",
}
N_LISTS = 10
LIST_SIZE = 10
MAX_ROUNDS = 40  # stop even if there are not enough manga on the sources
MAX_QUERIES = 4  # how many titles of one manga to search for


def publish(dry_run: bool) -> None:
    dataset.dump_my_interactions()
    main.offline(dataset.MY_ID)

    manga_ids = find_recommendations(N_LISTS * LIST_SIZE)
    if not manga_ids:
        sys.exit("nothing found on the sources, the old recommendations stay")

    # [1, 2, 3, 4, ...] -> [[1, 2], [3, 4], ...]
    lists = []
    for start in range(0, len(manga_ids), LIST_SIZE):
        lists.append(manga_ids[start : start + LIST_SIZE])

    if dry_run:
        print("dry run, nothing is saved")
        return

    save({"updated": int(time.time()), "lists": lists})
    print(f"saved {len(lists)} lists")


def find_recommendations(n: int) -> list[int]:
    """Returns ids of n recommended manga on the Suwayomi server (not AniList ids), the best are first"""
    all_items = dataset.load()[0].set_index("item_id")
    tried: list[int] = []  # AniList ids
    found: list[int] = []  # Suwayomi ids

    for _ in range(MAX_ROUNDS):
        recommended = main.online(dataset.MY_ID, k=LIST_SIZE, gamma=0.15, sigma=0.02, exclude=tried)

        for item_id in recommended.index:
            tried.append(item_id)
            item = all_items.loc[item_id]

            manga = find_on_sources(item.title, item.titles)
            if manga is None:
                print(f"  not found: {item.title}")
                continue
            if manga["inLibrary"] or manga["id"] in found:
                continue

            print(f"{item.title} -> {manga['title']} ({manga['source']})")
            found.append(manga["id"])
            if len(found) == n:
                print(f"{len(found)} found, {len(tried)} tried")
                return found

    print(f"{len(found)} found, {len(tried)} tried")
    return found


def find_on_sources(title: str, all_titles: list[str]) -> dict | None:
    """Search for the manga by its titles. Only an exact title counts, so it is never a different manga"""
    known_titles = {dataset._simplify(t) for t in all_titles + [title]}
    known_titles.discard("")

    # the sources are in English, so titles in other alphabets find nothing
    queries = [title]
    for other_title in all_titles:
        if other_title.isascii() and other_title not in queries:
            queries.append(other_title)

    for source_name, source_id in SOURCES.items():
        for query in queries[:MAX_QUERIES]:
            for manga in search(source_id, query):
                if dataset._simplify(manga["title"]) in known_titles:
                    return {**manga, "source": source_name}
    return None


def search(source_id: str, title: str) -> list[dict]:
    query = """mutation($source: LongString!, $title: String!) {
      fetchSourceManga(input: {source: $source, type: SEARCH, page: 1, query: $title}) {
        mangas { id title inLibrary } } }"""
    time.sleep(0.3)  # be polite to the source
    try:
        return ask(query, source=source_id, title=title)["fetchSourceManga"]["mangas"]
    except (OSError, RuntimeError) as error:
        print(f"  search failed: {title}: {error}")
        return []


def save(recommendations: dict) -> None:
    query = """mutation($key: String!, $value: String!) {
      setGlobalMeta(input: {meta: {key: $key, value: $value}}) { meta { key } } }"""
    ask(query, key=META_KEY, value=json.dumps(recommendations))


def ask(query: str, **variables: str) -> dict:
    """Send a query to the Suwayomi server"""
    body = json.dumps({"query": query, "variables": variables}).encode()
    request = urllib.request.Request(dataset.SUWAYOMI, body, dataset.HEADERS)
    answer = json.load(urllib.request.urlopen(request, timeout=60))
    if answer.get("errors"):
        raise RuntimeError(answer["errors"][0]["message"])
    return answer["data"]


if __name__ == "__main__":
    publish(dry_run="--dry-run" in sys.argv)
