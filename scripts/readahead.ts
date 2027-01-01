#!/usr/bin/env bun
// Run and query readahead (readahead/): it keeps the next unread chapters upscaled, with a
// pass every READAHEAD_INTERVAL_MINUTES (stack.conf).

import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import {
  alive, die, HISTORY_FILE, info, run, startDetached, stopProcesses, READAHEAD_DIR, READAHEAD_LOG,
  READAHEAD_PY, READAHEAD_URL, readaheadAnswers, readaheadInstalled, readaheadPids,
} from "./lib.ts";

const USAGE = `
scripts/readahead.ts start        start in the background, wait for /health
scripts/readahead.ts stop         stop it
scripts/readahead.ts status       running or not, the last and next pass, queued and failed jobs
                                    (--json: what /health answers)
scripts/readahead.ts plan         dry run: what a pass would upscale, which downloads it would delete
scripts/readahead.ts pass         run a pass now: library update, that cleanup, upscale the planned chapters
scripts/readahead.ts history [N]  the last N passes (default 24); works while it is stopped
scripts/readahead.ts ocr ID       read the text of chapter ID now -> ~/.local/state/manga-stack/ocr/ID.json

start.ts and stop.ts call start/stop when it is installed (scripts/build-readahead.ts).
Log: ~/.local/state/manga-stack/readahead.out; pass history: readahead-passes.jsonl beside it.`;

// ---------------------------------------------------------------- readahead's HTTP API

/** Call readahead. When the call fails, stop with the error message of readahead. */
async function call<T = any>(method: "GET" | "POST", path: string): Promise<T> {
  // A pass first waits for the server's library update, which can take minutes.
  const r = await fetch(READAHEAD_URL + path, { method, signal: AbortSignal.timeout(900_000) });
  const body: any = await r.json();
  if (!r.ok) die(`${path} failed: ${body.message ?? body.error}`);
  return body;
}

type Chapter = { id: number; name: string; isDownloaded: boolean; done: boolean };
type TitlePlan = { title: string; lastRead: { name: string } | null; upscale: Chapter[]; delete: Chapter[]; text: Chapter[] };
// Chapter ids: those whose download was deleted, no longer readahead's, tagged "upscaled" or untagged.
type Cleanup = { downloads: { id: number; chapter: string; deleted: boolean }[]; forgotten: number[] };
type Tags = { tagged: number[]; untagged: number[] };

async function plan() {
  const titles = await call<TitlePlan[]>("GET", "/api/plan");
  for (const t of titles) {
    console.log(`${t.title}  (read: ${t.lastRead?.name ?? "nothing"})${t.upscale.length ? "" : ", nothing unread after it"}`);
    for (const c of t.upscale) {
      const action = c.done ? "skip: done" : c.isDownloaded ? "upscale" : "download + upscale";
      console.log(`    ${c.name.padEnd(14)} id ${String(c.id).padEnd(6)} ${action}`);
    }
    for (const c of t.delete) {
      console.log(`    ${c.name.padEnd(14)} id ${String(c.id).padEnd(6)} delete download: read, readahead downloaded it`);
    }
    if (t.text.length) console.log(`    read text: ${t.text.map((c) => c.name).join(", ")}`);
  }
  const upscale = titles.flatMap((t) => t.upscale);
  const todo = upscale.filter((c) => !c.done);
  const fetchFirst = todo.filter((c) => !c.isDownloaded).length;
  const sum = (pick: (t: TitlePlan) => unknown[]) => titles.reduce((n, t) => n + pick(t).length, 0);
  console.log(`\n${todo.length} chapters to upscale (${fetchFirst} to download first), ${upscale.length - todo.length} done already`);
  console.log(`${sum((t) => t.delete)} downloads to delete`);
  console.log(`${sum((t) => t.text)} chapters to read the text of`);
}

function printCleanup(result: Cleanup) {
  for (const d of result.downloads) {
    console.log(`${(d.deleted ? "deleted" : "NOT deleted").padEnd(12)} ${d.chapter} (id ${d.id})`);
  }
  if (!result.downloads.length) console.log("no downloads to delete");
  if (result.forgotten.length) console.log("no longer downloaded, so no longer readahead's:", ...result.forgotten);
}

