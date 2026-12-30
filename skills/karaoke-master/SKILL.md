---
name: karaoke-master
description: >-
  Make NicoKara-style Japanese and English karaoke videos and timing projects from a song title,
  audio, or an MV / MAD. Use for 卡拉OK字幕、打轴、逐字走色、歌词时间轴、伴奏版 and game or anime
  KTV montages. The local three-stage workflow finds lyrics and furigana, assigns singer colors,
  separates vocals, aligns and cross-checks lyrics, then previews and edits timing in the browser.
  Use the source video, an aligned MV, a beat-synced montage with optional visualisation, or an
  OP/ED splice. Export SUG, Yurika, LRC, on/off vocal MP4, transparent subtitle MOV and lossless
  Hi-Res MKV. Built on Lin-K Lyrics and StrangeUtaGame.
---

# Karaoke Master

You (the agent) drive every step with `scripts/km.py`; the user watches and decides in a local
web page served by `km.py serve`. The page and you talk only through the job directory:
`job.json` (state you write) and `inbox.jsonl` (actions the user posts, read with `km.py wait`).

```
user ─▶ web page ──POST──▶ inbox.jsonl ──km.py wait──▶ you ──km.py <cmd>──▶ job.json ──SSE──▶ web page
```

Deterministic page actions (timing edits, style previews, engine frames, exports, applying the stage-1
form) are executed by the server itself; `km.py wait` only wakes you for things that need judgement.

## Hard rules

1. Lyrics come from `lyrics-search` results or text the user provides (page "粘贴歌词" →
   `uploads/`). Change lines with index-based tools (`lines`, `edit`) so word timings shift along.
2. All user-facing text (page messages via `say`, `--status`, song notes) is **Chinese**.
3. JSON arguments: write the JSON to a temp file and pass `@path` (PowerShell mangles inline quotes).
4. Line numbers: `lines`/`--include`/`--singer` use **1-based stage-1 lyric lines** (all candidate
   lines). `edit` ops use **0-based timing lines** (only included lines, as shown in stage 3).
   `realign --lines` and the stage-3 table use **1-based timing lines**.
5. Keep the page informed: post a `say` message after every meaningful step, and set
   `--status` while long jobs run. Don't leave the user staring at a silent page.
6. Do not edit `krok_helper/` (incl. the StrangeUtaGame code in `krok_helper/lyrics_timing`); the skill only calls it.

## Throughput — heavy jobs in the background, keep working

Never sit idle waiting for a render. Start heavy jobs in the background (no timeout — an export
can legitimately take 10-30+ min, page servers run for hours) and use the time for the next
song's timing / editing work:

- **Can run alongside an export** (render workers + hardware encoder): `analyze`, `timing` /
  `realign` (English mode), `match`, `qa`, `edit`, `style` / `mv --spec`, footage downloads and
  scans, lyrics search, song info, typo scans, page / docs edits.
- **Serialize these** (they fight for the same resource): two exports at once (render processes
  + encoder), an export next to `--enhance` (encoder + Vulkan compute), a Japanese forced
  alignment next to an export (heavy CPU/GPU). When in doubt, one heavy job at a time; light
  steps always fit in the gaps.
- The same applies to `--enhance` and footage downloads: queue them in the background and
  continue with stage 1-3 work on other projects.

## Stage 0 — environment and project

The skill folder only holds the install wizard, requirement lists, scripts and the page. The
wizard expands everything else into an **install home**:

```bash
python <skill>/scripts/km.py setup --check          # any Python 3.10–3.13, stdlib only; prints JSON
python <skill>/scripts/km.py setup [--target user|project|<dir>]
```

- `--target user` (default) → `%LOCALAPPDATA%\KaraokeMaster` / `~/.karaoke-master`;
  `project` → `<cwd>/.karaoke-master` (ask the user which they prefer on first install).
  The home holds `venv/` (app runtime), `ai_venv/` (AI runtime), `models/`, `km_config.json`,
  and `engine/` when needed (below); KTV projects live elsewhere (next sections). ~3–5 GB, 5–20 min → run in the background.
- **Engine.** Setup installs Lin-K Lyrics `v4.5.2.1` and its pinned StrangeUtaGame submodule
  under `<home>/engine/v4.5.2.1`. To upgrade an existing installation, run `KM engine-update`.
  Windows setup extracts the matching Skia sidecar from the verified release into the install
  home. The existing PyQt6 and AI environments are reused. On Linux/macOS set
  `KROK_SUBTITLE_SKIA_RENDERER` to the matching platform binary for Skia. `KM_REPO` overrides
  the engine selection. Use the pinned modern engine for the commands below.
- The AI runtime is a **CPU baseline**; it works everywhere. If `setup --check` lists GPUs, try
  hardware acceleration (next section) once per machine — optional.
- From now on `KM` means the `km` value it printed: `"<home venv python>" "<skill>/scripts/km.py"`.

### Hardware acceleration (try it, don't assume it)

`KM accel` prints the GPUs, the DirectML adapter order (Windows), ffmpeg's compiled-in hardware
encoders and what the active AI runtime can actually use (torch devices, ONNX Runtime providers,
CTranslate2 CUDA). Configure acceleration independently for each stage.

| stage | engine | knob (`KM accel --set key=value`) |
|---|---|---|
| forced alignment (biggest win) | PyTorch inside SUG's worker; any `torch.device` string is passed through | `align_device` (`cuda`, `xpu`, `mps`, `cuda:1` …) |
| 速度档人声分离 | MDX-Net Inst HQ 4 via ONNX Runtime | `onnx` (`cpu` / `cuda` / `dml` / `auto`), `dml_device` |
| 质量档人声分离 | Mel-Band RoFormer Deux via PyTorch | `deux_python`, `deux_device` (`cpu` / `xpu:0` / `cuda:0`) |
| ASR | faster-whisper / CTranslate2 | `asr_device`, `asr_compute` |
| MP4 encode | ffmpeg via the renderer | `encoder` (`nvenc`, `qsv`, `amf_qvbr`, `videotoolbox`, `auto`), `codec` (`h264` / `hevc`) |

How to approach it: identify the vendor/generation from `KM accel`, look up (web search) which
PyTorch build and ONNX Runtime execution provider support that GPU and this Python version, and
install them into a **separate** venv under the install home (keep `ai_venv` as the working CPU
fallback); then `KM accel --set ai_python=<new venv python>` and the device knobs, re-run
`KM accel` to verify the device is visible, then check it on **one short real step** (e.g. `realign`
of a few lines on a test job) and compare with the CPU time already in the job log. Never run stress
tests, benchmarks or several GPU workloads at once — consumer machines (laptop iGPU + dGPU, other
GPU apps running) can hang or crash; ask the user before any long GPU trial. Things to know: only one `onnxruntime*` flavour may be
installed in a venv (faster-whisper pulls the CPU one; reinstall the GPU flavour afterwards); an
encoder listed by ffmpeg may still fail on this machine (test a short encode); integrated GPUs are
worth trying too (DirectML adapter choice via `dml_device`). Every GPU path already falls back to
CPU on failure and logs it; `KM_DEVICE` / `KM_ONNX` / `KM_ENCODER` / `KM_AI_PYTHON` override one run.
`align_jobs` (parallel alignment processes) is opt-in for machines with headroom. Tell the user
what you enabled and how you verified it.

### One project = one folder + one page (like ppt-master)

Every KTV edit is its own **project**: a folder `projects/<name>_<YYYYMMDD>` (in the current working
folder; `--dir` / `KM_PROJECTS` to put it elsewhere) holding the media copies, analysis, timing,
renders and state, plus its own page server. Below, `<job>` = the project folder path.

```bash
KM new "<video|audio path or song title>" [--name N] [--title T --artist A] [--out <output folder>]
KM serve <job> --daemon   # starts (or reuses) this project's page in the background, prints {"url": ...}
...                       # stages 1–3
KM stop <job>             # at the very end: closes this project's page server
```

- `--out` sends finished files to a folder of the user's choice (e.g. `<media folder>/output`);
  otherwise they go to `<job>/export/`. Change later with `KM set <job> --options @f` →
  `{"output_dir": "..."}` or the stage-3 「导出到」 field (both write the same option).
- The page server's URL / port / pid are in `<job>/live_preview/lock.json`; `serve` never starts a
  second server for the same project. Tell the user the URL.
- **Closing**: when everything is delivered, run `KM stop <job>` (the page shows that the project
  has ended). The user can also click "完成并关闭" in the page: the server stops and `wait`
  returns a `page_closed` action — wrap up (final `say` is no longer visible; answer in the chat)
  and don't restart the page unless the user asks.
- Same song, another version (e.g. a visualisation version and a montage version from the same FLAC):
  `KM new <same source file> --like <project>` copies song info, lyrics, analysis and timing into a
  new project — go straight to the background design and export.
- A title-only project has no media: ask the user for an audio/video file (or a URL they
  downloaded) before stage 2; you can still search lyrics.

## Stage 1 — material analysis and confirmation

Run these in this order; start the slow one first.

