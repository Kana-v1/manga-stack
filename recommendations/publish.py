"""
python publish.py              train on what I have read, save new recommendations on the Suwayomi server
python publish.py --dry-run    the same, but only print them
python publish.py --new ID     one more list, without traininga

Since Suwayomi is private server, it doesn't have enough data to provide recommendations.
To get proper data external sources are used. The issue is that recommendations are made in their "coordinate system".
In essense, we're recommending items ids that are known to those sources, but have nothing to do with Suwayomi. 
The process of converting between "their" and "suwayomi" items is quite long. 
Solution is to prepare in advance some number of recommended lists and return them on request. 
And by demand recommend a new item from scratch (so offline + online + sources-resolve)

The UI marks every manga that it has shown. Marked manga are not recommended again for SEEN_DAYS.
"""

import json
import sys
import time
import urllib.request
from dataclasses import dataclass

import dataset
import main

DAY = 24 * 3600  # seconds


@dataclass
class ServerManga:
    """
    A manga that the Suwayomi server knows, in the library or not
    """

    id: int  # Suwayomi id
    in_library: bool
    seen: int  # when the UI showed it as a recommendation, in seconds. 0 = never


@dataclass
class Recommendations:
    """
    What the UI shows. Saved on the server as one JSON text
    """

    lists: list[list[int]]  # Suwayomi ids
    request: str | None  # the last answered request of the "New" button, the UI waits for its id
    updated: int = 0  # seconds


class SuwayomiServer:
    """
    Everything that this script reads from the Suwayomi server or changes on it
    """

    # Metadata keys, shared with the UI (ui/patches, recommendations patch)
    META_KEY = "manga_stack_recommendations"  # the saved lists
    SEEN_KEY = "manga_stack_recommendation_seen"  # on a manga: when the UI showed it, in seconds
    PINNED_KEY = "webUI_isPinned"  # on a source: "true" if it is pinned in the UI

    def load_manga(self) -> list[ServerManga]:
        nodes = self._ask("{ mangas { nodes { id inLibrary meta { key value } } } }")["mangas"]["nodes"]

        all_manga = []
        for node in nodes:
            meta = {pair["key"]: pair["value"] for pair in node["meta"]}
            seen = int(meta.get(self.SEEN_KEY, 0))
            all_manga.append(ServerManga(id=node["id"], in_library=node["inLibrary"], seen=seen))
        return all_manga

    def load_recommendations(self) -> Recommendations:
        query = "query($key: String!) { metas(condition: {key: $key}) { nodes { value } } }"
        nodes = self._ask(query, key=self.META_KEY)["metas"]["nodes"]
        if not nodes:
            return Recommendations(lists=[], request=None)

        saved = json.loads(nodes[0]["value"])
        return Recommendations(saved["lists"], saved.get("request"), saved["updated"])

    def save_recommendations(self, recommended_items: list[list[int]], request: str | None) -> None:
        """
        Saves the recommended items on the server, where the UI reads them from
        """
        
        value = json.dumps({"updated": int(time.time()), "request": request, "lists": recommended_items})
        query = """mutation($key: String!, $value: String!) {
          setGlobalMeta(input: {meta: {key: $key, value: $value}}) { meta { key } } }"""
        self._ask(query, key=self.META_KEY, value=value)
        print(f"saved {len(recommended_items)} lists")

    def load_source_ids(self) -> list[str]:
        """
        Returns the sources (manga providers) that are pinned in the UI, those with the most library manga first
        """

        answer = self._ask("""{
          sources { nodes { id meta { key value } } }
          mangas(condition: {inLibrary: true}) { nodes { sourceId } } }""")

        pinned = []
        for source in answer["sources"]["nodes"]:
            meta = {pair["key"]: pair["value"] for pair in source["meta"]}
            if meta.get(self.PINNED_KEY) == "true":
                pinned.append(source["id"])

        library = [manga["sourceId"] for manga in answer["mangas"]["nodes"]]  # one source id per manga
        return sorted(pinned, key=library.count, reverse=True)

    def search_source(self, source_id: str, title: str) -> list[dict]:
        """
        Returns the manga that a source finds: [{"id": 4695, "title": "Sword-Devouring Swordmaster"}]
        """

        query = """mutation($source: LongString!, $title: String!) {
          fetchSourceManga(input: {source: $source, type: SEARCH, page: 1, query: $title}) {
            mangas { id title } } }"""
        time.sleep(0.3)  # be polite to the source
        return self._ask(query, source=source_id, title=title)["fetchSourceManga"]["mangas"]

    def has_chapters(self, manga_id: int) -> bool:
        """
        Asks the source for the chapters of a manga. The server saves them, as when the UI opens the manga
        """

        query = """mutation($id: Int!) {
          fetchMangaAndChapters(input: {id: $id, fetchManga: false, fetchChapters: true}) {
            chapters { id } } }"""
        time.sleep(0.3)  # be polite to the source
        try:
            return len(self._ask(query, id=manga_id)["fetchMangaAndChapters"]["chapters"]) > 0
        except RuntimeError as error:
            if "No chapters found" in str(error):  # the server's error for an empty list
                return False
            raise

    def _ask(self, query: str, **variables: str | int) -> dict:
        body = json.dumps({"query": query, "variables": variables}).encode()
        request = urllib.request.Request(dataset.SUWAYOMI, body, dataset.HEADERS)
        answer = json.load(urllib.request.urlopen(request, timeout=60))
        if answer.get("errors"):
            raise RuntimeError(answer["errors"][0]["message"])
        return answer["data"]


