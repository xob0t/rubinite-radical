# Rubinite's browser VPK builder

A static web page (`web/`) where a player picks their own PC copy of Rubinite and the browser builds a complete,
installable PS Vita VPK: one file, installed in VitaShell, nothing else to copy. Nothing is uploaded and no toolchain
is needed. It follows Terminator 2D's builder (`xob0t/t2d-radical`, `web/`, live at its GitHub Pages site) and uses
Radical's shared `tools/web-builder/` (`export_base.py`, `livearea.py`, `zip_stream.js`, `worker_helpers.js`,
`base_crypto.py`/`base_crypto.js`). The base's game-derived files are served encrypted, with a key only the player's
own copy of the game gives ("Encrypted base" below).

Status: ready for GitHub Pages deployment at **[https://xob0t.github.io/rubinite-radical/](https://xob0t.github.io/rubinite-radical/)**
(`.github/workflows/web-builder.yml` + `web/base-release.txt`). The browser path builds and checks everything below
except the tutorial videos' stills ("Not yet").

## What differs from T2D, and how the browser handles each part

| | T2D | Rubinite | The browser |
|---|---|---|---|
| Game code | IL2CPP `GameAssembly.dll` | Mono DLLs, Unity `6000.3.23f1` | Nothing to do: the eboot is the port's dn2cpp build of the game's DLLs, prebuilt in the base like T2D's, but served encrypted with a key from the player's DLLs. The build check pins `Rubinite.exe`, `UnityPlayer.dll`, `globalgamemanagers` and every managed DLL by SHA-256 (`recovered/game-pack.json`) |
| Schema | 6000.0.60f1, 6000.0.51f1 | 6000.3.23f1 | In the base, at `app0:/typetrees` |
| Data | ~600 MB, copied as is | 3.9 GB, slimmed to 561 MiB | The same slimming as `scripts/vita/stage_data.py`, in the browser (below) |
| Textures | T2D's atlas repack (`texture-pack-f8`) | Texture substitution pack (`radical-textures/`, Radical's docs/texture-subst.md) | The very code `tools/textures/build_pack.py` runs (`tools/textures/texture_build.py`), in Pyodide |
| Audio | Unity audio | FMOD banks + the port's events table | `tools/fmod/fmod_rules.py` (pure Python) makes `events.json` from the player's banks |
| First-use list | none | `recovered/first-use.txt` | In the base, encrypted |
| LiveArea | Steam art + in-game bubble | Steam's store images, pinned by SHA-256 (`recovered/livearea.json`) | The site's own copies (`web/base/store/`), downloaded and checked against the pins when the site is staged (below); composed by `tools/rubinite_livearea.py`. The page never asks Steam |
| Trophies | 33, `TROPHY.TRP` | 39 (`RUBI00001_00`, 1P + 38 Steam achievements) | `stage_web.py` stages `trophies.json` + same-origin `trophy_icons.zip` into `web/base/`; `web/builder.py` packs `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` via `tools/rubinite_trophies.py` and Radical's `trp.py` ([docs/trophies.md](trophies.md)) |

### The data goes inside the VPK

Decided with the user (2026-12-12): the player's VPK carries its data in `app0:/data`, as T2D's does; the
`ux0:radical-data/rubinite/` staging stays for development and agent A/B runs only.
- Radical's Vita host already supports it: `export_base.py` writes an app0 `radical-game.txt` (`data app0:/data`,
  `schemas app0:/typetrees`), the host opens `<data>/radical-textures/manifest.bin` by default and
  `radical-textures.required` binds it, and `app0:` paths go through the same `sceIo*` calls as `ux0:` (Radical's
  docs/vita-game.md). Missing was only the pre-compiled shader cache: `export_base.py` didn't carry
  `shader-cache.bin` into the base (radical PR "web-builder: carry the VPK's pre-compiled GXP shader cache",
  `web_builder` 5).
