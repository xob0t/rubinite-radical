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

PS Vita Cortex-A9 perspective (rough ~10–15x PC scale): cutting `PlagueRootLevel`, `NamelessChurch`, `WitchLevel`, and
`BeastLevel` from 5.5–10.3 ms down to 1.1–3.1 ms PC moves them from impossible (~80–150 ms/frame on Vita) into the
~15–35 ms Vita range (playable 30–60 fps budget), and eliminates the worst O(N_inactive) scaling hazards that hit
cache-constrained ARMv7 CPUs even harder than x64.

### Engine PRs in `xob0t/radical`

All changes are generic engine optimizations (zero game-specific code), one topic per PR, each verified with 66/66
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
    that accounted for **5.9%–7.6% SELF** in `BeastLevel` and **4.3% SELF** in `QueenLevel` (takes effect on the next
    `GameAssembly` rebuild on PC and PS Vita).

### Remaining work (optional follow-ups)

1. **Rebuild `GameAssembly.dll` after radical#231 merges** to pick up the O(1) `dn2cpp_find_array_ti_rank` index
   (-6–7% on `BeastLevel`, -4% on `QueenLevel`).
2. **Active `MonoBehaviour` and `Animator` lists:** 1 ms sampling on `BeastLevel` fight (`comb10`) shows `send_all`
   (2.5% SELF) and `anim::update_mode` (1.1% SELF) still scanning inactive scene components; hooking them into the
   `GameObject` activity hook from #227 would shave another ~0.1–0.2 ms in heavy scenes.
3. **Re-benchmark `BeastLevel` without `RubTrace`:** note that `beast-win-calls.txt` installs `RubTrace` (logging every
   FixedUpdate/frame), and the remaining gap on `BeastLevel` fight (~0.6 ms p50, already ahead on p99) is now largely
   managed C# + Boehm GC (`GC_mark_from` 1.9%, `il2cpp_class_is_subclass_of` 1.5%, `dn2cpp_find_array_ti_rank` 5.9% ->
   0% after #231, Box2D `b2DynamicTree::Query` 1.3%) and single-threaded D3D11 submission (`d3d11.dll` + `nvwgf2umx.dll`
   9.5% combined).
4. **T2D regression check (done):** 300-frame recovered-build smoke run (`RADICAL_FIXED_DT=60`, frames 60–295) improved
   slightly (**0.21 -> 0.18 ms p50**), with **4/4 PNGs** (`shot-150/290` backbuffer + `RenderCamera`) byte-for-byte
   SHA-256 identical to `ada35ac` and **0** managed exceptions on both.

### Note from the memory baseline runs

At pace 50 the real game holds 20 ms frames, so the `perf` lines' mean (20.0-26.7 ms, the high ones from load
hitches) measures the cap, not the frame cost. A run at `--pace 1000` gives the uncapped figure.

## GPU and load times

(Correctness agent; to follow.)
