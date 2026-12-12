# Radical vs Unity on the PC: Rubinite, 2026-12-12

This compares the shipped Rubinite (Steam, Windows, Unity 6000.3.23f1, Mono) with Radical running the same game data
on Radical's own PC build. Both run on the same PC, over the same section of each scene. Radical uses less memory in
every scene and needs about half the main-thread frame time. Levels load sooner on Radical, but its longest single
load frame is longer than Unity's. The Vita comparison is in the sibling `docs/vs-unity.md`.

## Versions

- **Game:** Steam build `27284952` (game version `8e49ae2`, on the title screen as `Ver.202612101818.8e49ae2`). Both
  engines read this install's data.
- **Unity side:** the shipped `Rubinite.exe` (Unity `6000.3.23f1`, D3D11, threaded rendering), driven by
  `tools/reference-capture/capture.py` at this repo's `22af3c9`.
- **Radical side:** radical `905b26b`. The runs used the gate cache's `radical.exe` (RelWithDebInfo) built from
  `a0680ec`, and radical's `CMakeLists.txt`, `runtime/` and `hosts/` are identical in the two. The x64 dn2cpp
  `GameAssembly.dll` was built from radical `a210c51` and this repo's `22af3c9` for Steam build `27284952`. The
  trees a GameAssembly is built from are identical from `a210c51` to `905b26b`.
- **PC:** Ryzen 7 5800X3D (8 cores, 16 threads), 32 GB, RTX 5070 Ti, Windows 11. Both players render a 1920x1080
  back buffer. The PC was shared with other agents' work while these runs ran (about 15% CPU load at one check).
  Rep 2 of BeastLevel and EyesTreeLevel was disturbed on both sides, so the tables give medians.

## Method

Four runs per scene and side (rep 1–4), interleaved: a Radical run, then the real game on the same route, then the
next rep. Each table cell is the median of the four runs, with the range in brackets where it matters.

**Routes.** The port's `RADICAL_FIXED_DT=50` routes, with the level warp through `ApplicationCore.LoadLevel` at frame
900:

| Scene | Route (`tools/reference-capture/routes/`) | Radical frames | Measured window (Radical frames) |
|---|---|---:|---|
| TitleMenu | none (no input) | 2400 | 784–2300 (TitleMenu load +100 to +1616) |
| NamelessChurch (walk) | `survey/play.txt` + `survey/calls-NamelessChurch.txt` | 4000 | 2450–3850: walking, attacks, dashes |
| BeastLevel | `beast-win.txt` + calls | 3300 | 2470–2760: the fight up to the boss's death |
| EyesTreeLevel | `eyes-tree-win.txt` + calls | 3100 | 1800–2950: the fight through its phases |
| PlagueRootLevel | `plague-root-win.txt` + calls | 5700 | 3000–5500: the worm stages |
| GhostLevel | `ghost-win.txt` + calls | 7400 | 4300–7200: the Knight stage and the second stage |

In each calls file, RubTrace's log interval was raised from 3 or 30 frames to 1000. The hooks (`God`, `BossHp`,
`NearBoss`) still run. The real game's capture skips `Install` and applies the hooks itself, so this keeps Radical's
trace logging out of its frame times.

**The real game.** `capture.py --pace 0 --idle --landmarks= --radical-log <that rep's radical.log> --route ...
--calls ... --shots <one frame> --perf 100 --quit-after <scene>#1+<Radical's last frame>`:
- It runs on its own hidden desktop, muted (FMOD `NOSOUND`, confirmed in all 24 runs), with Steam not started, from a
  fresh sandboxed save.
- `--pace 0` uncaps the frame rate. `Time.captureFramerate = 50` still advances game time 1/50 s a frame, as
  `RADICAL_FIXED_DT=50` does.
- Keys and warps are anchored on scene loads, so a window maps to the same offset after the same scene load on both
  sides.
- Before the runs, the player's real save folder (`LocalLow/Cup Dog Games/Rubinite`) and its registry key were backed
  up. Afterwards both were checked: every file hash and the exported key are identical.

