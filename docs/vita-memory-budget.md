# Rubinite on the PS Vita: where the memory goes (desk study, 2026-12-05)

This is a memory budget for `RUBI00001` (Rubinite, dn2cpp ARMv7) built from what was already on disk: the linker map
of the last console build, the logs of the 2026-12-04 console and Vita3K runs, the game's serialized files, and one
new PC run. Nothing ran on a console, the Vita host or Vita3K for it. A figure marked *est.* is derived, and the text
says how. Every other figure was measured.

## Current Vita heap default (2026-12-15)

The ARMv7 wrapper defaults to 160 MiB. Use `--vita-heap-mb` to override it. The earlier 128 MiB choice came from
short, single-level runs. Newlib reserves the whole block at startup. Radical measures the unused part beyond the
arena for background reads because holes inside the arena may be too small for a contiguous allocation.

A console playtest across PlagueRoot, the hub and repeated Beast challenges reached 127.4 MiB taken. At the last
sample before a texture decode failed, about 81 MiB was live. A shorter 13,500-frame run with the large decode
buffer moved off the C heap reached 120 MiB taken with 114 MiB of kernel user memory still free at its lowest sample.
Both peaks leave less than the 32 MiB that Radical keeps free for other allocations when reading ahead.

A 160 MiB heap leaves 32.6 MiB beyond the observed 127.4 MiB peak. It costs 32 MiB of kernel user space on every
launch. A fresh console Beast benchmark with this setting and the deferred prewarm change kept at least 78 MiB of
kernel user memory free in the frame samples. The long session can still grow beyond that earlier peak. The figures
below describe earlier builds.

## Summary

- **User memory is 365 MiB** in extended mode (`ATTRIBUTE2=12`). Measured: Vita3K, which doesn't count the eboot,
  reports 109 MiB free at start beside a 256 MiB C heap.
- **The eboot and the process take 86 MiB before `main`.** The console reports 87 MiB free with a 192 MiB heap and
  24 MiB free with 256 (365 - 192 - 87 = 86). 74.5 MiB of that is the eboot's loaded segments.
- **The C heap is reserved whole at start.** Whatever the game doesn't use of it is lost to the GC and GXM. At
  TitleMenu the game uses 123 MiB of the 192.
- **TitleMenu fits with about 15 MiB to spare and Intro with about 7** (192 MiB heap). Both are derived from Vita3K
  runs plus the console's measured offsets: no console run has reached TitleMenu yet.
- **PlagueRootLevel doesn't fit as it is.** It has 228k live objects on PC, against 84k at TitleMenu (master scenes
  included). Its C heap alone is *est.* 210-250 MiB.
- **The biggest single item in the C heap is the asset database's object index: about 50 MiB** for the 728k objects
  of the 104 data files, held from start to exit. An engine-side compaction could free 35 MiB of it.
- **The eboot is 91% dn2cpp output, and 79% of that is metadata, not code.** Generated code is 12.3 MiB; metadata,
  dispatch tables and string literals are 54 MiB. Radical's engine is 2.8 MiB.
- **26 MiB of physically contiguous memory (`phycont`) stays unused for the whole run, and CDRAM has 74 MiB free at
  TitleMenu.** Both are headroom that main memory could use.

## Update (2026-12-06, Round 3): Vita heap right-sizing (`256 → 128 MiB`), gameplay sweep, and headroom budgets

### Why `VITA_HEAP_MB = 256` fails on real hardware

On real PS Vita hardware (extended memory mode, Radical `main` + `#271`), keeping `VITA_HEAP_MB = 256` leaves **51.0 MiB** of kernel user memory free at `start` (`39.0 MiB` after `engine init`), while `TitleMenu` only uses **53.6 MiB** of the C heap (**69.3 MiB** peak taken, **~187 MiB idle**). Once Boehm GC (`39.7 MiB`: `20.0 MiB` in `phycont` + `19.7 MiB` in user memory) and GXM LPDDR allocate at `TitleMenu`, kernel user memory hits **0.0 MiB** and GXM fails with:

```
W gxm      LPDDR: sceKernelAllocMemBlock(8160 KiB) failed: 0x80024302
E gxm      out of LPDDR memory for 8160 KiB
```

### Measured Vita3K heap-size sweep across the four heaviest gameplay routes

Built from Radical Round 2 + `main` (`#228` lazy shader variants included, ARMv7 dn2cpp, `--dn2cpp-trim-reflection`, `-O2`, incremental GC 3 ms slices, `--vita-test-controls`) and executed in Vita3K (`RADICAL_MEM_LOG=1`, `RADICAL_FIXED_DT=50`, 3,500 frames per run) using the real gameplay routes (`RubCompat.RubTrace.LoadLevel` + `play.txt` / `beast-fight.txt`, not bare `load-scene`):

| Heap (`--vita-heap-mb`) | Route (3,500 fr, 0 exc) | Live objects | Peak C heap used | Peak C heap taken | C-heap arena headroom | Peak GC heap | Peak CDRAM | Peak LPDDR | Min Vita3K kernel user free | Min CDRAM free | Min `phycont` free |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 192 | `PlagueRootLevel` (`play.txt`) | **227,683** | 85.5 | 101.5 | 90.5 | 47.7 | 42.2 | 29.9 | 97.3 | 58.0 | 6.0 |
| 192 | `NamelessChurch` (`play.txt`) | 153,551 | 78.3 | 85.8 | 106.2 | 48.1 | 34.1 | 25.9 | 101.4 | 58.0 | 6.0 |
| 192 | `MirrorRoom` (`play.txt`) | 145,445 | 71.0 | 85.7 | 106.3 | 48.1 | 34.0 | 24.9 | 101.4 | 42.0 | 6.0 |
| 192 | `BeastLevel` (`beast-fight.txt`) | 103,137 | 67.7 | 71.1 | 120.9 | 48.1 | 36.2 | 25.9 | 101.4 | 58.0 | 6.0 |
| 144 | `PlagueRootLevel` (`play.txt`) | 227,683 | 85.7 | 101.7 | 42.3 | 47.6 | 42.2 | 29.9 | 145.4 | 58.0 | 6.0 |
| **128** | **`PlagueRootLevel` (`play.txt`)** | **227,683** | **84.6** | **101.8** | **26.2** | **47.6** | **42.2** | **29.9** | **161.4** | **58.0** | **6.0** |
| **128** | **`NamelessChurch` (`play.txt`)** | **153,551** | **78.3** | **82.2** | **45.8** | **47.6** | **34.1** | **25.9** | **165.4** | **58.0** | **6.0** |
| **128** | **`MirrorRoom` (`play.txt`)** | **145,445** | **71.0** | **84.2** | **43.8** | **48.1** | **34.0** | **24.9** | **165.4** | **42.0** | **6.0** |
| **128** | **`BeastLevel` (`beast-fight.txt`)** | **103,137** | **67.7** | **71.8** | **56.2** | **47.6** | **36.2** | **25.9** | **165.4** | **58.0** | **6.0** |
| 112 | `PlagueRootLevel` (`play.txt`) | 227,683 | 85.4 | 99.0 | **13.0** *(below 16 MiB audio reserve)* | 47.7 | 42.2 | 29.9 | 177.3 | 58.0 | 6.0 |

