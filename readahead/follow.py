"""Follow mode: between passes, keep the titles being read prepared further ahead.

The hourly pass keeps AHEAD chapters ready, which is too few and too late on a new title: you
can read a dozen chapters before the next pass. Every FOLLOW_INTERVAL_SECONDS this loop finds the
titles with a chapter opened in the last FOLLOW_WINDOW_MINUTES, in the library or not, and queues
the next FOLLOW_AHEAD unread chapters after the furthest one opened. The chapter open now is
being read, so it is not queued.

It does not update the library or clean up: the pass does (cleanup.py deletes the downloads of
titles outside the library too). It queues a chapter at most once per service run, so a chapter
whose job fails waits for the pass instead of failing every minute.
"""

import logging
import time

import download_record
import jobs
import planner
import suwayomi
from config import FOLLOW_AHEAD, FOLLOW_INTERVAL_SECONDS, FOLLOW_WINDOW_MINUTES
from datatypes import QueuedChapter

log = logging.getLogger("readahead")


def follower() -> None:
    """Follow the titles being read, forever, while the server answers."""
    while True:
        time.sleep(FOLLOW_INTERVAL_SECONDS)
        try:
            if suwayomi.answers():
                follow()
        except Exception:
            log.exception("follow failed")


def follow() -> list[QueuedChapter]:
    """Queue the next FOLLOW_AHEAD chapters of each title being read. Returns the chapters queued."""
    since = int(time.time()) - FOLLOW_WINDOW_MINUTES * 60
    titles = suwayomi.mangas(sorted(suwayomi.recently_read(since)))
    recorded = download_record.load()
    queued: list[QueuedChapter] = []
    for manga in titles:
        plan = planner.plan_title(manga, recorded, ahead=FOLLOW_AHEAD, text_ahead=0, opened=True)
        for c in plan.upscale:
            # "idle": no job for it in this service run. The upscale job reads the text too.
            if not c.done and jobs.status(c.id).state == "idle":
                q = QueuedChapter(id=c.id, chapter=f"{manga.title} {c.name}")
                jobs.enqueue(q.id, "upscale", q.chapter)
                queued.append(q)
    if queued:
        log.info("follow: queued %s", [q.chapter for q in queued])
    return queued