- Sizes (Steam build 27284952): data 561.3 MiB (154 files), eboot 15 MiB, shader cache 0.8 MiB, schema, Cg programs
  and LiveArea about 1 MiB: the VPK is 598,252,871 bytes (570.5 MiB, measured below). VitaShell unpacks it to
  `ux0:app/RUBI00001`, so installing needs about 1.2 GB free (the VPK and the installed copy), about 600 MB once the
  VPK is deleted. T2D's 600 MB VPK installs the same way. The largest single file is
  `StreamingAssets/Master.bank`, 110 MiB (then `radical-textures/textures.bin`, 90 MiB); the ZIP is 32-bit with
  stored entries (Radical's `zip_stream.js`: under 4 GiB and 65,535 entries; this one has 232).
- Reading from `app0:` instead of `ux0:radical-data`: both are on the same memory card, through the same `sceIo*`
  calls. On a console the load times and the fight's frame rate are the same (["On a PS Vita console"](#on-a-ps-vita-console)).

### The texture pack, in the browser

The pack can't be hosted (it is the game's textures, recompressed), so the browser makes it. It runs
`tools/textures/texture_build.py`, the per-texture half that `build_pack.py` now imports too, with UnityPy's
pure-Python reader (no UnityPyBoost) and Pillow from Pyodide. Two native modules have no Pyodide build;
`tools/textures/texture_codecs.py` stands in for them:
- etcpak's BC1/BC3 encoders: its scalar path (per-channel bounding box inset by a sixteenth, indices from R+G+B) in
  numpy, byte for byte the same as etcpak's AVX2 and scalar builds (`recovered/tests/test_web_builder.py`; 25 of
  the game's textures checked too);
- texture2ddecoder's `unpack_unity_crunch`, adapted from Radical's `runtime/render/crunch.cpp`: the same bytes on all
  26 crunched textures of the game.
DXT1/DXT5/BC7 sources decode with Pillow's own BCn decoder, as UnityPy does on the command line.

For single-level `DXT1`, `DXT1A`, and `DXT5` textures with dimensions divisible by four (including `p8-quant` vs DXT
PSNR evaluations in `tools/textures/rules.py` and BC1/BC3 calls in `tools/textures/texture_codecs.py`), `web/dxt.js`
encodes 4×4 blocks directly from Pyodide memory in V8 JIT without full-frame NumPy temporaries. The NumPy
implementation in `tools/textures/texture_codecs.py` and `subst.bc1a_encode` handles padded textures, desktop runs,
and standalone Pyodide callers.

### Parallel workers and sharded sprite audit

After verifying the untouched game files, the builder divides the remaining work across up to four Web Workers. Each
worker has its own Pyodide heap, so the count is capped at `min(4, floor(hardwareConcurrency / 2), floor(deviceMemory / 2))`.
Smaller machines stay on one worker, and any helper startup, crash, or out-of-memory failure clears `/out` and retries
cleanly on one worker (validation refusals still fail fast).

1. **Sharded sprite audit:** `audit_sprite_textures` runs its Pass 1 metadata/Sprite scan sharded across the workers
   (balanced by non-texture metadata size), merges Pass 1 on the coordinator, runs Pass 2 raw-byte MonoBehaviour scans
   sharded across the same workers, and sends each worker only the `sprite_audit` subset for its assigned files
   (passing opaque Python JSON so 64-bit Unity `path_id`s never pass through JS `Number`).
2. **Parallel packing, inline stripping, and tables:** serialized files (kept together with their textures and
   `strip_inline` cuts) and the three port tables (`events.json`, `skins.tsv`, `videos.tsv`) are LPT-scheduled across
   the workers. Each worker streams one texture at a time directly into LZ4-HC9 blocks in a temporary `part-<i>` pack
   and reads each stripped `.assets` file once (`strip_inline.strip(..., data=raw)`).
3. **Merge and verify:** the main worker joins the temporary worker packs in `plan.json` order without recompressing
   their LZ4 blocks, verifies every block's SHA-256 and completeness, deletes each temporary `part-<i>` folder as it is
   consumed, and verifies the finished `manifest.bin` and `textures.bin` against the command-line pack.