class SourceSearch:
    """
    Finds AniList items on the sources, by title.

    Remembers the results in RESULTS_FILE, so the same item is searched only once in REMEMBER_DAYS
    """

    MAX_QUERIES = 4  # how many titles of one manga to search for
    REMEMBER_DAYS = 7

    # {"204435": {"manga_id": 4695, "time": 1798700000}}: AniList id -> Suwayomi id, null if not found
    RESULTS_FILE = dataset.DATA / "source_searches.json"

    def __init__(self, server: SuwayomiServer) -> None:
        self.server = server
        self.source_ids = server.load_source_ids() 
        if not self.source_ids:
            sys.exit("no pinned sources, pin at least one in the UI (Browse -> Sources)")

        self.results: dict[str, dict] = {}  # what RESULTS_FILE contains
        if self.RESULTS_FILE.exists():
            self.results = json.loads(self.RESULTS_FILE.read_text())

    def find(self, item_id: int, title: str, all_titles: list[str]) -> int | None:
        """Returns the Suwayomi id of the item, or None if no source has it with chapters"""
        result = self.results.get(str(item_id))
        if result is None or not self._is_fresh(result):
            manga_id = self._search(title, all_titles)
            result = {"manga_id": manga_id, "time": int(time.time())}
            self.results[str(item_id)] = result
            self.RESULTS_FILE.write_text(json.dumps(self.results))
        return result["manga_id"]

    def missing_items(self) -> list[int]:
        """AniList ids of the items that no source has with chapters"""
        missing = []
        for item_id, result in self.results.items():
            if result["manga_id"] is None and self._is_fresh(result):
                missing.append(int(item_id))
        return missing

    def items_of(self, manga_ids: set[int]) -> list[int]:
        """Suwayomi ids -> AniList ids, for the manga that were found by a search"""
        return [int(item_id) for item_id, result in self.results.items() if result["manga_id"] in manga_ids]

    def _is_fresh(self, result: dict) -> bool:
        return time.time() - result["time"] < self.REMEMBER_DAYS * DAY

    def _search(self, title: str, all_titles: list[str]) -> int | None:
        """
        Only an exact title counts, so it is never a different manga.
        A manga without chapters does not count, because there is nothing to read
        """
        known_titles = {dataset._simplify(t) for t in all_titles + [title]}
        known_titles.discard("")

        # the sources are in English, so titles in other alphabets find nothing
        queries = [title]
        for other_title in all_titles:
            if other_title.isascii() and other_title not in queries:
                queries.append(other_title)

        for source_id in self.source_ids:
            for query in queries[: self.MAX_QUERIES]:
                for manga in self.server.search_source(source_id, query):
                    same_title = dataset._simplify(manga["title"]) in known_titles
                    if same_title and self.server.has_chapters(manga["id"]):
                        return manga["id"]
        return None


