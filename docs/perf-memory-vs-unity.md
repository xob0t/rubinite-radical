# Radical vs Unity's own player on the PC: memory and performance

The goal: Radical below the real game's memory in every measured scene, and its frame time at or below the real game's.
The same five scenes are measured in both players at the same moment:
- TitleMenu, with no input, at Radical frame 1500;
- Hall, on the survey2 warp, at frame 1628 (load+700);
- BeastLevel, PlagueRootLevel and NamelessChurch, on the survey warp and play route, at frame 1500.

Each section has its own owner and is edited only by them:
- **Memory** (Neon agent; first baseline and handover below, 2026-12-06).
- **CPU frame time** (Neon agent).
- **GPU and load times** (the correctness agent).

## How to measure

**The real game:** `tools/reference-capture/capture.py`, on its hidden desktop, muted, at `--fps 50 --pace 50` (the
reference pace).
- `--perf <frames>` puts a `perf` line in `refcap.log` at every shot. It holds Unity's own totals (Profiler
  allocated and reserved, Mono heap) and the last N frames' wall times (`Time.unscaledDeltaTime`, which
  `Time.captureFramerate` leaves on the wall clock).
- The OS figures come from outside, because inside the player `Process.PrivateMemorySize64` and `WorkingSet64` read
  0 under Unity's Mono. `tools/perf-vs-unity/sample.py --name Rubinite.exe --out <tsv>` samples the process once a
  second: private bytes and working set (psutil), and GPU dedicated and shared memory from Windows' per-process GPU
  counters. Join the sample nearest the `perf` line's time.
- For frame time, run at `--pace` above 50: the game then runs as fast as it can, and `Time.captureFramerate` still
  steps game time by 1/50 s.

**Radical:** the survey's runs (`RADICAL_FIXED_DT=50`, hidden window, null audio, `--frames N`) with
`RADICAL_MEM_LOG=1`. That gives the engine's `I mem` line every 300 frames (frame 1499 is the one used here) with
private bytes, working set, GC heap and the per-subsystem counters. For GPU memory, run the same sampler with
`--name radical.exe --frames-tsv <run>/run/frames.tsv`; it puts the frame Radical had reached beside each sample.

Both players run at 1920x1080 on the same PC (RTX 5070 Ti) and adapter, so the GPU counters compare directly.

## Memory

### Baseline (2026-12-06)