The browser's pack is checked texture by texture against the command-line pack of the same build: `plan.json` holds,
for each of the 1,883 textures, its format, size, mips, the SHA-256 of its source bytes and of its encoded texels.
Making that check pass found a Radical bug: `subst.bc1a_encode` (DXT1 with one-bit alpha) depended on numpy's
default integer, which is 32 bits on wasm32 (radical PR "texture-subst: DXT1A endpoints search independent of
numpy's default int").

### The rest of the data

- **Checked game files.** The 120 files that go as they are (407 MiB) are hashed against `plan.json` before the
  build uses them; the 45 `.resS` files the pack stands in for are never read whole, only their textures' ranges,
  each checked through its texture's source SHA-256.
- **Cut copies.** 13 serialized files with inline texels cut out (`strip_inline.py`, 53 MiB) and the start of
  `resources.resource`, each checked against the command line's SHA-256.
- **Tables.** `events.json` (FMOD), `skins.tsv` (SpriteSkin stand-in) and `videos.tsv` (VideoPlayer stand-in), made
  from the install by the port's own tools, each the same bytes as the command line's. These tools now write LF on
  every OS (they wrote CRLF on Windows), so the bytes are the same wherever they run.

### One Steam build: the newest

Decided with the user (2026-12-12): the site supports exactly one Steam build of Rubinite, the newest the game pack
pins. `recovered/game-pack.json` normally pins just that one (the port keeps no older builds); if it ever lists more,
the last entry of `game.builds` is the newest, and `stage_web.py` stages only from an install of it. There is no
per-build selection and no older site kept up: `plan.json`'s build is the only one the page accepts.

The page checks the install's pinned files (`Rubinite.exe`, `UnityPlayer.dll`, `globalgamemanagers`, every managed
DLL) against that build before anything else. On a mismatch it names the first differing file and tells the player
to update Rubinite in Steam, or, if their copy is already up to date, that Steam has shipped a newer build than the
site and to wait for the site to catch up. Every later check (each copied file, each texture's source, each cut
copy) would stop the build too.

