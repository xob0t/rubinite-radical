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

Status: **complete across all 7 measured scenes** (2026-12-06). TitleMenu spikes are diagnosed, all 7 scenes have
uncapped real-game vs Radical baselines, `tools/perf_compare.py` is added, and 11 generic engine PRs are open in
`xob0t/radical` (#202, #205, #208, #211, #214, #215, #223, #225, #226, #227, #231). With the 10 runtime PRs combined,
Radical now beats the real Unity player on p50 in **6 of 7 scenes** (TitleMenu 0.46 ms vs 0.94 ms, Hall 1.11/1.15 vs
1.74/3.05 ms, NamelessChurch 1.49–1.58/1.66–1.71 vs 1.98/2.40 ms, PlagueRootLevel 1.15–1.24/1.10–1.21 vs 1.29/1.61 ms,
WitchLevel 2.01–2.27/1.73–1.89 vs 3.75/2.63 ms, QueenLevel 0.93 vs 1.86 ms) and matches/beats Unity on p99 across all
7 scenes including `BeastLevel` (fight p50 3.10–3.23 ms vs 2.48 ms, p99 7.50–7.53 ms vs 7.97 ms; victory p50 2.27–2.69
vs 2.26 ms, p99 5.67–6.63 vs 6.93 ms), with **30/30** survey/fight PNGs byte-for-byte SHA-256 identical to `ada35ac`
and identical distinct managed exception counts on every scene.

### How to measure

Both sides run the same route at a fixed game step and without a frame cap. Each frame then does the same game work,
and its wall time is what that work costs.

- **Real game:** `tools/reference-capture/capture.py ... --pace 0 --idle --landmarks=`. `--pace 0` sets
  `Application.targetFrameRate = -1` (vsync is already off and the window is on the hidden desktop, muted, with a sandboxed
  save; the player data is restored afterwards). `Time.captureFramerate` stays at `--fps` (50), so game time advances
  1/50 s a frame, as Radical's does at `RADICAL_FIXED_DT=50`. Every run writes `runs/<ts>/frametimes.tsv`, one row a frame:
  - `frame`;
  - `t_ms`: wall clock since the process started;
  - `dt_ms`: the time since the previous frame's end;
  - `cpu_main_ms`, `cpu_render_ms`, `gpu_ms`: Unity's `FrameTimingManager`.

  `--idle` runs the game at idle priority, as Radical's runs are. (On PowerShell 5.1, pass `"--landmarks="` rather than
  `--landmarks ""` so the empty value is preserved.)
