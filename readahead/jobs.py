"""Jobs, one for each chapter and kind:

- upscale: download the chapter if necessary, and read its text if it is not read (ocr.py).
  Then cut the ads out of its pages (ads.py) and upscale the pages in place.
- text: read the text of its speech bubbles (ocr.py).

A pass queues the jobs, and one thread does them in order. So only one job at a time downloads,
upscales or reads. The source allows approximately 2 requests per second, and the GPU takes one
page at a time. Each job runs in a process of its own (job_process.py), which loads the models
and ends with the job. So the service never holds the models' memory between jobs.

The state of a job: idle -> queued -> (downloading ->) upscaling or reading -> done, or error
with a message. The states are kept in memory only. After a restart, every chapter is idle
again, and the next pass queues the work that is not done.
"""

import logging
import os
import queue
import subprocess
import sys
import threading
from collections.abc import Callable

from pydantic import ValidationError

import ads
import download_record
import memory
import ocr
import pages
import suwayomi
import tags
from datatypes import ChapterText, Job, JobStatus, JobUpdate, Kind, ModelInfo, State

JOB_PROCESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "job_process.py")

log = logging.getLogger("readahead")
RUNNING: tuple[State, ...] = ("queued", "downloading", "upscaling", "reading")  # not finished yet
jobs: dict[tuple[Kind, int], Job] = {}  # (kind, chapter id) -> its job
names: dict[int, str] = {}  # chapter id -> "<title> <chapter name>", for the status
work: queue.Queue[tuple[Kind, int]] = queue.Queue()  # (kind, chapter id), in the order queued
lock = threading.Lock()  # passes queue jobs from the threads of the HTTP server and the scheduler


# ---------------------------------------------------------------- the queue


def status(chapter_id: int, kind: Kind = "upscale") -> JobStatus:
    job = jobs.get((kind, chapter_id), Job(state="idle"))
    return JobStatus(
        chapter_id=chapter_id, kind=kind, state=job.state, message=job.message, chapter=names.get(chapter_id)
    )


def unfinished() -> list[JobStatus]:
    """The jobs that are queued, running or failed, in the order they were first queued."""
    # The lock: enqueue() adds keys under it, and a dict must not grow while it is copied.
    with lock:
        keys = list(jobs)
    return [status(chapter_id, kind) for kind, chapter_id in keys if jobs[(kind, chapter_id)].state != "done"]


def running(chapter_id: int, kind: Kind = "upscale") -> bool:
    return status(chapter_id, kind).state in RUNNING


def enqueue(chapter_id: int, kind: Kind = "upscale", chapter: str | None = None) -> None:
    """Queue a job for the chapter, unless one of that kind is queued or running. `chapter` is
    its name, for the status."""
    if chapter:
        names[chapter_id] = chapter
    # The lock makes the check and the queueing one step. Without it, two threads could both
    # find the chapter not running, and both queue it. The queue itself needs no lock.
    with lock:
        if not running(chapter_id, kind):
            jobs[(kind, chapter_id)] = Job(state="queued")
            work.put((kind, chapter_id))


def worker() -> None:
    """Run the queued jobs one at a time, forever, each in a process of its own."""
    while True:
        # get() waits until a job is queued. The thread sleeps while it waits, and does not poll.
        # It needs no lock: queue.Queue is safe across threads, and this is the only reader.
        kind, chapter_id = work.get()
        run_in_process(kind, chapter_id)
        log.info("chapter %s: service memory after the job: %s", chapter_id, memory.line())


def run_in_process(kind: Kind, chapter_id: int) -> None:
    """Run the job in job_process.py, and follow its state from the lines it writes. All the
    memory of the models and the pages goes back to the system when that process ends."""
    key: tuple[Kind, int] = (kind, chapter_id)
    proc = subprocess.Popen(
        [sys.executable, "-u", JOB_PROCESS, kind, str(chapter_id)],
        stdout=subprocess.PIPE,  # the state lines (JobUpdate)
        text=True,  # stderr is not redirected: the job's log goes to the service's log
    )
    assert proc.stdout is not None  # stdout=PIPE
    for line in proc.stdout:
        try:
            update = JobUpdate.model_validate_json(line)
        except ValidationError:
            continue  # a library printed something: not a state line
        if update.chapter:
            names[chapter_id] = update.chapter
        jobs[key] = update.job
    code = proc.wait()
    if jobs[key].state in RUNNING:  # the process ended before the job did
        how = f"was killed (signal {-code})" if code < 0 else f"ended with code {code}"
        log.error("chapter %s: the job process %s", chapter_id, how)
        jobs[key] = Job(state="error", message=f"the job process {how}")


