# Radical vs Unity on the PC: Rubinite, 2026-12-12

This compares the shipped Rubinite (Steam, Windows, Unity 6000.3.23f1, Mono) with Radical running the same game data
on Radical's own PC build. Both run on the same PC, over the same section of each scene, and both process their audio
for real without opening a device. The Vita comparison is in the sibling `docs/vs-unity.md`.

In short, measured the same way on both sides:
- **Frame time.** Radical's wall frame interval is shorter than Unity's in every scene on mean, p50 and p90: 0.60–0.97x
  on the mean. The exception is GhostLevel, where Radical's p90 is 9% higher and the two are about level (0.97x on
  the mean).
  - This counts Radical's whole audio mix and stream opening on its main thread, work that normal play does on
    Radical's audio threads (see Method).
  - Its p99 is worse than Unity's in EyesTreeLevel and GhostLevel, because of those stream opens.
  - With Radical's audio on its own thread, as in normal play, Radical's frame is 0.39–0.48x of Unity's on the mean.
- **Total CPU, all threads.** Radical uses 0.31–0.42x the CPU time per frame of Unity, whose render and job threads
  count too.
- **Memory.** Radical uses 26–50% less private memory, 20–55% less working set and 17–50% less GPU memory.
- **Loads.** Radical starts 2.5–3.5x faster (2.5x against Unity less the capture tool's patching) and finishes level loads 10–43% sooner. But it loads a scene in one
  frame of 230–640 ms, where Unity spreads the load and its longest frame is 110–210 ms. That hitch is the clearest
  thing Unity does better here, and it is worth fixing.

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
  back buffer. The PC was shared with other agents' work while these runs ran, so the tables give medians of four
  runs per side.

## Method

**Sampling.** Four runs per scene and side, interleaved: a Radical run, then the real game on the same route, then the
next rep. Each table cell is the median of the four runs, with the run-to-run range where it matters.

**Routes.** The port's `RADICAL_FIXED_DT=50` routes, with the level warp through `ApplicationCore.LoadLevel` at frame
900:

| Scene | Route (`tools/reference-capture/routes/`) | Radical frames | Measured window (Radical frames) | Shot |
|---|---|---:|---|---:|
| TitleMenu | none (no input) | 2400 | 784–2300 (TitleMenu load +100 to +1616) | 2350 |
| NamelessChurch (walk) | `survey/play.txt` + `survey/calls-NamelessChurch.txt` | 4000 | 2450–3850: walking, attacks, dashes | 3900 |
| BeastLevel | `beast-win.txt` + calls | 3300 | 2470–2760: the fight up to the boss's death | 2790 |
| EyesTreeLevel | `eyes-tree-win.txt` + calls | 3100 | 1800–2950: the fight through its phases | 3000 |
| PlagueRootLevel | `plague-root-win.txt` + calls | 5700 | 3000–5500: the worm stages | 5550 |
| GhostLevel | `ghost-win.txt` + calls | 7400 | 4300–7200: the Knight stage and the second stage | 7250 |

- **Calls files:** RubTrace's log interval was raised from 3 or 30 frames to 1000. The hooks (`God`, `BossHp`,
  `NearBoss`) still run. The real game's capture skips `Install` and applies the hooks itself, so this keeps Radical's
  trace logging out of its frame times.
- **Screenshots:** each run's one shot is taken after its measured window, so neither side's window includes one.

**The real game.** `capture.py --pace 0 --idle --landmarks= --wav --radical-log <that rep's radical.log> --route ...
--calls ... --shots <frame> --perf 100 --quit-after <scene>#1+<Radical's last frame>`:
- It runs on its own hidden desktop with Steam not started, from a fresh sandboxed save.
- `--wav` sets FMOD's output to `WAVWRITER`: FMOD mixes for real, on its own thread and in real time, into a file. No
  audio device is opened, nothing is heard, and the mix is not muted. `capture.py` confirmed the output in all 24
  runs, and the WAV files were deleted after each run.
  - Unity's built-in audio (`AudioListener`) stays paused. Rubinite's sound goes through FMOD.
