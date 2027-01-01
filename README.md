# manga-stack

A self-hosted manga and webtoon reader for Linux. It tracks what you read, and prepares the next
chapters before you open them.

- **Upscaled pages:** the next chapters are upscaled 2x on your GPU †
- **No scanlator ads:** donation, Discord and credits panels are cut out †
- **Bubble text:** click a speech bubble to copy its text †
- **Smart scroll:** each click scrolls to the next bubble or panel †
- **Recommendations:** new titles based on what you read

† needs readahead, the optional GPU service.

## How it works

| Part | What it is |
|---|---|
| Server | [Suwayomi-Server](https://github.com/Suwayomi/Suwayomi-Server), as released |
| UI | [Suwayomi-Tsumiru](https://github.com/Suwayomi/Suwayomi-Tsumiru), built from source with [our patches](ui/README.md) |
| [`readahead/`](readahead) | Python service that prepares the next unread chapters, every hour and while you read |
| [`recommendations/`](recommendations) | recommender trained on public AniList lists and MangaBaka's catalogue |

![How readahead, the server and the UI work together](readahead/docs/diagrams/overview.excalidraw.svg)

## Getting started

You need Linux x86_64 (WSL2 works), [Bun](https://bun.sh), `git` and `unzip`.

```bash
git clone https://github.com/Kana-v1/manga-stack.git && cd manga-stack

# 1. Install the server, and start it once to create its config
scripts/build-server.ts
scripts/start.ts --no-browser

# 2. Use our UI, not the built-in one
tools/gql.ts --mutate 'mutation { setSettings(input: { settings: {
  webUIFlavor: CUSTOM, webUIUpdateCheckInterval: 0 } }) { settings { webUIFlavor } } }'

# 3. Get Tsumiru UI, apply our patches, build it and restart (downloads Flutter, about 2.3 GB on disk)
scripts/rebuild-and-start.ts --ui-only
```

Open <http://127.0.0.1:4567>. In Browse → Extensions → Extension stores, add the `EXTENSION_INDEX`
URL from [`stack.conf`](stack.conf). Then install an extension and add titles to your library.

> [!WARNING]
> The server has no login and listens on all network addresses by default. Keep port 4567 behind
> a firewall.

<details>
<summary><b>Optional: readahead</b> (NVIDIA GPU, Python 3, about 5.5 GB of disk)</summary>

```bash
scripts/build-readahead.ts   # install PyTorch and the upscaling model
scripts/start.ts             # from now on, this starts readahead too
scripts/readahead.ts status  # check it
```

</details>

<details>
<summary><b>Optional: recommendations</b> (Python 3.14, expect it to take several hours to download dataset)</summary>

First add titles to your library, read some chapters, and pin a source in Browse → Sources.
> [!WARNING]
> It's required to add titles to your library before you add dataset for recommendation.
> It's caused by the nature of how we're getting data for recommendations

```bash
cd recommendations
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
mkdir -p data && echo "item_id,title,mangabaka_title" > data/seeds.csv
.venv/bin/python dataset.py items          # the manga catalogue
.venv/bin/python dataset.py seeds          # match your library to it
.venv/bin/python dataset.py interactions   # other readers' lists (about 3 hours)
.venv/bin/python publish.py                # train, and show the results in the library
```

Readahead repeats the last step every day. Without readahead, run it by hand.

</details>

## UI patches

The UI is [Suwayomi-Tsumiru](https://github.com/Suwayomi/Suwayomi-Tsumiru). This repository holds
only our changes to it, as patch files in [`ui/patches`](ui/patches). They fit the Tsumiru release
that `TSUMIRU_VERSION` in [`stack.conf`](stack.conf) names.

```bash
scripts/rebuild-and-start.ts --ui-only   # apply the patches, build the UI, restart the server
ui/apply.ts                              # only apply them, to a clone in ui/Suwayomi-Tsumiru/
```

Both commands download Tsumiru when it is missing, and apply the patches in the order of
[`ui/patches/series`](ui/patches/series). [`ui/README.md`](ui/README.md) lists what each patch
does, and how to change one or add your own.

## Commands

| Command | Does |
|---|---|
| `scripts/start.ts`, `scripts/stop.ts` | start or stop everything |
| `scripts/rebuild-and-start.ts` | apply a new version or UI patch |
| `scripts/readahead.ts status` | show the passes and the failed jobs |
| `tools/doctor.ts` | check the health of the whole stack |

Every script has `--help`. All settings are in [`stack.conf`](stack.conf).

## Credits

[Suwayomi](https://github.com/Suwayomi), AnimeJaNai (upscaling model, CC BY-NC-SA 4.0),
[comic-text-and-bubble-detector](https://huggingface.co/ogkalu/comic-text-and-bubble-detector),
[PaddleOCR-VL](https://huggingface.co/PaddlePaddle/PaddleOCR-VL),
[MangaBaka](https://mangabaka.org) and [AniList](https://anilist.co).