def check_model() -> ModelInfo:
    """Load the model in a job process, as a check at the start: the service itself does not load
    it. Exits when the model does not load (the reason is in the log)."""
    result = subprocess.run(
        [sys.executable, "-u", JOB_PROCESS, "check"], check=False, stdout=subprocess.PIPE, text=True
    )
    if result.returncode != 0:
        raise SystemExit(f"the model did not load (job_process.py check ended with code {result.returncode})")
    return ModelInfo.model_validate_json(result.stdout.strip().splitlines()[-1])


# In a job process (job_process.py): sends each change of a job's state to the service.
report: Callable[[Kind, int, Job, str | None], None] | None = None


def set_job(key: tuple[Kind, int], job: Job) -> None:
    jobs[key] = job
    if report:
        kind, chapter_id = key
        report(kind, chapter_id, job, names.get(chapter_id))


# ---------------------------------------------------------------- the upscale job


def upscale(chapter_id: int) -> None:
    """Download the chapter if necessary, and read its text if it is not read. Then cut the ads
    out of its pages and upscale them. The state of the job shows how far it got."""
    key: tuple[Kind, int] = ("upscale", chapter_id)
    try:
        # Get the chapter as it is now, not as it was when it was queued. Someone may have
        # downloaded it since then.
        ch = suwayomi.chapter(chapter_id)
        name = f"{ch.manga.title} {ch.name}"
        names[chapter_id] = name
        log.info("chapter %s: job process memory at the start: %s", chapter_id, memory.line())

        # 1. Download the chapter, unless the server has it.
        if not ch.is_downloaded:
            set_job(key, Job(state="downloading"))
            log.info("chapter %s (%s): downloading", chapter_id, name)
            download_record.add(
                chapter_id
            )  # record it first, so that a crash cannot leave a download unrecorded
            suwayomi.download(chapter_id)
        folder = suwayomi.download_folder(ch)
        files = [os.path.join(folder, file) for file in suwayomi.page_files(folder)]

        # 2. Get its text, and read it now if it is not read. The text shows where the ads are.
        text = chapter_text(chapter_id, key, len(files))
        log.info("chapter %s: job process memory after the text: %s", chapter_id, memory.line())

        # 3. For each page: cut the ads out, then upscale the page.
        set_job(key, Job(state="upscaling"))
        log.info("chapter %s (%s): upscaling %d pages", chapter_id, name, len(files))
        cut, upscaled = process_pages(files, text, ch.manga.title)

        # 4. Put the "HD" mark on the chapter in the chapter list, if a page was upscaled. A
        # chapter whose original pages are wide enough gets no mark.
        if upscaled:
            tags.tag([chapter_id])
        set_job(key, Job(state="done"))
        log.info("chapter %s: done, %d ads cut, %d/%d pages upscaled", chapter_id, cut, upscaled, len(files))
    except Exception as exc:
        log.exception("chapter %s failed", chapter_id)
        set_job(key, Job(state="error", message=str(exc)))


def process_pages(files: list[str], text: ChapterText | None, title: str) -> tuple[int, int]:
    """Cut the ads out of each page file and upscale it (pages.process). When a page loses rows,
    its text boxes move up with them, and the text is saved again. Returns how many ads were cut
    and how many pages were upscaled."""
    cut = upscaled = 0
    for i, path in enumerate(files):
        page_text = text.pages[i] if text else None
        cuts, was_upscaled = pages.process(path, page_text, title)
        if cuts and page_text:
            ads.shift(page_text, cuts)
        cut += len(cuts)
        upscaled += was_upscaled
    if cut and text:
        ocr.save(text)
    return cut, upscaled


def chapter_text(chapter_id: int, key: tuple[Kind, int], page_count: int) -> ChapterText | None:
    """The recognised text of the chapter, read now if it is not read. The text shows where the
    ads are. None when the read fails: then the pages are upscaled with their ads. Also None
    when the text is from pages that are not the downloaded ones."""
    if not ocr.has_text(chapter_id):
        set_job(key, Job(state="reading"))
        try:
            ocr.read_chapter(chapter_id)
        except Exception:
            log.exception("chapter %s: reading its text failed; its ads stay", chapter_id)
            return None
    text = ocr.saved(chapter_id)
    return text if text and len(text.pages) == page_count else None


# ---------------------------------------------------------------- the text job


def read_text(chapter_id: int) -> None:
    """Read the text of the chapter (ocr.py), unless its upscale job read it already."""
    key: tuple[Kind, int] = ("text", chapter_id)
    try:
        if ocr.has_text(chapter_id):  # its upscale job read it already
            set_job(key, Job(state="done"))
            return

        set_job(key, Job(state="reading"))
        ocr.read_chapter(chapter_id)  # writes its own summary to the log
        set_job(key, Job(state="done"))

    except Exception as exc:
        log.exception("chapter %s: reading its text failed", chapter_id)
        set_job(key, Job(state="error", message=str(exc)))