### Chosen default: `VITA_HEAP_MB = 128` and subsystem headroom budgets

- **Why `128 MiB` (and not `112` or `144`):**
  - `ClipAudio` yields read-ahead priming when `c_heap_free_bytes()` (`heap_size - mallinfo.arena`) drops below its `16 MiB` reserve (`runtime/audio/clip.cpp`). At `112 MiB`, `PlagueRootLevel` leaves only `13.0 MiB` of arena headroom (and only `~5 MiB` when combined with `#271`'s `+8 MiB` block cache).
  - At **`128 MiB`**, all four heaviest gameplay routes pass 3,500 frames with 0 managed exceptions, 0 dry audio grains, and 0 stop-the-world full GC pauses (`p90` stop `3.46 ms`). Even `PlagueRootLevel` (`227,683` live objects) retains **26.2 MiB** of arena headroom (**43.4 MiB** used headroom) — still above the `16 MiB` audio reserve even with `#271`'s `+8 MiB` block cache (`~18 MiB` arena headroom before Round 3 C-heap cuts land, and `~29–39 MiB` after).
  - Lowering `VITA_HEAP_MB` from `256 → 128` returns **+128 MiB** straight to real-console kernel user memory (`51.0 → 179.0 MiB` free at `start`).
- **Subsystem memory budgets on real PS Vita (`VITA_HEAP_MB = 128`, *est.* from console `51.0 MiB` free at `256`):**
  - **C heap (`newlib`):** **128.0 MiB** reserved. Worst-case gameplay (`PlagueRootLevel`): `84.6 MiB` used / `101.8 MiB` taken (`26.2 MiB` arena headroom).
  - **Boehm GC heap:** Peaks at **47.6–48.1 MiB** across all four heaviest routes (`20.0 MiB` in `phycont` keeping the `6.0 MiB` reserve, plus `27.6–28.1 MiB` in kernel user memory). **Budget: 64 MiB** (`20 MiB` `phycont` + `44 MiB` kernel user, giving `+16 MiB` growth margin).
  - **GXM LPDDR:** Peaks at **29.9 MiB** in `PlagueRootLevel` (`24.9–25.9 MiB` in `BeastLevel`/`NamelessChurch`/`MirrorRoom`). **Budget: 40 MiB** (kernel user, giving `+10 MiB` margin).
  - **GXM CDRAM:** Peaks at **42.2 MiB** in `PlagueRootLevel` (`58.0 MiB` free); `MirrorRoom` reaches the lowest CDRAM free at **42.0 MiB**. **Budget: 70 MiB** of `112 MiB` total (keeping `>= 42 MiB` free).
  - **Real-console kernel user free (*est.*) at `VITA_HEAP_MB = 128`:**
    - `start`: `51.0 + 128.0 =` **~179.0 MiB** free.
    - `TitleMenu`: `179.0 - 12.0 (engine init) - 19.7 (GC user) - 16.0 (LPDDR) =` **~131 MiB** free (vs `0.0 MiB` OOM at `256 MiB`).
    - `PlagueRootLevel`: `179.0 - 12.0 (engine init) - 27.6 (GC user) - 29.9 (LPDDR) =` **~109.5 MiB** free (and still **~83 MiB** free even if GC and LPDDR simultaneously hit their `44 + 40 MiB` headroom budgets).

### Round 3 attribution: what remains in the C heap (`55.8 MiB` at `TitleMenu`) and GC heap (`41.9 MiB` live)

1. **C heap at `TitleMenu` (Vita3K frame 899 post-`#228`: `55.8 MiB` used / `57.7 MiB` taken):**
   - Already tracked by `stats.cpp` (`36.5 MiB`): `objects` **13.33 MiB** (84,672 objs), `asset_index` **11.11 MiB** (728,172 objs across 104 files — **9.43 MiB / 84.9% is 51 eagerly-opened `level*` scene files with 0 external references**), `read_caches` **4.00 MiB**, `assets_tables` **2.50 MiB**, `object_tables` **1.93 MiB**, `asset_types` **1.60 MiB** (**~1.2 MiB from eagerly-opened `level*` files**), `schemas` **1.20 MiB**, `audio` **0.55 MiB**, `wrappers` **0.12 MiB**.
   - Previously unattributed delta (`~19.3 MiB` Vita3K, measured directly on PC and scaled to ARM32):
     - `ShaderData` (`56` shaders, `8,432` variants, `7,770` deferred): **9.08 MiB** on PC (`~7.5–8.5 MiB` Vita3K) — `ProgramVariant` structs (`5.34 MiB`), per-variant `Deferred` structs (`1.30 MiB`) + per-variant copied `std::vector<std::string> keyword_names` (`1.97 MiB`), plus compressed `ShaderBlob`s.
     - `dn2cpp_radical` bridge (`il2cpp_init`): **5.08 MiB** on PC (**3.50 MiB** measured on Vita3K) — `9,436` `Il2CppClass` x `264 B` (`2.52 MiB` PC; only `278` are dynamic yet all carry inline `dyn_*` strings), `g_name_to_class` (`1.11 MiB` incl. `0.46 MiB` copied `.rodata` names), `g_ti_to_class` + `g_td_to_type` + `Il2CppType` (`1.17 MiB`).
     - `Tilemap` (`tiles` + `index` hash map): **2.36 MiB** on PC (`~1.8 MiB` Vita3K) at `TitleMenu`.
     - `texture_pack` / `texture_subst` manifest: **0.80 MiB** measured on Vita3K.
     - `AnimatorRuntime`: **0.72 MiB** PC (`1,080` runtimes at `TitleMenu`) / **1.84 MiB** PC (`2,609` runtimes in `PlagueRootLevel`).
     - `managed_fields` `FieldPlan` + callback cache: **0.60 MiB** PC (`TitleMenu`) / **0.74 MiB** PC (`PlagueRootLevel`).
2. **Boehm GC live-object census (post full `GC_gcollect()` on PC):**
   - `TitleMenu`: `55.16 MiB` total (`32.35 MiB` live marked, `17.22 MiB` free HBLKs, `5.40 MiB` unmarked slots).
   - `PlagueRootLevel`: `63.16 MiB` total (`41.89 MiB` live marked, `15.24 MiB` free HBLKs, `5.79 MiB` unmarked slots).
   - Over **80% of live GC bytes** is genuine game UI/TextMeshPro/font data (`UnityEngine.UI.Image` `3.81 MiB` + `UnityEvent`/`InvokableCallList`/`PersistentCallGroup` `~6.2 MiB`, `TextMeshProUGUI`/`RubyTextMeshProUGUI` + per-instance TMP stacks + 20k font glyphs `~10.6 MiB`, vertex/color arrays `~3.8 MiB`). Zero engine wrapper leaks (`managed.cpp` keep-alive table = `0.54 MiB`).
   - Top generic engine-side GC cuts identified:
     1. **Empty + duplicate serialized strings:** `7,917` empty `System.String` objects (`0.24 MiB` headers + `PTRFREE` buffers) + `21,189` duplicate non-empty strings (`~2.24 MiB`, e.g., `"UnityEngine.Object, UnityEngine"` x1,715, `"SetActive"` x872, I2.Loc metadata, `"Master.bank"` x597).
     2. **Empty `T[]` / `List<T>` arrays:** `30,334` 0-length arrays in `PlagueRootLevel` (`0.92 MiB`; `20,214` `PersistentCall[]`, `4,319` `Material[]`, `2,205` `ParamRef[]`).

---

## Update (2026-12-06): after Radical Round 1 & Round 2 (measured ARMv7 eboot & Vita3K)

Engine-side cuts from Radical Round 1 (`#199`–`#217`, merged to `main`) and Round 2 (`#232`, `#235`, `#239`, `#241`, `#243`, stacked on `main` `10d56a0`, top of stack `28eb6bd`) were built into a real ARMv7 Vita VPK (`RUBI00001`, `--dn2cpp-trim-reflection`, `--vita-heap-mb 192`, `-O2`, incremental GC 3 ms slices, `--vita-test-controls`) and measured in Vita3K (`RADICAL_MEM_LOG=1`, `RADICAL_FIXED_DT=50`). Every eboot, relocation, PC, and Vita3K figure below is **measured directly**; only the console-derived free-memory translation (and full-gameplay additive delta on `PlagueRootLevel`) is marked *est.*

### Measured ARMv7 eboot & relocations (`size.txt`, `relpack.json`)

| Metric | 2026-12-04 baseline | 2026-12-06 measured (`28eb6bd`) | Change |
|---|---|---|---|
| `.rodata` | 54.33 MiB | **29.26 MiB** (`30,676,928` B) | **-25.07 MiB (-46.1%)** |
| `.text` | 15.88 MiB | **13.87 MiB** (`14,542,896` B) | **-2.01 MiB (-12.7%)** |
| `.ARM.exidx` + `.ARM.extab` | 2.48 MiB | **1.96 MiB** (`2,051,792` B) | **-0.52 MiB (-21.0%)** |
| `.data` (incl. `dn2cpp_roots`) | 1.04 MiB | **0.78 MiB** (`821,870` B) | **-0.26 MiB (-25.0%)** |
| `.bss` | 0.74 MiB | **0.75 MiB** (`784,512` B) | +0.01 MiB |
| **Loaded segments (`loads[0]+loads[1]` `memsz`)** | **74.48 MiB** | **46.62 MiB** (`48,885,616` B) | **-27.86 MiB (-37.4%)** |
| **Unpacked type-0 relocation table** | 5.57M / **63.75 MiB** | **2.95M / 33.72 MiB** (`35,358,684` B) | **-30.03 MiB (-47.1%)** |
| **Packed relocations (`relpack`)** | **5.54 MiB** | **3.80 MiB** (`3,985,940` B, 0 crowded) | **-1.74 MiB (-31.4%)** |
| **`eboot.bin` (compressed SELF) / `.vpk`** | **20.3 MiB** | **15.56 MiB** / **15.20 MiB** | **-4.74 MiB (-23.3%)** |

- **Under the console relocation limit even before packing:** unpacked relocations dropped from `63.75 MiB` (which exceeded the real Vita console's ~52 MiB type-0 relocation limit) down to **33.72 MiB** (`2,946,557` entries, **~18 MiB below** the limit before `relpack`, and **3.80 MiB** packed).
- **What drove the -27.86 MiB eboot reduction:**
  - `radical#212` split 6,114 lines of `--probe` diagnostics out of `radical_runtime` into `radical_probes`.
  - `radical#232` compacted `_rad_*` metadata descriptors (`RadicalClassDesc` 76 B, `MethodDesc`/`FieldDesc` 24 B, `TypeDesc` 16 B on ARMv7) and switched to 3-arg invokers and lazy `Il2CppClass::fields`/`methods`.
  - `radical#235` auto-strips unused `UnityEngine.UIElements` / UI Toolkit interop (P4, dropping transpiled C++ from 432 files / 554 MiB to **321 files / 420 MiB**), narrows `HasRuntimeDispatchInterface`, drives `CachedInvokableCall<T>` from `persistent-calls.tsv`, and trims struct/state-machine method tables.
  - `radical#239` packs static-`typeof` metadata into `md_record_*`, omits `virtualmethods_*` and `itfmethods_*` under `--trim-reflection`, pools `md_ptr_*` per metadata chunk TU, and leaves unused synthetic array interfaces marked `DN2CPP_TF_METADATA_STRIPPED`.

### Measured Vita3K runs (`RADICAL_MEM_LOG=1`, 192 MiB C heap, incremental GC 3 ms)

Both runs executed with `RESULT exit 0` against the staged slim data (`728,172` indexed objects in 104 files). Note that `PlagueRootLevel` was entered via `test-calls` `frame 900 load-scene 23` (loading the level directly at 183,315 objects / 50,816 GameObjects, without `ApplicationCore.LoadLevel`'s additive gameplay-controller objects that bring the PC survey run to 227,700 objects / 62,446 GameObjects — ~44k extra objects, *est.* +8–10 MiB C heap and +4–8 MiB GC on ARMv7).

| Checkpoint / Metric (MiB) | 2026-12-04 baseline (Vita3K) | 2026-12-06 `TitleMenu` (1500 fr, 0 exc) | 2026-12-06 `PlagueRootLevel` (`load-scene 23`, 1550 fr) |
|---|---|---|---|
| `start`: C heap used / kernel user free | 0.5 / 109 (256 heap) | **0.5** / **173.0** (192 heap) | **0.5** / **173.0** (192 heap) |
| after asset DB (`texture substitution pack`): C heap used | ~50 | **18.6** (20.0 taken) | **18.6** (20.0 taken) |
| after `il2cpp_init`: C heap used / `phycont` free | — / 26.0 | **22.1** / **22.0** | **22.1** / **22.0** |
| after `engine init`: C heap / GC / LPDDR / user free | — / — / — / 95.5 (256 heap) | **23.1** / **0.8** / **1.0** / **163.5** | **23.1** / **0.8** / **1.0** / **163.5** |
| **End of run: C heap used / peak taken (of 192 MiB)** | **123** (TitleMenu) / *est. 210–250* (Plague) | **58.0 used / 63.7 peak** (128.3 idle) | **75.3 used / 92.9 peak** (99.1 idle) |
| Breakdown: `asset_index` + `asset_types` + `read_caches` + `schemas` | ~50 + ... | **17.91** (`11.11 + 1.60 + 4.00 + 1.20`) | **17.91** (`11.11 + 1.60 + 4.00 + 1.20`) |
| Breakdown: `assets_tables` + `object_tables` | — | **2.50 + 1.93** (59,938 moved) | **2.50 + 4.15** (158,708 moved) |
| Breakdown: `objects` (count, B/obj) | — | **12.98** (84,610 objs, 161 B/obj) | **31.71** (183,315 objs, 181 B/obj) |
| **GC heap (total / used)** | 37.7 (TitleMenu) | **36.3 / 35.0** (20.0 in `phycont`) | **44.3 / 37.2** (20.0 in `phycont`) |
| **GXM CDRAM used / free** | 20.8 / 74.0 | **20.9 / 74.0** | **43.2 / 58.0** |
| **GXM LPDDR used (peak)** | 16.0 | **16.0** | **29.9** |
| **`phycont` free (6 MiB reserve kept by `#217`)** | 26.0 | **6.0** | **6.0** |
| **Vita3K kernel free user main memory (192 MiB heap)** | 105.6* (at 256 heap) | **126.5** | **102.6** |

- **Engine C heap cuts (`#199`–`#217`, `#241`, `#243`):**
  - **Asset database index (`#200`, E1):** `~50 MiB → 11.11 MiB` (`ObjectInfo` 16 B + binary-searched sorted path IDs), bringing post-DB C heap from ~50 MiB down to **18.6 MiB** (**-31.4 MiB**).
  - **Scene objects & tables (Round 1 `#201`–`#216` + Round 2 `#241` `PropValue` 120→32 B x64 / 104→24 B ARMv7 with array-capacity reuse + `#243` ref-counted interned `CompactName`, `Object` 88→64 B x64 / 68→48 B ARMv7, `PointerSet` 70% load 1.5× growth, paged instance-ID tables):**
    - On PC (`RADICAL_MEM_LOG=1`, frame 1499, excl. GC, 13/13 screenshots byte-identical across 5 scenes, 0 managed exceptions): `TitleMenu` **46.9 MiB** (w/ 4 MiB `#126` `read_caches`), `NamelessChurch` **66.1 MiB**, `PlagueRootLevel` (full 227,700 objs) **79.4 MiB** (`objects` 46.31 MiB, `object_tables` 9.74 MiB; interned `CompactName` alone cut ~61k heap blocks / -1.8 MiB on `PlagueRootLevel` and ~29k blocks on `NamelessChurch`).
    - On 32-bit ARMv7 (Vita3K): `TitleMenu` dropped from **123 MiB → 58.0 MiB used / 63.7 MiB peak** (**-65 MiB / -52.8%**), and `PlagueRootLevel` measured **75.3 MiB used / 92.9 MiB peak** (vs *est.* 210–250 MiB before Round 1).
- **GC arena in `phycont` (`#217`, E2):** verified live in Vita3K — `phycont` dropped from `26.0 → 6.0 MiB`, confirming **20.0 MiB** of Boehm GC heap moved out of main memory while preserving the exact **6.0 MiB** `phycont` reserve.

### Console main-memory budget derived from Vita3K measurements (*est.*)

Using this study's measured Vita3K→console formula (`console_free = vita3k_free - (eboot_loaded + 11.5) + (192 - console_heap) - 5.5`) with the measured eboot loaded size **46.62 MiB** (`eboot + pre-main process = 58.1 MiB`, down from `86.0 MiB`):

| | `TitleMenu` (192 MiB heap) | `PlagueRootLevel` `load-scene 23` (192 MiB heap) | `TitleMenu` (128 MiB heap) | `PlagueRootLevel` `load-scene 23` (128 MiB heap) |
|---|---|---|---|---|
| Vita3K measured `kernel free: user` (192 MiB heap) | **126.5** | **102.6** | **126.5** | **102.6** |
| eboot (`46.62` measured) + pre-`main` process (`11.5`) (*est.*) | -58.1 | -58.1 | -58.1 | -58.1 |
| console vs Vita3K `engine init` delta | -5.5 | -5.5 | -5.5 | -5.5 |
| heap reduction (`192 → 128`) | 0 | 0 | +64.0 | +64.0 |
| **Console main memory left (*est.*)** | **~62.9 MiB** | **~39.0 MiB** *(~25–30 full gameplay)* | **~126.9 MiB** | **~103.0 MiB** *(~90–95 full gameplay)* |
| C heap peak taken / headroom (measured) | **63.7** / 128.3 idle | **92.9** / 99.1 idle | **63.7** / 64.3 idle | **92.9** / **35.1 idle** *(~25 full gameplay)* |
| CDRAM free (measured) | **74.0** | **58.0** | **74.0** | **58.0** |
| `phycont` free (measured, `#217` reserve) | **6.0** | **6.0** | **6.0** | **6.0** |

**Takeaways for the next real-console run:**
- At **192 MiB** heap, `TitleMenu` rises from **~15 MiB → ~63 MiB** free main memory and uncut `PlagueRootLevel` moves from **OOM (0 free + C-heap overflow)** to **~39 MiB** free (`~25–30 MiB` with full additive gameplay objects) with ~99 MiB of unused C heap.
- At **128 MiB** heap, uncut `PlagueRootLevel` still has **~35 MiB of measured C-heap peak headroom** (`~25 MiB` with full additive gameplay objects) while leaving **~103 MiB** (`~90–95 MiB` full gameplay) of free main memory on console. Once verified on real hardware, **128 MiB** is a strong candidate for the port's default `VITA_HEAP_MB`.
- **Status of ranked cuts in Section 4:** `E1` (`#200`), `E2` (`#217`), `E4` (`#201`–`#216`, `#241`, `#243`), `E6` (`#232`, `#239`), and `P4` (`#235`) are implemented and measured above. `E3` (LPDDR→CDRAM), `P2` (scene cuts), `P3` (pool caps), `P5` (`--no-root-all`), and `E7` (`-Os`/ILDiet) remain available as further headroom if needed after real-console verification.

---

The sections below preserve the original 2026-12-05 pre-Round-1 baseline measurements for reference.

## What was measured

| Source | What it gives |
|---|---|
| The 2026-12-04 console build: `size.txt`, `radical_vita_game.map` (312 MiB), `build.log`, `provenance.json` | the eboot's sections and every input section with its object file (radical `ee2ba3e`, a local build with the #122 and #126 drafts; heap 192, `-O2`, `--dn2cpp-trim-reflection`, stop-the-world GC) |
| Console runs `20261204-183518`, `-200458` (heap 256) and `-205537` (heap 192) | `I mem` lines: C heap, GC heap, GXM, the kernel's free user / CDRAM / phycont memory, at start, after the asset database, after `il2cpp_init` and after engine init. Run 3 reached frame 168 after a 1156 s start-up, so before TitleMenu |
| Vita3K runs `20261204-161944`, `-180500`, `-181620` (heap 256) | `frames.tsv` with the memory columns per frame, the full `I mem` lines every 300 frames and at the end: GameStartup, TitleMenu, Intro |
| The install's 105 serialized files | object counts per file and class (header parse, `work/` script) |
| PC run of PlagueRootLevel (this study) | `RADICAL_MEM_LOG=1` lines at GameStartup, TitleMenu and in the level: objects, GC heap, textures (Radical main `c98c71c`, this repo's x64 dn2cpp GameAssembly at `a0679b2`, `RADICAL_FIXED_DT=50`, the survey's warp and play route, 3000 frames) |
| rubinite-vita's `docs/performance.md` (Unity 2018.2 port, MIT) | the same game's scene objects and its scene cuts on a console |

Vita3K's free-memory figure doesn't count the eboot. A Vita3K figure translates to the console as: console free =
Vita3K free - 86 + (Vita3K heap - console heap) - 5.5. The 5.5 MiB is what the console takes in engine init beyond
Vita3K: its free memory drops 19 MiB from start to engine init (87 to 68), Vita3K's 13.5 (109 to 95.5).

## 1. The eboot

### Sections

| Section | MiB |
|---|---|
| `.rodata` | 54.33 |
| `.text` | 15.88 |
| `.ARM.exidx` + `.ARM.extab` | 2.48 |
| `.data` | 1.04 |
| `.bss` | 0.74 |
| **loaded in all** | **74.48** |

The text segment the host logs is 76,237,984 bytes (72.7 MiB: code, read-only data and unwind tables). The file
(`eboot.bin`) is 20.3 MiB compressed. Its relocations were 5.57M entries, 63.75 MiB unpacked and 5.54 MiB packed
(`tools/vita/relpack`). They sit outside the loaded segments.

### By origin

| Origin | MiB | Share |
|---|---|---|
| dn2cpp output: metadata, type infos, dispatch tables (`.rodata`, `.data`) | 46.23 | 62.1% |
| dn2cpp output: method code | 12.32 | 16.5% |
| C string literals, merged by the linker (mostly dn2cpp's: 8.9 of the 9.2 MiB before the merge) | 7.78 | 10.4% |
| Radical's engine (`radical_runtime` and its own libraries) | 2.84 | 3.8% |
| dn2cpp output: unwind tables | 2.25 | 3.0% |
| newlib, libstdc++, SDK stubs | 0.85 | 1.1% |
| dn2cpp's native runtime | 0.68 | 0.9% |
| libvorbis (the encoder too: the FSB5 Vorbis setup headers are rebuilt with it at run time) | 0.62 | 0.8% |
| alignment | 0.50 | 0.7% |
| Boehm GC | 0.19 | 0.3% |
| Box2D, LZ4, xxHash | 0.21 | 0.3% |

### dn2cpp's output by kind

The tables the generated code needs whatever is in them, pooled for every type (MiB):

| Kind | MiB | What it is |
|---|---|---|
| merged string literals | 7.78 | names in the dispatch tables (`"Finalize"`, `"ToString"`, ...), messages |
| `md_name_pool` | 5.89 | the metadata's name pool |
| `md_native_*` | 4.00 | native method tables of the engine classes (`md_native_methtab_*`, parameter pools) |
| `md_ptr_*` | 3.97 | pointer tables into the metadata (4 bytes and a relocation each) |
| `virtualmethods_*` | 3.77 | per-type virtual method targets |
| `ti_*` | 3.09 | type infos |
| `itfmethods_*` | 2.69 | interface dispatch rows |
| `md_display_*` | 2.65 | display names and tokens |
| `md_record_methtab_*` | 2.21 | method tables |
| Radical's `_rad_methods_*`, `_rad_cls_*`, `_rad_fields_*`, `_rad_td_*` | 3.98 | the class, field and method descriptors Radical's runtime reads |
| `constraint_*` | 1.39 | generic constraints |
| field getters and setters (code) | 1.32 | `fldget_*`, `fldset_*` |
| `itfspool_*` | 1.00 | interface slot pools |
| the rest of `md_record_*` (delegates, fields, reflection, parameters, properties, constructors) | 3.96 | |

### By assembly

Code and per-type tables attributed to the managed type they belong to (a generic instantiation goes to its first
non-BCL argument's assembly, `List<PlagueRootBody>` to Assembly-CSharp). 30.9 MiB can be attributed. The pooled
tables above (25.4 MiB of `.rodata`), the merged strings and the unwind tables (37.4 MiB in all) can't, so the last
column spreads them in proportion (x2.21). Read it as an upper bound of what dropping the assembly would give.

| # | Assembly | Kind | Code MiB | Tables MiB | Direct MiB | With its share of the pools, MiB |
|---|---|---|---|---|---|---|
| 1 | BCL (System.Private.CoreLib and friends) | runtime library | 1.91 | 5.28 | 7.20 | 15.9 |
| 2 | Assembly-CSharp | game | 1.73 | 3.16 | 4.90 | 10.8 |
| 3 | UnityEngine.UIElementsModule | Unity module | 0.97 | 2.65 | 3.63 | 8.0 |
| 4 | UnityEngine.CoreModule | Unity module | 0.56 | 1.65 | 2.21 | 4.9 |
| 5 | Assembly-CSharp-firstpass | game | 0.86 | 0.62 | 1.49 | 3.3 |
| 6 | Unity.TextMeshPro | Unity package | 0.59 | 0.67 | 1.27 | 2.8 |
| 7 | dn2cpp's managed runtime (`Dn2Cpp.Runtime`) | runtime | 0.10 | 1.10 | 1.20 | 2.7 |
| 8 | InControl | plugin | 0.69 | 0.45 | 1.14 | 2.5 |
| 9 | UnityEngine.UI | Unity package | 0.31 | 0.61 | 0.92 | 2.0 |
| 10 | UniTask | plugin | 0.39 | 0.45 | 0.84 | 1.9 |
| 11 | Cinemachine | plugin | 0.37 | 0.44 | 0.81 | 1.8 |
| 12 | UnityEngine.TextCoreTextEngineModule | Unity module | 0.30 | 0.35 | 0.65 | 1.4 |
| 13 | UnityEngine.PropertiesModule | Unity module | 0.24 | 0.37 | 0.61 | 1.4 |
| 14 | FMODUnity | plugin | 0.16 | 0.31 | 0.47 | 1.0 |
| 15 | DOTween | plugin | 0.32 | 0.14 | 0.47 | 1.0 |
| 16 | Unity.Timeline | Unity package | 0.12 | 0.27 | 0.39 | 0.9 |
| 17 | RubCompat | game (this port) | 0.14 | 0.20 | 0.34 | 0.7 |
| 18 | Sirenix.OdinInspector.Attributes | plugin | 0.05 | 0.16 | 0.21 | 0.5 |
| 19 | UnityEngine.IMGUIModule | Unity module | 0.10 | 0.11 | 0.21 | 0.5 |
| 20 | Febucci.TextAnimator.Runtime | plugin | 0.07 | 0.12 | 0.19 | 0.4 |
| 21 | UnityEngine.AnimationModule | Unity module | 0.02 | 0.16 | 0.18 | 0.4 |
| 22 | UnityEngine.Physics2DModule | Unity module | 0.02 | 0.15 | 0.18 | 0.4 |
| 23 | Unity.2D.Tilemap.Extras | plugin | 0.06 | 0.11 | 0.17 | 0.4 |
| 24 | UnityEngine.TextCoreFontEngineModule | Unity module | 0.05 | 0.12 | 0.17 | 0.4 |
| 25 | PugTool | game | 0.07 | 0.09 | 0.16 | 0.3 |
| 26 | UnityEngine.PhysicsModule | Unity module | 0.02 | 0.11 | 0.13 | 0.3 |
| 27 | UnityEngine.TextRenderingModule | Unity module | 0.02 | 0.08 | 0.10 | 0.2 |
| 28 | UnityEngine.ParticleSystemModule | Unity module | 0.01 | 0.09 | 0.10 | 0.2 |
| 29 | UnityEngine.UIModule | Unity module | 0.01 | 0.06 | 0.08 | 0.2 |
| 30 | UnityEngine.AudioModule | Unity module | 0.01 | 0.07 | 0.07 | 0.2 |

By group: Unity modules 8.7 MiB direct (19.2 with pools), BCL 7.2 (15.9), the game's own assemblies 6.9 (15.2),
plugins 4.3 (9.6), Unity packages 2.6 (5.7), dn2cpp's managed runtime 1.2 (2.7).

UI Toolkit, which Rubinite doesn't use, comes in as a chain: UIElementsModule, PropertiesModule,
TextCoreTextEngineModule, IMGUIModule and InputForUIModule are 5.2 MiB direct (11.4 with pools); TextCoreTextEngine
may have to stay if TextMeshPro reaches it. The likely root is
UnityEngine.UI's UI Toolkit interop (`PanelEventHandler`, `PanelRaycaster`, the `EventSystem`'s panel code), compiled
whole because the pack's assemblies are rooted whole (dn2cpp's default `rootAll`). Not yet checked method by method.

### What the build options would save

- **`--trim-reflection`**: already on in this build, so it saves nothing more. Without it, Radical's tables would list
  every method of every `UnityEngine.*Module` class.
- **The #150 split** puts the class, field and method tables in their own units for build caching. The tables stay the
  same size: no saving.
- **`--no-root-all`** (only Unity lifecycle methods, serializable types and preserve-list entries as roots): the
  rooted assemblies (game, plugins, packages) are 13.8 MiB direct. If 30-40% of plugin and package code is
  unreachable and 10-20% of the game's, that is *est.* 3-5 MiB direct, 7-11 MiB with pools. Rubinite calls methods
  by name (UnityEvents, animation events, `Invoke`, `SendMessage`, the behaviour trees), so it needs a preserve list
  built from the scenes and the game's string calls first. The bench VPK (`recovered/bench_vpk.py`) already builds
  that way.
- **Dropping assemblies or chains**: the UI Toolkit chain, *est.* 5-11 MiB. Sirenix's attributes, 0.2-0.5. InControl's
  device profiles beyond the Vita pad and the keyboard, *est.* 1-2.
- **dn2cpp's ILDiet** (the build passes `--no-ildiet`): applies to the BCL's 7.2 MiB direct, *est.* 2-5 MiB if it
  trims a third. Not tried.
- **`-Os` for cold generated code**: 12.3 MiB of generated code. Thumb-2 `-Os` is typically 10-20% smaller than
  `-O2`, so `-Os` everywhere but the hot methods gives *est.* 1-2 MiB.
- **Index-encoded metadata in dn2cpp** (name-pool offsets instead of `md_ptr_` slots, 2-byte indices in the dispatch
  rows, dropping `virtualmethods_` where a vtable is enough): `md_ptr_` + `virtualmethods_` + `itfmethods_` +
  `_rad_*` are 14.4 MiB, mostly 4-byte pointers. *est.* 6-10 MiB, plus a smaller relocation table.

### Changes since the measured build

The measured build predates radical #134, #135, #150, #156, #157, #162, #168 and #170 and this repo's #18-#22.

| Change | Effect on memory |
|---|---|
| #156 roots more methods | +1.3% GameAssembly on x64 |
| #135 incremental GC (the pack's `vita.gc_time_slice_ms` is now 3) | dn2cpp's write barrier at every reference store into the heap: more code. Incremental collection also leaves floating garbage, so the GC heap grows, *est.* +10-20% |
| #134 GC roots | the static roots are the 1.8 MiB `dn2cpp_roots` section: mark time only |
| #157 meshes, #168 SpriteShape (with this repo's #21) | small: PC Rubinite holds 0.03 MiB of mesh data at TitleMenu, 0.01 in PlagueRoot. SpriteShape geometry matters in MirrorRoom and the hub only |
| #162 GrabPass, #170 HDR, PPv2 (#18, #22) | none on the Vita: GrabPass is off there, HDR is 8-bit, PPv2 off by default |

Across those changes the x64 GameAssembly went from 306.8-312.2 MB (2026-12-04 builds) to 319.5 MB (radical
`4fa85dd`), +2.4-4.1%. Applied to the eboot, *est.* +2-3 MiB, plus the write barriers once the Vita build enables
them.

## 2. Runtime pools

Main memory (the 365 MiB) holds the C heap's reservation, the GC heap's kernel blocks, GXM's LPDDR blocks, thread
stacks and system modules. CDRAM (112 MiB free at start) and phycont (26 MiB free at start) are separate pools.

### The C heap (newlib, reserved whole at start)

Measured on the console (`I mem` lines; the same in all three runs and on Vita3K):

| Step | C heap used, MiB | Growth |
|---|---|---|
| start | 0.5 | |
| asset database open + texture substitution manifest | 48.6-51.0 | +50 |
| `il2cpp_init` (dn2cpp: type registry, statics, interned strings) | 56.1-58.6 | +7.6 |
| texture pack step (none: Rubinite names no LoadImage pack) | 57.0-59.4 | +0.8 |
| engine init (GXM, audio, shaders) | 57.1-59.6 | +0.2 |

From Vita3K (heap 256; `frames.tsv` and `I mem`):

| Point | Live objects | C heap used / taken, MiB | GC heap (used), MiB | GXM CDRAM used, MiB | GXM LPDDR used, MiB |
|---|---|---|---|---|---|
| GameStartup, frame 0 (master scenes and Resources loaded) | 64,504 | 106.4 / 107.3 | 29.7 (26.8) | 0.2 | 6.0 |
| TitleMenu (frame 1599) | 84,163 | 123.1 / 124.7 | 37.7 (37.2) | 20.8 | 16.0 |
| Intro, after Select Mode (frame 1799) | 82,081 | 128.4 / 135.1 | 45.7 (40.3) | 27.3 (peak 29.3) | 14.0 |

**The asset database's index, about 50 MiB.** `--game` opens all 104 files at start and indexes their 728,172 objects:
`SerializedFile::objects_` (one 32-byte `ObjectInfo` each, 22 MiB) and `by_path_id_` (an `unordered_map<int64,
uint32>`: a 16-byte node plus newlib's 8-byte header and a 4-byte bucket each, about 25 MiB). With the type trees
and the substitution manifest (0.3 MiB on disk) that is the +50 MiB. It doesn't depend on the scene. The objects by
file:

| File | Objects | Scene |
|---|---|---|
| level23 | 115,945 | PlagueRootLevel |
| resources.assets | 74,688 | |
| level4 | 64,153 | NamelessChurch (hub) |
| level35 | 53,332 | MirrorRoom |
| level31 | 29,134 | Garden |
| level27 | 23,470 | WitchLevel |
| level1 | 18,242 | TitleMenu |
| the other 98 | 349,064 | |

By class: 202k GameObjects, 163k MonoBehaviours, 152k Transforms, 64k SpriteRenderers, 50k RectTransforms, 34k
CanvasRenderers.

**Scene objects: 750-840 bytes of C heap per live object** (32-bit). (C heap - 59.6) / live objects is 0.73 KiB at
GameStartup, 0.74 at TitleMenu and 0.84 at Intro. This covers the engine object, the deserialized fields (a
MonoBehaviour keeps its raw remainder), components and render state.

**Audio** isn't in these figures. The Vita3K runs used `RADICAL_FIXED_DT=1` (frame-driven), which leaves the clip
read-ahead off. A real-time run lets clip read-ahead take up to 40 MiB of the C heap (16 MiB of it for primes), but
only while 16 MiB stays free (`runtime/audio/audio.cpp`, `clip.cpp`). It fills idle heap and gives way under
pressure.

**Readable textures' CPU copies** are in the C heap. Texture2D CPU was 0.5 MiB at TitleMenu and 5.3 at Intro
(Vita3K), and 6.2 in PlagueRoot on PC (the same textures: readable ones are never substituted).

**The texture pack's 64 MiB console budget doesn't apply.** Rubinite uses texture substitution, whose textures are
decoded into GXM memory. It names no LoadImage pack ("no texture pack (none named)").

### The GC heap (Boehm, its own kernel blocks)

| Point | GC heap, MiB | used, MiB | Source |
|---|---|---|---|
| GameStartup | 29.7 | 26.8 | Vita3K; console run 3 the same (26.8 at frame 168) |
| TitleMenu | 37.7 | 37.2 | Vita3K |
| Intro | 45.7 | 40.3 | Vita3K |
| PlagueRootLevel, in the fight | *est.* 50 | *est.* 46 | PC 61.8 / 50.0-56.5, times 0.80-0.84 (the Vita / PC ratio of GC used at GameStartup and TitleMenu: 26.8 / 33.3 and 37.2 / 44.1) |

Boehm grows its heap and never gives it back. The live set is what matters: 51.5 MiB allocated in a 1800-frame
Vita3K run, 7 collections of 37-97 ms (stop-the-world).

### GXM, CDRAM and phycont

- **CDRAM** (a separate pool): 112 MiB free at start, 90 after engine init (the display's 3 x 960x544 and the first
  16 MiB block), 74 at TitleMenu and Intro. Textures and render targets go there first: Texture2D 10.4 MiB (19.4 at
  Intro), render textures 20.3 MiB (15.8). GXM CDRAM in use was 20.6-20.8 MiB at TitleMenu and 27.3 at Intro.
  PlagueRoot *est.* about 58 MiB for textures, render targets and buffers. PC holds 161 MiB of Texture2D and 137 of
  render textures there, which scale by TitleMenu's Vita / PC ratios (10.4 / 124.1 and 20.3 / 73.7) to 13.5 + 37.7.
  That fits in CDRAM.
- **LPDDR** (main memory): vertex, index and depth buffers, and textures when CDRAM is full. 14-16 MiB, in 4 MiB
  blocks.
- **phycont**: 26 MiB free from start to end in every run. Nothing of Radical's uses it.

## 3. The budget

Console, heap 192 MiB, MiB. The TitleMenu and Intro columns come from Vita3K, translated with the console's
offsets. The PlagueRoot columns are *est.*

| | TitleMenu | Intro | PlagueRootLevel as it is (*est.*) | PlagueRootLevel with scene cuts (*est.*) |
|---|---|---|---|---|
| user memory, extended mode | 365 | 365 | 365 | 365 |
| eboot and process, before `main` | -86 | -86 | -86 | -86 |
| C heap, reserved whole | -192 | -192 | -192 | -192 |
| *of which used* | *123* | *128* | ***210-250: the heap runs out*** | *150-185* |
| boot: shader compiler, thread stacks, first GXM and GC blocks (console: 87 to 68 free) | -19 | -19 | -19 | -19 |
| growth after engine init: GC heap and LPDDR blocks | -53.5 | -61.5 | *-68* | *-64* |
| **main memory left** | **15** | **7** | **0, and the C heap overflows** | ***1-4*** |
| CDRAM free | 74 | 74 | *about 40* | *about 45* |
| phycont free (unused) | 26 | 26 | 26 | 26 |

The C heap for PlagueRoot comes two ways. (1) Per object: 228k live objects on PC (62k GameObjects, 47k
MonoBehaviours, objects pooled and instantiated included) at 0.75-0.84 KiB, plus the 59.6 MiB base, gives 229-250
MiB. (2) PC's private bytes: they grow 400 MiB from TitleMenu to PlagueRoot, less GPU memory, and the C heap's Vita /
PC ratio from GameStartup to TitleMenu is 0.22 (16.9 MiB on Vita3K against 79 on PC). That gives 123 + 88 = 211 MiB.

Scene cuts are rubinite-vita's `scene_rules.py`. It took PlagueRootLevel from 115,945 objects to 40,414 and freed 60
MiB in Unity 2018 on Windows. Here the same 75.5k objects at 0.75-0.84 KiB each come to about 57-63 MiB of C heap.

**Read across:**
- TitleMenu and Intro fit at 192 MiB, but with 64-69 MiB idle inside the C heap and only 7-15 MiB of main memory
  left. A busier menu, audio priming outside that heap, or a GC heap that grows during a load can cross that.
- The 256 MiB heap (still the port's default in `recovered/build.py`) leaves -49 to -57 MiB at TitleMenu: it can't
  work on a console. 192 has to become the default.
- PlagueRoot needs cuts on both sides: fewer objects (port), less C heap per object and index (engine), and the
  unused pools put to work.

## 4. Cuts, ranked

Port side first. The MiB are main memory a console run would gain in the scene named.

| # | Cut | Where | Saves, MiB | Effort |
|---|---|---|---|---|
| P1 | **Make 192 MiB the armv7 default heap** (`VITA_HEAP_MB` in `recovered/build.py`), and later right-size it to the heaviest scene's C heap + 20 MiB | port | 64 against 256; up to 40 more once the engine cuts land | trivial |
| P2 | **Scene cuts**: port rubinite-vita's `scene_rules.py` (MIT) to the shipped binary level files (the stager writes the cut `levelN` files; the rules, walker lists and checks carry over). PlagueRoot 116k to 40k objects, the hub 64k to 45k, MirrorRoom 53k to 30k, Garden 29k to 18k, Witch 23k to 15k | port (stage_data + a serialized-file writer) | PlagueRoot C heap 57-63, the hub 14-16, plus GC 2-5 per scene; the index -13 (199k fewer objects, every scene) | high: a binary scene writer, then each cut scene checked on PC |
| P3 | **Object pool caps**: every level instantiates its pool's `maximumCount` at start (PlagueRoot 15.6k objects, Ghost 21.4k, Guardian 20.2k). Cap them with counts from real fights | port (data rule on `Resources/objectpools`) | *est.* 5-12 in a fight | medium: needs pool counts from real fights (rubinite-vita's `-rub-pools` approach) |
| P4 | **Drop the UI Toolkit chain from the closure**: a Cecil pass removing UnityEngine.UI's UI Toolkit interop (`PanelEventHandler`, `PanelRaycaster`, `EventSystem`'s panel code), or rooting UnityEngine.UI by use instead of whole | port pass (+ maybe a dn2cpp-radical option) | eboot 5-11 | medium: first confirm the root, method by method |
| P5 | **`--no-root-all` with a preserve list** built from scenes, UnityEvents, animation events and the game's string calls | port pack + Radical's flag | eboot 7-11 (*est.*) | high: risky until a coverage run passes |
| P6 | **English-only fonts** (rubinite-vita's `font_rules.english_overlay`, MIT): atlases 6.0 to 2.4 MB in Unity, 3.6 MB per level (PlagueRoot 4.5, its boss name). Also the 9 MiB of readable TMP atlases if they're static | port (texture pack + fonts) | 3-5, CDRAM or C heap | medium |
| P7 | **InControl device profiles** beyond the Vita pad and the keyboard; Sirenix's attributes | port pass | eboot 1.5-2.5 | low |
| P8 | **Particle-shape CPU proxies** for the readable sprite sheets (Combustion_Debuff, ShapeTextureFollowSprite) | port | C heap 2-6 in burning fights | medium |

Engine side:

| # | Cut | Where | Saves, MiB | Effort |
|---|---|---|---|---|
| E1 | **Compact the asset index**: `ObjectInfo` from 32 to 16 bytes (`class_id` from the type, 16-bit type index, 40-bit offset), and `by_path_id_` as a sorted vector searched by binary search instead of an `unordered_map` (each file's path ids are written in order; check it, else sort once) | `runtime/serialize` (not frozen) | 35 (of ~50), in every scene | medium |
| E2 | **The GC heap in phycont**: try `SCE_KERNEL_MEMBLOCK_TYPE_USER_MAIN_PHYCONT_RW` first for the GC's 4 MiB arena blocks, then main memory (as rubinite-vita's `MainMem` pool did for Unity's heap) | `runtime/dn2cpp/gc/vita_platform.inc` | 26 of main memory | low-medium |
| E3 | **LPDDR to CDRAM where CDRAM has room**: 74 MiB of CDRAM is free at TitleMenu while LPDDR holds 14-16 MiB of buffers. Keep only what the GPU needs in LPDDR | `runtime/gfx/gxm/device_gxm.cpp` | up to 10-14 | low-medium |
| E4 | **Less C heap per scene object** (750-840 bytes now): look at each object's fixed cost first. The MonoBehaviour raw remainder, per-object `std::vector`s and maps, the object tables (3.9-4.1 MiB at TitleMenu, 14.8 in PlagueRoot on PC) | `runtime/core`, `runtime/serialize`, bindings | *est.* 20-30% of the scene part: TitleMenu 13-19, PlagueRoot 35-55 | high: profile first (a per-class allocation count in the `I mem` end line would show it) |
| E5 | **Grow the C heap on demand** instead of reserving it whole, so idle heap isn't lost to the GC and GXM. Or keep the fixed heap and size it per game from measurement (P1) | `hosts/vita` (newlib `_sbrk` over memory blocks) | the idle part: 64-69 at TitleMenu | medium |
| E6 | **Index-encoded dn2cpp metadata** (name-pool offsets, 2-byte dispatch indices, no `virtualmethods_` where the vtable is enough), already listed as the next relocation steps | `tools/dn2cpp-radical`, dn2cpp patch | eboot 6-10, relocations too | high |
| E7 | **ILDiet on the BCL** and **`-Os` for cold generated code** | `tools/recovered`, `hosts/vita/game.cmake` | eboot 2-5 and 1-2 | medium / low |

**A plausible order for PlagueRoot:** P1 + E1 + E2 + E3 take TitleMenu from 15 MiB free to about 15 + 26 + 10 = 51
MiB (E1's 35 MiB stays idle inside the heap until it is resized). With E1, PlagueRoot's C heap is *est.* 175-215
MiB: at 192 it still runs out unless P2 lands. P2 brings it to 115-155, so the heap can shrink to about 170 and
gives back 22 more. P4/P5/P6 are the next 10-25.

## 5. One boot check

A single console run that confirms the TitleMenu column and the fixed costs. Not run.

**Build.** Radical main with radical#122 (reflection for UnityEngine.Object classes under `--trim-reflection`) and
#126 (the descriptor pool), merged or applied locally. This repo's main.

```
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection \
    --vita-heap-mb 192
```

Keep `build.log`, `size.txt` and the map: `size.txt`'s loaded total against this study's 74.48 MiB measures the
growth since.

**Stage and run**, on Radical's console under its own lock (`AGENTS.local.md`). The slim data is already on that
console from 2026-12-04; `scripts/vita/stage_data.py --console` updates it if the data version changed.

```
python -I tools/vita-console/lock.py run vita-device "<you>: rubinite memory check" --wait 1800 -- \
    python -I tools/vita-console/run.py --host <console> game \
        --vpk <port>/work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk --out <port>/work/vita/console \
        --frames 1800 --seconds 2700 --clear-saves --input title-to-select-mode.txt \
        --env RADICAL_FIXED_DT=1 --env RADICAL_MEM_LOG=1 --env RADICAL_PROFILE=1 \
        --env RADICAL_RENDER_SHOT=700,1599,1799
```

`title-to-select-mode.txt` is the 2026-12-04 route (the pad doesn't drive the menus yet, Return does):

```
# TitleMenu -> Start Game -> Select Memory slot 1 -> New Game -> Select Mode -> Intro (RADICAL_FIXED_DT=1)
frame 1000 tap Return 4
frame 1200 tap Return 4
frame 1400 tap Return 4
```

`RADICAL_FIXED_DT=1` makes it comparable with the Vita3K runs (TitleMenu loads at about frame 640, Intro after the
last Return). `RADICAL_MEM_LOG=1` gives the full memory line every 300 frames. `RADICAL_PROFILE=1` times the
start-up: the `io: reopen` counter tells whether the 1156 s start-up was descriptor-pool churn. Pull `stall.txt` if
the watchdog fires.

**What to read** in `radical.log` and `frames.tsv`:

| Reading | Expected (this study) | Means |
|---|---|---|
| `I mem start: ... kernel free: user` | 87 MiB, less the eboot's growth (2-3) | the 86 MiB fixed cost and the 365 MiB total |
| `I mem texture substitution pack: C heap ... used` | 48-51 | the asset index |
| `I mem engine init: ... user` | 66-68 | the 19 MiB boot cost |
| `frames.tsv` `kernel_user_free_mib` at frame 1599 (TitleMenu) | 13-17 | the TitleMenu column |
| at frame 1799 (Intro) | 5-9 | the Intro column |
| `c_heap_used_mib` at 1599 / 1799 | 123 / 128 | the per-object cost, with the 32-bit eboot |
| `gc_heap_mib`, `lpddr_used_mib`, `cdram_used_mib` at 1599 | 37.7, 16, 20.8 | GC and GXM |
| `kernel_cdram_free_mib`, `I mem end: phycont` | 74, 26 | the unused pools (E2, E3) |
| the start-up line `frame 0 ended ... ms` and the profile's `io: reopen` | | the start-up, separately |

**Success:** `RESULT exit 0` with 1800 frames, the TitleMenu and Intro screenshots, and every reading within 3 MiB of
the expected value. A larger gap in the free memory with matching C heap and GC figures points at the system side
(modules, stacks), which a `--seconds`-long idle at the title would show. If the run dies, the last `I mem` and
`frames.tsv` row show which pool ran out.

## How it was measured

- **The map:** each input section of the map's memory map with its address, size and object file, summed per output
  section (the totals equal `size.txt`'s to the byte). Archives and object files give the origin. In dn2cpp's units,
  the section names give the symbol: the kind is its prefix (`md_name_pool`, `ti_`, `virtualmethods_`, ...), and the
  type is matched against the type tables of the 91 linked assemblies. For methods it comes from the
  `// Namespace.Type::Method` comment above each body in the generated C++, else from the mangled `this` parameter.
  The scripts are under `work/` (not tracked); a later doc can promote one to `tools/` if this is repeated.
- **Object counts:** the install's serialized-file headers (format 22, no embedded type trees): 728,028 objects in 105
  files, against the 728,172 the Vita log counts in the slim data's 104.
- **The PC run:** as in [survey-2026-12.md](survey-2026-12.md), `calls-PlagueRootLevel.txt` and `play.txt`, plus
  `RADICAL_MEM_LOG=1`, 3000 frames: TitleMenu at frame 683, PlagueRootLevel at 928.
