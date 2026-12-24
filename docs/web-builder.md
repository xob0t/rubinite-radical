# Rubinite's Browser VPK Builder

A static web page (`web/`, deployed at **[https://xob0t.github.io/rubinite-radical/](https://xob0t.github.io/rubinite-radical/)**) that builds a self-contained, VitaShell-installable `Rubinite.vpk` (`~575–600 MiB`, data inside `app0:/data`, ~1.2 GB free while installing, ~600 MB installed) directly in a Chromium browser from the player's own Steam PC copy. Nothing is uploaded and no toolchain is needed. Built on Radical's shared `tools/web-builder/` (`export_base.py`, `livearea.py`, `trp.py`, `zip_stream.js`, `worker_helpers.js`, `base_crypto.py`/`base_crypto.js`).

## How the Browser Builds Each Part

- **Game code & single Steam build:** The site supports one pinned Steam build (the newest entry in `recovered/game-pack.json`, currently `27284952`). The page verifies `Rubinite.exe`, `UnityPlayer.dll`, `globalgamemanagers`, and every managed DLL by SHA-256 before writing anything. The prebuilt ARMv7 `dn2cpp` `eboot.bin`, `shader-cache.bin`, `plan.json`, and `first-use.txt` live in the base encrypted with a key derived from the player's shipped DLLs.
- **Texture substitution pack (`tools/textures/texture_build.py`):** Built locally in Pyodide (pure-Python UnityPy + Pillow + `tools/textures/texture_codecs.py` for NumPy BC1/BC3 and Crunch decode). For single-level `DXT1`/`DXT1A`/`DXT5` textures divisible by 4, `web/dxt.js` encodes 4×4 blocks in V8 JIT directly from Pyodide memory. Every texture is checked against `plan.json` (format, size, mips, source SHA-256, and encoded SHA-256).
- **Parallel Web Workers:** After pin checks, work runs across up to `min(4, floor(hardwareConcurrency / 2), floor(deviceMemory / 2))` Pyodide workers (with automatic 1-worker retry on helper crash/OOM):
  1. Sharded 2-pass `audit_sprite_textures` (passing opaque JSON so 64-bit `path_id`s avoid JS `Number`).
  2. LPT-scheduled parallel texture packing (streaming LZ4-HC9 into `part-<i>` packs), single-read `strip_inline` cuts (13 files), and tables (`events.json`, `skins.tsv`, `videos.tsv`).
  3. Zero-recompression merge & SHA-256 verification of `manifest.bin` and `textures.bin`.
- **LiveArea & Trophies:** `stage_web.py` downloads and SHA-256-verifies Steam store images (`recovered/livearea.json`) into `web/base/store/` and stages `trophies.json` + `trophy_icons.zip` (`--offline-trophies` / `--store-images` supported for offline staging). The page never contacts Steam; `web/builder.py` composes LiveArea (`tools/rubinite_livearea.py`) and packs `TROPHY.TRP` (`tools/rubinite_trophies.py`, [trophies.md](trophies.md)).
- **Data layout:** Stored uncompressed in 32-bit ZIP (`zip_stream.js`) under `app0:/data` (with `app0:/typetrees` and `shader-cache.bin`). Console benchmarks show identical load times and 60 fps fight performance whether reading `app0:/data` or external `ux0:radical-data`.

## Encrypted Base (`base_crypto.py` / `base_crypto.js`)

Game-derived base files are served encrypted so the site holds nothing usable without the matching Steam install:

| Base files | Served | Reason |
|---|---|---|
| `eboot.bin`, `shader-cache.bin`, `plan.json`, `first-use.txt` | **Encrypted** (`.enc`) | Derived from the game's DLLs, materials, or asset hashes/path IDs. |
| `cg/*`, `typetrees/6000.3.23f1.bin`, `param.sfo`, `radical-game.txt`, `version.txt`, `game-pack.json`, `livearea.json`, `trophies.json`, `trophy_icons.zip`, `store/*`, `base-manifest.json`, `web/*`, `web/py/*` | Plain | Port code/configs, Unity schema, pinned store/trophy assets, third-party Python libs (`UnityPy`, `tpk_ar`). |

- **Key & cipher:** HMAC-SHA-256 of each pinned `Rubinite_Data/Managed/*.dll` (103 files) -> HKDF-SHA-256 master key -> per-file AES-256-GCM in 1 MiB authenticated chunks (bound to header, chunk index, last-chunk flag, and file path). A published 16-byte key check distinguishes a wrong game build from a corrupted download before any VPK write.

## Staging, Verification & Deployment

Requires `cryptography` for base encryption. Pass `--no-atlas-compact` and `--no-scene-cuts` when staging for the web builder because the browser reproduces uncompacted textures and whole scenes from the user's install (keep `work/stage-local` separate from external `ux0:radical-data` staging, which uses scene cuts):

```powershell
$env:RADICAL_ROOT = "<radical>"
python -I tools/textures/build_pack.py --no-atlas-compact
python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection `
    --precompile-shaders --schemas <radical>/work/typetrees --radical-exe <radical>/build/radical.exe
python -I scripts/vita/stage_data.py --local work/stage-local --no-scene-cuts --schemas <radical>/work/typetrees
python -I scripts/vita/stage_web.py --staged work/stage-local --schemas <radical>/work/typetrees [--bundle] [--serve 8080]
```

**Headless verification & tests:**

```powershell
# Headless Node/Pyodide end-to-end build (~2.5 min with --workers 4, byte-identical VPK vs serial):
npm install --prefix work/web-node pyodide@314.0.8
node scripts/vita/web_headless.mjs --site work/web-site --out work/web-headless/Rubinite.vpk --workers 4

# Unit tests & JS syntax checks:
python -I -B -m unittest discover -v -s recovered/tests -p test_web_builder.py
foreach ($f in @('app.js','worker.js','pyrun.js','dxt.js','vpk.js')) { node --check "web/$f" }
```

**GitHub Pages deploy (`.github/workflows/web-builder.yml`):** Assembles static `web/` + `web/py/` (`stage_web.py --assemble-site`), downloads `rubinite-web-base.tar.gz` + `.sha256` from the GitHub Release pinned in `web/base-release.txt`, verifies and extracts into `site/web/base` (`--verify-bundle`), and deploys. To ship a new base release: stage with `--bundle`, upload `work/web-base/rubinite-web-base.tar.gz{,.sha256}` to release `vX.Y.Z`, and update `web/base-release.txt`.

## Known Limitation

- **Tutorial video stills (`13` `.rvid` archives, `7.3 MiB`):** Omitted in the browser build because Pyodide lacks `ffmpeg`; tutorial video windows keep their timing (`videos.tsv`) without stills.
