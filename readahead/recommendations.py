"""Once every RECOMMEND_INTERVAL_HOURS, run recommendations/publish.py: it trains the recommender
on what was read, and saves new lists of recommended titles on the server. The library page of the
UI shows them (the recommendations patch in ui/patches).

It runs as a process of its own, with the Python of recommendations/.venv, which has the libraries
that it needs. Its output goes to RECOMMEND_LOG. The time of that file is the time of the last
run, so the interval continues across restarts. A failed run waits for the next interval too."""

import logging
import os
import subprocess
import time

import suwayomi
from config import PROJECT, RECOMMEND_INTERVAL_HOURS, RECOMMEND_LOG

log = logging.getLogger("readahead")

FOLDER = os.path.join(PROJECT, "recommendations")
PYTHON = os.path.join(FOLDER, ".venv", "bin", "python")
TIMEOUT_SECONDS = 3600  # a normal run takes about 7 minutes


def recommender() -> None:
    """Run publish.py when it is due and the server answers."""
    if not os.path.exists(PYTHON):
        log.info("recommendations: off, %s does not exist", PYTHON)
        return
    while True:
        time.sleep(60)
        try:
            if time.time() >= next_due() and suwayomi.answers():
                publish()
        except Exception:
            log.exception("recommendations failed, see %s", RECOMMEND_LOG)


def next_due() -> float:
    """When the next run is due, in seconds since the epoch. Before the first run, 0 (now)."""
    if not os.path.exists(RECOMMEND_LOG):
        return 0
    return os.path.getmtime(RECOMMEND_LOG) + RECOMMEND_INTERVAL_HOURS * 3600


def publish() -> None:
    log.info("recommendations: start")
    os.makedirs(os.path.dirname(RECOMMEND_LOG), exist_ok=True)
    with open(RECOMMEND_LOG, "w", encoding="utf-8") as output:
        # nice: training uses all processor cores, everything else goes first
        subprocess.run(
            ["nice", PYTHON, "-u", "publish.py"],
            cwd=FOLDER,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=TIMEOUT_SECONDS,
            check=True,
        )
    log.info("recommendations: done")