- `--pace 0` uncaps the frame rate. `Time.captureFramerate = 50` still advances game time 1/50 s a frame, as
  `RADICAL_FIXED_DT=50` does.
- Keys and warps are anchored on scene loads, so a window maps to the same offset after the same scene load on both
  sides.
- Before the runs, the player's real save folder (`LocalLow/Cup Dog Games/Rubinite`) and its registry key were backed
  up. Afterwards both were checked: every file hash and the exported key are identical.

**Radical.** `RADICAL_WINDOW=hidden RADICAL_AUDIO=wav:<run folder>/audio.wav RADICAL_FIXED_DT=50
RADICAL_SYSTEM_LANGUAGE=English`, the port's staged FMOD events, SpriteSkin and video tables, `--frames N`, idle
priority, and a fresh `--work` folder every run. The WAV files were deleted after each run. `RADICAL_STATE_HASH`,
`RUBINITE_TRACE_EXACT` and profiling were off.
- Radical's mixer runs on the frames with a WAV output (`runtime/audio/audio.h`). Every frame mixes 1/50 s of
  audio, and opens streams and reads clips, on the main thread.
- That makes Radical's frame heavier than in normal play, where the mixer and the streamer have their own threads.
- Its slowest 1% of frames are these stream opens: in GhostLevel and EyesTreeLevel they average 15–17 ms, of which
  9–12 ms is `au_open_ms`.
- **Normal play, in the "audio on its thread" column:** two more runs per scene with
  `RADICAL_AUDIO=null RADICAL_AUDIO_CLOCK=realtime`. The mixer runs on its own thread on the wall clock and mixes and
  discards. That is the same arrangement as Unity's FMOD `WAVWRITER` here.

**What each frame-time number includes.**
- **Unity, `dt_ms`** (`frametimes.tsv`): the wall time between consecutive frame ends on the main thread, uncapped.
  - Unity's render thread and job workers run alongside, so `dt_ms` is about the longer of the main thread and the
    render thread or GPU.
  - RefCapture's per-frame hooks (input postfixes, the frame-locked unscaled-time rewrites, `frametimes.tsv` itself)
    are inside it, a small overhead on Unity's side.
- **Radical, `frame_ms`** (`frames.tsv`): the wall time between consecutive frame ends, uncapped: the same measure as
  Unity's `dt_ms`. Radical does everything on one main thread: scripts, physics, animation, D3D11 submission and
  `Present`, plus the frame-driven audio above. Screenshot time is left out on both sides.
- **Radical, `work_ms`:** the same frame's work less the excluded tooling. It leaves out only the screenshots and, in
  `RADICAL_AUDIO=null` runs on the frame clock, that audio work. In these WAV runs it differs from `frame_ms` by
  0.01–0.02 ms, so it is a secondary column. An earlier version of this page compared `work_ms` from
  `RADICAL_AUDIO=null` runs, which left the audio out; this page replaces it.
- **All threads:** the process's user plus kernel CPU time (psutil, sampled every 0.1 s) over the window's wall-clock
  span, divided by the window's frames. This counts Unity's render and job threads, FMOD's threads and Radical's
  worker threads.
  - The audio work is not equal. Radical's WAV mixer mixes 1/50 s of audio per frame. Unity's real-time FMOD mixes
    only the wall time that passed: about 1/400 s per frame at the uncapped rate.
  - That favours Unity in this column, so Unity's per-frame audio CPU is understated.

**Muting and null audio.**
- **Unity muted vs unmuted:** an earlier set of four runs per scene had the real game muted (FMOD `NOSOUND`, master
  bus muted). Its main-thread `dt_ms` mean and private bytes were within run-to-run noise of these unmuted runs (for
  example GhostLevel 1.98 against 2.16 ms, 2039 against 2044 MiB). Muting skipped no work that shows up in those
  figures; all-thread CPU wasn't sampled in that set.