0. **Hi-Res / lossless source (optional, decide first).** Ask whether the user has a lossless
   release of the song (FLAC / WAV, often Hi-Res). If yes, register it before anything else:
   `KM hires-source <job> --on "<原唱 file>" [--off "<伴奏 file>" …]`. It is waveform-aligned to the
   media timeline (prints the shift and confidence; a MAD with cuts → warning, then it is not
   used), stored as `media/hires_on.wav`, and becomes the **timing audio**: separation, ASR,
   alignment, the off-vocal track and the Hi-Res MKVs all use it instead of the lossy media audio.
   The page's output card has the same fields (changing them re-registers; the server handles it).
   `--clear` reverts to the media audio. For audio-only jobs a lossless input file is already used
   as timing audio automatically.

   **NetEase Cloud Music `.ncm` files are accepted directly** (the player's encrypted FLAC/MP3
   container — what "下载到本地" gives you). `KM hires-source --on foo.ncm` decrypts it in place
   first, and `KM hires --on foo.ncm` does the same. To batch-convert the whole download folder:
   `KM ncm "<a.ncm>" "<b.ncm>" … [--out DIR] [--overwrite]`. AES-128 decryption is implemented in
   `kmlib/ncm.py` (pure Python — the runtime ships no crypto package), and the audio XOR is
   vectorised with numpy: a 116 MB lossless file converts in ~3 s. Output goes next to the source
   as `<name>.flac` unless `--out` says otherwise; the command prints title / album / bitrate /
   duration so the right file can be matched to the job before registering it.
1. **分离与识别**。在后台运行 `KM analyze <job>`。自动选档优先用质量档 Deux，资源不足才用速度档 HQ 4。
   需要指定时用 `--separation speed` 或 `--separation quality`，恢复自动用 `--separation auto`。
   用户指定的伴奏优先。阶段一和阶段三均可选档，切换伴奏不必重新打轴。
   详见[分离档位与设备](references/recipes.md#分离档位与设备)。使用 faster-whisper 识别分离出的人声。
   Progress shows on the page. ASR runs in `song.language`
   (default `ja`): for an English song set it first — `KM set <job> --song @f` with
   `{"language": "en"}` — or re-run `analyze` (the separation is reused).
2. **Identify the song** from the file name, `KM status <job>` → `media.tags`, and what the user
   said; use web search to complete it: official title notation, artist, tie-in work, 作詞/作曲/編曲,
   language, singers (for groups: each member; for anime/idol units the characters + CV), and
   **歌割り** (who sings which line) when a reliable source exists. Write `song.json` and run
   `KM set <job> --song @song.json`. Fields: `title artist work lyricist composer arranger language
   confidence(0–1) notes(Chinese: how you identified it, caveats) sources[{label,url}]
   singers[{id,name,color,colors?}]` (`colors` = 拼色 bands, see 5). Single artist → one singer (the artist). Group → first singer is the
   whole group ("全員"/unit name) used as default, then members.
3. **Lyrics:** `KM lyrics-search <job> --query "<title> <artist>" --utaten-query "<title> <artist>"`
   (UtaTen misses decorated titles such as `ALIVE～祈りの唄～`; simpler variants like `ALIVE ワルキューレ`
   are tried automatically — if there is still no `utaten-*` candidate, try the main title word + artist yourself).
   Choose with `KM lyrics-use <job> <candidate-id>`:
   - Japanese → prefer `utaten-*` (authoritative furigana). Synced versions (`qm/ne/kg/lrclib`) are
     used automatically as timing reference by `match`.
   - No UtaTen → the synced candidate whose duration matches the media. Missing readings are
     filled by SUG's analyzer (shown dimmer, marked `auto`).
   - Want LRC line breaks but UtaTen readings → `lyrics-use <lrc-id> --ruby-from <utaten-id>`.
   - **Word-level (逐字) lyrics** — candidates with `has_verbatim` (NetEase YRC `ne-*`, Kugou KRC
     `kg-*`) keep every word's start and length (`line.words`). Prefer one whose duration matches
     the media: English songs are timed from it (stage 2), other songs use it to correct the
     aligner. Compare its text with the other candidates; where they disagree on a word, check
     `analysis/asr.json` around that time. It is usually finer than an LRC the
     user brings — search even when the user gives one.
   - **The user's .lrc**: `lyrics-use <job> <file.lrc>` keeps its line times as the `match`
     reference (candidate `user-lrc`); NetEase credit lines (`{"t":0,"c":…}`, `作词 : …`) are not
     lyrics — they are printed in `notes` (useful for `song.json`).
   - Typos in the source — synced lyric sites have them (`it,ll`, `all.,`, `word ,`, a missing
     space `becomeour`, misspellings `Commenmorate`): scan the lines with regexes for punctuation
     slips and, for English, every word against a word list (SUG ships CMU / e2k lists under
     `krok_helper/lyrics_timing/src/strange_uta_game`), and report the offending word / position.
     Fix with `KM lines <job> --fix-char N:pos=TEXT` — the character at 0-based `pos` becomes
     `TEXT` (0–3 chars: `’` replaces, `"e "` inserts a space after an `e`, empty deletes); word
     times and readings shift along. Then re-run `timing` (English: seconds).
   - Lines wider than ~17 full-width chars won't fit: add `--split-long 17` (or `lines --split-long 17`
     later; Latin letters count as half, a comma near the middle is preferred), or `lines --split N:pos`.
     After timing, `qa` also flags lines the engine draws wider than the frame (「超出画面宽度」, from
     the review page's layout): `edit` `[{"op":"split_line","line":i,"char":k}]` splits the timed
     line at character `k` (0-based, e.g. the space after a comma) keeping every timestamp, and
     splits the stage-1 line the same way.
   - **读音校对（在 `match` / `timing` 之前完成）**：`KM lines <job> --list` 每行以内联形式显示
     注音（`{漢字||かんじ}`，与导入语法一致）。逐行核对读音本身与**注音和词的对位**（哪个词带
     哪段读音；对位错了打轴后走字会与演唱脱节）。参考来源：UtaTen / 用户歌词文件 / 原视频字幕。
     改动用 `lines <job> --ruby N:a-b=かな`（改单行一段；读音留空 = 删除该段）或 `--reannotate`
     （重补缺失注音）。**打轴之后再改读音要 `edit` `set_ruby` 加 `realign` 返工**，所以先把读音
     定稿再打轴。
4. **Locate the sung lines** (after `analyze` finished): `KM match <job> --apply`. Output per line:
   `✓/·  score  est-time  source(asr|lrc)  ref=reference line  note`. ASR anchors + the synced
   reference give a piecewise offset (handles MAD cuts); lines predicted outside vocal activity are
   dropped. Review it:
   - "参考歌词中没有这一行" = usually parenthesised backing chants / spoken parts → keep excluded
     unless clearly lead vocals; mention them to the user.
   - A run of consecutive missing lines in the middle = the MAD cut that part. Repeated chorus in
     the edit = `lines --dup N` then re-run `match --apply`.
   - Check the printed song region; fix with `KM set <job> --segment start,end` if needed.
5. **Singers (歌割り)** — take them from a source, never from listening (harmonies and unison
   parts cannot be told apart by ear or by the vocal stem). Sources in this order:
   1. a subtitle / lyric file the user gives (ASS with per-singer styles, actors or colours; LRC/TXT
      with `名前：` / `【名前】` prefixes);
   2. a reliable 歌割り source: official booklet or karaoke data, fan パート分け pages that
      colour-code members (`F&M&K`-style markers = those members together), fansub ASS;
   3. nothing found → keep the default singer and tell the user.
   After timing, import it with **`KM singers <job> --from <file|URL> --map KEY=歌手 …`**: it reads
   the runs (ASS Name/Style/inline colour, LRC prefix, HTML colour, or a JSON list you write), aligns
   them to the timed characters and sets every character's singer (mid-line switches included). Run
   it once without `--map` to see the keys (`need_map`: colours / names with character counts); map
   unwanted keys (legends, translations) to `-`. Check `coverage` (≈1.0) and the `uncovered` /
   `weak` line numbers; tell the user which source you used.
   **Fewer colours, fewer mistakes:** one colour per lead singer, and parts sung together become
   one 「和声」 singer drawn in **拼色** — `{"name":"和声","color":"<blend>","colors":["#lead1","#lead2"]}`
   in `song.singers` keeps the members' colours in each glyph (a singer named
   「A＆B」 after existing singers gets their bands automatically). Members who only sing backing
   chorus need no colour of their own; ask before showing more than ~4 colours. Backing lines that
   overlap the lead (e.g. "(ha～)") or whose position the source does not give stay excluded —
   mention them. Before timing, whole lines can be pre-assigned with `KM lines <job> --singer 1-4=<id>`.
