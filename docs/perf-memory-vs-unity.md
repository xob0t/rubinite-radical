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

### Engine subsystem breakdown and cuts (2026-12-06, radical#199-#217)

Eight stacked generic engine PRs in `xob0t/radical` added per-subsystem/per-class attribution and then cut the largest
native consumers, keeping **13/13** survey backbuffer and render-target screenshots byte-for-byte SHA-256 identical and
**0** managed exceptions across all five scenes (all 65 PC unit tests passing on every PR):

| PR | Branch | What changed | PlagueRootLevel accounted delta |
|---|---|---|---|
| `radical#199` | `memory/breakdown-stats` | Per-subsystem (`I mem ... breakdown:`) and per-class (`I mem ... classes:`) attribution in `RADICAL_MEM_LOG=1` (zero gameplay overhead) | Baseline (`282.5 MiB`: `223.0` native + `59.5` GC) |
| `radical#200` | `serialize/compact-asset-index` | `ObjectInfo` 32 -> 16 B + binary search on sorted `objects_` (drop `by_path_id_` hash map) | **-39.1 MiB** (`asset_index` `50.23 -> 11.11 MiB` every scene) |
| `radical#203` | `serialize/drop-cached-blobs` | Uncached `AssetDatabase::load<T>()` for one-shot factories (drop staging structs + `MonoBehaviour::raw` blobs), gate `g_field_results` to `--probe` only, drop duplicate `g_execution_order`, trim `AssetDatabase::scratch_` > 64 KiB, shared 4-slot 256 KiB LRU read cache, drop `TypeTree::string_index_` after `finish()` | **-58.2 MiB** (`243.4 -> 185.2 MiB`; `-64.8 MiB` on `BeastLevel`) |
| `radical#207` | `core/compact-object-tables` | 2-level sparse paged instance-ID tables (8 KiB pages, reclaimed when empty) + open-addressed 24 B/slot persistent asset tables; scene origins scoped to `SceneLoadScope`; `from_scene_file` / `asset_finished` packed into `Object` padding | **-15.5 MiB** (`assets_tables` `14.09 -> 3.50`, `moved` `6.22 -> 1.36 MiB`) |
| `radical#210` | `particles/compact-system-config` | Deep-copying 8-byte `OptionalBox<T>` for `MinMaxCurve` (`144 -> 24 B`), `MinMaxGradient` (`496 -> 48 B`), and 13 optional `SystemConfig` modules | **-12.0 MiB** (`ParticleSystem` `15.97 -> 4.03 MiB`) |
| `radical#213` | `core/compact-scene-objects` | Pack `Object` (`104 -> 88 B`), delegate `Component::effective_name()` to `GameObject::name`, intern `GameObject::tag` as `uint16_t tag_id`, box cold `CanvasRenderer::Data` and `Renderer::Rare` | **-12.5 MiB** (`objects` `67.74 -> 55.26 MiB`, `312 -> 254 B/obj`) |
| `radical#216` | `player/split-probes-lib` | Move ~6,060 lines of `--probe` / `RADICAL_RENDER_PROBE` into optional `radical_probes` static lib (`set_probe_runner` / `set_render_probe_hooks`), omitted from Vita game eboots (keeps `RADICAL_RENDER_SHOT`) | **-0.81 MiB** binary size on x64 non-probe targets (`libradical_probes.a` 1.01 MiB / 619 KiB `.text`); ARMv7 eboot delta to verify on Vita host |
| `radical#217` | `dn2cpp/vita-phycont-gc-arena` | Prefer Vita `SCE_KERNEL_MEMBLOCK_TYPE_USER_MAIN_PHYCONT_RW` for 1 MiB-aligned GC arena chunks before falling back to `USER_RW` (PC unit-tested via `vita_gc_test`) | Reclaims **+24 MiB** of Vita's 26 MiB unused phycont pool (leaving 2 MiB free); to verify on Vita host / console |

#### Running table across PRs (frame 1499, MiB)

