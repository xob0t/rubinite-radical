# Rubinite on the PS Vita (Radical)

The full game (`RUBI00001`, dn2cpp ARMv7) boots to TitleMenu on Vita3K and draws it: the sanctuary background with
AmplifyColor's darkness, the logo, the three menu buttons, the version text and the Discord icon (2026-12-04, run
`work/vita/emu/20261204-040741-i44`, `shot-999-backbuffer.png`; `RESULT exit 0`, 1000 frames). It hasn't run on a
console yet.

## Repeat it

```
# the user's data, the FMOD events table (made from the install's banks) and the 6000.3.23f1 schema to green
# (build identity check first)
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --schemas <radical main checkout>/work/typetrees
# the pipeline: recover .. vpk (the wrapper adds --vita-heap-mb 256 for armv7)
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection
# run on Vita3K (instance 44 by default), holding the staged Data and typetrees versions for the whole run
RADICAL_ROOT=<radical> python -I scripts/vita/run.py --frames 1000 --seconds 420 \
    --env RADICAL_RENDER_SHOT=700,850,999 --env RADICAL_FIXED_DT=1 --clear-saves
```

`run.py` runs Radical's `tools/recovered/vita_emu.sh` on `work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk`
(`--vpk` for another) into `work/vita/emu`; every other option goes to `vita_emu.sh`.

GameStartup (build index 0) plays its intro for about 640 frames under `RADICAL_FIXED_DT=1`, then its LevelLoader
loads TitleMenu; frames 700 on show the title.

## The data

`scripts/vita/stage_data.py` (adapted from t2d-radical's, MIT) puts `Rubinite_Data` without `Managed` and `Plugins`
at `ux0:radical-data/rubinite/Data` (3.9 GB, sent gzipped: the `.resS` files are mostly zeros, about 12:1), the FMOD
events table at `StreamingAssets/FmodData/events.json` inside it, and the `6000.3.23f1` schema at
`ux0:radical-data/rubinite/typetrees`. Radical's Vita host looks each Unity version up in that folder beside the data
first, then in the shared `ux0:radical-data/typetrees` (which T2D's stager publishes with its own two schemas only),
and falls back to another version only when neither has it. Each folder is published as a verified version folder
behind a link, under a lock on green, as T2D's stager does.

- **The events table** is made by the stager from the verified install's banks (`recovered/build.py`'s
  `export_fmod_events`, into `work/fmod/events.json`), so staging needn't wait for a build. Without banks it stops
  rather than stage data the FMOD shim would play nothing from. `--fmod-events <file>` sends a given table.
- **A version already on green** (a `--force`, or a link put back to an older digest) is checked against its
  manifest under the lock before the link names it. One that fails is replaced by the fresh verified upload, unless a
  run holds it; then nothing changes and the stager stops.
- **One version per run.** `run.py` holds the Data and typetrees versions the links name (under each destination's
  lock, a shared flock on `<version>.hold` by a process on green that lives as long as the run) and passes those
  version folders to the game in `RADICAL_DATA` and `RADICAL_SCHEMAS`. Vita3K follows green's links on every open, so
  a run reading through `Data` would see a publish made while it runs. A held version isn't changed or deleted by a
  publish. This is T2D's rule for its texture pack (t2d-radical `scripts/vita/build.py --run`).

## Shaders

Radical's built-in Cg covers `Sprites/Default`, `UI/Default` and the TMP SDF shaders. `recovered/cg/cg-programs.txt`
has the rest of what TitleMenu draws, each written from the game's DXBC (its disassembly and reflection names); a PC
run lists them as `drawn with no Cg program` (Radical logs that on PC as on the Vita):

| Shader | Program |
|---|---|
| `Sprites/SpriteHDR` | Sprites/Default's behaviour (the DXBC is the same) |
| `Shader Graphs/ColorGradient` | the gradient along `_Direction`, `_Tilling`/1000, `_Offset`, `_PixelStep` steps (the light shafts) |
| `Shader Graphs/SecondMaskEmission` | `_Color` (linear to sRGB) times `_EmissionTex`, plus `_ThirdColor` times `_ThirdEmissionTex` when `_SecondTex` is on |
| `AllIn1SpriteShader` `DISTORT_ON` (`ATLAS_ON`) | the distortion texture scrolled by `_Time`, offsetting the sprite's UV |
| `BlendModes/SpriteDefault/Grab` pass 1 `BMDarken` | black at the sprite's alpha: Radical has no GrabPass, so on PC the DXBC reads `_GrabTexture` as 0 too |
| `Hidden/Amplify Color/Mask` pass 18 | the 1024x32 LUT, blended by 1 - `_MaskTex` (LightingMap) |

Stand-ins for the long tail, which the log names per variant: AllIn1's other effects draw the base sprite,
BlendModes' other modes a normal blend, and Amplify Color's other passes copy the source. Not ported yet (no program:
they draw nothing, one warning each at load): `UI/Fire`, `Shader Graphs/Fire`, `WaterCaustic`, `SpriteDissolve`,
`SpriteBlur`, `SliceScreenFX`, the 2DxFX shaders, `TextMeshPro/Bitmap`, Amplify Color's other shaders, and the shader
graphs' ShadowCaster passes (which Radical's UI draws on PC).

## Memory

dn2cpp's metadata and the asset database (104 files, 728,172 objects) take 58 MiB of the C heap before the first
scene. In TitleMenu, at frame 999: C heap 180 MiB in use (245.7 MiB taken), GC heap 36.3 MiB, GXM CDRAM 65.6 MiB,
LPDDR 16 MiB, kernel user memory free 42.4 MiB, CDRAM free 36.5 MiB. With Radical's default 192 MiB heap the first
TitleMenu frame ran out of C heap (Radical's host now logs the failing `operator new` with a backtrace), so the
wrapper builds with 256 MiB. Eight BC7 textures and two DXT5 ones whose sides aren't powers of two are decoded to
RGBA8 at upload (GXM has no BC7, and its block formats need power-of-two sides), about 20 MiB of device memory.

## Frame times (Vita3K, not the console)

Vita3K on green (dynarmic JIT, lavapipe), `RADICAL_FIXED_DT=1`: frame 0 ends 57 s after the process starts, 37 s of it
compiling 457 GXP programs with an empty shader cache (each run clears it by default), GameStartup's intro 44 ms p50 / 62 ms p99, TitleMenu (frames
700-999) 132 ms p50 / 165 ms p99 of work. Console numbers will differ.