function printTags(changed: Tags) {
  const list = (ids: number[]) => (ids.length ? ids.join(", ") : "none");
  console.log(`chapter list tags: added ${list(changed.tagged)}, removed ${list(changed.untagged)}`);
}

async function runPass() {
  type Queued = { id: number; chapter: string };
  type PassResult = {
    newChapters: string[] | null; cleanup: Cleanup; tags: Tags; queued: Queued[]; textQueued: Queued[];
  };
  console.log("library update: the server is looking for new chapters ...");
  const result = await call<PassResult | null>("POST", "/api/pass");
  if (!result) die("skipped: a pass is already running (`scripts/readahead.ts history` shows when it ends)");

  if (result.newChapters === null) {
    console.log("library update failed (see readahead log); going on with the chapters known");
  } else {
    console.log(`library update: ${result.newChapters.length} new chapters`);
    for (const name of result.newChapters) console.log(`    ${name}`);
  }
  printCleanup(result.cleanup);
  printTags(result.tags);

  const jobs = [
    ...result.queued.map((q) => ({ ...q, kind: "upscale" })),
    ...result.textQueued.map((q) => ({ ...q, kind: "text" })),
  ];
  console.log(
    `${result.queued.length} chapters to upscale, ${result.textQueued.length} to read the text of;` +
      " following them (ctrl+c stops watching, not the work)",
  );
  process.on("SIGINT", () => {
    console.error("\nstopped watching; the queue goes on (`scripts/readahead.ts plan` shows what is left)");
    process.exit(1);
  });

  // Poll each job's state every 3 s and print it when it changes, until none is still running.
  const RUNNING = ["queued", "downloading", "upscaling", "reading"];
  const states = new Map<string, string>();
  for (;;) {
    for (const job of jobs) {
      const s = await call<{ state: string; message?: string }>(
        "GET", `/api/chapter-status?chapterId=${job.id}&kind=${job.kind}`,
      );
      const key = `${job.kind} ${job.id}`;
      if (states.get(key) === s.state) continue;
      states.set(key, s.state);
      const error = s.state === "error" ? `: ${s.message}` : "";
      const time = new Date().toTimeString().slice(0, 8);
      console.log(`${time} ${job.kind.padEnd(8)} ${s.state.padEnd(12)} ${job.chapter} (id ${job.id})${error}`);
    }
    if (![...states.values()].some((s) => RUNNING.includes(s))) break;
    await Bun.sleep(3000);
  }
  const done = [...states.values()].filter((s) => s === "done").length;
  console.log(`${done} done, ${jobs.length - done} failed (the pass history has it too)`);
}

// ---------------------------------------------------------------- the pass history

/** The last `n` passes, read from the history file, so it works while readahead is down. */
const DETAILS: [string, string][] = [
  ["newChapters", "new"], ["deleted", "deleted"], ["upscaled", "upscaled"], ["textRead", "text read"], ["failed", "failed"],
];