**Radical.** `RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=50 RADICAL_SYSTEM_LANGUAGE=English`, the
port's staged FMOD events, SpriteSkin and video tables, `--frames N`, idle priority, and a fresh `--work` folder
every run. `RADICAL_STATE_HASH`, `RUBINITE_TRACE_EXACT` and profiling were off.

**What each CPU number includes.**
- **Unity, `dt_ms`** (`frametimes.tsv`): the wall time between consecutive frame ends on the main thread.
  - Unity runs rendering on its own render thread and uses job workers. `dt_ms` is about the longer of the main
    thread and the render thread or GPU, not the sum.
  - Unity's `FrameTimingManager` reads 0 in this player, so no finer split is available.
  - RefCapture's per-frame hooks (input postfixes, the frame-locked unscaled-time rewrites, `frametimes.tsv` itself)
    are inside it, a small overhead on Unity's side.
  - The three frames from each shot are left out.
- **Radical, `work_ms`** (`frames.tsv`): the frame's work on its one main thread, from script updates through D3D11
  submission and `Present`. Screenshot time is left out.
  - With `RADICAL_AUDIO=null` and a fixed step, Radical mixes audio, opens streams and reads clips on the main thread.
    `work_ms` leaves that out by design (radical `runtime/audio/audio.h`), because a real-time run does it on its own
    threads, as FMOD does in the real game.
  - `frame_ms`, the full wall interval including that audio work, is 0.1 ms (TitleMenu) to 1.4 ms (GhostLevel) longer
    on average, with p99 4.8–10.9 ms in the levels.
  - `frame_ms` is not comparable with Unity's main thread, but it shows that Radical's audio work is not free. It
    just runs on another core.
- **Not measured:** total CPU time across all threads per frame. Unity's render and job threads and Radical's audio
  threads are not in either figure.

**Memory.** A sampler polled the game's own PID every 0.5 s (psutil): private bytes, working set and peak working set.
In another thread it read the per-process GPU counters (`\GPU Process Memory(*)\Dedicated Usage`, about one reading
per second).
- *Window* figures are the median of the samples inside the measured window's wall-clock span. Radical runs a window
  in under a second at times, so a window can have only one or two samples.
- *Peak* figures are over the whole run. For GPU memory the peak is the steadier number: typeperf's sparse readings
  sometimes caught Radical before its textures were up.
- Unity's own Profiler totals (allocated, Mono heap) come from the `perf` line at the shot.

**Load times.**
- **Start-up:** process start to the end of the first frame. Radical logs it
  (`start-up: frame 0 ended N ms after the process started`). For Unity it is `t_ms` of `frametimes.tsv`'s first row.
  - The Unity figure includes RefCapture's Harmony patching: the boot patches and the frame-0 unscaled-time lock.
    `refcap.log`'s timestamps measure 1.3–2.6 s of patching, given separately below and subtracted in "Unity, less
    RefCapture".
  - Doorstop and Harmony's own assembly loading is not subtracted, so the corrected Unity figure is still an upper
    bound.
- **To title:** process start to the end of the frame after TitleMenu's load.
  - Uncapped, both engines run `GameStartup`'s game-time waits as fast as they can. Unity also waits on its async
    loads: it reaches TitleMenu at frame ~1965, Radical at frame ~684.
  - The figure is therefore loading time, not the logo time a player sees at 60 fps.
- **Warp to level:** the wall time from the warp frame (900, `ApplicationCore.LoadLevel`) to the end of the frame
  after the level's load. That covers SceneTransition's fade (game time, so fast when uncapped) and the load.
  "Longest frame" is the worst single frame in that span, the hitch a player sees.

## Results

### CPU frame time (ms; Radical `work_ms` vs Unity `dt_ms`; median of 4 runs)

