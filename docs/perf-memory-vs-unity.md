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

(Neon agent.)

At pace 50 the real game holds 20 ms frames, so the `perf` lines' mean (20.0-26.7 ms, the high ones from load
hitches) measures the cap, not the frame cost. A run at `--pace 1000` gives the uncapped figure.

## GPU and load times

(Correctness agent; to follow.)