/** One pass of the history on one line: start, trigger, result, duration, counts. */
function passLine(e: any): string {
  // Times are local, "2026-11-10 09:59:55"
  const seconds = (Date.parse(e.finished.replace(" ", "T")) - Date.parse(e.started.replace(" ", "T"))) / 1000;
  const took = `${Math.floor(seconds / 3600)}:${String(Math.floor(seconds / 60) % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  const counts = DETAILS.map(([key, label]) => `${(e[key] ?? []).length} ${label}`).join(", ");
  const error = e.error ? `  (${e.error})` : "";
  return `${e.started}  ${e.trigger.padEnd(9)} ${e.result.padEnd(7)} ${took.padStart(8)}  ${counts}${error}`;
}

function history(n: number) {
  const lines = existsSync(HISTORY_FILE) ? readFileSync(HISTORY_FILE, "utf8").split("\n").filter((l) => l.trim()) : [];
  const entries = lines.slice(-n).map((l) => JSON.parse(l));
  for (const e of entries) {
    console.log(passLine(e));
    for (const [key, label] of DETAILS) for (const name of e[key] ?? []) console.log(`    ${label}: ${name}`);
  }
  console.log(entries.length ? `${entries.length} passes shown` : "no passes yet");
}

// ---------------------------------------------------------------- start, stop, status

async function start() {
  if (!readaheadInstalled()) die("not installed: scripts/build-readahead.ts");
  const running = readaheadPids();
  if (running.length) {
    info(`readahead already running (PID ${running.join(" ")})`);
    return;
  }
  if (await readaheadAnswers()) die(`something else answers at ${READAHEAD_URL}`);
  const pid = startDetached([READAHEAD_PY, "-u", join(READAHEAD_DIR, "readahead.py")], { log: READAHEAD_LOG });
  for (let i = 0; i < 60; i++) {
    if (!alive(pid)) {
      console.error(readFileSync(READAHEAD_LOG, "utf8").split("\n").slice(-21).join("\n"));
      die("readahead exited during startup");
    }
    if (await readaheadAnswers()) break;
    await Bun.sleep(500);
  }
  if (!(await readaheadAnswers())) die(`no answer at ${READAHEAD_URL} after 30 s (see ${READAHEAD_LOG})`);
  const health = await call("GET", "/health");
  info(`readahead running (PID ${pid}) at ${READAHEAD_URL}: ${health.model} on ${health.device}`);
}

async function stop() {
  if (!readaheadPids().length) {
    info("readahead not running");
    return;
  }
  await stopProcesses(readaheadPids, 10);
  info("readahead stopped");
}

type JobStatus = { chapterId: number; kind: string; state: string; message: string | null; chapter: string | null };
type Health = {
  device: string; model: string; passRunning: boolean; lastPass: any; nextPassDue: string; started: string;
  jobs: JobStatus[];
};

async function status(json: boolean) {
  // 1. Is it running?
  if (!(await readaheadAnswers())) {
    console.log(`not running${readaheadInstalled() ? "" : " (not installed: scripts/build-readahead.ts)"}`);
    return;
  }
  const h = await call<Health>("GET", "/health");
  if (json) {
    console.log(JSON.stringify(h, null, 2));
    return;
  }
  console.log(`running    since ${h.started}, ${h.model} on ${h.device}`);

  // 2. The passes: the one running now or the next one, then the last one.
  console.log(h.passRunning ? "pass       running now" : `next pass  ${h.nextPassDue}`);
  if (h.lastPass) {
    console.log(`last pass  ${passLine(h.lastPass)}`);
    for (const name of h.lastPass.failed ?? []) console.log(`    failed: ${name}`);
  }

  // 3. The jobs: how many wait or run, and each one that failed, with its error.
  const waiting = h.jobs.filter((j) => j.state !== "error");
  const failed = h.jobs.filter((j) => j.state === "error");
  const byState = new Map<string, number>();
  for (const j of waiting) byState.set(j.state, (byState.get(j.state) ?? 0) + 1);
  const summary = [...byState].map(([state, n]) => `${n} ${state}`).join(", ");
  console.log(`jobs       ${summary || "none queued or running"}`);
  if (!failed.length) {
    console.log("failed     none since the start");
    return;
  }
  console.log(`failed     ${failed.length} since the start (details: ${READAHEAD_LOG})`);
  for (const j of failed) {
    const error = (j.message ?? "").split("\n")[0].slice(0, 160);
    console.log(`    ${j.kind.padEnd(8)} ${j.chapter ?? "?"} (id ${j.chapterId})\n             ${error}`);
  }
}

/** Commands that talk to the running readahead service. */
async function needsRunning(command: () => Promise<void>) {
  if (!(await readaheadAnswers())) die("readahead is not running: scripts/readahead.ts start");
  await command();
}

// ---------------------------------------------------------------- main

const [command = "status", arg] = process.argv.slice(2);
switch (command) {
  case "start": await start(); break;
  case "stop": await stop(); break;
  case "status": await status(arg === "--json"); break;
  case "plan": await needsRunning(plan); break;
  case "pass": await needsRunning(runPass); break;
  case "history": history(Number(arg ?? 24)); break;
  case "ocr":
    if (!/^\d+$/.test(arg ?? "")) die("usage: scripts/readahead.ts ocr <chapterId>");
    process.exit(run([READAHEAD_PY, join(READAHEAD_DIR, "ocr.py"), arg], { check: false }));
  case "-h": case "--help": console.log(USAGE.trim()); break;
  default: die(`unknown command ${command} (start, stop, status, plan, pass, history, ocr)`);
}
