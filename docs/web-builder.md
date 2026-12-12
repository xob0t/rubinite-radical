# Rubinite's browser VPK builder

A static web page (`web/`) where a player picks their own PC copy of Rubinite and the browser builds a complete,
installable PS Vita VPK: one file, installed in VitaShell, nothing else to copy. Nothing is uploaded and no toolchain
is needed. It follows Terminator 2D's builder (`xob0t/t2d-radical`, `web/`, live at its GitHub Pages site) and uses
Radical's shared `tools/web-builder/` (`export_base.py`, `livearea.py`, `zip_stream.js`, `worker_helpers.js`).

Status: an MVP. The browser path builds and checks everything below except the tutorial videos' stills ("Not yet").
Nothing is deployed yet: no Pages site, no release asset.

## What differs from T2D, and how the browser handles each part

| | T2D | Rubinite | The browser |
|---|---|---|---|
| Game code | IL2CPP `GameAssembly.dll` | Mono DLLs, Unity `6000.3.23f1` | Nothing to do: the eboot is the port's dn2cpp build of the game's DLLs, prebuilt in the base like T2D's. The build check pins `Rubinite.exe`, `UnityPlayer.dll`, `globalgamemanagers` and every managed DLL by SHA-256 (`recovered/game-pack.json`) |
| Schema | 6000.0.60f1, 6000.0.51f1 | 6000.3.23f1 | In the base, at `app0:/typetrees` |
| Data | ~600 MB, copied as is | 3.9 GB, slimmed to 561 MiB | The same slimming as `scripts/vita/stage_data.py`, in the browser (below) |
| Textures | T2D's atlas repack (`texture-pack-f8`) | Texture substitution pack (`radical-textures/`, Radical's docs/texture-subst.md) | The very code `tools/textures/build_pack.py` runs (`tools/textures/texture_build.py`), in Pyodide |
| Audio | Unity audio | FMOD banks + the port's events table | `tools/fmod/fmod_rules.py` (pure Python) makes `events.json` from the player's banks |
| First-use list | none | `recovered/first-use.txt` | In the base (it is in this repo already) |
| LiveArea | Steam art + in-game bubble | Steam's store images, pinned by SHA-256 (`recovered/livearea.json`) | Fetched from Steam's CDN (it sends `Access-Control-Allow-Origin: *`), checked against the pins, composed by `tools/rubinite_livearea.py` |
| Trophies | 33, `TROPHY.TRP` | none yet | none |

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
  calls. Not measured on a console yet ("Not yet").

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

### Steam updates

Steam updates Rubinite on its own (build 27284952, 2026-12-10, changed the code and all the data). The base is pinned to
one build: the page checks the install's pinned files first and, on a mismatch, names the first differing file and
says the builder needs a new release made from the new build. Every later check (each copied file, each texture's
source, each cut copy) would stop the build too. A new game build needs: `build_pack.py`, `stage_data.py --local`,
`recovered/build.py ... vpk` and `stage_web.py` on that build, and a new release of the site.

## Staging the site

```
# the command-line build of the same Steam build, on this PC
RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection \
    --precompile-shaders --schemas <radical>/work/typetrees --radical-exe <radical>/build/radical.exe
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --local work/stage-local --schemas <radical>/work/typetrees
# the site: web/ + Radical's helpers + the port's Python + the verified base (eboot, param.sfo, cg/, shader cache,
# schema, app0 radical-game.txt) + plan.json
RADICAL_ROOT=<radical> python -I scripts/vita/stage_web.py --staged work/stage-local [--serve 8080]
```

`plan.json` holds names, sizes and SHA-256s, and the base holds the eboot (the port's dn2cpp build, with the game's
code compiled in, as T2D's base does), the schema, the shader programs, the first-use list and the port's Python:
nothing the game ships as a file.

## Measured (Steam build 27284952, 2026-12-12)

The headless run below, on this PC, one Pyodide worker (Pyodide 314.0.8 under Node 24, V8 like Chrome; the install
read through NODEFS, where the page uses WORKERFS):

| Phase | Time |
|---|---|
| Pyodide, packages, the port's Python | 2.3 s (cached wheels; the page also downloads ~30 MB the first time) |
| Build check (pinned files) | 0.3 s |
| The 120 game files checked (407 MiB) | 1 s |
| Texture pack, 1,883 textures | 351 s |
| Cut copies (13 + 1) | 20 s |
| Events table, skins, video table | 15 s |
| LiveArea | 6 s |
| Writing the VPK (598 MB) | 3 s |
| **Total** | **392 s (6.5 min)** |

Memory: the wasm heap peaked at 1.6 GiB, the Node process at 2.0 GB.

Against the command-line build of the same game build (`recovered/build.py` VPK + `stage_data.py --local`), file by
file: 226 of the browser VPK's 232 files are the same bytes, the texture pack's `manifest.bin` and `textures.bin`
included. The rest:
- `radical-game.txt`: `data app0:/data` and `schemas app0:/typetrees` (the CLI VPK reads `ux0:radical-data`);
- `typetrees/6000.3.23f1.bin` and `data/...`: in the VPK, where the CLI stages them to `ux0:radical-data/rubinite`;
- the four LiveArea PNGs: the same pixels (bg0.png differs on a few pixels by at most 10/255), other PNG bytes
  (Pyodide's Pillow 12.2, the CLI's 12.3);
- `videos.tsv` and the 13 `.rvid` stills: no stills yet.

WORKERFS reads through `FileReaderSync`, slower for UnityPy's many small reads than NODEFS: the page's time will be
somewhat longer than this; not measured in a browser (no browser windows on this PC).

## Checking it

`scripts/vita/web_headless.mjs` runs the staged site's build under Node with the Pyodide release the page loads, the
site's own `pyrun.js`, `vpk.js` and `zip_stream.js`, and the install mounted read-only. No browser window:

```
npm install --prefix work/web-node pyodide@314.0.8
node scripts/vita/web_headless.mjs --site work/web-site --out work/web-headless/Rubinite.vpk
```

## Not yet

- **A console run.** Not done: the console tools' `run.py game` requires the data staged in `ux0:radical-data` and
  refuses a self-contained VPK (a generic change in Radical's `tools/vita-console/run.py`), and the free console was
  busy. So `app0:` load times against `ux0:` are not measured either.
- **A browser run.** Only headless under Node so far.

- **The tutorial videos' stills** (13 `.rvid` archives, 7.3 MiB). The command line decodes the game's VP8 clips with
  ffmpeg; the page has no decoder. Without them the tutorial windows keep their timing and show no picture. Next: decode
  with the browser's own `<video>`/WebCodecs into the same RVID archives (JPEG stills won't be ffmpeg's bytes, so
  `plan.json` would check their count and sizes, not hashes).
- **One worker.** The textures run on one Pyodide worker; several workers would divide the time.
- **Release flow.** T2D publishes its base as a release asset and the Pages deploy fetches it (`base-release.txt`,
  `stage_web.py --bundle`); this port has no release or deploy yet.
- **Trophies**: none for Rubinite yet.

## Open questions for the user

- Publishing the eboot: it is the port's code compiled together with the game's (as T2D's site does). Same policy?
- If Valve changes the store images, the pinned hashes fail and the build stops. Stop (now), or build with the new
  images and a warning?
- Keep one site per Steam build (old releases stay up for players who don't update), or only the newest?