class Publisher:
    """
    Makes the lists of recommendations and saves them on the server
    """

    EXCLUDED_TYPES = ("manhua",)  # never recommend these. All types: manga, manhwa, manhua, oel, other
    MIN_RATING = 60  # never recommend manga rated lower (0 to 100). Manga without a rating stay
    SEEN_DAYS = 30  # do not recommend a manga again for so long after the UI showed it

    LIST_SIZE = 10
    N_LISTS = 10  # how many lists the daily run makes
    MAX_LISTS = 20  # with the lists that the "New" button adds

    MAX_ROUNDS = 40  # stop even if there are not enough manga on the sources
    MAX_FAILURES = 10  # so many failed searches = the source is down, stop

    def __init__(self, server: SuwayomiServer) -> None:
        self.server = server

    def publish_all(self, dry_run: bool) -> None:
        dataset.dump_my_interactions()
        main.offline(dataset.MY_ID)

        manga_ids = self._find_recommendations(self.N_LISTS * self.LIST_SIZE, skip=set())
        if not manga_ids:
            sys.exit("nothing found on the sources, the old recommendations stay")

        # [1, 2, 3, 4, ...] -> [[1, 2], [3, 4], ...]
        lists = []
        for start in range(0, len(manga_ids), self.LIST_SIZE):
            lists.append(manga_ids[start : start + self.LIST_SIZE])

        if dry_run:
            print("dry run, nothing is saved")
            return
        self.server.save_recommendations(lists, request=self.server.load_recommendations().request)

    def publish_new(self, request: str) -> None:
        """Put one more list before the saved ones. It has no manga from the saved lists"""
        lists = self.server.load_recommendations().lists
        in_lists = {manga_id for manga_ids in lists for manga_id in manga_ids}

        new_list = self._find_recommendations(self.LIST_SIZE, skip=in_lists)
        if new_list:
            lists = [new_list] + lists
        self.server.save_recommendations(lists[: self.MAX_LISTS], request)

    def _find_recommendations(self, n: int, skip: set[int]) -> list[int]:
        """
        Find n recommended manga that I have not seen yet

        Params:
            n - how many manga to find
            skip - Suwayomi ids that must not be recommended

        Returns Suwayomi ids (not AniList ids), the best are first
        """
        all_items = dataset.load()[0].set_index("item_id")
        sources = SourceSearch(self.server)

        skip = set(skip)
        for manga in self.server.load_manga():
            seen_recently = time.time() - manga.seen < self.SEEN_DAYS * DAY
            if manga.in_library or seen_recently:
                skip.add(manga.id)

        # AniList ids that `online` must not return
        exclude = all_items.index[all_items["type"].isin(self.EXCLUDED_TYPES)].tolist()
        exclude += all_items.index[all_items["rating"] < self.MIN_RATING].tolist()
        exclude += sources.missing_items()
        exclude += sources.items_of(skip)

        found: list[int] = []  # Suwayomi ids
        n_failures = 0

        for _ in range(self.MAX_ROUNDS):
            recommended = main.online(dataset.MY_ID, k=self.LIST_SIZE, gamma=0.15, sigma=0.02, exclude=exclude)

            for item_id in recommended.index:
                exclude.append(item_id)
                item = all_items.loc[item_id]

                try:
                    manga_id = sources.find(item_id, item.title, item.titles)
                except (OSError, RuntimeError) as error:
                    print(f"  search failed: {item.title}: {error}")
                    n_failures += 1
                    if n_failures == self.MAX_FAILURES:
                        sys.exit("too many failed searches, the old recommendations stay")
                    continue

                if manga_id is None:
                    print(f"  not found: {item.title}")
                    continue
                if manga_id in skip or manga_id in found:
                    continue

                print(f"{item.title} -> {manga_id}")
                found.append(manga_id)
                if len(found) == n:
                    return found

        return found


if __name__ == "__main__":
    publisher = Publisher(SuwayomiServer())
    if sys.argv[1:2] == ["--new"]:
        publisher.publish_new(request=sys.argv[2])
    else:
        publisher.publish_all(dry_run="--dry-run" in sys.argv)