6. **Background and output format** (page card "输出设置"; you set defaults, the user changes them).
   Three modes cover everything; everything else is an export detail:
   - **视频** — a video plays as-is: the material's own video (default for video jobs), or a chosen
     video file — the song's MV downloaded from YouTube / Bilibili with Lin-K Lyrics' video
     downloader, or a local video, aligned to the song (see "MV from the web" below). Typical for
     "use the official MV / anime OP·ED as the background".
   - **混剪** — an auto beat-synced montage from images and / or video clips (found online, the
     user's packs, or both — see "Image montage" / "Video-clip montage"), with the 乐曲可视化 as an
     optional layer over it (see below): the cut footage is what the visualisation plays against,
     and turning it off leaves the footage plain. Presets without a montage layer (the cover-based
     spectrum looks) are the montage-less variant of the same mode, so a job without footage still
     has something to show. Typical for "game footage cut to the beat", "pictures plus a spectrum".
   - **OPED 拼接** — several long sources (OP/ED videos, official PVs, gameplay takes) each aligned
     onto the song's timeline and stitched in add order; neighbouring parts cross-fade and
     uncovered gaps freeze on the previous part's last frame (see "OP/ED 拼接背景" below).
     Typical for "long takes, no chopping" — or when a single MV is not enough.
   - **仅 KTV 字幕** — subtitles only on a plain colour (`{"type": "subs", "color": "#000000"}`;
     green `#00B140` for keying); pair it with export kind `alpha` = a transparent ProRes 4444 MOV
     to lay over the user's own footage in an editor. A utility, not one of the three modes.
   - **乐曲可视化 is one switch across all three modes** (`options.background.visualize`): on a
     design (混剪) it is part of the design's own layers; on 视频 / OPED / 图片 it is composited on
     as **one extra layer** by the background pass (rendered once on black, screen-blended, cached
     per song) — the same toggle either way. There the treatment follows the material's own
     quality — `options.background.visualize_mode`: `auto` (default: resolution / frame rate decide)
     · `overlay` 直接叠加 · `dim` 背景变淡 · `blur` 毛玻璃（只模糊可视化图案覆盖到的区域，其余画面保持
     清晰；图案是环形就是环形毛玻璃）. The overlay itself is a plain layer set — design it for the song
     like any scene (any visualiser, any position / size / shape: a bottom band, a ring around a
     face, scattered patches); `KM mv <job> --overlay @spec.json` writes `render/overlay_spec.json`,
     `--overlay` alone prints the current one, and the default is just a bottom band to start from.
   - 用户提供完整原视频时，先探测视频流，原唱和伴奏分别输出单音轨文件，都沿用原片的分辨率和帧率。原片配独立音频也适用。用原片合成字幕，不从预览放大。设置 `options.resolution` 为实际宽高、`options.fps` 为 `"source"`，复用旧工程时重新核对。引擎会取整分数帧率，遇到分数帧率或可变帧率时按原片时间戳合成并核对成品。用户指定的规格优先。
   - 仅自行剪辑的画面按素材选择固定档位，可选 **24 / 25 / 30 / 50 / 60 / 120 fps** 和合适的输出分辨率。
   Set it with `KM style <job> @patch.json` → `{"background": {...}}` (validates a video path and
   prepares the design stills) or let the user click in the page (`set_background` action).
7. **字幕选型与预览**。优先挑与歌曲气质、画面明暗和语言相配的字体模板及动态特效，尽量避开
   `classic` 模板和普通淡入淡出。新建工程以「月光圆体」与「星光扫字」起步，按曲目比较其他组合。
   保留用户明确选择的样式。详见[样式搭配与分唱检查](references/recipes.md#样式搭配与分唱检查)。
   多人曲开启 `singer_tints`。正文与注音都用**待唱白字彩边，已唱彩字白边**，外加细深边。
   从人物造型或演出服取色，控制饱和度，保留色相差异。独唱一色，合唱按固定顺序显示参与者各自的颜色，
   色带之间柔和过渡。改旧工程时显式开启。
   A job whose background is a design makes that design first (below) so previews have a background.
   Then `KM previews <job>` (~10–30 s): template, effect (8-frame sprites) and per-singer cards
   rendered by the real subtitle engine on the user's own media with the song's first lines.
8. Post a summary with `KM say` (song identified, lyric source, N lines located / excluded and
   why, region, anything uncertain, the background idea; mention the optional Hi-Res 混流 if a
   lossless release exists), then `KM set <job> --await-user --status "请确认制作方案"`.
9. **Wait loop:** `KM wait <job> --timeout 540` (repeat until something arrives; it prints
   `{"actions": [...]}`). Handle:

| action `type` | meaning | what you do |
|---|---|---|
| `confirm_stage1` | user confirmed (server already wrote it into job.json) | go to stage 2 |
| `use_lyrics` `{candidate}` | switch lyric source | `lyrics-use`, `match --apply`, `previews`, `say` |
| `custom_lyrics` `{path}` | user pasted lyrics (supports `漢字(かんじ)`, `{漢字|かな}`, `[歌手]`) | `lyrics-use <job> <path>`, `match --apply`, `previews`, `say` |
| `set_background` `{background}` | user picked a background (already applied; default stills rendered) | design not made for this song yet → make it; 图片混剪 → ask where the images should come from unless `montage_source` is set; `previews`, `say` |
| `montage_source` `{source: web\|user\|mixed}` | where montage images come from (saved in `options.montage_source`) | `web` / `mixed`: search and import images (the choice is the user's go-ahead to download; still say which sites); `user`: wait for the pack, say how many images the plan wants |
| `mv_assets_import` `{paths}` | the user uploaded an image pack (already imported, stills re-rendered) | check `mv-assets --plan`; say how many were used; top up with web images if `mixed` and short |
| `mv_video_use` / `mv_video_local` `{url}` / `{path}` | the user picked an MV in the page (already downloaded, aligned, previews refreshed) | read `media.mv_video.notes` (`KM status --full`); a bad alignment → suggest another candidate; `say` |
| `prompt` `{text, stage, t, active_line}` | free-text request | interpret, act, reply with `say` |
| `handled_by: "server"` items | timing edits, previews, exports, Hi-Res registration, preset / stills / gallery, image removal / re-plan — already done | context only (react if the user's choices change your plan) |

### MV from the web (audio projects)

`KM mv-video <job> --search "<artist> <title> MV"` lists YouTube results (also stored for the page).
Pick the real MV: an official channel or the anime OP / ED footage, duration close to the song,
**motion video** — "… - Topic" uploads and many fan uploads are a still cover (tiny file for its
length is a hint). `KM mv-video <job> --info "#k"` prints title / channel / duration / format / size:
**ask the user before downloading**, naming that video (a click on 「使用」 in the page is the user's
own choice). Then `KM mv-video <job> --use "#k"` (or a URL; Bilibili URLs work too):

- downloads ≤1080p through `krok_helper.video_download` (yt-dlp, the desktop app's step 1; proxy
  from `HTTPS_PROXY` / `KM_PROXY`) into `media/mv_download/`;
- aligns the MV's audio to the song and renders `media/mv_bg.mp4` — picture only, start trimmed or
  padded with black, cut to the song length — and sets `background: {"type": "video", "path": …}`;
- prints notes: confidence < 20 % = a different version (live, TV size, cover) → pick another;
  "无法用单一偏移对齐" = an edited MV whose picture will drift in places → tell the user.

All audio (karaoke MP4, on / off vocal, Hi-Res) still comes from the song file. `--local <path>`
does the same alignment for a video the user already has.

### OP/ED 拼接背景（oped 模式）

One `mv-video` background is a single video; when the song's OP/ED footage comes in several pieces
(a short ver covering the opening, a long ver or another OP/ED for the rest, extra footage the user
supplies), the `oped` command stitches them onto the song's timeline:

1. `KM oped <job> --add <视频路径或URL> --label "…" --credit "…" [--section A-B]` — registers one
   source (repeatable; **先添加的优先** when segments overlap). Local files are referenced in place,
   URLs are downloaded (≤1080p) into `media/oped_src/`. `--section A-B`（视频内时间，秒或 m:ss）uses
   only that part of the source — the covered song interval becomes `[shift+src_start, shift+src_end]`;
   a source can be added several times with different sections (e.g. the short ver's final passage
   cut out with `--section 96.7-124.0` and re-placed at the song's end via `--shift`). `--speed X`
   （缺省 1.0；X<1 = 慢放拉长，如 0.55）stretches a section to fill 间奏等无词空缺 — it wins over the
   freeze / black gap fill, and the covered interval becomes `shift+src_start +
   (src_end-src_start)/X`. Every add
   immediately waveform-aligns the source against the song and prints its shift / confidence /
   covered song interval. Confidence < 20 % = probably a different song or version → check with
   the user, or override with `--shift sN=SEC`. When waveform alignment fails outright (OP-size
   剪辑版 / 不同录音), anchor the sections by where the lyric passages appear instead: ASR both the
   song and the videos, compare per-line times, and place each section with `--section` + `--shift`.
2. `KM oped <job> --list` — per segment: id, label, source section, duration, shift, confidence,
   covered song interval `[max(0, shift+src_start), shift+src_end]`; plus the fade and whether
   `media/oped_bg.mp4` exists.
3. `KM oped <job> --render` — stitches `media/oped_bg.mp4` (picture only, song length, output
   resolution / fps): highest-priority segment at every moment, `xfade` cross-fades between parts
   (`--fade 秒`, default 0.7), uncovered stretches filled with the previous part's last frame (the
   beginning stays black), and sets `background: {"type": "oped"}`. Results are cached by a
   signature of the segments (file + shift + section) + fade + output format; `--force` re-renders.
   `--remove sN` / `--clear` edit the segment list (re-render afterwards).

Generalization notes: put the complete MV (usually the short ver) **first**; after alignment, its
tail beyond the song may need a separate cut, and footage the long ver lacks can be covered by
another video (user-supplied or a second OP/ED) added later to fill the gaps. Low-confidence
alignments and uncovered intervals are printed by `--list` and stored in `media.oped.notes`.

**Place the footage by strength, not by order.** Long sources are uneven: a take can open with
dialogue, cut to a menu, then have its one spectacular moment. Rate the candidate ranges first
(a few seconds per thumbnail — wide sampling hides dialogue scenes, menus and hands in frame),
find each song's **climax windows** (the `energy` curve of the job's own features: the P80 blocks
and the loudest ~20 s), and make sure the strongest footage lands there; fill verses with the
calmer material and keep the ending low-key. Keep a rating per range (a ★1–★5 scale works) so the
same inventory can be reused across songs — and check a take's real content before trusting its
title or a thumbnail grid: the same trailer is often uploaded under several ids, and 720² VR
single-eye captures or tightly cropped gameplay look soft on a 1080p timeline.

A segment can also be a **video you build yourself** — a stills slideshow (cuts on the lyric
phrases, judder-free float-rendered slow moves, the visualiser composited into that segment only)
or a prepared clip. Produce it as a normal video file under `media/`, give it the song's own
audio so the next `--add` waveform-aligns it (a silent segment cannot — place it with
`--shift sN=秒`), then stitch as above. Replacing a segment file's content needs
`--render --force`（缓存只比较段配置，不看文件内容）. Full chain — cut planning, slow-move
rendering, segment-scoped visualiser, stitching and verification:
[references/segment-editing.md](references/segment-editing.md).

### 混剪 / 可视化设计 (montage design for a song without footage)

The design is the background when `background.type` is `montage`; it is also exported alone as
`<name> (混剪).mp4` (export kind `mv`). It has two ends of the same mode: footage cut to the beat
(a `montage` layer plus optional visualisation layers), or — for a job with no footage — a
cover / still driven scene with the same visualisers. **Design it for this song** — don't just take
the first preset:

1. Read the song: lyrics themes, tie-in work, cover art,
   tempo / mood from `analyze`. Pick imagery, palette and motion that fit (e.g. 祈り / 星空 →
   night sky, slow drifting light; summer idol song → bright sky, petals, bouncy bars).
2. `KM mv <job> --list-presets --kind mv`, start from the closest one (`KM mv <job> --preset <id>`),
   then write your own spec `KM mv <job> --spec @spec.json`: `theme` (short Chinese title of the
   idea), `notes` (Chinese, why these visuals), `palette` (`"auto"` = from the cover, or 5
   colours), `layers` (catalog + rules in [references/recipes.md](references/recipes.md#混剪--可视化-design)).
   Keep the lower third calm (karaoke lines live there): dark ground / `lyrics_band`.
   `options.background.visualize: false` removes the music-reactive layers (频谱 / 波形 / 律动) at
   render time without touching the saved spec — the page's 混剪 card exposes it as a toggle.
3. `--spec`/`--preset` render 3 stills (intro / verse / loudest chorus) into the page's design
   card; `KM mv <job> --gallery` renders one chorus still per preset for comparison. Iterate on the
   user's feedback (`prompt` actions). View the stills yourself before presenting them.
4. The full background video renders at export time at the output frame rate (or `KM mv <job>
   --video`, `--seconds 20` for a trial); it runs as one process — start it in the background and
   don't run other GPU / render jobs at the same time.

### Image montage (图片混剪)

`background.type` = `montage`; its design is separate from the visualisation design (`KM mv <job> --kind montage`
…; presets `anime_montage` 标准混剪 / `montage_cinematic` 电影感 / `montage_beat` 高燃踩点 — the
montage layer at the bottom, visualizer effects on top; adapt them to the song).
Exported alone as `<name> (混剪).mp4`.

- **Where images come from** (`options.montage_source`, the page asks the user): `web` — you
  search; `user` — the user's image packs; `mixed` — both. User packs arrive through the page
  (upload images / a .zip, or type a local folder / .zip path) or from you:
  `KM mv-assets <job> --add "<folder|.zip|image>"` (folders are read recursively in natural file
  order; GBK zip names are handled). In a mixed pool the user's images are used first and spread
  evenly between the others (layer option `prefer`).
- **How many**: `KM mv-assets <job> --plan` prints the BPM, shot count, `needed_unique` (images
  for the current plan), `ideal_unique` (for the designed pacing) and `by_origin`. Aim for
  `ideal_unique`; with fewer, shots get longer automatically.
- **Finding images online** (`web` / `mixed`): web-search official key visuals, promotional art,
  episode / event stills and character art related to the song (the scene it plays in, the
  singers' characters, the story the lyrics refer to). Prefer official sources and large images
  (short side ≥ 720 px; < 480 is rejected), no watermarks / UI / subtitles burned in, varied shots
  (characters, scenery, close-ups). If the user has not chosen `web` / `mixed` in the page, **ask
  before downloading** (which sites, roughly how many). Always record the origin:
  `KM mv-assets <job> --add <url> [--add …] --source <page url> --credit "<作品 / 出处说明>" --tags chorus,character`.
- Exact and near-duplicates are rejected (output says why). Video jobs can also use
  `--from-video N` (distinct scenes from the source video). `--remove <id|all>`, `--list`,
  `--credits` (put them in the video description and tell the user).
- What the planner does: cuts land on bar downbeats of the detected beat grid; section starts and
  repeated passages force a cut; loud parts cut faster, quiet ones slower; on top of that the plan
  is **section-aware** — a repeated passage (and its source) or the hottest sung block is the
  chorus and cuts fastest with the most dynamic clips, verses run at normal pace, and instrumental
  gaps / the intro slow down with the calmest clips (`section_pace` / `section_motion` /
  `section_tags` tune or disable this). Every image is used once,
  **except** that a repeated lyric passage (e.g. the last chorus) reuses, in order, the images shown
  the first time; if the pool is still too small, the least-used images repeat and the plan says
  so. One pool feeds the montage: images (user packs, web finds, video stills) and video clips mix
  freely; `sources: ["image"]` / `["clip"]` restricts it to one kind. Knobs on the layer: `bars`,
  `min_shot`, `max_shot`, `transitions`, `punch`, `dim`, `fit`,
  `prefer`, `exclude`, `images`, `pins` (recipes.md).
- Keep montages **smooth** by default: crossfades and slow pans only (`transitions: "auto"`, no `punch`,
  no `flash` layer). Beat zooms / white flashes on still images look like twitching — use the `beat`
  transitions, `punch` or the `montage_beat` preset only when the user explicitly wants a 燃 / 踩点冲击 edit.
- A **hand-picked slideshow that fills one passage exactly** (chosen images in a chosen order, one
  duration per image, effects per segment) is not a montage-layer job: the planner paces the whole
  song from a pool. Build it as a video segment and stitch it with `KM oped` — recipe (cut
  planning, judder-free slow moves, segment-scoped visualiser, stitching):
  [references/segment-editing.md](references/segment-editing.md).
- The page shows the cut plan as a filmstrip plus the image pool (badges: 图包 / 网络 / 视频 / 片段); the
  user can remove images (re-plans and re-renders stills), upload more, or ask you for others.

### Video-clip montage (视频片段混剪 / 游戏素材卡点剪辑)

The same `montage` background, filled with **video clips** instead of (or next to) images — for
"use this game's / anime's footage". Start from the preset `game_montage` (游戏素材卡点混剪:
hard cuts on the beat, short crossfades in quiet parts, a lyrics band, no particles — game footage
is busy enough) and adapt it to the song.

1. **Find footage** that fits the song's role: concert scenes for an in-game idol song, the ending
   for an ED theme, battles for the loud parts, the story's key places / characters. Search with
   `KM mv-clips <job> --search "<game> no commentary"` (also `実況なし` / `全編` / `walkthrough` /
   `trailer` / `PV` / `all cutscenes`); `--info URL` prints duration, best height and the uploader's
   chapters (they often name every scene). Prefer, in this order: official trailers / PVs / opening
   movies (only their caption-free ranges — most have feature captions, logo and release cards),
   full **no-commentary** playthroughs in high resolution (no facecam, flat 16:9 mirror view; VR
   lens views and Twitch layouts are poor), then let's plays whose picture is clean. Look before
   choosing ranges: the thumbnail, the storyboard or a few single frames.
2. **Download** (ask first unless the user already told you to search and use footage; name the
   videos): `KM mv-clips <job> --add <url> [--sections "a-b,c-d"] --credit "<频道 · 作品>"`. Picture
   only, ≤1080p (`--max-height`), into the **footage library** `<projects>/_footage` shared by sibling
   projects (each source downloaded once; `--library` for another one). Long videos: only
   `--sections` (seconds or m:ss; ~1–3 min each, 10–15 min of good footage per song) — fetched as
   byte ranges of the stream through yt-dlp's own session, so no full download. Short trailers:
   whole. One `--add` per video when the sections differ; run them one after another in the
   background (each is a download plus a quick scan, not a render).
3. **Shots**: every file is scanned once (cuts at 6 fps; long continuous shots split into ≤ 7 s
   pieces) and each shot scored for brightness, colour, detail and motion; black bars are cropped
   automatically (`--crop x,y,w,h` also cuts a logo / facecam corner off a source); near-identical
   shots from different trailers are dropped. `--min-score` (0.35), `--max-clips` per source (80).
   Only the files of the given `--sections` go into this project's pool, so each song gets its
   own footage from a shared library.
4. **Review**: the planner already rejects black bars, low scores and duplicates, and battle HUD
   (FIRE / DANGER / radar / the full-screen TOUCH hexagons) is part of the show — keep it. When the
   user asks for a careful review (or the footage is new and untrusted), do two rounds:
   - *Pool*: `KM mv-clips <job> --sheet` writes `previews/clip_sheet_N.jpg` (one middle frame per
     clip, yellow numbers `#N`; `previews/clip_sheet_N.json` maps them to ids). Look at every sheet
     (several sheets → fan them out to sub-agents, one sheet each, answering by number) and
     `--exclude "#3,#17,…"` shots with burned-in captions / marketing text, credits, menus,
     logos, facecams, livestream overlays, black / white / blurred frames — they clash with the
     karaoke lines. Shots whose only problem is an in-game dialogue subtitle can stay as a last
     resort: put their ids in the layer's `avoid`. Tag the rest (`--tag id+id=concert,best`);
     `best` shots are preferred, `prefer_tags` on the layer boosts a theme. Scans already carry
     derived tags (`dynamic` / `calm` / `bright` / `dark`); while reviewing the sheets, also give
     shots semantic content tags (`--tag "#3=concert,noa"` — sheet numbers work) so the layout can
     match them to the lyrics (`lyric_tags` on the layer).
   - *Used*: after the plan exists, `KM mv-clips <job> --sheet-used` shows start / middle / end of
     the part of each **used** clip that will actually be on screen (`clip_used_N.jpg`, numbers
     `U1`…) — subtitles, UI pop-ups and fades that appear mid-clip only show up here.
     `--exclude "U5,U8" --mark-checked`, re-plan (`mv --spec` or `--sheet-used` again, which
     only shows the newly used clips) until a round comes back clean.
   - Footage can lie about its content: a "game longplay" may end in another game or a stream
     outro, trailers hide release-date / name cards in their last seconds, a streamer's overlay
     or camera can drift over the game picture mid-video. Spot-check a frame per section
     (`ffmpeg -ss`) before trusting the pool; exclude the whole off-topic section or source, and
     delete it from the library so sibling projects never import it. In-game dialogue subtitles
     of a visual novel are part of the show; keep those shots unless the user objects, but prefer
     them last (`avoid`).
   - *Which source is this shot from?* When a background was assembled earlier (or by hand) and the
     plan is gone, recover the mapping instead of guessing: pull the montage frame and match it
     against each candidate source on 96×54 gray thumbnails — coarse 6 fps scan, then refine
     ±0.4 s at 30 fps by mean absolute difference (a true match is < 2, a wrong one > 20). The same
     distance answers "*is* this source frame already used?" — search it over a 2 fps grid of the
     whole montage; the best MAD under ~10 means it is. Cheaper and far more reliable than eyeballing
     contact sheets when you need a specific answer.
5. **Design and plan**: `KM mv <job> --kind montage --preset game_montage`, then a spec of your own
   (theme / notes in Chinese). Then **lay out the shot order yourself**: `KM mv-clips <job> --list`
   prints every pool entry (id, source, `t_in`, duration, motion, score, tags) — order the ids by
   the rules (video clips first, calm sources early, hottest for the chorus, one source's shots in
   `t_in` order, images last) and write them into the montage layer's `images` array via
   `mv --spec`. The planner then plays them in that order (length-fit and source-order guards still
   apply; an entry too short for the current shot is skipped and picked up by a later shorter one).
   Without `images`, the planner fills each shot with an unused clip whose length fits and whose
   motion suits the music there, alternates sources, reuses the first
   occurrence's clips for a repeated chorus, and slows a short clip down (≥ 0.7×) instead of
   repeating one. `transitions: "auto"` on clips = hard cut exactly on the beat (卡点), short
   crossfade in quiet parts and at calm section starts; `clip_zoom` adds a slow push-in; `dim`
   darkens. A second song from the same library: `KM mv-clips <job2> --avoid-from <job1>` puts the
   first song's shots last. `mv-assets --plan` / `mv-clips` print `clips`, `unique_used`,
   `ideal_unique`, `slow_motion`; aim for a pool of ~1.5× `ideal_unique` after review. A clip is
   never given a shot it cannot fill at ≥ 0.7× speed (it would freeze on its last frame); when the
   clean pool is small, `max_scale: 1.0` keeps the designed pacing and repeats the least-used long
   clips (`fallback_repeats`) instead of stretching every shot — prefer that over subtitled shots,
   and tell the user how many repeats there are. Tempo: if `bpm` comes out half of the felt tempo
   (a ballad at ~78), `bars: 1` gives ~3 s shots; `bars: 2` suits ~110–130 BPM.
6. Check `KM mv <job> --stills` (and the karaoke `frame`s) before exporting. The background video is
   rendered once at export (clips decoded with ffmpeg while drawing, one process).
   **切点别落在下一镜的黑场淡入上**: official trailers often open a shot with a fade from black
   (and end the previous one fading out), so a cut that lands on that head shows a brief black
   flash — very visible right after a hard cut. Inspect each hand-tuned cut point with
   `ffmpeg … -vf "scale=64:36,format=gray,showinfo"` (prints `mean` and `iskey` per frame;
   `blackdetect=d=0.05:pix_th=0.12` lists real black runs) and move the cut past the fade, dropping
   the incoming shot's head instead of fading. Frame-exact way to re-cut an already rendered
   background: segment-editing.md §6.
7. **Credits**: `KM mv-clips <job> --credits` lists every source if you need a record.
8. **Low-quality footage → AI enhance (optional)**: sources below 1080p or 30 fps (VR eye-mirror
   recordings are often 720×720@24) look soft after the cover-crop to 16:9. `KM mv-clips <job>
   --enhance` re-encodes each such source in the library with **RIFE frame interpolation**
   (2× fps) and **Real-ESRGAN super-resolution** (2×, `realesr-animevideov3` — great on cel-shaded
   game footage) and repoints the pool at the enhanced copies. `--only-used` limits it to the
   sources the current plan actually uses (the cheap default), `--no-sr` / `--no-rife` skip one
   stage, `--ids` names clips explicitly. It runs strictly serially and resumes across runs.
   Cost is dominated by the GPU: on a mid-range discrete GPU RIFE runs ≈ 10–15 fps of 720²
   frames and Real-ESRGAN ≈ 4 fps — a few minutes per source with `--only-used`, hours for whole
   longplays (don't). First run needs the tools under
   `<home>/tools/`; the command prints the download links when they are missing.

## Stage 2 — automatic timing

1. `KM timing <job>` (background). Steps shown live: prepare → separate (reused from `analyze`;
   redone automatically when the timing audio changed, e.g. a Hi-Res source registered later) → pronounce
   (SUG project + readings) → align (SUG forced-alignment worker, model
   `NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn`, split into blocks at instrumental breaks so
   errors cannot drift) → refine (energy-based line-head / tail / breath correction) → QA.
   About 1.5–3 min per 4-min song on CPU. It prints `bad_lines` / `warn_lines` (1-based).
   - With **word-level lyrics** (`line.words`), aligned words that land more than 0.2 s away from
     the lyric source's time (after its constant offset) are moved there afterwards — the log says
     「逐字歌词校正」; nothing changes when the source mostly disagrees (another version). `--no-words`
     skips it.
   - **English songs** (`song.language` = `en`): the aligner (a Japanese romaji model) is skipped —
     on English it was off by 3–5 s on whole lines. Every word is timed from the word-level lyrics
     when they are reliable (≥ 60 % of their words within 0.25 s of the English recognizer after
     their offset; they lead because the recognizer's word starts after a held note are pulled
     into the previous word), otherwise from the stage-1 English recognition (`analysis/asr.json`)
     with the word-level lyrics filling gaps — the same code as `realign --english`, in seconds.
     Line ends that run < 0.3 s into the next line are trimmed; stale mid-line pauses are dropped.
     `--aligner` forces the aligner anyway. It prints `mode`, `lyrics_offset`, `lyrics_agree`.
   - **新歌从自动初轴开始。** `KM timing <job>` 生成第一版时间轴。日文用 Echora 复核 NextFire 的字首；英文用 Qwen3 ForcedAligner 与 Echora 对照词首。同一录音的可靠 YRC/KRC 可提供锚点。进入阶段三前，分别试听句首和句中分歧最大的字词，按实际起唱修正初轴。操作与实例见[日英打轴交叉复核](references/alignment-review.md)。
   - **拉丁字母的走字粒度 —— 默认「一个单词一个时间点」**: an English line ends up with one block per
     **letter** — accurate, but unusable in the page's 字块轨 (twenty blocks and dots per line;
     nothing can be grabbed) and the wipe reads as a letter-by-letter stutter. Unless the user asks
     for per-letter timing, run `edit` `[{"op":"word_level"}]` on every western-text song once the
     axis is roughly right: every whitespace-delimited word becomes one group with a single
     checkpoint on its first character, so the page edits whole words and each word wipes
     continuously. **The review granularity is the point** — one block per word is what a human can
     still correct line by line; per-syllable or per-letter blocks make proof-reading fiddly and add
     isolated single-glyph blocks that nobody can drag. Split a **long word** (roughly ≥ 10 letters
     held over a long note) only when the wipe visibly lags behind the singing, and then at most
     1–2 checkpoints inside it (e.g. `Entertain` | `ment`) via `set_word_links` + `set_char`; never
     fragment a line into syllables. `word_level` folds the per-letter times into the word's first
     character — say so before applying it to an axis that was already nudged letter by letter.
     Fine-grained repair of one word is still possible afterwards (`set_word_links` to split,
     `set_char` to move that word).
2. **Review with your own judgement** — `KM qa <job>` lists every line with flags. Fix, then re-run
   `qa`; stop after ~3 rounds and report what is left:
   - "人声能量很低，疑似错位" / "与语音识别位置相差" → `KM realign <job> --lines N[-M]` (auto
     window = previous end … next start; pass `--window a,b` from `match` estimates if the
     neighbours are wrong too).
   - "第 k 字…持续 X 秒，其中 Y% 无人声" → a breath inside a syllable: `edit` `set_pause`
     (release at the last voiced moment), or realign with a tighter window. A long held **final**
     note is normal.
   - "语速过快" (squeezed) / "与下一行重叠" → realign that line together with its neighbour.
   - **「整体走字偏慢 / 偏快」先量再改**: measure the per-line offset before shifting anything —
     take the 20 ms RMS envelope of the vocal stem and, for each line start, the nearest rising
     edge within ±0.25 s; look at the **median** of those offsets. |median| within ~0.05 s means the
     axis is already on the singing and a `shift_all` will only make it worse: the real cause is
     usually elsewhere (missing trailing timestamps per line → see recipes.md「行尾未点亮的字」,
     or a wipe that finishes early). Only a median clearly away from 0 (or a handful of lines that
     disagree with their neighbours) justifies per-line `shift_lines` — and never let a bulk op
     rewrite character timestamps line by line without re-checking that every line still ends with
     a timed character.
   - "读音待确认"（读音 QA：注音与 ASR 在该词时间窗实际听到的发音不一致）→ 逐条核对，**以音源
     实际演唱为准**——当て字 / 原唱与翻唱读法不同很常见（实例：違う→たがう、瞬間（とき）、
     理由（わけ）；UtaTen 的注音可能来自翻唱版）。确认错了用 `edit` `set_ruby` 改后
     `realign --lines N`；确认无误（ASR 听错）就直接放过，不用改。（读音校对本应在打轴前完成、
     见 3——这里是兜底，出现的条目按此处理。）
   - **English lines in a Japanese song** (refrains, English verses): the aligner is built for
     Japanese and QA flags miss its mistakes — a word stretched over an interlude, the next words
     squeezed into a few frames, neighbours shifted. Compare every English line and its neighbours
     with the synced reference (`match` maps English lines by their letters; NetEase `ne-*` line
     starts are usually within ±0.3 s): for a line off by more than ~0.4 s run
     `KM realign <job> --lines N --window a,b` with `a` = its reference start − 0.3 and `b` = the
     next line's reference start (one line per call; the vocal-stem energy shows where a held note
     ends). Without a synced reference, `realign --english` (English recognizer word times) helps,
     but its word starts often swallow the silence before a phrase (~1 s early) — check them
     against the energy before keeping them. Then check with `qa` that no character is shorter than
     a frame or longer than a held note. When the chosen lyrics are **word-level** (`ne-*` / `kg-*`
     with `has_verbatim`), `realign --lines N --english` uses their word starts and lengths
     (`--asr-first` to prefer the recognizer, `--fresh-asr` to recognize the windows again).
   - Line missing entirely / sung lyrics differ → back to stage 1 (`lines`, then `timing`).
3. `KM say` a summary (lines timed, fixes made, lines the user should listen to), then
   `KM set <job> --stage 3 --await-user --status "打轴完成，请审阅"`.

### 打完轴后的两种可选后处理（也可以不加）

Both write through `edit` (or the page), so 「↶ 撤销」 covers them. Neither is required — use them
after `qa` is clean, or to chase down what `qa` / the user flagged.

* **平滑走字** — `edit` `[{"op":"smooth"}]` (`lines` / `strength` / `max_ms` / `passes`; details in
  Stage 3 and `references/recipes.md`): evens the wipe speed inside phrases — phrase starts,
  pauses and held notes stay, no checkpoint moves more than `max_ms` (typical 0.6 / 200 ms / 2 遍).
  Use when 逐字闪跳 / 忽快忽慢; the review page's 「平滑走字」 button is the same op.
* **对时频图细调** — `KM wavecheck <job>` renders one zoomed **spectrogram strip per line**
  (`timing/wavecheck/line_NN.png`, plus `axis.json` with the same numbers): the separated vocal's
  spectrogram with the current axis on top (绿=行起 · 青=每字亮起 · 红=收尾/换气 · 灰虚=上行止/下行起,
  下=dB 能量与门限) — 辅音起音（垂直宽频冲击）、元音谐波、长音尾、换气 都看得见. Read the strips
  line by line and refine the axis by eye:
  - 判读：字亮起线对辅音起音上沿；换气点对谐波空档；收尾盖到谐波真正结束处（模糊拖尾 = 混响，
    不算）；紧贴「下行起」灰线的谐波属于下一行，别算作本行的尾巴。
  - 修正照常走 `edit`（`set_char` / `set_line_end` / `set_pause` / `shift_lines`…），改完
    `wavecheck --lines N` 再出同一批图复核。全曲 77 行约 6 s，`--lines 3-12` 只渲一部分，
    `--pad 2` 渲更宽的上下文（默认 0.8 s；上下行的边界线在 2.5 s 内会自动纳入窗口，尾巴 /
    起唱复核一般直接可做），`--audio` / `--out` 可换音源与目录。
  - 整行错位 / 整段无人声的行走 `realign`（见步骤 2），wavecheck 用于它之后的几十毫秒级细调。

## Stage 3 — review, tweaks, export

The page plays the media with a live karaoke overlay (engine sprites), a draggable timeline,
per-line 「调句子」 / 「精调」 buttons and "⇤ 播放头", a singer bar (歌割り by hand), 「平滑走字」, 「↶ 撤销」 /
「↷ 重做」, an "引擎帧预览" button (real renderer frame) and an export card (tick what to output →
「⬇ 一键导出」, plus a 「导出到」 folder picker). Those are handled by the server. You run the wait
loop and handle `prompt`s:

- **播放器的画面和声音 = 导出用的那一套**：`/api/job` 会返回 `media.player` = `media/preview_media.mp4`，
  这是由**实际导出背景**（`options.background` 指向的改动版 MV，没改则用源片）和**实际音源**
  （注册过 Hi-Res 就用 FLAC，否则 `media/audio.wav`）重新混出来的 720p 预览，输入一变就在后台线程里重建
  （`player_stale: true` 表示还在重建，页面角标显示「更新中」）。所以换了背景/换了音源，页面跟着变，
  **不需要另外渲一版预览**；用户说「预览里看不到改动」时先查 `options.background` 指对了没有。

- **字符级细调** (word- and line-boundary scales + reading edits): a line's 「调句子」 / 「精调」
  buttons zoom the timeline into that line — four lanes:
  上下文轨 (drag the `▲上行收尾` / `▼下行起唱` marks = the previous line's release / the next
  line's start; the gap is read on the canvas), 整行条 (drag = move the line; drag either end
  handle = 拉长 / 缩短，改行首起唱 / 行尾收尾), 词轨 (word cards = ruby groups: drag = move the whole word, double-click = popup
  for 读音 / ⇤ 并入前词 · ✂ 拆分 · ⌫ 清注音), 字块轨 (drag a char = move it; click/Ctrl-click
  selects; 圆点 = checkpoints — one per 注音拍, with a strip of the kana inside the block; hover /
  drag shows 拍名 + 时间 in the hint row; 粉旗 = 换气点). Empty area drags
  pan / clicks seek, wheel zooms; double-click a char block = 试听; right-click a char opens the
  menu (试听 / ±节奏点 / 换气点 / 均分 / 清节奏点), right-click empty area exits. Keyboard: `←→` 跳字 ·
  `↑↓` 跳行 · `Alt+←→` 平移所选 (`Shift` = ±50 ms) · `Alt+↑↓` ∓10 ms (`Shift` = ±50) · `=` / `−`
  节奏点 · `P` 换气 · `[` `]` A/B 循环 · `,` `.` 逐帧 · Space play · `1–9` singers · `Esc` exit.
  Tool row: ±节奏点 · 换气点 · 均分 · 试听字 · ✎ 歌词/注音; hover any element to see what it does.
  Everything goes through `edit_timing` ops (`set_char` / `shift_chars` / `add_checkpoint` /
  `remove_checkpoint` / `set_pause` / `set_line_end` / `set_word_links` / `set_word_ruby`),
  debounced in batches, each batch one undo step. `set_word_ruby` rewrites readings only;
  `set_word_links` flips word links and — when the flip creates a new word inside a line that
  `word_level` already collapsed — gives that word's first character an interpolated checkpoint
  (without one the wipe runs straight through the split, so the user's ✂ appears to do nothing).
- Timing: "第 12 行晚了 0.2 秒" → `edit` `[{"op":"shift_lines","lines":[11],"ms":-200}]`;
  "整体提前 0.1 秒" → `shift_all`; "这句" uses `active_line` / `t` from the payload.
- **行尾手柄拖不动 / 只能把行首提前、行尾拉不出去**: the page's right handle (`edge-r`) needs the
  line's `is_sentence_end` character to **own a checkpoint** — that is how the view reads
  `sentence_end_ts` and how the drag writes it back. A character with no checkpoints gets its `c.e`
  recomputed to "the previous character's end", so the drag is undone on the next frame. So any bulk
  operation that clears checkpoints (`word_level`, `set_check_count 0`, a home-grown script) must
  leave one checkpoint on that character.
  **But do not put it on `sentence_end_ts`**: that gives the glyph a zero-width window, and the
  last letter then flips colour in a single frame (「每句最后一个字母是瞬间变色」) while the rest of
  the line sweeps. Give it **one character-cell before the release** — `se − (se − word_start) /
  chars_in_last_word` — so the sweep runs through the final glyph and still ends at the release.
  Retrofit an existing project with `edit` `[{"op":"set_char","line":i,"char":last,"cp":0,"t":…}]`
  for every line.
- Readings: `edit` `set_ruby` then `realign --lines N`. **The page can do text and ruby edits
  itself**: the ✎ button on each line of the stage-3 table (or the toolbar's ✎ 歌词/注音 / double-click
  a line bar) opens an editor with the lyric-text box, a per-word list (one reading box per word;
  ⇤ 并入前词 · ✂ 对半拆开 · ⌫ 清注音 — the lyric↔reading word mapping) and the raw UtaTen inline
  line (`漢字(かな)`) under 「原始注音行（高级）」; it submits `set_text` / `set_ruby` / `set_word_ruby` /
  `set_word_links` ops — timing is kept when the text is unchanged, undo (「↶ 撤销」) covers these
  edits, and the stage-1 lyric line is synced back (a rebuild keeps the edits).
- Singers on the page: click line numbers to select (Shift = range; none = the playing line),
  click one or more singers in the bar (several = chorus 「A＆B」, drawn in 拼色), then 「设为…」 or
  press 1–9; a singer's colour dot recolours it, 「＋ 歌手」 adds one. In chat use `KM singers` /
  `edit` `set_singer` (tell the user the page can do it in bulk).
- "走字不够平滑 / 速度忽快忽慢" → `edit` `[{"op":"smooth"}]` (or the page's 「平滑走字」; `lines` to
  limit it, run again for more): evens the wipe speed between neighbouring characters, keeps phrase
  starts, pauses and held notes, moves no checkpoint more than `max_ms` (80). Every manual change
  on the page can be undone (「↶ 撤销」 / ui-action `undo`, last 30 changes) and redone
  (「↷ 重做」 / `redo`, up to the last fresh edit).
- 要逐行核对到几十毫秒（起唱 / 收尾 / 换气 vs 实际人声）→ `KM wavecheck <job>`（见 Stage 2 的两个
  可选后处理：每行一张 人声时频图 + 当前轴 的放大图，照图判读后 `edit` 修正）。
- Look: `KM style <job> @patch.json` with `template`, `effect`, `overrides` (Style fields),
  `singer_styles {id: {color}}`, `ruby`, `title`, `background`, `resolution`, `fps` (24 / 25 / 30 / 50 / 60 / 120, or `"source"` = the material's own rate).
  导出前用 `KM frame` 对照待唱、走字中和下一句，检查独唱、换人及实际出现的合唱组合。
  抽查最长句、亮暗场和密集注音。粒子或光晕遮字时先收小尺寸、密度或半径，再换效果。
  复核页用引擎字图和走字时钟模拟擦色与星光，动态特效的最终效果看引擎帧或实渲短片。
  English lyrics: `"ruby": false` and a Latin font in `overrides` — `font_family_latin`
  (`Segoe UI`, `Georgia` …; the templates' Japanese fonts are wide for Latin), `space_width_percent`
  ≈ 28, `font_size_px` 86–88 so a 34-letter line fits; check the longest line with `KM frame`.
- Export: `KM export <job> --kinds sug,yurika,mp4,onoff` (the default; add `lrc`, `alpha`, `mv`,
  `hires`). MP4 ≈ 1–1.5× song length on 8 CPU cores, at the chosen frame rate. `--clip 25` first
  renders a 25-second trial `<name> (preview).mp4` (and `(透明字幕 preview).mov` with `alpha`) —
  offer it before a long full render (the page has "试看 25 秒").
- **封面**。正式视频导出自动附一张 1920×1080 的 `(封面).jpg`。优先从正片选无 KTV 字幕的清晰近景，
  多人曲尽量让演唱者同框、脸够大且无遮挡。只放歌名或极少的必要文字，避开人脸和手部动作。
  标题和人脸留在中央 4:3 安全区，需要独立推荐位封面时设置 `cover.export_4_3` 为 `true`。
  需要双语标题时将原名放在 `cover.title`，译名写入 `cover.subtitle`，两行都要在缩略图中清晰可见。
  自动取帧只按清晰度和构图粗选，须亲自看缩略图。可指定时间、裁切或使用自备封面图。
  `KM export <job> --kinds cover` 单独重出，详见[封面选帧](references/recipes.md#封面选帧)。
- On the page the export card is the same thing: **tick the kinds → 「⬇ 一键导出」** (the ticked set
  is saved to `options.outputs` and restored next time), and 「导出到」 picks the folder (「浏览…」
  drills through folders in-page — no OS dialog — 「默认」 = `<job>/export`; saved to
  `options.output_dir`, same field as `--out` / `KM set --options`). The card also shows the
  投屏延迟 field and whether the last export is up to date.
- **成品 MP4 过期自动重渲**: `onoff` / `hires` reuse the master MP4's video stream (copy), so
  `KM export` checks whether that master was rendered from the current timing — every MP4 export
  records a fingerprint of `timing/project.sug`, falling back to file mtimes for older projects
  (`tracks.master_stale`). If the axis changed since, it **re-renders the master MP4 first** (log:
  「时间轴在上次成品导出之后有改动：先重新渲染成品 MP4…」) and only then builds the versions; the
  page warns the same before you tick 一键导出. So after timing edits, exporting just `onoff` /
  `hires` (or `sug,lrc`) is enough — the picture is never silently stale.
- `alpha` = `<name> (透明字幕).mov`: subtitles only, ProRes 4444 with alpha + PCM audio, for PR / AE /
  DaVinci (a whole song is several GB; ordinary players may show it on black — that is normal).
- **投屏延迟** (`options.cast_delay_ms`, default **+200 ms**): how far the picture leads the sound in
  every exported video — karaoke MP4, on / off vocal, Hi-Res MKV, transparent MOV (the audio is
  delayed, the frames are unchanged). Casting to a TV shows the picture late; ask the user if they
  watch that way and adjust. `KM export <job> --cast-delay 400 …` (saved with the project) or the
  page fields (stage 1 输出设置 / stage 3 导出). `0` = no offset.
- Back to stage 1: `KM set <job> --stage 1 --await-user`.

Effects whose animation enlarges the sung characters (Utopia 柔光擦色 / 辉光 / 跳动放大) get extra
furigana spacing automatically, so the popping glyph never runs into the reading above it.

Always confirm what you changed with `say` (e.g. "已将第 12 行整体提前 0.2 秒"). Prompt patterns,
Style fields and edit-op schemas: [references/recipes.md](references/recipes.md).

成品文件名以歌名开头，歌手在后。视频、封面、独立字幕和工程统一使用同一个主文件名，让列表截断时也能看清歌名。
Outputs land in the output folder (`--out` / `options.output_dir` / the page's 「导出到」) or
`<job>/export/`: `<title> - <artist>.sug` (open in Lin-K Lyrics / SUG for manual
fine timing), `.yurika` (Lin-K Lyrics step-5 subtitle project; media paths are absolute), `.lrc`
(word-level), `.mp4` (match the supplied video, or use the selected edit preset, hardware encoder from the
`encoder` setting, falls back to libx264).

**on vocal / off vocal** (export kind `onoff`, on by default): the same video stream with the
audio swapped (AAC 320k). `<name> (on vocal).mp4` carries the best 原唱 (registered Hi-Res source /
lossless original / the user's file) and replaces the master `<name>.mp4`, so a finished project
has exactly the two versions; `<name> (off vocal).mp4` carries the 伴奏 —
the user's instrumental files when given, else the instrumental separated from the timing audio
(the registered Hi-Res source if any). Several instrumentals → `(off vocal 2)` …. Redo with other
files: `KM versions <job> [--video V] [--on F] [--off F …] [--no-align]` (files are aligned to the
video's audio first). Audio-only jobs with kind `mv` also get the plain MV in both versions.

**Hi-Res 混流 (optional, off by default)** — when the user ticks it or asks: `KM hires <job>`
after the MP4 exists (or `export --kinds …,mp4,hires`). Uses the workbench's step-6 pipeline:
video stream copied, original FLAC audio stream-copied with timestamp offsets, other audio losslessly encoded to FLAC, outputs `<name> (Hi-Res on vocal).mkv` /
`<name> (Hi-Res off vocal).mkv`. It uses the sources registered in stage 1 (`hires-source`) automatically;
`--on` / `--off` override them (waveform-aligned to the video, shift reported, warning when an
edited MAD has no single offset). Without an 伴奏 file the instrumental is separated from the
lossless 原唱. If the user only now brings a lossless file, prefer registering it with
`hires-source` and re-running `timing` so the timing uses it too; mention that a MAD's own audio is
lossy.

**Open in Lin-K Lyrics (optional last step)** — if the user wants to keep editing in the full app:
`KM open-app <job> [--file yurika|sug] [--exe "…/Lin-K Lyrics.exe"]` (page button
"在 Lin-K Lyrics 中打开"). Without `--exe`/`KM_LINK_EXE` it starts the engine checkout from source
with the skill venv and loads the exported project.

## Command reference

| command | purpose |
|---|---|
| `setup [--check] [--target user\|project\|DIR] [--reinstall-ai] [--engine-ref TAG] [--with-models]` | install wizard / status |
| `accel [--set KEY=VALUE …] [--quick]` | probe GPUs / AI runtime, set acceleration knobs (`encoder`, `codec`, `align_device`, `onnx`, `asr_device` …) |
| `new SRC [--name N] [--title --artist] [--dir D] [--out D] [--like PROJECT]` | create a project folder (probe, extract audio, peaks, browser proxy) |
| `serve JOB [--daemon] [--port --no-browser]` · `stop JOB` | the project's page server (stdlib HTTP + SSE) / close it |
| `status JOB [--full]` / `qa JOB` | compact state / per-line QA table |
| `wait JOB [--timeout S] [--peek]` | block until the user acts; prints actions JSON |
| `say JOB TEXT` | agent message in the page |
| `set JOB [--song @f] [--segment a,b] [--options @f] [--stage N] [--status T] [--await-user]` | write state |
| `analyze JOB [--separation auto\|speed\|quality] [--skip-asr] [--asr-model M]` | separation + ASR |
| `lyrics-search JOB --query Q [--utaten-query Q]` · `lyrics-use JOB ID\|file [--ruby-from ID] [--split-long N]` | lyrics (a `.lrc` file → candidate `user-lrc`; `has_verbatim` = word-level) |
| `lines JOB [--list] [--split N:pos] [--merge N] [--dup N] [--delete N] [--include R] [--exclude R] [--singer R=id] [--ruby N:a-b=かな] [--reannotate] [--fix-char N:pos=X] [--split-long N]` | stage-1 line ops; `--list` 显示内联注音 `{漢字||かんじ}`（打轴前逐行核对读音） |
| `match JOB [--apply] [--ref ID]` | locate lines via ASR + synced reference |
| `hires-source JOB [--on F] [--off F …] [--no-align] [--clear]` | stage-1 lossless source → timing audio（`F` 可直接给 `.ncm`，会先就地解密） |
| `ncm FILE … [--out DIR] [--overwrite]` | 解密网易云 `.ncm` → 同目录 FLAC/MP3；打印标题/专辑/码率/时长；不依赖 job |
| `mv JOB [--kind mv\|montage] [--list-presets] [--preset ID] [--spec @f] [--show] [--stills] [--gallery] [--video] [--seconds N] [--overlay [@f]]` | 混剪 / 可视化 designer (alias `spectrum`)；`--overlay` 单独用 = 打印乐曲可视化叠加层，带 `@f` = 写入自定义图层 |
| `mv-video JOB [--search Q] [--n N] [--info URL\|#k] [--use URL\|#k] [--local PATH] [--max-height H]` | MV background from YouTube / Bilibili or a local video, aligned to the song |
| `oped JOB [--add PATH\|URL [--label L] [--credit C] [--section A-B] [--speed X]] … [--shift sN=SEC] [--remove sN] [--clear] [--list] [--render [--fade S] [--force]]` | OP/ED 拼接背景: each source waveform-aligned, stitched in add order with cross-fades, gaps freeze-filled; `--section` uses only part of a source, `--speed` slow-stretches it |
| `mv-clips JOB [--search Q] [--info URL] [--add URL\|PATH … [--sections a-b,…] [--credit C] [--crop x,y,w,h] [--max-height H]] [--library L] [--from-library] [--min-score S] [--max-clips N] [--sheet] [--sheet-used] [--mark-checked] [--exclude IDS\|#N\|UN] [--tag ID=t] [--avoid-from PROJECT] [--enhance [--only-used] [--ids IDS] [--no-sr] [--no-rife] [--sr-scale N] [--rife-multi N]] [--list] [--credits]` | video-clip montage: footage library → shots in the montage pool; review sheets; AI enhance (RIFE + Real-ESRGAN) for low-quality sources |
| `mv-assets JOB [--add URL\|IMAGE\|FOLDER\|ZIP …] [--origin user\|web\|video] [--source U] [--credit C] [--tags a,b] [--from-video N] [--remove ID] [--list] [--credits] [--plan]` | montage image pool / cut plan |
| `previews JOB [--only templates\|effects\|singers]` | engine-rendered galleries |
| `timing JOB [--device DEV] [--no-chunk] [--no-words] [--aligner]` · `realign JOB --lines R [--window a,b] [--english [--asr-first] [--fresh-asr]] [--no-words]` | alignment (English songs: word-level lyrics / English recognizer instead of the aligner) |
| `singers JOB --from FILE\|URL [--map KEY=歌手 …] [--ignore-unmapped] [--dry-run]` | 歌割り from a subtitle file / part-distribution source (ASS, LRC, TXT, colour-coded HTML, JSON runs) |
| `edit JOB @ops.json` · `style JOB @patch.json` · `frame JOB T` | review |
| `wavecheck JOB [--lines R] [--pad S] [--audio F] [--out DIR] [--hop S]` | per-line vocal spectrogram + current-axis strips for by-eye timing refinement (optional post-timing pass) |
| `export JOB [--kinds sug,yurika,lrc,mp4,alpha,onoff,mv,hires,cover] [--clip N] [--cast-delay MS]` | output (default `sug,yurika,mp4,onoff`，正式视频附封面，投屏延迟 default +200 ms，成品母版落后于时间轴时 onoff / hires 会先自动重渲) |
| `versions JOB [--video V] [--on F] [--off F …] [--no-align]` | on / off vocal versions |
| `hires JOB [--on F] [--off F …] [--video V] [--no-align]` · `open-app JOB [--file yurika\|sug] [--exe EXE]` | optional extras |

## 上游渲染、模板与字幕源

- `KM studio JOB --catalog` 列出预设。阶段一「背景带、材质与字幕源」及阶段三「字幕样式与导唱」共用工程设置。
- `KM studio JOB --band staff_scroll --no-dynamic-notes --effect feather --romaji`。五线谱的动态和两端静态音符各有开关。其他行背景带为 `plain_round / diagonal / stars / bubbles`。特效还可选 `snow / snow_solid / heart / flame / lightning / ripple / noise`。
- `KM studio JOB --backend skia --material iridescent --filter chromatic --feather 12 --blend screen`。其他 Skia 材质与滤镜见目录。流速和尺寸用 `--material-speed`、`--material-scale`。阴影发光叠加用 `--decoration both --shadow-blur 4`。分唱色优先，材质不能覆盖走字前后的角色色。核对当前时刻的引擎帧或实渲片段，后端、显卡与字体回退见工程日志。Qt 预设用 `--backend qt`，先清除依赖 Skia 的选项。
- `KM studio JOB --countdown --bpm auto --bpm-scale 1 --lamp-count 4` 从歌曲估算 BPM，也可填数值。半速和倍速为 0.5、2。
- `KM studio JOB --tpl FILE.tpl --layout builtin-2`。布局按工程保存，可 `--save-layout 名称` 后在另一工程 `--layout 名称`。选过的字体模板保存为样式快照。
- `KM studio JOB --kra FILE.kra --kra-mode overlay --group split`。按源文件解析相对图片与注音。重叠声部按时间回退分轨，`--group single` 保留单轨。可在已有工程叠加 KRA，或选 `--kra-mode primary` 作为主渲染源。KRA 原文件及其引用资源须随工程保留。
- `KM export JOB --kinds mp4,hires --start 57 --end 64 --cast-delay 300` 输出指定段的真机试看及原唱、伴奏 MKV。`--clip 25` 仍可试看片头。素材已切换时，母版核对字幕轴、样式、歌手、背景与源文件版本。
- `KM lyrics-search JOB --query "歌名 歌手" --utaten-query "歌名" --utaten-artist "歌手"`。单一来源失败可在网页与工程日志查看。

## 对齐模型与效果抽查

- `analyze --asr-model` 选 faster-whisper 模型名、CT2 仓库或本地 CT2 目录，默认 `large-v3-turbo`。识别使用人声、词时间戳和关闭 VAD 的唱歌配置。`KM_ASR_THREADS` 可限制单次 CPU 推理线程。
- `timing / realign --align-model 仓库ID或目录` 接入 SUG 的 Wav2Vec2 CTC 模型。日文默认 `NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn`。项目记录模型来源与文件指纹。英文优先使用可靠 YRC/KRC 的单词锚点。
- 首次使用候选模型时，按需执行 `KM align-check-setup echora`、`KM align-check-setup qwen` 或 `KM align-check-setup echora-700m`，下载与推理均串行。Echora 采用官方 `v3-sung` 规则；700M 加载 MuQ-large，启用 fusion 和 inline backing。Qwen 使用 AI 环境的 Transformers 处理器。自定义安装可设置 `KM_ECHORA_PYTHON`、`KM_ECHORA_MODEL`、`KM_ECHORA_700M_MODEL`、`KM_MUQ_MODEL` 或 `KM_QWEN_MODEL`。
- 用 `align-check` 生成只读对照，紧密衔接处用 `--context-lines 1`，日文可用 `--sug-ruby` 带入工程已校订的读音。英文可用 `--write-ops` 导出候选修改，或在选定模型后用 `KM realign JOB --english --lines 1-5 --engine qwen` 直接应用并保留撤销快照。选段、比对口径与听审步骤见[日英打轴交叉复核](references/alignment-review.md)。


## Troubleshooting

- Page shows "等待 Agent" forever → you are not in `KM wait`; run it.
- Tofu boxes in previews → Qt platform lacks fonts; on Windows the native platform is used, on
  headless Linux set `QT_QPA_FONTDIR`. `KM_QT_PLATFORM` overrides.
- First `analyze` / `timing` downloads models (separation ~59 MB or ~435 MB from Hugging Face, ASR ~0.8 GB and
  alignment ~1.2 GB from Hugging Face). Set `HF_ENDPOINT` for a mirror; proxies come from
  `HTTPS_PROXY`.
- Port busy → the server picks the next free port and writes it to `<job>/live_preview/lock.json`.
- GPU problems → the log says "<device> 推理失败…改用 CPU"; force a device for one run with
  `KM_DEVICE` (alignment), `KM_ONNX` (separation), `KM_ENCODER` (MP4), or reset with
  `KM accel --set align_device=default`.
- YouTube downloads: 403 → the other player clients are tried automatically (as Lin-K Lyrics'
  downloader does). Behind a proxy whose exit address changes, stream URLs are bound to the
  address that asked for them, so never hand them to ffmpeg — `mv-clips --sections` fetches byte
  ranges through yt-dlp's own session for that reason (a 403 mid-download re-extracts a fresh URL;
  "Sign in to confirm you're not a bot" moves on to the next player client). If a source still
  fails, re-run that one `--add` later — finished sections are kept and skipped.
  Ad-hoc `yt-dlp --download-sections` (outside `mv-clips`) has the *same* problem from the other
  side: the section is cut with **ffmpeg**, which does not inherit yt-dlp's proxy and dies with
  `Error number -138` / an empty output. Drop `--download-sections` and `--force-keyframes-at-cuts`
  and pull one video-only format whole (`-f 299` = mp4 1080p60, `-f 137` = mp4 1080p30), then trim
  locally.
- **Export overwrites the deliverables in place** (`<name>.mp4`, `(on vocal)`, `(off vocal)` are
  written to the same paths, no temp + rename): killing a render halfway leaves a truncated mp4
  where a good one used to be. So (a) never start a full re-render before confirming *which*
  version the user wants, (b) let an already-running one finish rather than aborting it, and (c)
  don't run two exports at once — two `hevc_qsv` jobs with 4 workers each slow each other down by
  ~40 % and gain nothing. Several variants (a merged-lyrics cut, an alternate background) belong in
  **separate project folders** with their own `options.output_dir`, not in repeated re-exports of
  one job.
- Command output must stay JSON: `km.py` drops QFluentWidgets' advert from stdout.
- Logs: `<job>/logs/events.log`, page-triggered actions in `<job>/logs/ui_actions.log`.
