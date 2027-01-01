#!/usr/bin/env bun
// Install readahead: a Python venv with PyTorch (CUDA) in readahead/.venv, and the model named
// by UPSCALE_MODEL, checked against UPSCALE_MODEL_SHA256.

import { copyFileSync, existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { abs, config, die, download, fileHash, flags, info, output, PROJECT, run, READAHEAD_DIR, READAHEAD_PY } from "./lib.ts";

const opts = flags(
  `
scripts/build-readahead.ts           install what is missing
scripts/build-readahead.ts --force   recreate the venv and fetch the model again

PyTorch with CUDA is ~5 GB on disk. The GPU comes from the Windows NVIDIA driver under WSL (or
the Linux driver on a plain Linux box); nothing else to install. Then start.ts (or
scripts/readahead.ts start) runs it.`,
  ["--force"],
);
const force = opts.has("--force");
if (!Bun.which("python3")) die("python3 not found");

const venv = join(READAHEAD_DIR, ".venv");
const pip = join(venv, "bin", "pip");
if (force) rmSync(venv, { recursive: true, force: true });
if (!existsSync(READAHEAD_PY)) {
  info(`creating ${venv}`);
  run(["python3", "-m", "venv", venv]);
  run([pip, "install", "-q", "--upgrade", "pip"]);
}
// torch reports e.g. "2.14.1+cu130"
if (!output([READAHEAD_PY, "-c", "import torch; print(torch.__version__)"]).startsWith(config.TORCH_VERSION)) {
  info(`installing torch ${config.TORCH_VERSION} from ${config.TORCH_INDEX} (large download)`);
  run([pip, "install", `torch==${config.TORCH_VERSION}`, "--index-url", config.TORCH_INDEX]);
}
info("installing readahead/requirements.txt");
run([pip, "install", "-q", "-r", join(READAHEAD_DIR, "requirements.txt")]);

const model = abs(config.UPSCALE_MODEL);
const modelOk = async () => existsSync(model) && (await fileHash(model)) === config.UPSCALE_MODEL_SHA256;
if (force || !(await modelOk())) {
  info(`fetching ${basename(model)}`);
  mkdirSync(dirname(model), { recursive: true });
  mkdirSync(join(PROJECT, ".cache"), { recursive: true });
  const fetched = join(PROJECT, ".cache", basename(config.UPSCALE_MODEL_URL));
  if (force || !existsSync(fetched)) await download(config.UPSCALE_MODEL_URL, fetched);
  if (fetched.endsWith(".zip")) {
    // The release zip holds several models: take the one whose file name matches.
    const member = output(["unzip", "-Z1", fetched]).split("\n").find((m) => basename(m) === basename(model));
    if (!member) die(`${basename(model)} is not in ${fetched}`);
    writeFileSync(model, Bun.spawnSync(["unzip", "-p", fetched, member]).stdout);
  } else {
    copyFileSync(fetched, model);
  }
  if (!(await modelOk())) {
    rmSync(model, { force: true });
    die(`sha256 of ${basename(model)} does not match UPSCALE_MODEL_SHA256`);
  }
}

info("checking the GPU");
run([READAHEAD_PY, "-c", `
import torch
ok = torch.cuda.is_available()
print("  torch", torch.__version__, "| CUDA:", ok, "|", torch.cuda.get_device_name(0) if ok else "running on CPU will be very slow")
`]);
info("done. It starts with scripts/start.ts, or now: scripts/readahead.ts start");