| Scene | Radical mean / p50 / p90 / p99 | Unity mean / p50 / p90 / p99 | Radical / Unity (mean, p50, p99) |
|---|---|---|---|
| TitleMenu | 0.44 / 0.41 / 0.53 / 0.69 | 0.89 / 0.75 / 1.72 / 3.11 | 0.49x, 0.55x, 0.22x |
| NamelessChurch (walk) | 0.88 / 0.90 / 1.02 / 1.21 | 2.17 / 1.56 / 4.12 / 9.40 | 0.41x, 0.58x, 0.13x |
| BeastLevel fight | 1.32 / 1.28 / 1.59 / 2.52 | 2.60 / 2.00 / 4.77 / 8.38 | 0.51x, 0.64x, 0.30x |
| EyesTreeLevel fight | 1.17 / 1.11 / 1.48 / 2.09 | 2.77 / 2.10 / 4.90 / 6.69 | 0.42x, 0.53x, 0.31x |
| PlagueRootLevel fight | 1.02 / 0.96 / 1.31 / 1.88 | 2.44 / 1.93 / 4.91 / 8.73 | 0.42x, 0.50x, 0.22x |
| GhostLevel fight | 0.84 / 0.78 / 1.07 / 1.92 | 1.98 / 1.66 / 3.34 / 5.83 | 0.42x, 0.47x, 0.33x |

Run-to-run spread of the p50 over the four runs (Radical; Unity):
- TitleMenu 0.39–0.43; 0.71–0.97
- NamelessChurch 0.66–0.96; 1.34–2.05
- BeastLevel 0.87–1.78; 1.82–3.09
- EyesTreeLevel 1.01–1.91; 1.93–4.66
- PlagueRootLevel 0.88–1.09; 1.89–2.23
- GhostLevel 0.70–0.84; 1.63–1.90

In each pair, the high end is rep 2, which was disturbed on both sides. On the full interval including the
main-thread audio mix (`frame_ms`, see above), Radical's p50 is 0.43–1.68 ms. That is below Unity's in five scenes and level with it in GhostLevel (1.68
against 1.66 ms). Its p99 (4.8–10.9 ms in the levels) is not below Unity's, and its GhostLevel mean (2.19 ms) is
above Unity's (1.98 ms).

### Memory (MiB; median of 4 runs)

| Scene | Private, in window: Radical / Unity | Working set, in window | Peak private | Peak working set | GPU dedicated, peak | Unity Profiler: allocated / Mono heap |
|---|---|---|---|---|---|---|
| TitleMenu | **732** / 1381 (−47%) | **476** / 740 (−36%) | 736 / 1397 | 485 / 751 | **310** / 568 (−45%) | 207 / 88 |
| NamelessChurch | **860** / 1705 (−50%) | **543** / 872 (−38%) | 873 / 1783 | 572 / 905 | **394** / 787 (−50%) | 256 / 106 |
| BeastLevel | **1322** / 1791 (−26%) | **814** / 1015 (−20%) | 1364 / 1896 | 835 / 1070 | **528** / 694 (−24%) | 432 / 101 |
| EyesTreeLevel | **959** / 1613 (−41%) | **540** / 884 (−39%) | 982 / 1652 | 570 / 914 | **432** / 588 (−27%) | 231 / 103 |
| PlagueRootLevel | **1062** / 1633 (−35%) | **575** / 942 (−39%) | 1084 / 1690 | 607 / 953 | **452** / 555 (−19%) | 319 / 106 |
| GhostLevel | **1108** / 2039 (−46%) | **450** / 973 (−54%) | 1316 / 2198 | 734 / 1115 | **675** / 959 (−30%) | 289 / 101 |

The spread between runs is small: in-window private bytes vary by under 90 MiB on either side, except
EyesTreeLevel (205 MiB on Radical, 121 on Unity, from the disturbed rep 2). BeastLevel is the
closest scene. Its particle shape sheets are readable textures, and Radical keeps their CPU copies (the 37 MiB of
`Texture2D` CPU memory noted in `perf-memory-vs-unity.md`).

### Load times (ms; median of 4 runs, range in brackets)