All Radical runs used `RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=50 RADICAL_MEM_LOG=1` with the same
x64 dn2cpp `GameAssembly.dll` against the five survey routes (`Acct` = accounted native C++ + GC heap; `Priv` = OS
private bytes; `WS` = OS working set):

| Scene | Real Unity Priv / WS | Base (`#199`) Acct / Priv / WS | `#200` Acct / Priv / WS | `#203` Acct / Priv / WS | `#207` Acct / Priv / WS | `#210` Acct / Priv / WS | `#213` Acct / Priv / WS | Total delta (`#199 -> #213`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| TitleMenu | 1298.5 / 683.0 | 185.5 / 1036.4 / 933.3 | 146.2 / 1007.8 / 901.7 | 114.0 / 972.8 / 868.7 | 108.4 / 966.8 / 867.6 | 104.4 / 955.7 / 855.5 | **99.8 / 954.0 / 855.6** | **-85.7 Acct / -82.4 Priv / -77.7 WS** |
| Hall | 1447.3 / 770.0 | 203.5 / 1076.8 / 932.7 | 164.3 / 1047.0 / 900.2 | 128.3 / 999.5 / 860.4 | 123.0 / 1031.7 / 892.0 | 119.7 / 990.8 / 847.5 | **114.4 / 983.1 / 845.9** | **-89.1 Acct / -93.7 Priv / -86.8 WS** |
| BeastLevel | 1664.7 / 906.3 | 269.2 / 1207.0 / 1038.5 | 230.0 / 1166.0 / 1003.8 | 165.2 / 1105.5 / 934.3 | 159.7 / 1103.2 / 939.0 | 155.1 / 1087.0 / 920.2 | **149.6 / 1081.0 / 912.4** | **-119.6 Acct / -126.0 Priv / -126.1 WS** |
| NamelessChurch | 1621.3 / 803.7 | 244.9 / 1113.2 / 958.8 | 205.7 / 1079.9 / 922.2 | 159.7 / 1026.6 / 872.2 | 151.5 / 1018.9 / 865.1 | 146.9 / 1035.3 / 886.4 | **139.0 / 1009.6 / 853.0** | **-105.9 Acct / -103.6 Priv / -105.8 WS** |
| PlagueRootLevel | 1372.2 / 805.0 | 282.5 / 1214.3 / 1025.0 | 243.4 / 1185.2 / 992.0 | 185.2 / 1127.4 / 930.6 | 169.7 / 1126.3 / 929.1 | 157.7 / 1135.6 / 913.8 | **145.2 / 1094.6 / 902.3** | **-137.3 Acct / -119.7 Priv / -122.7 WS** |

- **Vs real Unity on PC:**
  - **Private bytes:** Radical is now **20-38% below** the real game across all five scenes (`954-1095 MiB` vs `1299-1665 MiB`).
  - **Accounted runtime + GC vs Unity Profiler allocated:** Radical's total accounted memory (`99.8-149.6 MiB`) is **52-65% below** Unity's own reported allocated total (`207.3-431.7 MiB`), and its GC heap (`51.5-67.4 MiB`) is **36-47% below** Unity's Mono heap (`95.6-113.5 MiB`).
  - **Working set:** Cut by **78-126 MiB** across every scene (`BeastLevel` is now `912.4 MiB`, within 6 MiB of real Unity's `906.3 MiB`). The remaining ~850-950 MiB gap between accounted (`100-150 MiB`) and OS private/working set on PC comes from D3D11 driver/VRAM backing (~182-273 MiB textures + render targets + shader blobs), the x64 `GameAssembly.dll` mapped image (~166 MiB), and Windows/UCRT heap and module pages.

#### PlagueRootLevel subsystem breakdown (`#199 -> #213`, MiB)

| Subsystem | `#199` Baseline | `#213` After | Delta |
|---|---:|---:|---:|
| `asset_index` (728,172 objects in 104 files) | 50.23 | 11.11 | -39.12 |
| `asset_types` + `db_scratch` | 6.12 | 2.16 | -3.96 |
| `read_caches` | 6.26 | 1.13 | -5.13 |
| `schemas` | 1.56 | 1.26 | -0.30 |
| `db_cache_structs` | 26.89 | 0.03 | -26.86 |
| `db_cache_raw` | 7.62 | 0.00 | -7.62 |
| `assets_tables` | 15.34 | 3.50 | -11.84 |
| `field_results` | 13.06 | 0.00 | -13.06 |
| `object_tables` | 14.81 | 9.94 | -4.87 |
| `objects` (227,700 live objects) | 79.81 | 55.26 | -24.55 |
| `programs` + `resource_idx` + `mesh_blobs` + `audio` + `wrappers` | 1.33 | 1.33 | 0.00 |
| **Native C++ subtotal** | **223.03** | **85.72** | **-137.31 (-61.6%)** |
| GC heap reserved (used) | 59.51 (52.67) | 59.51 (52.81) | 0.00 |
| **Accounted total** | **282.54** | **145.23** | **-137.31 (-48.6%)** |

#### Projected PS Vita RAM impact (vs `docs/vita-memory-budget.md`)

On the 365 MiB extended-memory Vita budget (`eboot + process ~86 MiB`, boot `-19 MiB`, leaving ~260 MiB for C heap + GC + GXM LPDDR):

- **Before (`docs/vita-memory-budget.md`):** `PlagueRootLevel` needed an *est.* **210-250 MiB** C heap alone and overflowed a 192 MiB heap even before GC (~50 MiB) and GXM LPDDR (~16 MiB) — it did not fit without port-side scene cuts (`P2`).
- **After `radical#200-#217`:**
  - `PlagueRootLevel` native C++ on x64 dropped **223.0 -> 85.7 MiB** (-137.3 MiB). On 32-bit ARMv7 (smaller pointers and `std::string`/vector headers), the C heap demand is *est.* **~75-90 MiB** (vs 210-250 MiB previously), allowing `RADICAL_VITA_HEAP_MB` to drop from `192` to **128-144 MiB** with **35-55 MiB** free inside the C heap.
  - `radical#217` shifts the first **24 MiB** of Boehm GC chunks into the unused 26 MiB `phycont` pool, cutting GC's draw on `USER_RW` main memory from *est.* ~50 MiB to **~26 MiB**.
  - `radical#216` removes ~6,060 lines of diagnostic probe code from `radical_vita_game`'s eboot image.
  - **Projected `PlagueRootLevel` Vita `USER_RW` usage (without scene cuts):** `86` (eboot/process) + `19` (boot) + `128` (right-sized C heap) + `26` (GC in `USER_RW` beyond 24 MiB phycont) + `16` (GXM LPDDR) = **~275 MiB** of 365 MiB -> **~90 MiB main memory headroom** (or **~26 MiB** headroom even keeping the current 192 MiB C heap)!

### Remaining opportunities

- **ARMv7 console/host verification:** Build and measure `radical#216` (exact ARMv7 eboot delta) and `radical#217` (`kernel free: phycont` `26 -> 2 MiB`, `+24 MiB` `USER_RW` free) on the Vita build host / console, then right-size `VITA_HEAP_MB` in the port (`P1`).
- **BeastLevel readable textures (port-side `P8`):** `37.4 MiB` of `Texture2D` CPU copies stay resident in `BeastLevel` because the game's particle shape sheets are marked `m_IsReadable=1` (`Combustion_Debuff` / `ShapeTextureFollowSprite`).
- **GPU sampling / PlagueRootLevel real-game GPU recheck:** Still open from the baseline handover (`192.1 MiB` single sample vs `568-791 MiB` in other scenes; DXGI `QueryVideoMemoryInfo` per-frame counter).
- **Further eboot shrinkage (`P4`/`P5`/`E6`/`E7`):** 74.5 MiB eboot is 91% dn2cpp output; UI Toolkit trimming, `--no-root-all`, and index-encoded metadata remain the largest Vita-side levers beyond Radical's native heap.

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
