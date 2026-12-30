# Rubinite's Browser VPK Builder

A static web page (`web/`, deployed at **[https://xob0t.github.io/rubinite-radical/web/](https://xob0t.github.io/rubinite-radical/web/)**) that builds a self-contained, VitaShell-installable `Rubinite.vpk` (`~600 MiB`, data inside `app0:/data`, ~1.2 GB free while installing, ~600 MB installed) 100% locally in a Chromium browser from the player's own Steam PC copy. Nothing is uploaded, and zero game binaries, game assets, or encrypted files are hosted.

## How the Browser Builds Each Part

- **PS Vita executable (`eboot.bin`) — 100% in-browser AOT:** The site supports the newest Steam build pinned in `recovered/game-pack.json` (`27284952`). After verifying `Rubinite.exe`, `UnityPlayer.dll`, `globalgamemanagers`, every pinned managed DLL, and all BuildSettings scenes (`level0..level50`), `web/aot_rub_worker.js` downloads Radical's verified open-source `aot-toolchain-v2` (`llvm.wasm.gz`, `vita-elf-create.wasm`, `headers.tar.gz`, `sdk-2d.tar.gz`, `bcl-win-11.tar.gz`) plus `RubAotWasm` (`.NET 11` Browser WASM), runs Rubinite's 18 Cecil passes, compiles its 5 replacement assemblies (`Unity.Postprocessing.Runtime`, `RubCompat`, `Unity.2D.SpriteShape.Runtime`, `Unity.2D.Animation.Runtime`, `Coffee.UIParticle`) with Roslyn, runs `Bind` checks, transpiles to C++17 via `RadicalDn2Cpp` (`--dn2cpp-trim-reflection`), compiles all C++ TUs in parallel Web Workers (`llvm.wasm` + `createBrowserCompilePool`), links via `ld.lld --target2=rel` against `sdk-2d.tar.gz`, and packages `eboot.bin` via `vita-elf-create.wasm` → `relpack.js` → `fself.js`.
- **First-launch shader jobs (`cg-jobs.bin`):** Generated client-side from the player's `Rubinite_Data` + open-source `base/builtin-cg.json` + `base/cg/` by Radical's `tools/web-builder/cg_jobs.py` (990 jobs). On first launch, Radical compiles shaders once on the Vita via `libshacccg.suprx` and caches them under `ux0:data/radical-game/RUBI00001/`.
- **Texture substitution pack (`tools/textures/texture_build.py`):** Built locally in Pyodide (pure-Python UnityPy, Pillow, and Radical's `tools/texture-subst/texture_fallback.py` for Unity Crunch and BC1/BC3 fallback, with V8-JIT `tools/web-builder/dxt.js` for 4×4 `DXT1`/`DXT1A`/`DXT5`) across up to `min(4, floor(hardwareConcurrency / 2), floor(deviceMemory / 2))` parallel Web Workers (with automatic 1-worker fallback):
  1. Sharded 2-pass `audit_sprite_textures`.
  2. LPT-scheduled parallel texture packing (`part-<i>`), `strip_inline` cuts, FMOD `events.json` (+ unplayed `.bank` pruning), `skins.tsv`, and tutorial video extraction.
  3. Zero-recompression merge & SHA-256 verification of `manifest.bin` + `textures.bin` + `radical-textures.required`, plus VideoClip tail trimming on `resources.resource`.
- **LiveArea & Trophies:** `stage_web.py` downloads and SHA-256-verifies Steam store images (`recovered/livearea.json`) into `web/base/store/` and stages `trophies.json` + `trophy_icons.zip`. The browser composes LiveArea (`tools/rubinite_livearea.py`) and packs `TROPHY.TRP` (`tools/rubinite_trophies.py`, [trophies.md](trophies.md)).
- **Data layout:** Stored uncompressed in 32-bit ZIP (`zip_stream.js`) under `app0:/data` (with `app0:/typetrees`, `cg/`, `cg-jobs.bin`, and `data/radical-first-use.txt`).

## Zero-Encryption Format-3 Open-Source Base

Zero game binaries, zero game assets, and zero encrypted files are served under `web/base/`. Both `scripts/vita/stage_web.py --verify-base` and `web/vpk.js` strictly forbid `eboot.bin`, `plan.json`, `cg-jobs.bin`, `shader-cache*`, `il2cpp_data/`, and `.enc` files, enforce exact `store/` and `cg/` allowlists against `livearea.json` and `cg/cg-programs.txt`, and verify every file by size and SHA-256 against `base-manifest.json`.

## Staging, Verification & Deployment

**GitHub Pages deploy (`.github/workflows/web-builder.yml`):** Automatically builds and deploys on matching path changes pushed to `main` (and on manual `workflow_dispatch`):

1. Runs Radical's `tools/web-builder/tests` and Rubinite's `recovered/tests/test_web_builder.py` + `node --check`.
2. Publishes `tools/web-aot/RubAotWasm.csproj` (`.NET 11` Browser WASM).
3. Downloads Radical's pinned open-source `aot-toolchain-v2` release (`llvm.wasm.gz`, `vita-elf-create.wasm`, `headers.tar.gz`, `sdk-2d.tar.gz`, `bcl-win-11.tar.gz`) and generates Unity `6000.3.23f1` type-tree schema.
4. Runs `scripts/vita/stage_web.py --assemble-site`, `--stage-open-base`, and `--verify-base`.
5. Uploads and deploys `site/` to GitHub Pages.

### Timing and resource use

The build log uses local clock time on every line. It reports the elapsed time from selecting the game folder to readiness and a separate duration for writing the VPK. Time spent in the save picker is excluded. The builder reuses verified Cg sources when saving and checks the other archive inputs before packing starts.

The site compiles the open-source .NET translator to WebAssembly during publication. The player's assemblies are processed locally. On desktops reporting at least 8 GiB of memory and eight logical CPUs, the builder loads the translator and reads the DLLs while resolving AOT roots. Translation then runs alongside data preparation. Other devices run these stages consecutively. The managed worker transfers its output and exits before Clang starts. Large desktops use up to eight Clang workers, with one per two reported logical CPUs. Other devices use at most four workers, subject to the memory limit. The coordinator scans the texture inventory and builds shader jobs during the first sprite audit. It prepares LiveArea art and trophies while the helpers pack textures. A single-worker build runs these steps in sequence. DLL reads are limited to eight at a time and retain assembly order. The translator releases each generated file from its virtual filesystem as it transfers the output. Clang instantiates shared templates when building the precompiled header, keeping the existing ARM optimization level. The log reports header, parallel compilation and link times separately.

**Local staging and serving:**

After publishing `tools/web-aot/RubAotWasm.csproj` and downloading the pinned `aot-toolchain-v2` assets + `6000.3.23f1.bin` schema (as in `.github/workflows/web-builder.yml`), assemble the site, stage and verify the open base, and then serve it over localhost (blocking):

```powershell
$env:RADICAL_ROOT = "<radical>"
python -I scripts/vita/stage_web.py --assemble-site work/web-site `
    --stage-open-base work/web-site/web/base `
    --aot-toolchain-dir <toolchain-dir> --rub-aot-wasm-dir <rub-aot-wasm-dir>
python -I scripts/vita/stage_web.py --verify-base work/web-site/web/base
python -I scripts/vita/stage_web.py --out work/web-site --serve
```

**Local tests:**

```powershell
$env:RADICAL_ROOT = "<radical>"
python -I -B -m unittest discover -v -s recovered/tests -p test_web_builder.py
foreach ($f in @('app.js','worker.js','aot_rub_worker.js','pyrun.js','video.js','vpk.js')) { node --check "web/$f" }
node --check tools/web-aot/rub_aot_wasm.mjs
```

## Tutorial and skill-book videos

The coordinator reads each VP8 WebM range from the original Steam files before discarding the video streams from the VPK. WebCodecs decodes one clip at a time. OffscreenCanvas produces 360-pixel-wide JPEGs at 12 fps for the same indexed `.rvid` format as the native exporter. The pinned build has 13 clips and 1,232 frames. A failed decode stops the build so a blank tutorial cannot pass as a completed package.

Parallel builds do this while helpers pack textures. Serial builds finish the videos first. The Node headless tool uses local FFmpeg for decoding because Node lacks WebCodecs.

## Full browser check

After staging and verifying the site, run the shared check from the port checkout with a local copy of the game. This exercises folder selection, translation, data conversion, ARM compilation and saving to a temporary file. It checks the VPK and prints its SHA-256 digest without launching the game.

```sh
python -m pip install playwright
python -I ../radical/tools/web-builder/check_web.py --site work/web-site --game "<game folder>" --channel msedge
```

Use the directory passed to `--assemble-site` for `--site`. Substitute `--channel chrome` to use Chrome.