- **Radical null vs WAV:** Radical's memory with `RADICAL_AUDIO=null` was the same as with WAV, within run-to-run
  noise. Null loads the same banks and clips.

**Memory.** A sampler polled the game's own PID every 0.1 s (psutil): private bytes and working set, and the OS's
peak working set and peak private bytes. In another thread it read the per-process GPU counters
(`\GPU Process Memory(*)\Dedicated Usage`, about one reading per second).
- *Window* figures are the median of the samples inside the measured window.
- *Peak* figures are over the whole run. For GPU memory the peak is the steadier number: typeperf's sparse readings
  sometimes caught Radical before its textures were up.
- Unity's own Profiler totals (allocated, Mono heap) come from the `perf` line at the shot.

**Load times.**
- **Start-up:** process start to the end of the first frame. Radical logs it
  (`start-up: frame 0 ended N ms after the process started`). For Unity it is `t_ms` of `frametimes.tsv`'s first row.
  - The Unity figure includes RefCapture's Harmony patching: the boot patches and the frame-0 unscaled-time lock.
    `refcap.log`'s timestamps measure 1.3–2.0 s of patching, given separately below and subtracted in "Unity, less
    RefCapture".
  - Doorstop and Harmony's own assembly loading is not subtracted, so the corrected Unity figure is still an upper
    bound.
- **To title:** process start to the end of the frame after TitleMenu's load.
  - Uncapped, both engines run `GameStartup`'s game-time waits as fast as they can. Unity also waits on its async
    loads: it reaches TitleMenu at frame ~1965, Radical at frame ~684.
  - The figure is therefore loading time, not the logo time a player sees at 60 fps.
- **Warp to level:** the wall time from the warp frame (900) to the end of the frame after the level's load. That
  covers SceneTransition's fade (game time, so fast when uncapped) and the load. "Longest frame" is the worst single
  frame in that span, the hitch a player sees.

## Results

### Frame time: wall frame interval, the same measure on both sides (ms, median of 4 runs)

| Scene | Radical `frame_ms` mean / p50 / p90 / p99 | Unity `dt_ms` mean / p50 / p90 / p99 | Radical / Unity: mean, p50, p90, p99 | Radical, audio on its thread: mean / p50 / p99 (2 runs) |
|---|---|---|---|---|
| TitleMenu | 0.54 / 0.45 / 0.61 / 1.61 | 0.90 / 0.77 / 1.61 / 2.74 | 0.60x, 0.58x, 0.38x, 0.59x | 0.43 / 0.40 / 0.62 |
| NamelessChurch (walk) | 1.45 / 1.14 / 2.39 / 6.08 | 1.88 / 1.41 / 3.27 / 9.00 | 0.77x, 0.81x, 0.73x, 0.68x | 0.84 / 0.83 / 1.26 |
| BeastLevel fight | 1.82 / 1.54 / 2.75 / 5.62 | 2.39 / 1.93 / 3.93 / 6.64 | 0.76x, 0.80x, 0.70x, 0.85x | 1.10 / 1.05 / 2.08 |
| EyesTreeLevel fight | 2.12 / 1.61 / 3.48 / 8.54 | 2.86 / 2.18 / 5.08 / 6.72 | 0.74x, 0.74x, 0.69x, **1.27x** | 1.22 / 1.19 / 2.01 |
| PlagueRootLevel fight | 1.95 / 1.50 / 3.04 / 5.38 | 2.35 / 1.92 / 4.70 / 7.74 | 0.83x, 0.78x, 0.65x, 0.70x | 1.12 / 1.09 / 1.91 |
| GhostLevel fight | 2.09 / 1.62 / 3.60 / 10.43 | 2.16 / 1.69 / 3.30 / 7.45 | 0.97x, 0.96x, **1.09x**, **1.40x** | 0.84 / 0.76 / 1.76 |