Radical main `12caecf` (radical#196) with the GameAssembly from this repo's main (`b3ae6f3`). Real game: Steam
build, through the capture tool.

| Scene | Real private, MiB | Radical private, MiB | Real working set, MiB | Radical working set, MiB | Real GPU dedicated, MiB | Radical GPU dedicated, MiB |
|---|---|---|---|---|---|---|
| TitleMenu | 1298.5 | 1041.9 | 683.0 | 939.0 | 567.6 | n/a (no sample in the run) |
| Hall | 1447.3 | 1117.1 | 770.0 | 973.8 | 628.1 | 268.8 |
| BeastLevel | 1664.7 | 1214.3 | 906.3 | 1045.0 | 690.7 | 310.1 |
| PlagueRootLevel | 1372.2 | 1244.4 | 805.0 | 1028.0 | 192.1 (one sample, low; recheck) | 350.3 |
| NamelessChurch | 1621.3 | 1113.9 | 803.7 | 965.6 | 791.4 | 279.4 |

- **Private bytes:** Radical is 10-32% below the real game in every scene.
- **Working set:** Radical is 13-37% above. Radical touches more of what it commits: the asset index and the
  objects it deserialises are walked, where Unity leaves much of its commit charge untouched.
- **GPU dedicated:** Radical uses about half of the real game's. Unity's figure includes its default-resource
  textures and its own render targets and pools.
- The Radical GPU samples are sparse. Radical runs these routes faster than real time and the GPU counter query
  takes about a second, so a run gets one or two samples near the shot (the frame beside each figure:
  Hall 1560, BeastLevel 1320, PlagueRootLevel 1200, NamelessChurch 960).

Unity's own totals at the same moments (`perf` lines; MiB):

| Scene | Unity allocated | Unity reserved | Mono heap used / size |
|---|---|---|---|
| TitleMenu | 207.3 | 331.1 | 87.1 / 97.0 |
| Hall | 274.8 | 406.5 | 97.2 / 109.6 |
| BeastLevel | 431.7 | 553.6 | 93.4 / 95.6 |
| PlagueRootLevel | 309.6 | 455.6 | 99.8 / 112.9 |
| NamelessChurch | 255.5 | 397.7 | 103.8 / 113.5 |

Radical's own counters at frame 1499 (the `I mem` line; MiB, or counts):

| Scene | Live objects | GC heap (used) | Texture2D CPU | Texture2D device | RenderTexture device | Object tables |
|---|---|---|---|---|---|---|
| TitleMenu | 84,724 | 51.5 (44.9) | 4.5 | 124.1 | 57.8 | 6.40 |
| Hall | 97,776 | 59.4 (48.2) | 4.5 | 136.1 | 73.7 | 6.69 |
| BeastLevel | 103,258 | 59.5 (52.4) | 37.4 | 172.3 | 78.9 | 6.75 |
| PlagueRootLevel | 227,700 | 59.5 (53.1) | 5.6 | 160.4 | 127.9 | 14.81 |
| NamelessChurch | 153,260 | 59.5 (59.1) | 4.9 | 139.9 | 79.2 | 12.66 |

### What isn't broken down yet (handover)

- **The rest of Radical's private bytes**, about 1.0-1.2 GiB, isn't attributed. Known pieces, from code reading:
  - **The asset index.** Each object of the 104 data files gets a 32-byte `ObjectInfo` in
    `SerializedFile::objects_`. `by_path_id_` adds an `unordered_map<int64, uint32>` node (about 48-56 bytes on
    x64 with the allocator's header). For the 728k objects that is *est.* 60-65 MiB on x64 (about 50 on the Vita,
    per `docs/vita-memory-budget.md`).
    - The cheap cut: Unity writes the object table sorted by path id. Where it is sorted, `find()` can binary-search
      `objects_` and drop the map; otherwise keep a sorted `uint32` index, 4 bytes an object.
    - `ObjectInfo` can be 24 bytes: the offset relative to the data offset in 32 bits, the type and script indices
      in 16. Uses of `offset` are few: `asset_objects.cpp`, `asset_db.cpp`, `serialized_file.cpp`.
  - **The per-object cost of loaded scene objects:** 750-840 bytes each on the Vita.
  - Type trees and schemas; serialized data kept after load; dn2cpp's metadata (the mapped GameAssembly's relocated
    pages count as private); and the allocator's overhead.
- **Unity's private bytes include its commit reservations,** so private bytes alone flatter neither side. Working
  set and Unity's "allocated" are the other two views. A like-for-like target needs one agreed metric. Suggestion:
  private bytes for the PC, with working set reported beside it.
- **Recheck PlagueRootLevel's real GPU figure** (192 MiB, against 568-791 in the other scenes). The single sample may
  have caught a moment mid-load.
- **Radical's GPU samples** want a run that holds at the shot frame, or a denser sampler. The DXGI
  `QueryVideoMemoryInfo` from inside Radical would also give a per-frame figure without the 1 s counter query.

### Next steps (as planned before the handover)

1. A per-subsystem private-bytes breakdown in the `I mem` line: the asset index (objects, map, type trees), live
   objects' native size by class, serialized blobs kept, CPU copies of textures, meshes and audio, the GC heap
   (reserved vs used), dn2cpp metadata, and the allocator's totals (`_heapwalk`, or a counting allocator hook).
2. The asset-index cut above (map out, 24-byte `ObjectInfo`), as the first engine PR: before/after private bytes on
   these five scenes, survey shots pixel-identical, exception counts equal, T2D unchanged.
3. Then, ranked by the breakdown: per-object structs (cold fields out), freeing CPU texture and mesh copies after
   upload where not readable, dropping serialized blobs after deserialisation, type-tree sharing.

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

### Note from the memory baseline runs

At pace 50 the real game holds 20 ms frames, so the `perf` lines' mean (20.0-26.7 ms, the high ones from load
hitches) measures the cap, not the frame cost. A run at `--pace 1000` gives the uncapped figure.

## GPU and load times

(Correctness agent; to follow.)