| | Radical | Unity (as measured) | Unity, less RefCapture's patching |
|---|---|---|---|
| Start-up: process start to the first frame | **1,130–1,400** (all 24 runs 1,042–2,231) | 4,340–5,230 (4,196–7,154) | ~3,000–3,600 |
| Process start to TitleMenu loaded | **1,790–2,200** (1,649–3,117) | 5,690–6,700 (5,493–9,581) | ~4,300–5,000 |
| RefCapture patching inside Unity's start-up | none | 1,330–1,660 (1,275–2,631) | |

Warp to level loaded, with the longest single frame in that span:

| Level | Radical: total / longest frame | Unity: total / longest frame |
|---|---|---|
| NamelessChurch | **740** [489–929] / 505 [320–621] | 1,041 [962–1,115] / **228** [198–269] |
| BeastLevel | **576** [392–645] / 322 [202–326] | 805 [772–871] / **139** [124–229] |
| EyesTreeLevel | **436** [352–1,341] / 210 [179–447] | 730 [715–948] / **112** [106–284] |
| PlagueRootLevel | **877** [634–941] / 623 [432–720] | 950 [939–976] / **173** [170–180] |
| GhostLevel | **546** [443–709] / 309 [245–448] | 855 [823–918] / **134** [128–223] |

Radical finishes a level load 8–40% sooner. Unity spreads its load over several frames with async loading. Radical
loads a scene in one frame, so its worst single frame is 1.9–3.6 times Unity's (PlagueRootLevel: 623 ms against 173 ms).
That hitch is the one load figure where Unity is clearly better.

### Rendering at the same moment

One screenshot per scene and run: Radical's back buffer (`RADICAL_RENDER_SHOT`) and the real game's
(`ScreenCapture`), at the same frame offset after the same scene load. The side-by-side images are attached to the PR.
- **TitleMenu, BeastLevel:** the same picture.
- **EyesTreeLevel, PlagueRootLevel, GhostLevel:** the same arena, lighting and HUD, but a different moment of the
  fight. Fights don't replay frame for frame even between two runs of the real game (`reference-capture.md`, "Exact
  traces"), so each window is the same section of the fight, not the same attacks. The frame-time windows are 290 to
  2,900 frames long, which averages that out. The 291-frame BeastLevel window is the shortest and noisiest.
- **NamelessChurch and the levels:** the real game shows an "Objective updated / Check TAB" toast and a book-and-quill
  icon at the top right, which Radical's shots don't.
  - These are UI elements on unscaled time.
  - Uncapped, the real game's native unscaled clock falls 15–90 s behind game time by the shot (`capture.py`'s
    `drift`), so this comparison can't tell whether that's a timing artefact or a Radical difference.
  - A paced (`--pace 50`) capture would settle it. Not done here.

## Verdict

On this PC, Radical runs Rubinite's main-thread frame in about half the time of Unity's own player:
- mean 0.41–0.51x and p50 0.47–0.64x in all six scenes;
- p99 0.13–0.33x, with a much smaller spread.

Radical does this on one thread, including the D3D11 submission that Unity moves to its render thread.

It uses 26–50% less private memory, 20–54% less working set and 19–50% less GPU memory. It starts faster even after
subtracting the capture tool's patching, and finishes level loads 8–40% sooner.

Where Unity is better:
- **Load hitch.** Unity's longest frame during a level load is 1.9–3.6 times shorter (112–228 ms against 210–623 ms),
  because it loads asynchronously over several frames.
- **Off-main-thread work.** Radical's audio mixing and stream reads run on another thread in real-time use. This
  comparison doesn't count them, and it doesn't count Unity's render and job threads either.
- **Total CPU.** This is a main-thread comparison. Total CPU across threads was not measured.

## What's left

- A paced (`--pace 50`) capture of NamelessChurch and GhostLevel would settle whether the missing objective toast and
  book icon are a Radical difference.
- Total process CPU per frame on both sides, with Radical's audio on the real-time clock (`RADICAL_AUDIO_CLOCK=realtime`)
  so the audio threads count the same way on both.
- Radical's single-frame level load (the 200–600 ms hitch) is the clearest gap to Unity on this PC.