When Steam ships a new build (Steam updates Rubinite on its own; build 27284952, 2026-12-10, changed the code and all
the data):
1. Move the port to it, as for any build: the new pins in `recovered/game-pack.json` replace the old ones, and the
   passes, `readable_allowlist.json` and `first-use.txt` are rechecked on it (the PR that did this for 27284952: #135).
2. On an install of the new build, run the command-line build and stage the site from it (below): `build_pack.py`,
   `recovered/build.py ... vpk`, `stage_data.py --local`, `stage_web.py`.
3. Deploy the new site over the old one. Until then the site still serves the old build, and players who have
   updated get the "wait for the site to catch up" message; once it is deployed, players still on the old build get
   the "update Rubinite in Steam" one.

## Staging the site

```
# the command-line build of the same Steam build, on this PC
# (--no-atlas-compact: the browser builder reproduces the uncompacted pack and game files)
RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py --no-atlas-compact
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection \
    --precompile-shaders --schemas <radical>/work/typetrees --radical-exe <radical>/build/radical.exe
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --local work/stage-local --no-scene-cuts --schemas <radical>/work/typetrees
# the site: web/ + Radical's helpers + the port's Python + the verified base (eboot, param.sfo, cg/, shader cache,
# schema, app0 radical-game.txt) + plan.json.
# Add `--bundle` to also write a deterministic work/web-base/rubinite-web-base.tar.gz (+ .sha256)
# for GitHub Releases / GitHub Pages deployment (refused with --allow-stale-radical).
RADICAL_ROOT=<radical> python -I scripts/vita/stage_web.py --staged work/stage-local --schemas <radical>/work/typetrees [--bundle] [--serve 8080]
```

Only the browser builder needs `--no-scene-cuts` here. It copies whole scenes from the user's game and cannot
reconstruct the cut files. Whole scenes can exhaust the Vita heap on fight restart. Keep this staging directory
separate from the external data installation, which uses verified scene cuts.

Staging encrypts the base's game-derived files ("Encrypted base" below) and needs the Python package `cryptography`.

`plan.json` holds names, sizes and SHA-256s, and the base holds the eboot (the port's dn2cpp build, with the game's
code compiled in, as T2D's base does), the schema, the shader programs, the first-use list, the port's Python and
the four Steam store images below: nothing the game ships as a file. The game-derived ones (the eboot, the shader
cache, `plan.json`, the first-use list) are encrypted at staging ("Encrypted base" below says why each file is or
isn't).

### The store images are the site's

Decided with the user (2026-12-12). `stage_web.py` downloads the LiveArea art's sources, Steam's store images for app 1845250 (`recovered/livearea.json`:
`capsule_616x353.jpg`, `library_600x900_2x.jpg`, `library_hero.jpg`, `logo_2x.png`), fresh each time it stages, and
checks each against its SHA-256 pin. They go into the staged site, `web/base/store/<source name>`, listed in
`base-manifest.json` with their sizes and SHA-256s like every base file; the page checks them against that manifest
and `builder.py` against the pins again. The page never fetches from Steam: a change on Valve's side can't break a
player's build. They live only in the staged site under `work/`, never in the repository.

The pins are the deploy's check, done first, before the slow staging and before anything is written:
- an image whose bytes no longer match its pin stops the staging with `STORE IMAGE CHANGED`, the URL, the new and
  the pinned SHA-256 (exit status 1); the site already online stays as it was;
- an image no CDN serves stops it with `STORE IMAGE MISSING` and each URL's error.
The fix is to look at the new image, update its SHA-256 (and its crop, if the art moved) in `recovered/livearea.json`,
check the LiveArea art with `tools/rubinite_livearea.py`, and stage again. `--store-images <folder>` takes the images
from a folder instead (each named by its source or remote name), checked the same way: for staging offline.

## Encrypted base

Decided with the user (2026-12-12): the site ships game-derived files only encrypted, with a key that comes from the
player's own copy of the game. A visitor without that build's exact game code (its managed DLLs) gets bytes they can't use; a player with it
decrypts in the browser, and nothing is uploaded.

### What the site holds

| Site file | Whose | Served | Why |
|---|---|---|---|
| `base/eboot.bin` | game-derived | encrypted | The port's dn2cpp build of the game's DLLs: the game's code, translated to C++ and compiled. Its compressed segments hold 6,549 of Assembly-CSharp's 6,814 identifiers of 12+ characters |
| `base/shader-cache.bin` | mixed | encrypted | GXPs compiled from Radical's built-in Cg and the port's `recovered/cg` (no game shader code), but the set of variants is enumerated from the game's materials, and it is compiler output: encrypted to be safe |
| `base/plan.json` | game-derived | encrypted | Every data file's name, size and SHA-256 and every texture's name, format and hashes, read from the install |
| `base/first-use.txt` | game-derived | encrypted | The game's asset names and path IDs, recorded from runs of the game. The same list is `recovered/first-use.txt` in this public repo, so this protects the site, not the list |
| `base/cg/*.cg`, `cg-programs.txt` | ours | plain | The port's own Cg programs (`recovered/cg`, in this repo) |
| `base/typetrees/6000.3.23f1.bin` | Unity's layouts | plain | Field layouts of Unity's engine classes for that Unity version (Radical's `gen_schema.py` from UnityPy's type-tree package): the same for every game on that version, nothing of this game |
| `base/param.sfo`, `radical-game.txt`, `version.txt` | ours | plain | Title, title ID, paths and options from the game pack |
| `base/store/*` | ours to serve | plain | Steam's four store images the LiveArea art is cut from (decided with the user: ours to serve, "The store images are the site's" above) |
| `base/game-pack.json`, `livearea.json`, `trophies.json`, `trophy_icons.zip` | ours / public Steam metadata | plain | This repo's game pack and LiveArea config, plus staged Steam achievement metadata and icons so the browser builds `TROPHY.TRP` without asking Steam |
| `base/base-manifest.json` | ours | plain | Each base file's path, size and SHA-256 (of the plaintext, and of what is served), the provenance chain, and the encryption section (the key files' paths and a key check) |
| `web/*.js`, `web/index.html`, `web/style.css` | ours | plain | The page, and Radical's `zip_stream.js`, `worker_helpers.js`, `base_crypto.js` |
| `web/py/*.py`, `readable_allowlist.json` | ours | plain | This repo's and Radical's build code, as in the repos (they name some of the game's classes and textures where a rule needs one) |
| `web/py/packages.zip` | third party | plain | UnityPy's pure-Python reader and `tpk_ar`, with their licences |

### The key and the cipher

Radical's `tools/web-builder/base_crypto.py` (staging) and `base_crypto.js` (the page, WebCrypto) hold the format.
- **Key files**: the pinned build's managed DLLs (`Rubinite_Data/Managed/*.dll`, 103 files, 38 MiB), the code dn2cpp
  compiles into the eboot. `stage_web.py` takes them from the game pack's pins and names them in the manifest.
- **Key**: an HMAC-SHA-256 of each whole file under a fixed label, then HKDF-SHA-256 over the paths and those
  digests, with a fixed salt and info string. The game pack publishes plain SHA-256s of the same files, which give
  nothing towards the key: it can only be computed from the files themselves.
- **Cipher**: AES-256-GCM, each file under its own key (HKDF of the master key with a random per-file salt), in 1 MiB
  chunks, each authenticated with the file's header, its index, a last-chunk flag and the file's path, so a chunk
  can't be dropped, moved or swapped from another file.
- **Checks**: the page checks the install's pins first (it names the first file that differs), then derives the key.
  A published 16-byte key check (HKDF with another info string) tells a wrong key from a damaged file. A wrong key
  says "This site needs the current Steam build of Rubinite..."; a file that fails authentication says the site's base
  didn't decrypt and to reload. Neither writes a VPK: each base file is decrypted and checked whole before it goes
  into the ZIP, and the VPK's own check is unchanged.

### What it protects against, and what it doesn't

- It keeps the game's code (and the lists made from the game) from anyone who visits the site, mirrors it or scrapes
  it without the game: they get random-looking bytes.
- It doesn't keep them from anyone who has that build of the game. Every owner can derive the key, decrypt the eboot
  and share it. It is not DRM; it makes the site hold nothing usable without the game, as the VPK it builds needs the
  player's own data.
- The key is tied to the exact set of the pinned build's managed DLLs, not to the whole build. A Steam update that
  changes any of those DLLs changes the key; a data-only update that keeps them identical keeps the key, and only the
  pins (which name one build) refuse that install.
- The pins, the port's code and the shader programs are public anyway (this repo).

### Checked (Steam build 27284952, 2026-12-12)

- **Same VPK**: the same inputs staged by `main` (unencrypted) and with encryption, each built by `web_headless.mjs`:
  both VPKs are 598,252,871 bytes with the same SHA-256. Checking the install, deriving the key from the 103 DLLs and
  decrypting `plan.json` and the first-use list took 0.5 s (0.4 s without encryption).
- **Refusals**, each before the build starts, so nothing is written: a copy with one changed `Assembly-CSharp.dll` gets the
  pins' message naming that file; a base encrypted under another key gets "This site needs the current Steam build of
  Rubinite..."; a `plan.json.enc` with one bit flipped (and its listed SHA-256 matched to it) gets "The site's Vita
  base didn't decrypt (plan.json: chunk 0 failed authentication)...". A tampered `eboot.bin.enc` fails the same way
  when the VPK is written (chunk 4), and the page aborts the file.
- **Nothing readable**: the four `.enc` files measure 8.0 bits per byte. The unencrypted site's eboot inflates to 43 MB holding
  6,549 of Assembly-CSharp's 6,814 identifiers of 12+ characters; the encrypted site (every file, and anything that
  inflates from one) holds 77 of them, plus 99 of the first-use list's 3,631 asset names. All 177 are also in this
  repo's files, the type-tree schema or UnityPy: common Unity names (`AnimationClip`, `CanvasRenderer`...) and the
  names the game pack and texture rules give.

## Measured (Steam build 27284952, v0.1.0 base)

Headless runs with `scripts/vita/web_headless.mjs` on this PC (Pyodide 314.0.8 under Node 24, V8 like Chrome; the
install read through NODEFS, where the page uses WORKERFS), all three modes producing the exact same 575,265,886-byte
`Rubinite.vpk` (identical `manifest.bin`, `textures.bin`, and VPK SHA-256):

| Mode | Audit | Textures / parts | Total | Speedup | Main WASM heap | Peak RSS (`maxRSS`) | End RSS |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline (`--workers 1 --no-js-dxt`) | ~135 s (serial) | 328.2 s (serial pack) | **499.2 s (8m 19s)** | 1.00× | 1,584 MiB | ~2.0 GiB | 1,891 MiB |
| JS DXT (`--workers 1`) | ~115 s (serial) | 219.4 s (serial pack) | **368.8 s (6m 09s)** | 1.35× | 1,495 MiB | **1.93 GiB** | 1,899 MiB |
| Parallel + JS DXT (`--workers 4`) | 43.3–44.9 s (incl. worker boot) | 85.2–85.4 s (4 workers) + 1.7–1.9 s merge | **148.0–152.4 s (2m 28s–2m 32s)** | **~3.3×** | 129.5 MiB | **3.66 GiB** | 525 MiB |

4-worker phase breakdown (`148.0–152.4 s` across two unloaded runs): Pyodide setup `2.7–3.3 s`, build check & base
decryption `0.4–0.5 s`, 120 game files checked `2 s`, sharded sprite audit pass 1 `39.0–40.1 s` + pass 2 `4.3–4.8 s`,
parallel textures/cuts/tables `85.2–85.4 s`, pack merge & verify `1.7–1.9 s`, LiveArea + trophies + verify `~9 s`, VPK
write `3.8 s`.

Each helper worker holds its own Pyodide WASM heap while active, so 4-worker builds peak higher in OS high-water-mark
RSS (`3.66 GiB` via `process.resourceUsage().maxRSS`, dropping back to `525 MiB` once helpers terminate before merge
and VPK streaming) than a single worker (`1.93 GiB` peak RSS). That is why `workerCount()` caps helpers at
`min(4, floor(hardwareConcurrency / 2), floor(deviceMemory / 2))` and falls back to one worker if any helper runs out
of memory.

Against the command-line build of the same game build (`recovered/build.py` VPK + `stage_data.py --local`), the
texture pack's `manifest.bin` (`7001f162803f…`) and `textures.bin` (`edbc2bb4a991…`), all 13 cut copies, the trimmed
stream, `events.json`, `skins.tsv`, and `TROPHY.TRP` match byte for byte. The only differences from the CLI staging
are `radical-game.txt` (`app0:/data` vs `ux0:radical-data`), the LiveArea PNG encoding (Pillow 12.2 vs 12.3), and the
13 omitted `.rvid` tutorial stills (`videos.tsv` without stills).

WORKERFS reads through `FileReaderSync`, slower for UnityPy's many small reads than NODEFS: the page's time will be
somewhat longer than this; not measured in a browser (no browser windows on this PC).

## Checking it

`scripts/vita/web_headless.mjs` runs the staged site's build under Node with the Pyodide release the page loads, the
site's own `pyrun.js`, `dxt.js`, `vpk.js` and `zip_stream.js`, and the install mounted read-only. No browser window:

```
npm install --prefix work/web-node pyodide@314.0.8
node scripts/vita/web_headless.mjs --site work/web-site --out work/web-headless/Rubinite.vpk [--workers 4] [--no-js-dxt]
```

Unit tests and syntax checks:

```
python -I -B -m unittest discover -v -s recovered/tests -p test_web_builder.py
node --check web/app.js
node --check web/worker.js
node --check web/pyrun.js
node --check web/dxt.js
node --check web/vpk.js
```

## On a PS Vita console

Measured on 2026-12-12 with Steam build 27284952, port `7ebdb97` and Radical `be3f53a` plus radical#570, which lets
`tools/vita-console/run.py` run a self-contained VPK.

**Browser VPK.** Built headlessly from this PC's install (`stage_web.py`, then `web_headless.mjs`): 598,252,871 bytes,
232 files. The command-line VPK of the same commits has an identical `eboot.bin` (SHA-256 `2641d479…`).

**Normal build.** The command-line VPK, reading the data staged in `ux0:radical-data/rubinite`. All 154 staged files
match `stage_data.py --local` of this build, except three small tables (`skins.tsv`, `videos.tsv`,
`radical-textures.required`): the staged copies have CRLF line endings, from before the tools wrote LF.

**How it ran.** `run.py game` on one console, sandboxed saves, real time (no `RADICAL_FIXED_DT`), screen off. The
runs went in this order: the browser VPK's title and fight run twice, then the normal build's.
- **Title run:** 1,200 frames.
  - *Boot to frame 0* is the log's `start-up: frame 0`, which includes `GameStartup`'s load.
  - *Boot to TitleMenu* is frame 0's time plus every frame up to the one that loaded `TitleMenu`. It includes about
    13 s of the game's own splash.
  - *TitleMenu load* is the scene's own load, from the first-use line.
- **Fight run:** the `RubFightBench` warp to `BeastLevel` (`RADICAL_GAME_BENCH_AB=none:60:1`, `WARMUP=3`, `QUIT=1`).
  The bench goes from `GameStartup` straight to the fight, not through the title.
  - *Boot to fight* is the wall time up to the first frame of the `RUB_PERF_SEG` window.
  - *BeastLevel load* is the scene's own load.
  - The fps and p99 come from the `RUB_PERF_SEG` segment, about 3,430 frames (57 s).

| | Browser VPK (`app0:/data`), run 1 / 2 | Normal (`ux0:radical-data`), run 1 / 2 |
|---|---|---|
| Boot to frame 0 | 17.97 / 18.07 s | 18.34 / 17.79 s |
| GameStartup load | 14.87 / 15.14 s | 15.22 / 14.83 s |
| Boot to TitleMenu on screen | 41.25 / 41.58 s | 41.56 / 41.22 s |
| TitleMenu load | 6.34 / 6.56 s | 6.34 / 6.52 s |
| Boot to the fight (bench run) | 35.34 / 33.55 s | 33.11 / 33.87 s |
| BeastLevel load | 5.21 / 4.91 s | 5.20 / 5.22 s |
| Fight fps | 59.89 / 59.90 | 59.82 / 59.70 |
| Fight frame p50 / p99 | 16.66 / 20.01, 16.67 / 20.79 ms | 16.66 / 20.22, 16.67 / 21.07 ms |

Where the data lives makes no difference: every pair is within the run-to-run spread. The screenshots
(`RADICAL_RENDER_SHOT`) show the same title screen and the same Beast fight. Only the logo's animation phase differs,
since these are real-time runs.

**Installing.** The full install of the 598 MB VPK over vitacompanion took 297 s, sending at about 2 MiB/s. The
browser player installs through VitaShell instead. `run.py` checked that `ux0:` had room first (1.83 GiB free; it asks
for 1.18 GiB). Afterwards it checked the installed app's file set, sizes and key files in about 4 s. Comparing every
installed file by SHA-256 over FTP (`--deploy auto` or `--no-install`) took 212-229 s at about 2.4 MiB/s.

**Nothing broken found** in what these runs covered: boot, title, the bench's warp and the Beast fight. They didn't
reach the tutorial windows, whose stills the browser VPK lacks ("Not yet").

## GitHub Pages deployment

The Pages workflow (`.github/workflows/web-builder.yml`) publishes **[https://xob0t.github.io/rubinite-radical/](https://xob0t.github.io/rubinite-radical/)** without storing any binaries or game-derived files in git:

1. Runs Radical's `tools/web-builder/tests` and Rubinite's `recovered/tests/test_web_builder.py` + `node --check`.
2. Runs `scripts/vita/stage_web.py --assemble-site site --radical <radical>` to assemble the clean static UI and `web/py/` bundle.
3. Reads the pinned release tag from `web/base-release.txt` (semantic version `vMAJOR.MINOR.PATCH`), downloads `rubinite-web-base.tar.gz` and `rubinite-web-base.tar.gz.sha256` from that GitHub Release, and verifies and extracts them into `site/web/base` via `scripts/vita/stage_web.py --verify-bundle ... --sha256-file ... --extract-to site/web/base --radical <radical>`.
4. Uploads and deploys `site/` to GitHub Pages.

To ship a new base release:
1. Build and stage with `--bundle` (`scripts/vita/stage_web.py --staged work/stage-local --schemas <radical>/work/typetrees --bundle`), which verifies the store image pins, validates every encrypted/plain base invariant, and writes `work/web-base/rubinite-web-base.tar.gz` + `.sha256`.
2. Upload `rubinite-web-base.tar.gz` and `rubinite-web-base.tar.gz.sha256` to the next `vX.Y.Z` GitHub Release (keep it a draft if it requires a `web/` change not yet on `main`).
3. Update `web/base-release.txt` on `main` and publish the release. Publishing triggers the workflow to verify and deploy the pinned base.

## Not yet

- **A browser run.** Only headless under Node so far.

- **The tutorial videos' stills** (13 `.rvid` archives, 7.3 MiB). The command line decodes the game's VP8 clips with
  ffmpeg; the page has no decoder. Without them the tutorial windows keep their timing and show no picture. Next: decode
  with the browser's own `<video>`/WebCodecs into the same RVID archives (JPEG stills won't be ffmpeg's bytes, so
  `plan.json` would check their count and sizes, not hashes).
