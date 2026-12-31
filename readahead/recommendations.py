"""Runs recommendations/publish.py, which saves lists of recommended titles on the server. The
library page of the UI shows them (the recommendations patch in ui/patches). It runs:

- once every RECOMMEND_INTERVAL_HOURS: train on what was read, and make all lists again
- when the "New" button of the UI asks for one more list. The UI saves the id of its request in
  the global metadata of the server (REQUEST_KEY), so the button works on every device. The request
  is answered when the saved recommendations (RESULT_KEY) contain the same id.

publish.py is a process of its own, with the Python of recommendations/.venv, which has the
libraries that it needs. The output of the daily run goes to RECOMMEND_LOG. The time of that file is
the time of the last run, so the interval continues across restarts. A failed run waits for the
next interval too."""

import logging
import os
import subprocess
import time

import suwayomi
from config import PROJECT, RECOMMEND_INTERVAL_HOURS, RECOMMEND_LOG, RECOMMEND_NEW_LOG
from datatypes import Nodes, Struct

log = logging.getLogger("readahead")

FOLDER = os.path.join(PROJECT, "recommendations")
PYTHON = os.path.join(FOLDER, ".venv", "bin", "python")
CHECK_SECONDS = 3  # between two looks for a request
TIMEOUT_SECONDS = 3600  # a daily run takes up to 10 minutes

REQUEST_KEY = "manga_stack_recommendations_request"  # the UI writes it
RESULT_KEY = "manga_stack_recommendations"  # META_KEY in publish.py


class Meta(Struct):
    key: str
    value: str


class MetasAnswer(Struct):
    metas: Nodes[Meta]


class Result(Struct):
    """The part of the saved recommendations that is needed here."""

    request: str | None = None


def recommender() -> None:
    """Run publish.py when it is due, or when the UI asks for a new list."""
    if not os.path.exists(PYTHON):
        log.info("recommendations: off, %s does not exist", PYTHON)
        return
    tried = None  # the last request that ran. A failed one must not run again and again
    while True:
        time.sleep(CHECK_SECONDS)
        try:
            request = open_request()
            if request and request != tried:
                tried = request
                publish(["--new", request], RECOMMEND_NEW_LOG)
            elif time.time() >= next_due():
                publish([], RECOMMEND_LOG)
        except OSError:
            pass  # the server does not answer: it is off, or it starts
        except Exception:
            log.exception("recommendations failed, see %s and %s", RECOMMEND_LOG, RECOMMEND_NEW_LOG)


def open_request() -> str | None:
    """The id of the UI's last request, or None when it has its answer."""
    data = suwayomi.gql(
        "query($keys: [String!]) { metas(filter: {key: {in: $keys}}) { nodes { key value } } }",
        {"keys": [REQUEST_KEY, RESULT_KEY]},
    )
    values = {meta.key: meta.value for meta in MetasAnswer.model_validate(data).metas.nodes}
    request = values.get(REQUEST_KEY)
    result = Result.model_validate_json(values.get(RESULT_KEY, "{}"))
    return None if request == result.request else request


def next_due() -> float:
    """When the next daily run is due, in seconds since the epoch. Before the first run, 0 (now)."""
    if not os.path.exists(RECOMMEND_LOG):
        return 0
    return os.path.getmtime(RECOMMEND_LOG) + RECOMMEND_INTERVAL_HOURS * 3600


def publish(args: list[str], log_file: str) -> None:
    log.info("recommendations: start %s", " ".join(args))
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    with open(log_file, "w", encoding="utf-8") as output:
        # nice: training uses all processor cores, everything else goes first
        subprocess.run(
            ["nice", PYTHON, "-u", "publish.py", *args],
            cwd=FOLDER,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=TIMEOUT_SECONDS,
            check=True,
        )
    log.info("recommendations: done")
