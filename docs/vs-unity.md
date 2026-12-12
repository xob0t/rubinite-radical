# Radical against Unity's own PS Vita player (Rubinite, 2026-12-12)

The same console, the same day, the same fights: Rubinite on Radical (this port) and Rubinite on Unity 2018.2.19f1's own
PS Vita player (the `rubinite-vita` port, its prebuilt VPK). The question: is Radical faster and leaner than Unity on the
Vita? The numbers are reported as measured, including where Unity wins or the comparison isn't like for like.

**Status: partial.** The comparison was cut short on request. Every Rubinite scene below has **one Unity run** and two
Radical runs (one Unity run-2 had finished for three scenes; it isn't in the tables). T2D wasn't measured: its Vita
VPK doesn't build on current Radical main (below).

## Summary

| | Unity 2018.2 port | Radical |
|---|---|---|
| Fights (9 boss arenas), fps | **15.9–37.9** (median 26.8) | **52.6–59.9** (median 59.8) |
| Fights, dropped frames a minute | 1,326–2,646 | 1–440 (7 of 9 under 100) |
| Hub (`NamelessChurch`, walking) | 33.7 fps | 59.9 fps |
| Title screen | 59.7 fps | 59.8 fps |
| Boot to the title loaded | 77.4 s | 44.5 s |
| Scene load into a fight | 16.8–29.6 s | 11.1–43.9 s (faster in 8 of 10; `PlagueRootLevel` 15 s slower) |
| Installed size | 1,075 MiB app (511 MB VPK) | 16 MiB app (15.8 MB VPK) + 578 MiB staged data |

Radical runs every fight at or near the display's 60 Hz where Unity's port runs at 16–38 fps: about 2.2x the frame
rate (1.6x in `QueenLevel`, 3.6x in `PlagueRootLevel`), with p99 frame times of 17–35 ms against 53–160 ms. It boots
to the title in 58% of the time and loads 8 of 10 scenes faster. Unity's port wins one load (`PlagueRootLevel`), ties
the title screen and the hub's load, and its biggest fight-time weakness has a Radical counterpart: `WitchLevel`'s fire
phase drops Radical to 31–37 fps for its duration (below), a phase Unity's bot didn't reach in its window.

Memory can't be compared exactly (the two report different things, below). By each engine's own report Radical
keeps more free in every scene: 94–125 MiB of kernel user memory against 46–99 MiB of Unity's free LPDDR, with the same
`param.sfo` memory budget (`ATTRIBUTE2 = 12`, the extra 109 MB, in both).

## Method

- **Console.** One PS Vita (the second console), under its own lock, one process per run, nothing else on it. Both
  engines set the clocks to 444/222 MHz (CPU/GPU).
- **Builds.**
  - Unity: `rubinite-vita`'s `builds/rub-2018.2.19f1-vita.vpk` (code `09874cf`, data `a9aaf3b`, 2026-11-22), repacked
    under a test title ID (only `param.sfo` changed: `TITLE_ID`, `CONTENT_ID`, the titles) so it couldn't replace
    `RUBI00001` or its saves. Game data from Steam build 26734516 (Unity 6000.3.23f1, exported to 2018.2).
  - Radical: `radical` `905b26b` (code as of `a0680ec`, #555) + this repo `22af3c9`, ARMv7 dn2cpp VPK
    (`--dn2cpp-trim-reflection --vita-test-controls --precompile-shaders`, 1,116 GXPs, 0 compiled at run time in every
    run), staged data `745a92f2` (561.3 MiB, texture pack included). Steam build 27284952.
- **Load.** Each port's own fight bot, warped to the fight, god mode with a boss HP floor, 120 s of fight per run.
  - Unity: its runner's protocol (`-rub-autoplay -rub-god -rub-autoplay-seed 1 -rub-heartbeat 5 -rub-phases`,
    `-rub-scenes <scene> 120 420`: a new game from the title, 120 s of fight frames, `RUB_FRAMES scene`). The hub:
    `-rub-autoplay walk`. Game speed (game seconds per real second) 0.987–1.000 in every run.
  - Radical: `RubFightBench` (adapted from the same `Autoplay.cs`) with one 120 s segment
    (`RADICAL_GAME_BENCH_AB=none:120:1`), warped from `GameStartup`; the four arenas whose fight starts at a trigger use
    the bench's walk-in pad scripts (`tools/reference-capture/routes/bench/`), stretched x1.2 because they were written
    for `RADICAL_FIXED_DT=50`. The window is the `RUB_PERF_SEG` segment.
  - **Real time on both sides.** No `RADICAL_FIXED_DT` (benches #1–#6 used `=50`), so both engines run the game at
    wall-clock speed, as a player gets it.
  - **Sound on both sides.** Unity's earlier tables were muted (`-rub-mute`); these runs aren't, because Radical's
    play their sound.
  - Title screen: no input, 60 s (Radical frames 900–4499; Unity the 5 s heartbeats from 10 s to 70 s after the
    title is ready).
- **The bots differ.** Radical's bench deals more damage in 120 s (e.g. Witch 656 → 434/467 HP against Unity's
    656 → 500; Ghost 360 → 230/261 against 334; Master 500 → 297/290 against 419), so Radical's windows reach later
    boss phases. Where that matters it's said below.
- **Measures.** Each engine's own frame interval: Unity's `FrameStats` (the `RUB_FRAMES` line), Radical's
  `frames.tsv` `frame_ms` (screenshot frames and the three after left out).
  - fps = frames / seconds of the window.
  - Dropped frames a minute: vblanks that repeated a picture. Radical counts them at the display (`disp_missed`).
    Unity's player can't, so its column is `60 * (60 - fps)`; the same estimate for Radical is given beside its
    display count and agrees within 5.
  - Unity logs no p90 and no slowest-1% mean, so the tables give p50/p95/p99 for both.
- **Screenshots.** Each port's own mechanism: Unity's `-rub-shot` (15 s after its fight window ended), Radical's
  `RADICAL_RENDER_SHOT` (inside the window, frames left out). No system screenshots.

## Per scene

One Unity run (u1); Radical's two runs (r1 / r2).

| Scene | Unity fps | Radical fps (r1 / r2) | Unity dropped/min (from fps) | Radical dropped/min (display; from fps) | Unity p50 / p95 / p99 ms | Radical p50 / p95 / p99 ms | Unity longest ms | Radical longest ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BeastLevel` | **26.8** | **59.8** (59.8 / 59.8) | 1,992 | 6; 11 | 34.9 / 48.6 / 84.4 | 16.7 / 17.1 / 20.4 | 981 | 78 |
| `GuardianLevel` | **29.1** | **59.8** (59.8 / 59.8) | 1,854 | 7; 12 | 31.2 / 46.4 / 110 | 16.7 / 19.5 / 21.9 | 788 | 83 |
| `GhostLevel` | **27.2** | **58.5** (59.4 / 57.6) | 1,968 | 84; 90 | 33.5 / 46.6 / 160 | 16.7 / 20.8 / 25.6 | 695 | 229 |
| `EyesTreeLevel` | **21.2** | **58.6** (58.9 / 58.2) | 2,328 | 82; 86 | 43.8 / 58.7 / 120 | 16.7 / 20.4 / 28.5 | 1,769 | 78 |
| `MasterLevel` | **28.0** | **59.8** (59.8 / 59.8) | 1,920 | 6; 11 | 32.6 / 50.3 / 80.8 | 16.7 / 17.0 / 19.9 | 588 | 82 |
| `NestlingLevel` | **24.0** | **56.9** (59.8 / 53.9) | 2,160 | 184; 189 | 37.7 / 60.9 / 120 | 16.7 / 17.8 / 60.0 | 638 | 250 |
| `PlagueRootLevel` | **15.9** | **57.5** (57.1 / 58.0) | 2,646 | 142; 147 | 58.0 / 110 / 160 | 16.7 / 20.7 / 34.6 | 517 | 86 |
| `QueenLevel` | **37.9** | **59.9** (59.9 / 59.9) | 1,326 | 1; 6 | 25.2 / 33.6 / 53.0 | 16.7 / 16.8 / 17.0 | 619 | 74 |
| `WitchLevel` | **20.3** | **52.6** (51.3 / 53.9) | 2,382 | 440; 443 | 46.4 / 65.0 / 87.9 | 16.7 / 17.7 / 100 | 741 | 685 |
| `NamelessChurch` (hub) | **33.7** | **59.9** (59.9 / 59.9) | 1,578 | 1; 6 | 27.9 / 33.8 / 110 | 16.7 / 16.8 / 16.9 | 884 | 75 |
| `TitleMenu` | **59.7** | **59.8** (59.8 / 59.8) | 19 | 7; 11 | 16.7 / 17.8 / 21.2 | 16.7 / 17.2 / 17.4 | 118 | 18 |

- **Spread.** Radical's two runs agree within 0.1 fps in 7 of 11 scenes. They differ in `NestlingLevel` (59.8 /
  53.9), `GhostLevel` (59.4 / 57.6), `WitchLevel` (51.3 / 53.9) and `PlagueRootLevel` (57.1 / 58.0): real-time runs
  don't replay the same fight, and these four have phases whose cost depends on where the fight is. Unity's own
  November table (muted, same build) is within 1 fps of today's run in every fight it had (Beast 27.4, Ghost 24.1 →
  27.2, EyesTree 20.1 → 21.2, Master 28.8, Nestling 23.4 → 24.0, PlagueRoot 15.6, Witch 20.0, hub 33.1).
- **`WitchLevel` isn't like for like.** Radical's windows reach the Witch's fire phase (under 75% HP), Unity's didn't
  (500 HP at the end). Before the phase Radical runs at 59.7 / 59.8 fps (76 s / 94 s of the windows); from its start
  31–37 fps, with stretches of 8–12 fps where every frame waits 60–110 ms for the GPU. Unity's 20.3 fps is the fight
  before that phase.
- **The title screen is a tie.** Both hold 60 fps. Unity's longest frame is 118 ms, Radical's 18 ms.

### Loads

| Scene | Unity, title → fight (s) | Radical, `GameStartup` → fight (s, r1 / r2) |
|---|---:|---:|
| `BeastLevel` | 19.6 | 11.2 (11.2 / 11.2) |
| `GuardianLevel` | 19.3 | 12.4 (12.5 / 12.3) |
| `GhostLevel` | 20.0 | 11.4 (11.4 / 11.4) |
| `EyesTreeLevel` | 19.4 | 12.8 (12.8 / 12.8) |
| `MasterLevel` | 24.5 | 16.1 (16.1 / 16.1) |
| `NestlingLevel` | 16.8 | 12.2 (12.3 / 12.2) |
| `PlagueRootLevel` | **28.8** | **43.9** (44.2 / 43.7) |
| `QueenLevel` | 19.6 | 11.1 (11.3 / 11.0) |
| `WitchLevel` | 25.5 | 16.4 (16.4 / 16.4) |
| `NamelessChurch` | 29.6 | 31.0 (31.1 / 30.9) |

- Both from the load request to the scene loaded (Unity `RUB_SCENES load` → `RUB_DIAG scene loaded`; Radical
  `RUB_BENCH_FIGHT warping` → the scene switch), through `SceneTransition`. Unity leaves from the title, Radical from
  `GameStartup` (the bench warps at frame 10), so the scene unloaded on the way differs.
- **Boot to the title loaded:** Unity 77.4 s (76.9–78.5, 11 runs, `realtimeSinceStartup` at `RUB_DIAG scene loaded
  TitleMenu`), Radical 44.5 s (44.8 / 44.2: frame 0 at 19.9 s, then the intro and the title load). Both play the
  game's logo intro first.

### Memory

The two engines report different things, so read this per engine, not as a difference:
- Unity: `UnityEngine.PSVita.Diagnostics` free LPDDR and CDRAM (Unity's own view of the memory it can still use), the
  lowest heartbeat in the scene, and its managed heap.
- Radical: the kernel's free user memory and CDRAM (`sceKernelGetFreeMemorySize`), lowest over the run, and the C and
  GC heaps' peaks.

| Scene | Unity free LPDDR, lowest (MiB) | Unity free CDRAM, lowest | Unity managed heap, peak | Radical kernel free user, lowest (MiB) | Radical kernel free CDRAM, lowest | Radical C / GC heap peak |
|---|---:|---:|---:|---:|---:|---:|
| `BeastLevel` | 76 | 26.1 | 54.9 | 110 | 26 | 67.2 / 48.4 |
| `GuardianLevel` | 75 | 29.8 | 52.5 | 113 | 26 | 72.5 / 48.0 |
| `GhostLevel` | 63 | 14.5 | 45.3 | 109 | 26 | 85.4 / 48.4 |
| `EyesTreeLevel` | 79 | 34.2 | 47.6 | 115 | 26 | 68.6 / 48.0 |
| `MasterLevel` | 61 | 0.4 | 55.1 | 112 | 10 | 69.0 / 48.1 |
| `NestlingLevel` | 79 | 32.7 | 47.0 | 114 | 26 | 66.4 / 47.5 |
| `PlagueRootLevel` | 46 | 39.4 | 58.2 | 117 | 42 | 93.2 / 48.0 |
| `QueenLevel` | 71 | 20.7 | 58.1 | 114 | 26 | 58.7 / 47.5 |
| `WitchLevel` | 49 | 1.1 | 52.3 | 94 | 10 | 74.1 / 48.0 |
| `NamelessChurch` | 75 | 19.3 | 48.8 | 109 | 42 | 63.9 / 56.0 |
| `TitleMenu` | 99 | 22.0 | 38.9 | 125 | 42 | 51.5 / 39.5 |

- Unity's port runs `MasterLevel` and `WitchLevel` with 0.4 and 1.1 MiB of CDRAM left; Radical keeps 10 MiB in both.
- Install: Unity 511 MB VPK, 1,075 MiB installed, everything in the app. Radical 15.8 MB VPK, 16 MiB installed, plus
  the data staged from the player's own copy of the game (561.3 MiB with the texture pack) and the schema (0.5 MiB).

## Fidelity

Both ports cut things for the Vita; they cut different things, so a frame isn't the same work on both.

**Unity port (this build's PS Vita defaults, `rubinite-vita` docs/performance.md, "What the build changes"):**
PPv2 post-processing off (no Bloom, grading tint or vignette), every camera without HDR, BlendModes' light modes
without the grab pass (Overlay drawn as the Switch's doubled multiply), the light mask camera every 2nd frame, the
masks at half the screen, sprite culling by Unity, idle UniTask runners skipped, `Fire` shaders on baked noise, the
caustic overlay off, textures at most 1024 px and DXT-compressed, inactive scene subtrees cut at build time, English
fonts only. Its later `low`/`bare` presets are off in this build.

**Radical port (this repo's docs/vita.md):** Graphic quality forced to Low (masks at a quarter: 240x136), the
Switch cuts (light mask every 2nd frame, half-rate cosmetic Animators, idle sleep, PlagueRoot mask throttle and
caustic off), static grass, the Low preset's `glow,ambient,light-nestling,distort,slice-water` parts, half-precision
Cg, the slim texture pack, 1920x1080 render textures capped to the screen and half-float targets stored as RGBA8. It
keeps PPv2's Uber pass (the vignette is in the logs) and the BlendModes' own Overlay programs.

**Seen in the screenshots** (three scenes have both; the sheets are on the PR):
- Unity's `GhostLevel` draws opaque black rectangles over the arena and Unity's `GuardianLevel` a column of square
  particles: the export's particle and distortion materials, which `rubinite-vita` docs/status.md lists ("Visual
  glitches"). Radical draws both cleanly.
- Radical's `BeastLevel` shot is in the bot's aiming (the red Focus spotlight); Unity's isn't. That's the bot's state,
  not a rendering difference.
- Radical's other eight scenes all draw the arena in play (no Unity counterpart; the Unity second runs were stopped).

## Findings for Radical

1. **`WitchLevel`'s fire phase is GPU-bound.** From the Witch's fire attack (`Shader Graphs/Fire_BakedNoise`;
   `FireNoise_Baked` first uploaded at r1 f4852, r2 f5963) the main thread waits 60–110 ms a frame on the GPU, 8–12
   fps for stretches, 31–37 fps over the phase (44 s / 24 s of the windows). Benches #1–#6's 15 s windows never
   reached it. Fix: look at what the phase draws (`RADICAL_GPU_PROFILE` over that window); likely a full-screen
   fire/noise layer to cheapen or draw at lower resolution, as the Unity port's baked-noise and Nestling cuts did.
2. **`PlagueRootLevel` loads in 44 s against Unity's 29 s.** The Unity port strips inactive subtrees nothing can
   activate at build time (`scene_rules.py`, PlagueRoot 116,000 → 40,000 objects); Radical loads the whole scene.
   Fix: the same build-time cut in this port's pack (or skipping their instantiation at load), checked on the gate.
3. **`NestlingLevel` varies run to run** (59.8 / 53.9 fps, p99 20 / 60 ms). Worth one profiled run of the slow case.
4. **T2D's Vita VPK doesn't build on current Radical main.** dn2cpp stops in the `il2cpp` stage:
   `castclass requires the runtime identity of 'System.OrdinalCaseSensitiveComparer' (assembly 'mscorlib')`, from a
   clean work folder, `t2d-radical` main. The last T2D Vita build is from 2026-12-08.

## Repeat it

The drivers were local (untracked) helpers; what they did:
- Unity: install the repacked VPK through vitacompanion; per run, write the probe's flags to `ux0:data/rub/args.txt`,
  `launch <title>`, keep the display on, read `ux0:data/rub/log.txt` until `RUB_SCENES done`, fetch the log, quit
  all and confirm, clear the flags.
- Radical: `tools/vita-console/run.py game --vpk <vpk> --seconds 900 --clear-saves --env
  RADICAL_GAME_BENCH_SCENE=<scene> --env RADICAL_GAME_BENCH_AB=none:120:1 --env RADICAL_GAME_BENCH_WARMUP=3 --env
  RADICAL_GAME_BENCH_QUIT=1 [--input <walk-in x1.2>]`; the title with `--frames 4500 --window 900-4499`.