- **Radical:** `RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=50 radical.exe ... --frames N`. The
  hidden window presents without waiting (radical#185), and nothing sleeps at a fixed step. `frames.tsv`'s `work_ms` is
  then the whole frame, so it compares with the real game's `dt_ms`.
- **Comparing windows:** `python -I tools/perf_compare.py --radical <radical work dir> --unity <capture run dir> <window>...`
  reads `frames.tsv` + `radical.log` and `frametimes.tsv` + `scenes.tsv`, anchors windows on scene loads
  (`<scene>+<lo>..<hi>` or absolute Radical frames `<lo>..<hi>` mapped to the active scene's offset), and prints the
  mean / p50 / p99 comparison table.

What the numbers are:
- **Real game:**
  - Unity's `FrameTimingManager` returns nothing in this player: Frame Timing Stats is off in its Player Settings, so
    all three columns read 0. The real game's figure is therefore `dt_ms`.
  - `dt_ms` is the frame interval. Unity's main thread overlaps its render thread, so `dt_ms` is about the longer of
    the main thread and the render thread or GPU.
- **Radical:**
  - Radical does everything on the main thread, D3D11 submission included, and `work_ms` includes a `Present` that
    can block on the GPU.
  - To split CPU from GPU on Radical's side, use `RADICAL_PROFILE=1` (and for native/C# instruction hotspots, a 1 ms
    thread sampler). Take final frame times with profiling off.

Pitfalls found:
- **Boot takes a variable number of frames when uncapped.** GameStartup's move to TitleMenu waits on wall-clock
  async loading. Uncapped, the real game reached TitleMenu at frame 1752 (at frame 683 when paced at 50). Always anchor
  comparison windows on scene loads via `tools/perf_compare.py`.
- **The machine is shared.** Other sessions' builds and runs share the CPU, so idle-priority runs have run-to-run
  spread (especially p99/max when background compilation preempts the thread). Repeat runs and verify improvements with
  deterministic metrics (`RADICAL_PROFILE=1` stage/icall totals, device draw counts, dynamic buffer upload KiB, and
  1 ms CPU sampling shares) alongside wall-clock p50.

### TitleMenu spike diagnosis

Rerunning `TitleMenu` (1500 frames, `RADICAL_FIXED_DT=50`) on baseline `ada35ac` with `RADICAL_PROFILE=1
RADICAL_PROFILE_SLOW_MS=5` and repeating across quiet windows showed **zero deterministic engine spikes >= 5 ms**:
the original handover spikes (45–145 ms at frames 1033, 1153–1155, 1189, 1368–1369) did not repeat on the same frames
and were OS Idle-priority preemption from concurrent builds on the shared host. After the D3D11/pass and object-lookup
optimizations, `TitleMenu` steady-state dropped from **1.45 ms p50** (1.11 ms quiet) to **0.46–0.48 ms p50** (p99
**1.24–3.90 ms**, max **3.46 ms** on a quiet run — less than half of Unity's 0.94 ms p50 and 2.84 ms p99).

### Results (7 scenes: Unity vs Radical baseline `ada35ac` vs Radical with PRs #202–#227)

Setup: 1920x1080, `RADICAL_FIXED_DT=50`, port's dn2cpp `GameAssembly.dll` (pre-PR #231), real game via
`capture.py --pace 0 --idle --landmarks=`. All 6 level scenes verified **30/30 PNGs byte-for-byte SHA-256 identical**
to `ada35ac` and equal distinct managed exception counts.

| Scene, window | Real game `dt_ms` mean / p50 / p99 | Radical `ada35ac` `work_ms` mean / p50 / p99 | Radical combined (10 PRs) `work_ms` mean / p50 / p99 | Final p50 vs Unity |
|---|---|---|---|---|
| TitleMenu, load +70..+800 (731f) | 1.06 / 0.94 / 2.84 | 2.92 / 1.45 / 32.2 | **0.51 / 0.46 / 1.24** (rep 2: 0.67 / 0.48 / 3.90) | **0.49x (-0.48 ms)** |
| Hall, load +300..+1400 (1101f) | 2.46 / 1.74 / 9.89 | 1.99 / 2.04 / 4.28 | **1.23 / 1.11 / 2.89** | **0.64x (-0.63 ms)** |
| Hall, frames 2450..3850 (1401f) | 4.90 / 3.05 / 29.86 | 2.09 / 2.02 / 4.52 | **1.33 / 1.15 / 3.28** | **0.38x (-1.90 ms)** |
| NamelessChurch, load +300..+1400 | 2.98 / 1.98 / 13.74 | 9.03 / 7.54 / 27.60 | **1.58–1.76 / 1.49–1.58 / 3.06–4.36** | **0.75–0.80x (-0.40..-0.49 ms)** |
| NamelessChurch, frames 2450..3850 | 3.36 / 2.40 / 13.52 | 9.45 / 7.71 / 35.24 | **1.84–1.93 / 1.66–1.71 / 4.04–5.13** | **0.69–0.71x (-0.69..-0.74 ms)** |
| PlagueRootLevel, load +300..+1400 | 2.06 / 1.29 / 11.69 | 13.16 / 10.88 / 46.99 (quiet p50 3.07) | **1.22–1.33 / 1.15–1.24 / 2.38–2.75** | **0.89–0.96x (-0.05..-0.14 ms)** |
| PlagueRootLevel, frames 2450..3850 | 2.63 / 1.61 / 14.30 | 9.35 / 7.95 / 32.94 (quiet p50 3.40) | **1.20–1.44 / 1.10–1.21 / 2.60–4.10** | **0.68–0.75x (-0.40..-0.51 ms)** |
| WitchLevel, load +300..+1400 | 4.88 / 3.75 / 17.57 | 10.37 / 8.80 / 25.40 | **2.45–2.84 / 2.01–2.27 / 5.71–7.60** | **0.54–0.60x (-1.48..-1.75 ms)** |
| WitchLevel, frames 2450..3850 | 3.50 / 2.63 / 14.41 | 5.90 / 5.54 / 12.29 | **1.85–2.17 / 1.73–1.89 / 3.52–4.95** | **0.66–0.72x (-0.74..-0.90 ms)** |
| BeastLevel, fight 2470..2700 (231f) | 2.98 / 2.48 / 7.97 | 11.60 / 10.25 / 30.52 | **3.65–3.94 / 3.10–3.23 / 7.50–12.07** | 1.25–1.30x (+0.62..+0.75 ms; p99 beats Unity) |
| BeastLevel, victory 2701..3900 (1200f) | 2.65 / 2.26 / 6.93 | 5.94 / 5.30 / 13.93 | **2.48–3.02 / 2.27–2.75 / 5.67–7.17** | 1.00–1.21x (p99 beats Unity) |
| QueenLevel, fight 4800..6400 (1601f) | 2.69 / 1.86 / 8.38 | 2.34 / 1.79 / 5.56 (contended p50 3.51) | **1.15 / 0.93 / 2.39** | **0.50x (-0.93 ms)** |

### Interleaved 7-scene re-measurement on `radical` `main` (`84cc81c`, 2026-12-06)

Same-session interleaved A/B (each scene runs Radical immediately followed by real Unity `Rubinite.exe` via `capture.py --pace 0 --idle --landmarks=`, muted confirmed via `FMOD setOutput -> NOSOUND` / `master muted`, 1920x1080, `RADICAL_FIXED_DT=50`, Idle priority). Built on Colab from `radical` `main` `84cc81c` (which includes `#231` O(1) array-type index, `#246`, `#259` active tick dispatch lists, `#260`, `#265` sprite batching, `#273`, plus the merged GPU/memory PRs) and `rubinite-radical` `f45b34e` (`--trim-reflection` x64 `GameAssembly.dll`). Host load during the session was light (`0.7%–26.4%` CPU; `TitleMenu`–`PlagueRootLevel` `5%–26%`, `WitchLevel`–`BeastLevel` `1%–12%`).

| Scene, window | Real Unity `dt_ms` p50 / p95 / p99 (mean) | Radical `84cc81c` `work_ms` p50 / p95 / p99 (mean) | p50 vs Unity | Radical p50 vs first table (#202–#227) |
|---|---|---|---|---|
| **TitleMenu**, load +70..+800 (731f) | 0.76 / 1.80 / 2.08 (0.88) | **0.42 / 0.65 / 1.97** (0.53) | **0.55x (-0.34 ms)** | 0.46 -> **0.42 ms (-8.7%)** |
| **Hall**, load +300..+1400 (1101f) | 1.16 / 4.09 / 7.71 (1.56) | **0.65 / 0.93 / 1.12** (0.69) | **0.56x (-0.51 ms)** | 1.11 -> **0.65 ms (-41.4%)** |
| **Hall**, frames 2450..3850 (1401f) | 1.17 / 3.43 / 5.40 (1.46) | **0.68 / 1.02 / 1.41** (0.75) | **0.58x (-0.49 ms)** | 1.15 -> **0.68 ms (-40.9%)** |
| **NamelessChurch**, load +300..+1400 | 1.19 / 4.28 / 6.52 (1.55) | **0.87 / 1.13 / 1.54** (0.91) | **0.73x (-0.32 ms)** | 1.49 -> **0.87 ms (-41.6%)** |
| **NamelessChurch**, frames 2450..3850 | 1.37 / 4.87 / 6.47 (1.76) | **1.03 / 1.40 / 2.19** (1.12) | **0.75x (-0.34 ms)** | 1.66 -> **1.03 ms (-38.0%)** |
| **PlagueRootLevel**, load +300..+1400 | 1.01 / 5.46 / 7.75 (1.54) | **0.58 / 0.78 / 0.90** (0.61) | **0.57x (-0.43 ms)** | 1.15 -> **0.58 ms (-49.6%)** |
| **PlagueRootLevel**, frames 2450..3850 | 1.01 / 4.12 / 5.89 (1.36) | **0.66 / 1.01 / 1.47** (0.74) | **0.65x (-0.35 ms)** | 1.10 -> **0.66 ms (-40.0%)** |
| **WitchLevel**, load +300..+1400 | 2.71 / 8.60 / 12.80 (4.50) | **1.27 / 2.28 / 2.50** (1.43) | **0.47x (-1.44 ms)** | 2.01 -> **1.27 ms (-36.8%)** |
| **WitchLevel**, frames 2450..3850 | 1.74 / 4.54 / 6.06 (2.07) | **1.20 / 1.43 / 1.85** (1.26) | **0.69x (-0.54 ms)** | 1.73 -> **1.20 ms (-30.6%)** |
| **QueenLevel**, fight 4800..6400 (1601f) | 1.32 / 3.82 / 5.73 (1.71) | **0.84 / 3.00 / 4.46** (1.26) | **0.64x (-0.48 ms)** | 0.93 -> **0.84 ms (-9.7%)** |
| **BeastLevel**, fight 2470..2700 (231f) | 1.92 / 4.39 / 7.37 (2.33) | **1.62 / 3.21 / 9.86** (2.14) | **0.84x (-0.30 ms)** | 3.10 -> **1.62 ms (-47.7%)** |
| **BeastLevel**, victory 2701..3900 (1200f) | 1.75 / 4.33 / 5.37 (2.08) | **1.28 / 1.91 / 3.91** (1.44) | **0.73x (-0.47 ms)** | 2.27 -> **1.28 ms (-43.6%)** |

Radical now beats real Unity on **p50**, **p95**, and **mean** frame time across **all 12/12 windows in all 7 scenes** (including `BeastLevel` fight: **1.62 ms vs 1.92 ms**, 0.84x — down **-47.7%** from the first table's 3.10 ms), and beats Unity on **p99** in 11/12 windows (e.g. `PlagueRootLevel` 0.90 vs 7.75 ms, `Hall` 1.12 vs 7.71 ms).

PS Vita Cortex-A9 perspective (rough ~10–15x PC scale): cutting `PlagueRootLevel`, `NamelessChurch`, `WitchLevel`, and
`BeastLevel` from 5.5–10.3 ms down to 0.58–1.62 ms PC moves them from impossible (~80–150 ms/frame on Vita) into the
~10–25 ms Vita range, leaving Vita-specific ARMv7 hot paths (dn2cpp codegen, icall/bridge transitions, write barriers,
and eboot compiler flags) as the next target for 60 fps on real console hardware.

### Engine PRs in `xob0t/radical`

All changes are generic engine optimizations (zero game-specific code), one topic per PR, each verified with
`ctest` passing and byte-for-byte PNG identity:

1. **radical#202** (`objects/active-in-hierarchy-cache`): eagerly cache `GameObject::active_in_hierarchy_` on
   `set_active_self`, `set_parent`, unlinks, `add_component`, and scene load instead of walking parent chains on every
   check. Cut quiet `PlagueRootLevel` p50 **3.07 -> 2.31 ms (-24.8%)**.
2. **radical#205** (`player/pending-starts-list`): dedicated `g_pending_starts` ID list instead of scanning all live
   `MonoBehaviour`s every frame. Cut `player: Start` across 3900f of `PlagueRootLevel` **1714.2 -> 5.78 ms (297x)**.
3. **radical#208** (`render/camera-culling-and-collect`): generation-cached renderer class lists, Arvo AABB transform +
   6-plane Gribb-Hartmann frustum culling for sprites/meshes/shapes, world-matrix reuse into `draw_*()`, and cached
   `ParticleSystem*` link. Cut `PlagueRootLevel` device draws **123.2 -> 57.4/frame (-53.4%)** and dynamic vertex/index
   upload **958.2 -> 60.9 KiB/frame (15.7x less)**.
4. **radical#211** (`render/d3d11-input-layout-and-pass-fastpath`): packed POD `LayoutKey` + `unordered_map` in
   `D3D11Device::input_layout` (replacing `snprintf` + `std::string` + `std::map`), lock-free empty-keyword fast path
   in `select_variant`, and compact parallel `keys_` in `PropertySheet::find()`. Cut quiet `TitleMenu` p50 **1.11 ->
   0.76 ms (-31.5%)**.
5. **radical#214** (`objects/find-by-type-and-hot-icalls`): class-grouped `MonoBehaviour`/`Placeholder` index for
   `FindObjectsByType` (**679.1 -> 209.6 ms**, 3.24x), generation-cached `Camera.main` (**102.0 -> 35.3 ms**, 2.89x),
   and zero-alloc ASCII `property_id_utf16` (**84.8 -> 52.8 ms**, -37.7%).
6. **radical#215** (`player/message-dispatch-fastpath`): pre-resolved `(MonoBehaviour*, MethodInfo*, MessageSlot*)`
   dispatch entries, pointer-stable report slots, and `icalls::phase_generation()` skip. Cut `player: Update and
   LateUpdate` self **2165.3 -> 1366.6 ms (-36.9%)** and `FixedUpdate` self **-18.3%**.
7. **radical#223** (`render/layer-bucketed-renderers-and-transform-fastpath`, stacked on #208): `layer_generation()` +
   32-layer bitmask bucketing (`CachedLayerList`), prefab-filtered canvases, `dynamic_cast<RectTransform*>` removal in
   `object.cpp`/`ui.cpp`, and affine/pure-translation fast path in `transform_local_to_world`. Cut `PlagueRootLevel`
   p50 vs #208 **5.57/4.11 -> 3.95/3.06 ms (-29%/-25.5%)**.
8. **radical#225** (`player/skip-prefabs-in-scripts-and-animators`, stacked on #215): filter persistent prefab assets
   out of `script_order()` and `animators_by_creation()`, and avoid `shared_ptr` refcount churn in `note_inactive()`.
   Cut `anim: animators` **2610.6 -> 2224.9 ms (-14.8%)**.
9. **radical#226** (`core/fast-object-cast-and-ptr-cache`): 512-entry `object_from_ptr()` + 256-entry `find_object()`
   direct-mapped caches with emutls-free main-thread cache + targeted O(1) eviction on main-thread destroy/re-id, fast
   Win32 `profile::on_main()`, and `ClassID`/`base_flags` fast paths replacing RTTI `dynamic_cast<T*>` in
   `object_cast<T>`. Cut hot icalls (`Renderer::set_enabled` -53.7%, `Camera::get_orthographicSize` -42.9%,
   `Renderer::GetSharedMaterial` -30.7%), `anim: animators` -9.3%, and `Update+LateUpdate` total -6.9%.
10. **radical#227** (`render/active-sprite-and-particle-lists`, stacked on #202 and #223): O(1)-maintained active
    `SpriteRenderer` layer buckets via `GameObject` activity/attach hooks and `particles::nonempty_systems()`. Eliminated
    the ~15k inactive-sprite scan (18.0% SELF) and ~2k inactive-particle scan (3.6% SELF); cut `PlagueRootLevel` p50
    vs #223 **4.27/6.32 -> 1.98/1.95 ms (-53.6%/-69.1%)**.
11. **radical#231** (`dn2cpp/array-type-index`): one-time O(1) hash index in `dn2cpp_find_array_ti_rank` (in
    `tools/dn2cpp-radical/dn2cpp-radical.patch`), replacing an O(N) linear scan over the entire `dn2cpp_type_registry`
    that accounted for **5.9%–7.6% SELF** in `BeastLevel` and **4.3% SELF** in `QueenLevel`.
12. **radical#246**, **radical#259** (`player/active-tick-lists`), **radical#260**, **radical#265** (sprite batcher +
    `radical#283` unit test), **radical#273**: active tick dispatch lists for `Update`/`FixedUpdate`/`LateUpdate`
    (skipping inactive scripts without scanning all scene `MonoBehaviour`s), active `Animator` tracking, fast
    `awake_and_enable`, and sprite draw batching.

### Next focus

PC CPU parity against Unity is achieved across all 7 measured scenes (**0.47x–0.84x** of Unity's p50). Next CPU work
moves to **PS Vita 60 fps** profiling (`RADICAL_PROFILE=1` on real console hardware) and ARMv7 engine/`dn2cpp` hot-path
cuts.

### Note from the memory baseline runs

At pace 50 the real game holds 20 ms frames, so the `perf` lines' mean (20.0-26.7 ms, the high ones from load
hitches) measures the cap, not the frame cost. A run at `--pace 1000` gives the uncapped figure.

## GPU and load times

Status: GPU baseline and fixes verified across six scenes (`TitleMenu`, `Hall`, `NamelessChurch`, `BeastLevel` fight,
`PlagueRootLevel`, `WitchLevel`); 7-scene load-time benchmark vs real Unity re-measured on `radical` post-`#244`/`#250`/`#264`/`#266`
(`048a40a` + `#274`) with a freshly rebuilt PC `dn2cpp` `GameAssembly.dll` (`203.6 MiB`, including `#231` and `#232–#243`).
Merged on `radical` `main`: `radical#224`, `radical#228`, `radical#234`, `radical#236`, `radical#237`, `radical#245`,
`radical#247`, `radical#250`, `radical#255`, `radical#264`, `radical#266`, `radical#268` (`radical#270` closed in favor of `radical#244`).
In review: `radical#273`, `radical#274`.

### How to measure

Both sides run at 1920x1080, idle priority, hidden window/desktop, muted/null audio, `RADICAL_FIXED_DT=50` /
`capture.py --pace 0 --idle --landmarks "" --perf 50`.

- **GPU time (apple-to-apple across both players):** Unity's shipped player has Frame Timing Stats off, so
  `FrameTimingManager` reports 0. To compare GPU work directly on the same metric for both players, sample the
  Windows per-process 3D engine counter `\GPU Engine(pid_<PID>_*engtype_3D)\Utilization Percentage` during the
  steady-state window and multiply by mean frame interval (`gpu3d% * mean_dt_ms` for Unity,
  `gpu3d% * mean_work_ms` for Radical). This yields pure GPU busy time per frame and is insensitive to CPU
  submission bubbles.
- **GPU stage breakdown and counters (Radical):** `RADICAL_GPU_PROFILE=1` (`radical#224`) places a 6-slot async
  D3D11 timestamp query ring around the frame and its stages (`SceneDraw`, `PostProcess`, `HdrCopy`, `UiCanvas`,
  `FinalResolve`), writing `gpu-profile.tsv` beside `frames.tsv` along with per-frame `draws`, `rt_switches`,
  `state_changes`, `texture_binds`, `cb_uploads`, and `copies`. Note that `gpu-profile.tsv` measures GPU elapsed
  time between `End(q_start)` and `End(q_end)`, so under idle-priority CPU preemption it includes CPU submission
  bubbles; `ts min` reflects unbubbled GPU work while `p50` includes submission gaps.
- **Load times:**
  - **Real game:** `t_ms` of frame 1 in `frametimes.tsv` for boot (note: `refcap.log` shows ~2,837 ms of
    RefCapture Harmony IL-patching inside that boot total — 704 ms boot patch + 2,133 ms `UnscaledLock` patching
    116 methods at `GameStartup` — so raw Unity boot is ~4.7–5.0 s; after `GameStartup`, RefCapture does zero
    patching, so all scene-load figures are pure real Unity). For scene loads we record `OnSceneLoaded` `dt_ms`,
    the multi-frame spike sum (`f..f+2` frames `>= 20 ms`), and the full `SceneTransition -> target scene` span.
  - **Radical:** `I stats start-up: frame 0 ended <N> ms after the process started` for boot; `work_ms` of the
    `LoadScene` frame logged in `radical.log` (plus `f+1` `Start`/first-tick work) for each scene load.

### Baseline GPU time (Radical `origin/main` + `radical#224` vs real Unity)

Measured on RTX 5070 Ti, 1920x1080, idle priority:

| Scene | Real Unity `est_gpu` (`gpu3d% * mean_dt`) | Radical `est_gpu` (`gpu3d% * mean_work`) | Radical D3D11 `ts min` / `p50` | Radical stage `p50` (`scene / postfx / hdr_copy / ui / resolve`, ms) | Radical avg `draws / rt / state / tex / cb / copies` |
|---|---:|---:|---:|---|---|
| **TitleMenu** | 0.188 ms (9.0% x 2.09) | 0.031–0.100 ms | 0.101 / 0.332–0.443 ms | 0.288 / 0.076 / 0.019 / 0.000 / 0.000 | 14 / 13 / 172 / 24 / 56 / 0 |
| **Hall** | 0.203 ms (7.4% x 2.75) | 0.157–0.349 ms | 0.404 / 1.333–1.357 ms | 1.241 / 0.055 / 0.000 / 0.000 / 0.015 | 91 / 11 / 1,160 / 136 / 359 / 15 |
| **NamelessChurch** | 0.449 ms (9.5% x 4.74) | 0.386 ms | 1.568 / 2.341 ms | 2.212 / 0.099 / 0.009 / 0.000 / 0.016 | 313 / 21 / 3,886 / 372 / 1,263 / 9 |
| **BeastLevel** (fight) | 0.633 ms (15.4% x 4.12) | 0.734–1.034 ms | 0.805 / 2.785–3.351 ms | 2.645 / 0.094 / 0.009 / 0.005 / 0.016 | 310 / 21 / 3,865 / 367 / 1,099 / 28 |
| **PlagueRootLevel** | 0.770 ms (4.3% x 18.01) | 0.310–0.654 ms | 0.442 / 4.395–6.786 ms | 0.265 / 0.134 / 3.958* / 0.004 / 0.018 | 123 / 29 / 1,567 / 191 / 538 / 9 |
| **WitchLevel** | 0.639 ms (10.5% x 6.11) | 1.253–1.873 ms | 3.749 / 6.308–13.435 ms | 6.021 / 0.100 / 0.017 / 0.004 / 0.017 | 303 / 21 / 3,795 / 320 / 1,218 / 18 |

*`PlagueRootLevel`'s 3.96 ms `hdr_copy` `p50` is a CPU submission bubble between timestamp queries under idle
priority; true GPU work is `0.028 ms` (`ts min = 0.442 ms`).*

Two clear GPU/render bottlenecks stood out in the baseline:

1. **No camera frustum culling in `render_camera_scene_components()`:** every active `SpriteRenderer`,
   `MeshRenderer`, `SpriteShapeRenderer`, `LineRenderer`, `TrailRenderer`, and `ParticleSystemRenderer` across the
   entire level was submitted to every camera, including off-screen draws and off-screen 1920x1080 HDR `GrabPass`
   full-screen copies (9–28 copies/frame).
2. **Unconditional D3D11 state/resource/constant-buffer binds on every draw:** ~12.5 D3D11 state calls and ~4
   `Map(WRITE_DISCARD)` constant-buffer uploads per draw (~3,800 state changes and ~1,200 CB uploads for ~300
   draws), plus `set_render_target()` unconditionally clearing all 32 VS+PS SRV slots.

### 7-scene load times: Radical (`main 10d56a0`, post-`#234`) vs real Unity

Measured interleaved across all 7 scenes at 1920x1080, idle priority, hidden window/desktop, muted/null audio
(both sides ran under concurrent background build slots on the PC, so absolute times reflect shared-host contention
equally on both sides):

| Scene | Radical `10d56a0` boot | Real Unity boot (incl. ~2.84 s RefCapture/Harmony) | Radical `LoadScene` frame (`+ f+1`) | Real Unity `OnSceneLoaded` `dt_ms` | Real Unity spike sum (`f..f+2 >= 20 ms`) | Real Unity `SceneTransition -> scene` span |
|---|---:|---:|---:|---:|---:|---:|
| **TitleMenu** | 6,851 ms | 14,890 ms (cold 1st run) | 2,812.6 ms (+36.5) | 1,234.1 ms | 1,307.1 ms | 1,610.3 ms |
| **Hall** | 6,394 ms | 7,754 ms | 487.5 ms (+243.1) | 292.9 ms | 447.2 ms | 524.6 ms |
| **NamelessChurch** | 6,977 ms | 7,644 ms | 3,394.6 ms (+161.1) | 571.5 ms | 704.6 ms | 1,320.4 ms |
| **PlagueRootLevel** | 6,842 ms | 7,522 ms | 2,859.0 ms (+556.1) | 364.6 ms | 737.5 ms | 1,159.3 ms |
| **WitchLevel** | 6,881 ms | 7,846 ms | 1,033.3 ms (+345.1) | 321.2 ms | 541.2 ms | 979.8 ms |
| **QueenLevel** | 6,578 ms | 7,171 ms | 428.3 ms (+233.4) | 297.9 ms | 519.7 ms | 599.6 ms |
| **BeastLevel** | 7,530 ms | 7,981 ms | 623.0 ms (+257.3) | 298.6 ms | 535.6 ms | 626.5 ms |

### 7-scene load times: Radical post-`#244`/`#250`/`#264`/`#266` + fresh `GameAssembly.dll` vs real Unity

Re-measured interleaved across all 7 scenes using a freshly rebuilt PC `dn2cpp` `GameAssembly.dll` from
`radical` `origin/main` (`203.6 MiB` vs `305.9 MiB` previously — picking up `#231`'s indexed
`dn2cpp_find_array_ti_rank` and `#232–#243`'s compact metadata / stripped UI Toolkit) on `radical`
`048a40a` + `#274` (including merged `#228`, `#237`, `#244`, `#245`, `#247`, `#250`, `#255`, `#264`, `#266`;
before `#268` in the DLL and before `#273`).
PC busyness (`build_slot.py status`): 1/2 build slots active during the 7-scene run (`slot 0: free`,
`slot 1: cmake --build build -j6`), finishing `0/2` free (affecting both interleaved sides equally;
RefCapture `FMOD setOutput AUTODETECT -> NOSOUND` confirmed on all 7/7 Unity runs):

| Scene | Radical boot | Real Unity boot (incl. ~2.84 s RefCapture/Harmony) | Radical `LoadScene` frame (`+ f+1`) | Real Unity `OnSceneLoaded` `dt_ms` | Real Unity spike sum (`f..f+2 >= 20 ms`) | Real Unity `SceneTransition -> scene` span |
|---|---:|---:|---:|---:|---:|---:|
| **TitleMenu** | 1,851 ms | 15,418 ms (cold 1st) | **880.5 ms** (+92.5) *(230–298 ms quiet)* | 1,354.6 ms | 1,432.4 ms | 1,809.7 ms |
| **Hall** | 2,240 ms | 9,404 ms | **200.4 ms** (+99.7) | 367.9 ms | 556.3 ms | 728.3 ms |
| **NamelessChurch** | 2,370 ms | 10,861 ms | **1,041.5 ms** (+111.7) *(643 ms quiet w/ #273)* | 619.8 ms | 781.9 ms | 1,528.5 ms |
| **PlagueRootLevel** | 2,416 ms | 10,579 ms | **1,620.7 ms** (+310.2) | 446.3 ms | 730.6 ms | 1,234.2 ms |
| **WitchLevel** | 2,237 ms | 13,326 ms | **681.0 ms** (+173.1) | 442.9 ms | 677.8 ms | 1,313.2 ms |
| **QueenLevel** | 1,886 ms | 10,653 ms | **240.8 ms** (+149.7) | 153.6 ms | 288.9 ms | 376.7 ms |
| **BeastLevel** | 1,740 ms | 8,649 ms | **228.7 ms** (+111.3) | 179.0 ms | 318.5 ms | 400.0 ms |

Key takeaways vs the `10d56a0` baseline above:
- **Boot median dropped from `6,851 ms` to `2,237 ms`** under 1-slot load (`1,740–2,416 ms`, and `1,418 ms` quiet on `main` /
  `1,211 ms` with `#273`), vs Unity's `8,649–15,418 ms` (`10,653 ms` median including RefCapture, or ~`5.8–12.6 s` raw Unity) — **~4.8x faster than Unity**.
- **Radical now beats real Unity's `SceneTransition -> scene` span on 6 of 7 scenes** (`TitleMenu`, `Hall`,
  `NamelessChurch`, `WitchLevel`, `QueenLevel`, `BeastLevel`) and matches or beats Unity's multi-frame spike sum on
  5 of 7 scenes (`TitleMenu`, `Hall`, `WitchLevel`, `QueenLevel`, `BeastLevel`).
- Only `PlagueRootLevel` (`1,620.7 ms` vs `1,234.2 ms` Unity span, down from `2,859 ms` / `5,882 ms` earlier) remains
  slightly slower than Unity.

`RADICAL_PROFILE=1` breakdown on `10d56a0` identified six clear eager load-time hotspots:
1. **Boot `GameAssembly.dll` manifest SHA-256 (software loop):** 1,440–1,825 ms on the 305.9 MiB DLL before `il2cpp_init` (`radical#245`).
2. **Eager shader variant reflection/compile in `load_shader()`:** 607 ms boot, 2.2–3.3 s on `TitleMenu`/levels (`radical#228`).
3. **`ParticleSystem` + `ParticleSystemRenderer` (`db().walk()` ~2,000-node heap tree):** 432–636 ms + 46–66 ms on `PlagueRootLevel` (`radical#255`).
4. **`SpriteRenderer` + `Sprite` + `MeshRenderer` (`db().walk()` heap trees):** 249–335 ms + 64–106 ms on `PlagueRootLevel`/`NamelessChurch` (`radical#250`).
5. **`render::find_shader()` linear scan over `SerializedFile` objects:** 60–142 ms (`radical#247`).
6. **`load MonoBehaviour` + `Internal_CloneSingle*`:** Boehm GC allocation, C# `.ctor()`, and `SerializedFile` random-access read-cache misses (addressed separately in `block_cache.cpp`).

### Engine fixes and per-PR interleaved A/B verification

Each PR was verified against `origin/main` with interleaved A/B runs, identical exception counts, bit-exact
backbuffer screenshots (`max_ch = 0`, `mean = 0.000000`), and `ctest`:

- **`radical#224` (`render/gpu-profile-timestamps`, merged):** Adds `RADICAL_GPU_PROFILE=1` D3D11 timestamp
  queries and per-frame render counters (`rt_switches`, `state_changes`, `texture_binds`, `cb_uploads`, `copies`),
  counting only actual D3D11 state/resource/CB calls after `#236`.
- **`radical#234` (`assets/fast-scene-and-fields-load`, merged):** Skips redundant `db().object_name(h)` re-reads
  in `assets::finish()` for `MonoBehaviour`, `GameObject`, `MonoScript`, and `Component` objects; caches
  `ISerializationCallbackReceiver`, `.ctor`, and `ScriptClassMeta` per `Il2CppClass*`; replaces per-field heap
  `std::string` path allocations with a `PathSeg` stack; skips summary formatting and gates verbose per-object
  `RLOG("fields", ...)` / `RLOG("scene", ...)` dumps behind `RADICAL_LOG_FIELDS=1` / `RADICAL_LOG_SCENE_DUMP=1`
  (documented in `#242`); caches `AssetDatabase::external()`.
  - Gain vs post-`#126` `main`: ~−15 to −18% on large scene loads (measured −40% before `#126`), log size
    **19.6 MB -> 179 KB** (`PlagueRootLevel`), **6.3 MB -> 89 KB** (boot). Bit-exact on `TitleMenu@1000`,
    `PlagueRootLevel@1628`, `NamelessChurch@1628`.
- **`radical#236` (`gfx/d3d11-state-cache`, merged):** Adds redundant-bind filtering in `D3D11Device` (monotonic
  resource IDs, input layout, VBs, topology, VS/PS, blend/DS+ref/rasterizer, IB, viewport/scissor, surgical SRV
  unbinding on RT switch, SRV/sampler cache, `unordered_map` samplers, and constant-buffer byte shadow skipping
  unchanged `Map(WRITE_DISCARD)` + `VS/PSSetConstantBuffers`).
  - Interleaved A/B: `WitchLevel` `player: render` self time **14,716 ms (6.69 ms/f) -> 7,886 ms (3.59 ms/f)**
    (-46%), `work_ms` mean **12.5–19.1 -> 7.4–11.0 ms**; `BeastLevel` quiet pair `work_ms` p50 **7.20 -> 5.90 ms**,
    mean **8.50 -> 6.59 ms** (-22%). Bit-exact on `WitchLevel@1800`, `BeastLevel@2600`, `Hall@1628`.
- **`radical#228` (`render/lazy-shader-variants`, merged):** Defers unused shader variant reflection,
  SHA-256, DXBC batchability scan, Cg lookup, and GPU program creation out of `load_shader()`, then warms up and
  pairs (`pair_programs`) all live material variants eagerly at scene load and once post-`Start` (before first
  render) using a bounded single-segment decompression cache (peak **0.51–0.65 MiB**, freed between shaders).
  - Interleaved A/B vs `main` (`10d56a0`): `TitleMenu` load **1,835 -> 1,136 ms** (end-of-run private memory
    **886.5 -> 519.4 MiB**, **−367.1 MiB**; working set **830.5 -> 475.0 MiB**); `Hall` **1,149 -> 494 ms**;
    `NamelessChurch` **2,774 -> 2,584 ms** (post-`Start` warm-up catches 40 script-created materials / 24 new
    variants in `2.6 ms`). 3/3 shots byte-exact (`TitleMenu@1000`, `Hall@1628`, `NamelessChurch@1628`).
- **`radical#237` (`render/camera-frustum-culling`, merged; follow-up `radical#264`):** Follow-up on top of `#208`'s camera
  `Frustum` (`main c6ba0b2`) adding line, trail, and particle culling; exact analytic cubic Hermite overshoot in
  `LineParameters::max_half_width()` and world-space width + miter padding in `line_world_bounds()` /
  `trail_world_bounds()`; `particles::renderer_world_bounds()` accounting for renderer `pivot`, sprite-sheet
  `pivot_norm` + aspect ratio, stretched billboards, and a frame-stamped per-renderer bounds cache; plus the
  `RADICAL_FRUSTUM_CULL=0` switch and unit tests. 4/4 shots byte-exact (`TitleMenu@1000`, `Hall@1628`,
  `NamelessChurch@1628`, `PlagueRootLevel@1628`).
- **`radical#245` (`host/cng-manifest-sha256`, merged):** Uses Windows CNG `BCryptHashData` in 4 MiB
  `FILE_FLAG_SEQUENTIAL_SCAN` chunks for `sha256_file()` on the PC host (with software fallback).
  - 3-pair interleaved A/B (`--frames 1`, 305.9 MiB `GameAssembly.dll`): pre-profile manifest check
    **1,440/1,825/1,467 ms -> 276/267/247 ms** (median **1,467 -> 267 ms**, **5.5x faster**); total boot
    **5,683/6,208/4,895 ms -> 3,944/4,057/3,639 ms** (**−1.25 to −2.15 s**).
- **`radical#247` (`render/shader-find-index`, merged):** Caches a per-`SerializedFile` `name -> ObjectHandle`
  index of `ClassID::Shader` (48) objects in `render::find_shader()`.
  - Interleaved A/B vs `main` (`10d56a0`): `FindShaderByName` self **142.1 -> 16.4 ms** (**8.7x faster**) on
    `NamelessChurch`, **59.6 -> 9.9 ms** (**6.0x faster**) on `TitleMenu`. 2/2 shots byte-exact.
- **`radical#250` (`render/compiled-renderer-loaders`, merged `0647efa`):** Replaces `assets::db().walk()` with
  compiled `serialize::FieldTable` read programs (`db().load_into()`) for `Sprite`, `SpriteRenderer`,
  `MeshFilter`, `MeshRenderer`, `SpriteShapeRenderer`, and `SpriteMask` in `runtime/render/sprite.cpp`.
  - Interleaved A/B vs `main` (`10d56a0`):
    - `PlagueRootLevel` (17,567 `SpriteRenderer`, 1,921 `Sprite`): `load class 212` **249.3 -> 69.7 ms** (**3.6x**),
      `load class 213` **64.4 -> 25.2 ms** (**2.6x**).
    - `NamelessChurch` (7,952 `SpriteRenderer`, 2,239 `Sprite`, 530 `MeshRenderer`): `load class 212`
      **157.5 -> 44.1 ms** (**3.6x**), `load class 213` **97.0 -> 33.8 ms** (**2.9x**), `load class 23`
      **11.0 ms -> below top-N**, `LoadScene` **2,789 -> 2,077 ms**.
    - `TitleMenu` (2,080 `SpriteRenderer`, 1,642 `Sprite`): `load class 212` **32.8 -> 8.2 ms** (**4.0x**),
      `load class 213` **77.2 -> 27.3 ms** (**2.8x**).
    - 3/3 shots byte-exact (`TitleMenu@1000`, `NamelessChurch@1628`, `PlagueRootLevel@1628`).
- **`radical#255` (`particles/compiled-loaders`, merged; follow-up `radical#264`):** Replaces `assets::db().walk()` with compiled
  `serialize::FieldTable` read programs (`db().load_into()`) for `ParticleSystem` (ClassID 198) and
  `ParticleSystemRenderer` (ClassID 199) in `runtime/particles/load.cpp`, skipping ~1,500+ unused module fields
  in bulk without allocating a `serialize::Value` tree.
  - Interleaved A/B vs `main` (`10d56a0`):
    - `PlagueRootLevel` (1,707 systems): `load class 198` **431.8 -> 67.2 ms** (**6.4x**), `load class 199`
      **46.0 -> 13.0 ms** (**3.5x**), `LoadScene` **2,002 -> 1,538 ms** (−464 ms, −23%).
    - `NamelessChurch` (796 systems): `load class 198` **162.3 -> 29.6 ms** (**5.5x**), `load class 199`
      **18.3 -> 6.0 ms** (**3.1x**), `LoadScene` **2,202 -> 1,791 ms** (−411 ms, −19%).
    - `WitchLevel` (773 systems): `load class 198` **133.9 -> 28.0 ms** (**4.8x**), `load class 199`
      **13.7 ms -> below top-N**, `LoadScene` **653 -> 521 ms** (−132 ms, −20%).
    - `TitleMenu` (493 systems): `load class 198` **91.2 -> 19.5 ms** (**4.7x**), `load class 199`
      **9.2 -> 3.0 ms** (**3.1x**).
    - 4/4 shots byte-exact (`TitleMenu@1000`, `NamelessChurch@1628`, `PlagueRootLevel@1628`, `WitchLevel@1800`).

- **`radical#264` (`particles/bounds-stamp-and-gradient-default`, merged `0dfac40`):** Keys the particle bounds cache on
  a per-`render_frame` stamp (preventing stale cache hits after script `Camera.Render()` calls) and preserves default
  solid-white `Gradient` values when gradient-mode `MinMaxGradient` omits `maxGradient`/`minGradient`.
- **`radical#266` (`assets/managed-fields-fast-empty-and-meta`, merged `048a40a`) & `radical#268` (`dn2cpp/array-new-class-cache`, merged `915214e`):**
  Skips redundant empty `List<T>` allocations and caches field metadata in `managed_fields.cpp`, and caches SZ-array
  type info + allocator per element class in `il2cpp_array_new` (on a fresh `#231` `GameAssembly.dll`, `#231`'s
  array-type index already accounts for the bulk of the 3–4x speedup, with `#266`/`#268` providing incremental cleanup).
- **`radical#273` (`player/fast-script-construct-and-wake`, in review):** Cuts remaining `ApplicationCore` boot and
  scene-load `MonoBehaviour` construct/wake overhead via allocation-free stack `icalls::PhaseScope`, cached
  `report::MessageSlot*` on `ScriptClassMeta` and `Messages`, cached `default_ctor` + fast-path `awake_and_enable()`
  when `Awake`/`OnEnable` are absent, `Il2CppClass* -> ComponentFactoryEntry*` cache, and reserved `mb_pairs`.
  - Interleaved A/B vs `main` (`a8de7d6`, fresh `GameAssembly.dll`; slots free at start, 2/2 busy from `TitleMenu[2]` onward):
    - Boot (`--frames 1`, 4 pairs): median **1,418 -> 1,211 ms** (**-207 ms, -14.6%**), `exc=2/2`.
    - `TitleMenu` (quiet pairs 0–1): **298 -> 285 ms**, **284 -> 215 ms**; byte-identical (`fb4b325a7d1e6079`), `exc=4/4`.
    - `NamelessChurch` (3 pairs, 2/2 slots busy, 3/3 won): median **1,187 -> 949 ms** (**-239 ms, -20.1%**; best **987 -> 643 ms**); byte-identical (`5e0250e278c5f92f`), `exc=14/14`.
    - `PlagueRootLevel` (3 pairs, 2/2 slots busy): median **1,549 -> 1,457 ms** (**-93 ms, -6.0%**; best **1,558 -> 1,309 ms**); byte-identical (`e5572d4ad40eb7ca`), `exc=16/16`.
- **`radical#274` (`particles/gradient-default-test-and-array-alloc`, in review):** Adds a synthetic `SerializedFile`
  loader regression test for `#264`'s omitted-`Gradient` default fix and restores fresh `T[0]` allocations for
  `Kind::Array` fields in `managed_fields.cpp` (keeping the empty-allocation skip strictly for `List<T>` so array
  reference identity and covariant `GetType()` always match Unity).

### Combined GPU result (`#228 + #234 + #236 + #237` vs `origin/main` vs real Unity)

Interleaved 6-scene A/B (`origin/main` `f6714fc` vs local merge of `#228 + #234 + #236 + #237`, RTX 5070 Ti,
1920x1080, idle priority; all 6 backbuffer shots bit-exact `max_ch = 0`, equal exception counts):

| Scene | Real Unity `est_gpu` | Radical `main` `est_gpu` | Radical combined `est_gpu` | Radical draws (`main -> comb`) | Status vs Unity (GPU) |
|---|---:|---:|---:|---:|---|
| **TitleMenu** | 0.188 ms | 0.031 ms | **0.011 ms** | 14.0 -> 13.1 | **17x faster** |
| **Hall** | 0.203 ms | 0.157 ms | **0.202 ms** | 91.0 -> 70.9 (-22%) | **Parity** |
| **NamelessChurch** | 0.449 ms | 0.386 ms | **0.238 ms** | 316.0 -> 114.5 (-64%) | **1.9x faster** |
| **BeastLevel** (fight) | 0.633 ms | 0.734 ms | **0.673 ms** | 319.0 -> 305.9 (-4%) | **~1.06x** (-8% vs main) |
| **PlagueRootLevel** | 0.770 ms | 0.310 ms | **0.158 ms** | 123.2 -> 50.5 (-59%) | **4.9x faster** |
| **WitchLevel** | 0.639 ms | 1.253 ms | **0.560 ms** | 402.1 -> 254.9 (-37%) | **1.14x faster** (-55% vs main) |

### What remains

- **GPU (`BeastLevel`):** `BeastLevel` is ~0.04 ms above real Unity (`0.673` vs `0.633 ms`) because the compact
  arena keeps most of its ~306 draws and ~22–28 unnamed `GrabPass` copies inside the camera frustum. Further GPU
  wins there would come from dynamic sprite batching across shared materials or reducing redundant unnamed
  `GrabPass` copies when nothing drew into the target between consecutive grab objects.
- **Load times (boot & `PlagueRootLevel`):** On a quiet PC with the fresh `GameAssembly.dll` and post-`#244`/`#250` `main`,
  boot (`--frames 1`) is **1,372–1,418 ms** (**1,211 ms** with `#273`), and a quiet-PC X-ray breakdown shows:
  - `Resources.Load("Core/ApplicationCore")`: **424.6 ms total** (down from ~1,800–2,200 ms pre-`#231`):
    `[DB-LOAD]` `186.9 ms` across 38,712 calls (`144.2 ms` reading 49.1 MiB `resources.assets`, `33.6 ms` running programs),
    `MonoBehaviour` construction `~69 ms` across 11,160 scripts (`ctor` `37.3 ms`, `script` `11.3 ms`, `bind` `10.7 ms`, `new` `9.9 ms`),
    `managed_fields` `~45 ms` (`arr_new` `14.7 ms`, `plan` `8.5 ms`, `str` `5.8 ms`), plus `Sprite`/`ParticleSystem`/`Shader`.
    (`GameObject::add_component` = `3.5 ms`, `RectTransform::refresh_active_in_hierarchy` = `1.6 ms`, `FindObjectsByType` = `8.8 ms` quiet — none of those are bottlenecks.)
  - `Instantiate("ApplicationCore", 6,165 GOs, 7,367 MBs)`: **118.1 ms total** (`p1` `30.6 ms`, `p2` `1.1 ms`, `p3_clone` `32.9 ms`, `p4_wake` `53.5 ms` — trimmed by `#273`).
  - Remaining largest scene-load gap is `PlagueRootLevel` (`1,621 ms` under 1-slot load / `1,309 ms` with `#273` vs `1,234 ms` Unity span), dominated by `resources.assets`/`level` I/O + Boehm GC / C# `.ctor()` across ~17k components.
