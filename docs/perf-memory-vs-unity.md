# Rubinite on Radical vs Unity's player: performance and memory

The goal: Radical runs Rubinite faster than Unity's own player and in less memory, scene for scene. Each section has
its own owner. This file starts with the CPU section; the memory, GPU/render and load-time sections go beside it.

## CPU frame time

Status: started, handed over (2026-12-06). The tooling is in place and the first scene (TitleMenu) is measured.
The rest of the plan is under "Next steps".

### How to measure

Both sides run the same route at a fixed game step and without a frame cap. Each frame then does the same game work,
and its wall time is what that work costs.

- **Real game:** `tools/reference-capture/capture.py ... --pace 0 --idle --landmarks ""`. `--pace 0` sets
  `Application.targetFrameRate = -1` (vsync is already off and the window is on the hidden desktop, muted, with a sandboxed
  save; the player data is restored afterwards). `Time.captureFramerate` stays at `--fps` (50), so game time advances
  1/50 s a frame, as Radical's does at `RADICAL_FIXED_DT=50`. Every run now writes `runs/<ts>/frametimes.tsv`, one row a frame:
  - `frame`;
  - `t_ms`: wall clock since the process started;
  - `dt_ms`: the time since the previous frame's end;
  - `cpu_main_ms`, `cpu_render_ms`, `gpu_ms`: Unity's `FrameTimingManager`.

  `--idle` runs the game at idle priority, as Radical's runs are.
- **Radical:** `RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=50 nice -n 19 radical.exe ... --frames N`. The
  hidden window presents without waiting (radical#185), and nothing sleeps at a fixed step. `frames.tsv`'s `work_ms` is
  then the whole frame, so it compares with the real game's `dt_ms`. Summarize a window with
  `python -I tools/frames.py <run>/run/frames.tsv <first>-<last>` (in a Radical checkout).
- **Same moments:** the routes are anchored on scene loads, so the windows are "N frames after scene X loaded", not
  absolute frames. The real game's boot doesn't take a fixed number of frames when uncapped (below).

What the numbers are:
- **Real game:**
  - Unity's `FrameTimingManager` returns nothing in this player: Frame Timing Stats is off in its Player Settings, so
    all three columns read 0. The real game's figure is therefore `dt_ms`.
  - `dt_ms` is the frame interval. Unity's main thread overlaps its render thread, so `dt_ms` is about the longer of
    the main thread and the render thread or GPU.
- **Radical:**
  - Radical does everything on the main thread, D3D11 submission included, and `work_ms` includes a `Present` that
    can block on the GPU.
  - To split CPU from GPU on Radical's side, use `RADICAL_PROFILE=1`. It writes `profile.tsv` and breakdowns of slow
    frames. Take the frame times with profiling off.

Pitfalls found so far:
- **Boot takes a variable number of frames when uncapped.** GameStartup's move to TitleMenu waits on wall-clock
  async loading. Uncapped, the real game reached TitleMenu at frame 1752 (at frame 683 when paced at 50). A run that
  only loads TitleMenu needs `--max-frames` well past that: 1500 ended before TitleMenu.
- **The machine is shared.** Other sessions' builds and runs share the CPU. Run both sides close together in time,
  repeat each a few times, and look at p50 before p99.

### Results

| Scene, window | Real game `dt_ms` mean / p50 / p99 | Radical `work_ms` mean / p50 / p99 | Note |
|---|---|---|---|
| TitleMenu, load +70 to +800 (730 frames) | 1.06 / 0.94 / 2.84 | 2.92 / 1.45 / 32.2 | Radical slower: p50 +0.5 ms, plus spikes |

Setup: Radical main ada35ac, the port's dn2cpp build at 78fc222+, 1920x1080, idle priority for both. The real-game run
was `capture.py --route <a route that only ends at 1500> --scene-frames TitleMenu=683 --landmarks "" --pace 0
--max-frames 20000 --idle`. The Radical run used the same route, 1500 frames, `RADICAL_FIXED_DT=50`.

Radical's spikes in that window, in ms: 1033: 61, 1153-1155: 55/44/145, 1189: 66, 1368-1369: 106/93, and about 20
frames between 5 and 32. The log's "slow frame" lines show the GC's used size unchanged across them, so they aren't
collections. They are unexplained: they may be contention from other processes at idle priority, or real work
(TitleMenu's animations, a texture upload, a first-use path). The real game's p99 at the same priority was 2.8 ms.

### Next steps

1. **Explain TitleMenu's spikes.** Rerun with `RADICAL_PROFILE=1` (and `RADICAL_PROFILE_SLOW_MS=5`) and read the
   slow-frame breakdowns. Repeat once to see whether the same frames spike. If they do, fix what they show.
2. **Measure the other scenes the same way**, each as a route, a Radical run and a real-game capture with
   `--pace 0 --idle --landmarks ""`:
   - Hall, NamelessChurch, PlagueRootLevel and WitchLevel: `routes/survey/play.txt` with `survey/calls-<scene>.txt`
     (Hall: `survey2/calls-Hall.txt`). Windows: arrival at load +300 to +1400, light play at 2450-3850.
   - BeastLevel's fight: `routes/beast-win.txt` + `beast-win-calls.txt`, from 2470 to the kill (~2700) and the
     victory sequence after it.
   - QueenLevel's fight: `routes/queen-win.txt` + `queen-win-calls.txt`, 4800 to 6400. WitchLevel has no fight route
     yet; the survey route only walks it.
   - Give `capture.py` the Radical run's `radical.log` (`--radical-log`) so the keys and warps are placed after the
     same scene loads.
3. **For every scene where Radical's p50 or p99 is above the real game's,** profile it (`RADICAL_PROFILE=1`, the
   slow-frame breakdowns and `profile.tsv`) and fix the engine generically, one PR each. Show before and after, with
   survey shots identical, exception counts equal and T2D unchanged.
4. **A small script would help:** a `tools/perf_compare.py` that takes a Radical run's `frames.tsv` + `radical.log`
   and a capture run's `frametimes.tsv` + `scenes.tsv`, and prints the table above for windows given as
   `<scene>+<from>..<to>`.
5. Load times and boot (the `t_ms` column, `scenes.tsv`, Radical's `stats start-up` lines) belong to the load-time
   section, not this one.