Run-to-run p50 range over the four runs (Radical; Unity):
- TitleMenu 0.42–0.52; 0.71–0.80
- NamelessChurch 1.04–1.29; 1.32–1.82
- BeastLevel 1.14–1.60; 1.82–2.98
- EyesTreeLevel 1.40–1.80; 1.98–5.08
- PlagueRootLevel 1.31–2.16; 1.89–2.21
- GhostLevel 1.49–1.78; 1.60–1.78

The high Unity ends are single runs disturbed by other work on the PC.

In the WAV runs, Radical's `work_ms` is within 0.02 ms of `frame_ms` at mean, p50 and p99. With the audio on its own
thread it is within 0.02 ms too. Against Unity's main thread, the audio-on-its-thread column is 0.39–0.48x on the
mean, 0.45–0.59x on p50 and 0.14–0.31x on p99.

### Total CPU, all threads (ms of CPU per frame, median of 4 runs)

| Scene | Radical | Unity | Radical / Unity |
|---|---:|---:|---:|
| TitleMenu | 0.86 | 2.47 | 0.35x |
| NamelessChurch | 1.71 | 4.97 | 0.34x |
| BeastLevel | 2.18 | 5.91 | 0.37x |
| EyesTreeLevel | 2.45 | 7.50 | 0.33x |
| PlagueRootLevel | 2.21 | 7.17 | 0.31x |
| GhostLevel | 2.42 | 5.76 | 0.42x |

Unity spends 2.5–3.1 cores' worth of CPU time per frame interval, Radical 1.1–1.6. Radical's figure includes its full
per-frame audio mix; Unity's includes much less audio per frame (see Method), so the gap is if anything understated.

### Memory (MiB, median of 4 runs)

| Scene | Private, in window: Radical / Unity | Working set, in window | Peak private | Peak working set | GPU dedicated, peak | Unity Profiler: allocated / Mono heap |
|---|---|---|---|---|---|---|
| TitleMenu | **711** / 1340 (−47%) | **458** / 714 (−36%) | 737 / 1435 | 485 / 749 | **310** / 568 (−45%) | 207 / 89 |
| NamelessChurch | **857** / 1697 (−50%) | **542** / 860 (−37%) | 867 / 1799 | 571 / 892 | **394** / 783 (−50%) | 256 / 106 |
| BeastLevel | **1333** / 1804 (−26%) | **811** / 1013 (−20%) | 1375 / 1975 | 837 / 1059 | **547** / 698 (−22%) | 432 / 102 |
| EyesTreeLevel | **977** / 1598 (−39%) | **536** / 874 (−39%) | 1059 / 1671 | 574 / 904 | **448** / 588 (−24%) | 230 / 94 |
| PlagueRootLevel | **1062** / 1584 (−33%) | **571** / 895 (−36%) | 1099 / 1689 | 573 / 923 | **483** / 583 (−17%) | 320 / 106 |
| GhostLevel | **1151** / 2044 (−44%) | **438** / 969 (−55%) | 1317 / 2227 | 732 / 1112 | **675** / 965 (−30%) | 294 / 102 |

BeastLevel is the closest scene. Its particle shape sheets are readable textures, and Radical keeps their CPU copies
(the 37 MiB of `Texture2D` CPU memory noted in `perf-memory-vs-unity.md`).

### Load times (ms, median of 4 runs per scene; ranges over all 24 runs)

| | Radical | Unity (as measured) | Unity, less RefCapture's patching |
|---|---|---|---|
| Start-up: process start to the first frame | **1,100–1,340** (1,024–2,144) | 4,310–4,510 (4,174–5,886) | ~2,900–3,100 |
| Process start to TitleMenu loaded | **1,760–2,090** (1,647–3,217) | 5,680–5,950 (5,496–10,661) | ~4,300–4,600 |
| RefCapture patching inside Unity's start-up | none | 1,370–1,430 (1,313–2,030) | |

Warp to level loaded, with the longest single frame in that span:

| Level | Radical: total / longest frame | Unity: total / longest frame | Radical's longest frame / Unity's |
|---|---|---|---:|
| NamelessChurch | **591** [499–695] / 384 [319–460] | 1,008 [969–1,088] / **212** [200–244] | 1.8x |
| BeastLevel | **451** [388–709] / 227 [198–391] | 789 [767–842] / **141** [137–192] | 1.6x |
| EyesTreeLevel | **472** [357–515] / 232 [180–249] | 721 [701–866] / **110** [107–160] | 2.1x |
| PlagueRootLevel | **892** [624–1,504] / 635 [435–1,036] | 996 [936–1,174] / **185** [177–249] | 3.4x |
| GhostLevel | **552** [427–740] / 316 [250–396] | 830 [827–846] / **134** [128–135] | 2.4x |

- **Total load time:** Radical finishes a level load 10–43% sooner.
- **Longest frame:** Unity loads a scene asynchronously over several frames, while Radical loads it in one frame,
  so Radical's worst frame is 1.6–3.4 times Unity's (PlagueRootLevel: 635 ms against 185 ms). A player sees that as
  a hitch.
- **The fix:** spread scene loading over frames.

### Rendering at the same moment

One screenshot per scene and run: Radical's back buffer (`RADICAL_RENDER_SHOT`) and the real game's
(`ScreenCapture`), at the same frame offset after the same scene load. The side-by-side images are attached to the PR.
- **TitleMenu, BeastLevel:** TitleMenu is the same picture. BeastLevel's is the death flash in both.
- **EyesTreeLevel, PlagueRootLevel, GhostLevel:** the same arena, lighting and HUD, but a different moment of the
  fight. Fights don't replay frame for frame even between two runs of the real game (`reference-capture.md`, "Exact
  traces"), so each window is the same section of the fight, not the same attacks. The windows are 290 to 2,900
  frames long, which averages that out. The 291-frame BeastLevel window is the shortest and noisiest.
- **NamelessChurch and the levels:** the real game shows an "Objective updated / Check TAB" toast and a book-and-quill
  icon at the top right, which Radical's shots don't.
  - These are UI elements on unscaled time.
  - Uncapped, the real game's native unscaled clock falls 15–90 s behind game time by the shot (`capture.py`'s
    `drift`), so this comparison can't tell whether that's a timing artefact or a Radical difference.

## Verdict

**CPU.** Measured the same way on both sides, as the wall frame interval with all audio processed for real, Radical's
frame is shorter than Unity's on mean, p50 and p90 in five of six scenes: 0.60–0.83x on the mean. GhostLevel is about
level (0.97x mean, 1.09x p90). That holds even though Radical does its whole audio mix and its stream opens on the
main thread in these runs, where Unity's FMOD mixes on its own thread.

Those stream opens make Radical's p99 worse than Unity's in EyesTreeLevel and GhostLevel. With Radical's audio on its
own thread, as in normal play, its frame is 0.39–0.48x of Unity's on the mean and well under it at p99. Counting every
thread, Radical uses about a third of Unity's CPU time per frame (0.31–0.42x).

**Memory.** Radical uses 26–50% less private memory, 20–55% less working set and 17–50% less GPU memory than Unity's
player.

**Loads.** Radical starts 2.5–3.5x faster and finishes level loads 10–43% sooner. Its one-frame scene load, a 230–640 ms
hitch against Unity's 110–210 ms, is where Unity is clearly better.

## What's left

- **Load hitch:** load scenes over several frames, as Unity does: the 230–640 ms single-frame hitch above.
- **Stream opens:** in frame-driven audio runs (WAV, deterministic), Radical opens streams on the main thread. That
  is the p99 spike in the WAV runs. It is a test-mode cost, not normal play, but it slows any gate that runs with a
  WAV output.
- **Objective toast and book icon:** a paced (`--pace 50`) capture of NamelessChurch and a level would settle whether
  their absence in Radical's shots is a Radical difference.
