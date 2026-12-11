#!/usr/bin/env python3
"""One job in its own process, started by the service (jobs.py):

    job_process.py upscale CHAPTER_ID   the upscale job of a chapter
    job_process.py text CHAPTER_ID      the text job of a chapter
    job_process.py check                load the model, and print where it runs (ModelInfo)

The models and the decoded pages use gigabytes of memory. In a process of its own, all of it
goes back to the system when the job ends. The service stays small between jobs, so earlyoom
does not pick it when the system runs low on memory.

Each change of the job's state goes to stdout as one JSON line (JobUpdate). The log goes to
stderr, which is the service's log.
"""

import logging
import sys

import jobs
import memory
import pages
from datatypes import Job, JobUpdate, Kind, ModelInfo

log = logging.getLogger("readahead")


def report(kind: Kind, chapter_id: int, job: Job, chapter: str | None) -> None:
    line = JobUpdate(kind=kind, chapter_id=chapter_id, job=job, chapter=chapter)
    print(line.model_dump_json(by_alias=True), flush=True)


def main(args: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    match args:
        case ["check"]:
            up = pages.upscaler()
            info = ModelInfo(device=str(up.device), dtype=str(up.dtype), scale=up.model.scale)
            print(info.model_dump_json(by_alias=True), flush=True)
        case ["upscale", chapter_id]:
            jobs.report = report
            jobs.upscale(int(chapter_id))
            log.info("chapter %s: job process memory: %s", chapter_id, memory.line())
        case ["text", chapter_id]:
            jobs.report = report
            jobs.read_text(int(chapter_id))
            log.info("chapter %s: job process memory: %s", chapter_id, memory.line())
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
