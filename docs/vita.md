# Rubinite on the PS Vita (Radical)

The full game (`RUBI00001`, dn2cpp ARMv7) runs on both Vita3K and real PS Vita hardware across `TitleMenu`, tutorial scenes (`TutorialLevel`, `TutorialSpecialAttackLevel`), and boss arenas (`BeastLevel`, `NestlingLevel`, `PlagueRootLevel`, `EyesTreeLevel`) with precompiled Cg shaders (`app0:shader-cache.bin`), whole-texture substitution, native Vita pad input, and LiveArea. (First Vita3K TitleMenu boot: 2026-12-04, `shot-999-backbuffer.png`, `RESULT exit 0`.)

Players build their own self-contained VPK (the data inside, in `app0:/data`) in the browser: [web-builder.md](web-builder.md).

Where the console's memory goes (the eboot, the C and GC heaps, GXM), the budget per scene and the cuts ranked:
[vita-memory-budget.md](vita-memory-budget.md).

## Repeat it

```
# the pipeline: recover .. vpk (the wrapper passes --vita-heap-mb 128 as the soft speculative C-heap budget and generates LiveArea art for armv7)
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection
# Stage after the build so the verified scene cuts are available.
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --schemas <radical main checkout>/work/typetrees
# standalone LiveArea generation or injection into an already-built VPK
# (also needed after `colab_build.py vita`, which bypasses `recovered/build.py`):
RADICAL_ROOT=<radical> python -I tools/rubinite_livearea.py [--pack-vpk work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk]
# run on Vita3K (instance 44 by default), holding the Data and typetrees versions stage.request names
RADICAL_ROOT=<radical> python -I scripts/vita/run.py --frames 1000 --seconds 420 \
    --env RADICAL_RENDER_SHOT=700,850,999 --env RADICAL_FIXED_DT=1 --clear-saves
```

`run.py` runs Radical's `tools/recovered/vita_emu.sh` on `work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk`
(`--vpk` for another) into `work/vita/emu`; every other option goes to `vita_emu.sh`. Automated runs through
`vita_emu.sh` and `tools/vita-console/run.py` pin `RADICAL_SYSTEM_LANGUAGE=English` in `run.txt` by default
(`--system-language <name|none>` / `--no-system-language` overrides or disables it) so before/after screenshots stay
in one language across hosts and consoles; manual LiveArea playtest launches have no `run.txt` and keep the console's
own language (and any language saved in `PlayerPrefs["I2 Language"]` by I2 Localization always wins over
`Application.systemLanguage`).

GameStartup (build index 0) plays its intro for about 640 frames under `RADICAL_FIXED_DT=1`, then its LevelLoader
loads TitleMenu; frames 700 on show the title.

## The data

`scripts/vita/stage_data.py` (adapted from t2d-radical's, MIT) puts `Rubinite_Data` without `Managed` and `Plugins`
at `ux0:radical-data/rubinite/Data`. By default it uses the slim texture pack (see "Textures" below).
`--full` keeps the original textures. Both modes require the verified scene cuts by default. The stager puts the FMOD
events table at `StreamingAssets/FmodData/events.json` inside it, and the `6000.3.23f1` schema at
`ux0:radical-data/rubinite/typetrees`. Radical's Vita host looks each Unity version up in that folder beside the data
first, then in the shared `ux0:radical-data/typetrees` (which T2D's stager publishes with its own two schemas only),
and falls back to another version only when neither has it.

**How it publishes** (as Radical's `tools/texture-pack/stage.sh` does for the probes' pack). Each folder is uploaded
to a temporary folder and verified there, file by file, against the manifest sent with it. Then one command on the Vita host,
run under `flock` on the port's staging lock (`<root>/radical/locks/stage-rubinite.lock`), so the lock lasts
exactly as long as the publish:
- puts each verified folder in place as a version folder, `Data.v-<digest>` and `typetrees.v-<digest>`, never changed
  once there;
- writes `ux0:radical-data/rubinite/stage.request` in one rename: a `data` line and a `schemas` line naming both
  version folders. This is the single commit point of both; a run resolves it once;
- points the `Data` and `typetrees` links at the same folders, as a convenience only;
- removes old versions but the newest `--keep` of each (2), unverified ones first, and never one a run holds (a
  shared flock on `<version>.hold`; removal takes an exclusive, non-blocking one).

The publish step ignores a hang-up, so a dropped ssh session can't stop it half way while the lock goes.
`scripts/vita/publish_check.py` runs it on the Vita host in a scratch folder: first publish, republish, keep, a damaged held
version, and a publish whose session drops while it checks a 3 GiB version under the lock.

- **The events table** is made by the stager from the verified install's banks (`recovered/build.py`'s
  `export_fmod_events`, into `work/fmod/events.json`), independently of the scene export.
  Without banks it stops. `--fmod-events <file>` sends a given table.
- **A version already on the Vita host** isn't sent again. With `--force` it is sent, and the version folder there is
  checked against its manifest under the lock; one that passes is kept. One that fails is never moved away: the fresh
  copy goes in under a new name (`Data.v-<digest>.r<random>`), the request switches to it, and the damaged folder
  loses its record and is removed once no run holds it.
- **One version per run.** `run.py` passes Radical's `vita_emu.sh` the request and the lock (`--stage-request`,
  `--stage-lock stage-rubinite`). On the Vita host it reads the request once under the lock and holds both folders, in its
  remote session and inside the emulator's container, so the holds last as long as the emulator, however the session
  ends. The game gets the folders as `RADICAL_DATA` and `RADICAL_SCHEMAS`. Vita3K follows the Vita host's links on every open,
  so a run reading through `Data` would see a publish made while it runs; a held version isn't changed or deleted.

**On a console** (`--console <host>`, adapted from t2d-radical's stager): the same two folders, as
`ux0:radical-data/rubinite/Data` and `.../typetrees`, sent over vitacompanion's FTP with Radical's console tools
(`tools/vita-console`). Each folder is staged inside that console's own lock (Radical's `lock.py run vita-device`,
started with `device.wrapper_env(host)`), one at a time: the console agent says how much of `ux0:` is free first,
the copy goes to `<dest>.v-<digest>.tmp-console`, the agent hashes every file there against the manifest, and
Radical's `device.publish` renames it into place (a console has no links, so a run reads `Data` and `typetrees`
themselves, with no stage request). An interrupted upload resumes. Staging again, a folder whose record already names
the version counts as staged only if every file's size matches and the agent's hashes of `radical-textures/` and the
marker do (for the schemas, every file); otherwise it is staged again. The console's paths come from the game pack's
`vita.data` alone, so console staging needs no Vita host in the local config. `--dry-run` stays local;
`--dry-run --probe` reads what the console has over FTP (each file's size) and writes nothing there: it doesn't ask
the console agent, whose request is a file on the console, for the free space or for hashes.

```
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --console <host> --schemas <radical main checkout>/work/typetrees
```

First staging (2026-12-04): the 140 slim files, 812.8 MiB, went at 1.6 MiB/s (about 8.5 min); the console hashed
them in 171 s, none differing.

## Textures

`tools/textures/build_pack.py` makes a texture substitution pack (Radical's `docs/texture-subst.md`, `texture_subst` API 3)
of the game's Texture2Ds, 1,883 of them, in about 90 s (3 to 8 minutes with `--jobs 2`):

```
RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py      # into work/textures/pack
```

What each becomes is `tools/textures/rules.py`, adapted from rubinite-vita's measured rules (MIT, its commit `ab4b882`)
and extended with GXM hardware paletted formats (`xob0t/radical#618`, cold-texture CDRAM LRU eviction `#617`):
- **Hardware paletted pixel art (`P4_ABGR`, `P8_ABGR`, `mips == 1`, up to `4096` on each side and `<= 4 MiB` per texture):**
  unmipped point-filtered sprite sheets stay at their exact native NPOT dimensions with zero resampling and zero DXT block
  artifacts: `P4_ABGR` (0.5 B/px, 16-color RGBA8 palette, lossless `∞ dB`, up to `8M` pixels = `4 MiB`) for `<= 16` unique
  colors (`619` native sheets + `112` `T_Water_Splash_*` frames capped at `1024` via `NEAREST`), `P8_ABGR` (1.0 B/px,
  256-color RGBA8 palette, lossless `∞ dB`, up to `4M` pixels = `4 MiB`) for `17..256` unique colors (`585` native sheets +
  `1` `water-splash`), and deterministic median-cut quantized `P8_ABGR` (`p8-quant`, `42–105 dB` PSNR vs `19–29 dB` POT
  DXT1A) for `257..1024` unique colors (`66` sheets, e.g. `IntroSheet_3`, `Prince_Attack`, `UI_Dia_ChooseMunu`). Keeping
  single paletted sheets `<= 4 MiB` matches the DXT path's `4 MiB` ceiling and avoids `GxmHeap`'s `8 MiB` dedicated kernel
  block threshold (`> 4 MiB` sheets fall back to `NEAREST`-resampled POT DXT). Pixel-art UI/controller glyph & icon sheets
  (`PSControllerIcon`, `XboxControllerIcon`, `SkillsTreeIcon`, `TalismansIcon`, etc.) and small point-filtered sprites
  upgrade from `RGBA8` (4 B/px) to strictly lossless `P4_ABGR`/`P8_ABGR` (4–8× smaller CDRAM, pixel-identical; `> 256`
  colors stay lossless `RGBA8`). GXM hardware wrap rule: `P4_ABGR` (all sizes) and NPOT or `< 8x8` `P8_ABGR` use
  `InitLinearStrided` (which forces `Clamp` wrap), while POT `>= 8x8` `P8_ABGR` uses `InitSwizzled` (supporting `Repeat`
  wrap). In Rubinite, 383 of 400 `Repeat`-marked color Point textures are sprite sheets with same-file `Sprite` sub-assets
  whose UVs stay in `[0, 1]`; the 17 non-Sprite `Repeat` textures (`CausticTexture`, `CausticTextureHighlights`,
  `retrieveFocusLine_*`, `Chain`, etc.) plus `Magma2_Texture` (`2DxFX/Standard/Liquid` UV warp) pass `wrap_repeat=True`
  and stay on swizzled POT layouts (`P8_ABGR` if already POT `>= 8x8`, else POT DXT; `smooth/4..8` NPOT also falls back to
  swizzled POT).
- **Resampling & fallback formats:** remaining point-filtered textures that still need resizing (`> 4096` such as
  `Beast_Attack4`, `> 1024`-color painted CGs/backgrounds, mipped Point textures, or non-Sprite `Repeat` textures) use
  `NEAREST` resampling instead of Lanczos, capped at 2048 (`VITA_MAX_POINT_TEXTURE`) or 4096 for sheets `>= 2560` px
  (never `4096x4096`), and stored as POT DXT1 / DXT1A / DXT5. Bilinear textures stay capped at 1024
  (`VITA_MAX_TEXTURE`) with Lanczos resampling; `T_Water_Splash_*` stays capped at 1024; Alpha8 font atlases cap at
  2048 (`NotJamOldStyle11`, `Butler_Black`, and the `SILVER` atlases at 1024; `Cubic_11_1 Atlas` 8192² -> 2048, 4 MiB);
  `smooth_factor` stays intact (`RGBA8` at 4×/8×, DXT at 2×); colour-grading LUTs (1024x32, AmplifyColor's) stay exact
  `RGBA8`; anything under 4 texels on a side (`White1px`, 4x1 palettes) stays `RGBA8`.

### Readable textures

156 Texture2Ds are readable, 245.6 MiB, all inline in the serialized files. Radical substitutes a readable texture only
when the pack marks it approved (texture_subst API 2), and creates it not readable. `tools/textures/readable_audit.py`
works out which ones the game can read on the CPU and writes `tools/textures/readable_allowlist.json`. Its
"approved" list is what `build_pack.py` substitutes; "kept" and "readers" are the audit's record.

The readers come from a scan of the game's IL. That covers every assembly in `Managed/` except Unity's and the BCL,
plus `UnityEngine.UI`, and every call to GetPixel(s)/GetPixels32/GetPixelBilinear/GetPixelData/GetRawTextureData,
EncodeTo*/ImageConversion, ReadPixels, Graphics.CopyTexture, SetPixel(s), Apply and Reinitialize, plus
`Sprite.texture` and `ParticleSystem.shape.texture`:
- **ShapeTextureFollowSprite and Combustion_Debuff.** In LateUpdate, each hands a SpriteRenderer's `sprite.texture` to
  `ParticleSystem.shape.texture` when `isReadable`, and Unity's particle system samples a shape texture on the CPU.
  There are 31 of them in the data. 28 are Combustion_Debuffs: one on every boss that can burn (Beast, Dimon, Alcina,
  the Queen, the Prince, the Puppet, the Guardian, the Plague Bird, Nestling, the Apostle and the Priest) and one on
  Ruby (`GamePlayCore`). The other 3 are ShapeTextureFollowSprites on the control icons. 12 particle systems also name
  such a sheet as a serialized shape texture. By default the audit approves these sheets anyway: both scripts pass
  `null` when the texture isn't readable (what rubinite-vita's `RUB_SHAPE_TEXTURES=off` does), and Radical's particle
  system never samples a shape texture on the CPU, so the pack's non-readable copy changes no frame and no gameplay.
  `readable_audit.py --keep-shape-textures` keeps them out of the pack again, for when Radical samples shape textures.
- **TMP_FontAsset atlases.** A dynamic font asset writes its atlas on the CPU. The audit doesn't parse the population
  mode, so the 4 readable atlases (SILVER, SILVER BossName, ARIAL, LiberationSans; 9 MiB) stay.
- **Nothing else reads a shipped texture.** Mirror (ReadPixels, GetPixelData), AmplifyColor's LUTs,
  XPostProcessing's noise and the post-processing stack work on textures they make. AllIn1Shader.CreateNormalMap has
  no caller. The bug reporter, MCPForUnity's screenshots and DiscordWebhook aren't on any game path.
  `Image.IsRaycastLocationValid` (GetPixelBilinear) runs only with `alphaHitTestMinimumThreshold` set, and nothing
  sets it.

What a reader's renderer can show is taken broadly: every readable texture that anything under the renderer's
top-level GameObject references. That covers its SpriteRenderers' sprites, the clips of its Animators (override
controllers too), and its MonoBehaviours' object references, found in their raw bytes and followed through the
MonoBehaviours and ScriptableObjects they name, transitively. A tighter rule (the clips that animate the renderer
itself) would free only 1.9 MiB more.

Where the audit can't see who reads a texture, it keeps it, and its output's "unresolved" says why:
- A reader whose renderer isn't in the data (set at run time) keeps everything under its own top-level GameObject. A
  reader on no GameObject approves nothing.
- A texture or sprite named by a script field outside every reader's hierarchy stays: a script may hand it to a
  renderer at run time, and the audit doesn't trace where. uGUI's Image and RawImage are the exception, since they only
  draw theirs. In Rubinite this keeps 21 textures, named by ObjectPool, TimelineAsset, ActivationTrack, BehaviourTree,
  RuleTile and others.
- Textures and sprites in the Resources container (loadable by path) stay, and so do the sprites of clips no
  Animator's controller plays (Timeline tracks, clips a script plays).
- UnityEvent persistent calls carry their object arguments as field references, so the rule above covers them.
  Reflection isn't followed: the IL scan found none on Texture2D, Sprite or ParticleSystem members.

The result: **4 textures, 9.0 MiB, stay full**: the TMP font atlases. **152 are approved, 236.6 MiB**: the burnable
bosses' and Ruby's sprite sheets (Beast_Attack4 48.8 MiB, Beast_Opening 32.7, Beast_Execution 25.0, Alcina_Attack3
16.4, ...) that Combustion_Debuff gives to the fire's particle shape, plus smoke, AllIn1 colour ramps, the light fade
circle and a few one-off sprites. Loading those sheets uncompressed mid-fight froze Beast and Witch for 1.6-3.8 s on
the console and filled CDRAM; from the pack they load as `P4_ABGR`, `P8_ABGR` or DXT. The builder cuts an
approved texture's inline texels out of a copy of its serialized file (`tools/textures/strip_inline.py`: its image
data becomes 0 bytes, objects after it move down, and the copy is read back and checked object by object against the
game's file). Radical takes such an asset as the pack's only in data bound to the pack.

### What the stager stages

The pack: 1,883 textures, 66.5 MiB stored (LZ4; down from 89.6 MiB before paletted pixel art), 603.0 MiB of texels
(P8_ABGR 252.6, P4_ABGR 104.9, DXT5 102.0, DXT1A 64.0, DXT1 62.0, A8 13.8, RGBA8 3.8; largest single texture 4.0 MiB).
The stager leaves out what it stands in for and writes `radical-textures.required` (the manifest's SHA-256), so
Radical runs that data only with that very pack:

| | MiB |
|---|---|
| the game's data (and the events table) | 3960.8 |
| 45 `.resS` files only listed textures read (Radical never opens them) | -3072.5 |
| 2 `.resource` files only VideoClips read (Radical plays no video) | -127.9 |
| the video at the end of `resources.resource`, after its two AudioClips (`staging.json` "trimmed") | -58.9 |
| the approved readable textures' inline texels, cut from 13 serialized files ("stripped") | -236.6 |
| the FMOD banks no clip of the events table names (`Queen&King.bank`, `Master.strings.bank`) | -2.4 |
| the pack and its marker | +66.6 |
| **staged** | **529.2** (536.5 with video stills; 553.4 before paletted pixel art) |

The builder writes the cut copies (`stripped/`, `trimmed/`) beside the pack, and the stager sends them in place of the
game's files after checking both against the SHA-256s the builder recorded. The video cut works because Radical reads
a stream range only when something loads it, and it plays no video. Leaving out the two banks works because the port's
FMOD shim opens a bank file only to read a clip's subsound (`Radical.Audio.CreateFsb5Clip`), and it answers
`loadBankFile` by name from the events table.

Before it stages, it checks every file right in `Rubinite_Data` against the size and SHA-256 the builder recorded
(`staging.json` "files"): what to leave out was worked out from those files, so a changed, missing or new file stops
it. Names compare without letter case, as Radical opens them.

### What's left (545.4 MiB)

| kind | MiB | how it could shrink | saving |
|---|---|---|---|
| the 4 readable TMP font atlases (a dynamic font asset writes its atlas on the CPU) | 9.0 | into the pack only if the audit learns to read the fonts' population mode and they turn out static | at most 9 |
| FMOD banks (FSB5 Vorbis, 48 kHz, 125 kbit/s on average) | 208.9 | drop the subsounds no clip plays (WitchCore 19.7, Memory 14.5, Ghost 2.1, ...), rewriting the FSB5 and the events table's indices. First check that no programmer instrument or audio table plays them | about 51 |
| | | re-encode as lower-rate Vorbis (about 64 kbit/s, 32 kHz for SFX). This needs Radical's FSB5 reader to take setup headers other than FMOD's four, plus listening checks | about 100 more |
| scene objects (level23 16.6, level35 11.5, level45 10.4, ...) | 116.5 | pruned by `tools/scene_cuts/cuts.py` (166,943 of 617,863 objects across 48 level files; see "Scene cuts" below) | done (`level23` 22.8 -> 9.5 MiB) |
| the texture pack | 53.2 | lower caps for big backgrounds, or more DXT1A | 10-20 |
| `sharedassets43.assets.resS`: two listed 9.5 MiB textures and a 0.5 MiB Cubemap after them | 24.7 | patch the Cubemap's stream offset in a copy of `sharedassets43.assets` and stage a 0.5 MiB stream file | 24.2 |
| MonoBehaviours, other serialized data, sprites, animation | 80.7 | little to gain without rewriting scenes | small |
| legacy Fonts (TTF data in `resources.assets`) | 7.0 | fonts by language, as rubinite-vita did | up to 7 |
| `unity default resources`, shaders, materials and the rest | 13.5 | none worth it | 0 |

TitleMenu, frame 999, Vita3K (run `work/vita/emu/20261204-130507-i44`, RUBI00001 with only the slim data): the pack
bound to the data, 28 textures from it, none failed; Texture2D 10.2 MiB of device memory, render textures 20.3 MiB,
GXM CDRAM 20.6 MiB (65.6 with the full data), CDRAM free 74.0 MiB (36.5), C heap 118.3 MiB used (180).
rubinite-vita's budget for TitleMenu was 84.4 MB of textures and render textures (73.7 with DXT1A). On PC (D3D11,
`stage_data.py --local`, `RUBINITE_FMOD_EVENTS` set) the title is the same picture as with the full data, apart from
DXT and the downscale (a mean difference of 3 of 255 a pixel; the logo's hairline red stroke comes out shorter at
1024), Texture2D 104.4 MiB to 10.2 MiB. The full install with the pack (`--texture-subst`, not bound: each texture's own
texels checked, 28 in 503 ms) draws the very same pixels as the slim data.

Not done by substitution: rubinite-vita's fonts by language (a font asset's glyph table, not its atlas) and its
half-size masks (render textures the game makes, not Texture2D assets).

### Scene cuts

Every level file goes without the inactive subtrees nothing can ever activate (Radical's `tools/scene-cuts`,
docs/scene-cuts.md there): `recovered/build.py` runs `tools/scene_cuts/cuts.py` after a build, which scans the built
assemblies' IL, checks that `tools/scene_cuts/rules.json` covers every site it lists, and writes the cut files afresh
to `work/scene-cuts/files/` with `work/scene-cuts/scene-cuts.json` (the SHA-256 of every proof input: Radical's tool,
the rules, the scan, the game's serialized files, the assemblies). The stager sends them in place of the game's level
files only when every proof input is still the one recorded and each game file the one the cut was made from
(`--no-scene-cuts` sends the whole files), and PC runs and the engine gate take them through `RADICAL_DATA_OVERLAY`.
A failed proof removes `work/scene-cuts` and fails the build. Older engines without the scene cuts API
can still build the executable. Data staging requires the manifest and a smaller `level23` even with `--full`.
After repair, regenerate missing or partial cuts with `python -I tools/scene_cuts/cuts.py --force`.
Reserve `--no-scene-cuts` for development. Restarting Plague Bearer with the original scene can exhaust the Vita heap.

Stage the data before installing a release that uses external data. An existing stage can pass its own integrity
checks with whole levels. Compare its full stage digest with the expected data manifest for that release.
For Steam build 27284952 the verified export covers 48 levels and reduces `level23` from 22,752,996 to 9,491,892 bytes.

The rules started from the earlier Unity 2018.2 port's review (`rubinite-vita` `tools/downgrade/scene_rules.py`) and
were checked against this build's IL; every site the scan lists is a walker there or has its reason under `reviewed`.

Steam build 27284952: 166,943 of 617,863 objects in 48 level files. `PlagueRootLevel` 115,945 to 42,033 (its boss's
unused segments: each PlagueRootBodyManager uses the few its `bodies` list names), the hub 64,153 to 47,523,
`MirrorRoom` 53,332 to 33,283, `Garden` 29,134 to 22,891, `WitchLevel` 23,470 to 18,066.

On the console (2026-12-12, one console, the VPK of docs/vs-unity.md, only the staged level files changed, two
`RubFightBench` runs each, real time, 120 s fight window):

| Scene | Objects | Load (s) | Fight fps | p99 (ms) | C heap peak (MiB) |
|---|---:|---:|---:|---:|---:|
| `PlagueRootLevel` before | 115,945 | 44.27 / 44.58 | 57.5 / 57.7 | 34.8 / 34.3 | 90.0 / 89.8 |
| `PlagueRootLevel` after | 42,033 | **13.96 / 13.75** | 57.9 / 57.9 | 23.1 / 23.1 | 80.0 / 75.6 |
| `WitchLevel` before | 23,470 | 16.32 / 16.27 | 47.9 / 53.7 | 133.4 / 66.8 | 74.7 / 69.4 |
| `WitchLevel` after | 18,066 | 15.18 / 15.43 | 53.6 / 53.9 | 66.8 / 100.1 | 71.7 / 72.2 |
| `BeastLevel` before | 10,405 | 11.27 / 10.94 | 59.8 / 59.8 | 20.6 / 20.1 | 65.2 / 63.0 |
| `BeastLevel` after | 9,920 | 11.11 / 10.97 | 59.7 / 59.8 | 20.8 / 20.6 | 62.6 / 66.9 |

Unity 2018.2's own port loads `PlagueRootLevel` in 28.8 s (docs/vs-unity.md). Witch's fps and p99 move with how far
each run gets into the fire phase (docs/vs-unity.md), not with the cuts. (At the time of this December 2026
measurement the fixed newlib C heap was reserved up front; current builds use Radical's dynamic TLSF heap.) The
first-use list (recovered/first-use.txt) was recorded on whole scenes, so it still reads ahead textures only cut objects
used; a new list on the cut data is a follow-up.

## Shaders

Radical's built-in Cg covers `Sprites/Default`, `UI/Default` and the TMP SDF shaders. `recovered/cg/cg-programs.txt`
has the rest of what TitleMenu draws, each written from the game's DXBC (its disassembly and reflection names); a PC
run lists them as `drawn with no Cg program` (Radical logs that on PC as on the Vita):

| Shader | Program |
|---|---|
| `Sprites/SpriteHDR` | Sprites/Default's behaviour (the DXBC is the same) |
| `Shader Graphs/ColorGradient` | the gradient along `_Direction`, `_Tilling`/1000, `_Offset`, `_PixelStep` steps (the light shafts) |
| `Shader Graphs/SecondMaskEmission` | `_Color` (linear to sRGB) times `_EmissionTex`, plus `_ThirdColor` times `_ThirdEmissionTex` when `_SecondTex` is on |
| `Shader Graphs/MaskEmission` pass 0 | `_MainTex` plus `_EmissionTex.r` times linear-to-sRGB `_Color` times `_EmissionValue`, alpha scaled by `_Opacity` |
| `Shader Graphs/WaterShader` pass 0 | SGX543-friendly procedural caustics (periodic pure-ALU value noise with per-vertex fader noise and wrapped `_Time.y`) + highlight + direct shore foam (`tile.a * tile.r`) in half precision (3 texture taps, down from 8; deliberate Vita cut omitting the 5-tap textured foam blur `_FoamBlurAmount` and second specular sparkle noise pass `_SpecularColour`) |
| `Shader Graphs/WaterCaustic`, `UI_WaterCaustic` pass 0 | loop-free 2-layer counter-scrolled cellular caustics over `_Color` (SGX543 simplification: replaces Unity's 9-cell Voronoi loop with `min()` of two rotated cell grids, zero loops/trig/`sqrt`, 4096 s time wrap) |
| `Shader Graphs/WaterReflection` pass 0 | horizontally rippled `_MainTex` reflection over `_MaskTex` / `_WaveTex` (SGX543 simplification: 3-octave periodic pure-ALU value noise instead of Unity's integer-XOR noise) |
| `Shader Graphs/ShadowInWaterShader`, `PoisonGroundShader`, `FogShader 1` pass 0 | `_Tex` masked by `_MaskTex.r` (`* _Tex.a`, `* _Tex.b`, or `1 - _MaskTex.r`) |
| `Shader Graphs/Fire`, `Fire_BakedNoise` pass 0 | procedural pixel-art campfire flame (`Fire`: 2-octave periodic pure-ALU value noise, fixed-width SDF mask AA without `ddx`/`ddy`, branchless `lin_to_srgb` gamma hoisted on uniform `_Color`, half-precision output; `Fire_BakedNoise`: `_NoiseTex` lookup, hard squared-distance flame and circle masks without `ddx`/`ddy` or `sqrt`, half-precision colour: the Witch's FlameCircle draws ~1,100 of these flames at once, "The Witch's fire" below) |
| `Shader Graphs/SaveSlot_FrameEffect_NGPlus` pass 0 | NG+ save-slot frame flame with 2-octave periodic pure-ALU value noise, alpha clip at 0.5, optional `UNITY_UI_CLIP_RECT`, and premultiplied UI output |
| `Shader Graphs/TrailShader` pass 0 | animated noise-dissolved weapon/dash trail (SGX543 simplification: 3-octave periodic pure-ALU value noise replacing integer-XOR noise) |
| `Shader Graphs/SpriteDissolve` pass 0 | noise-driven dissolve with glowing edge (SGX543 simplification: 3-octave periodic pure-ALU value noise) |
| `Shader Graphs/AxisMove`, `SliceScreenFX`, `DottedLine`, `Tentacle`, `BlinkScreenEffect` pass 0 | exact translations of each Shader Graph's DXBC (UV-scrolled sprites, slash-line screen flash, SDF dashed bar/tentacle mask, eye-blink vignette) |
| `Shader Graphs/PixlelGlitchFade` pass 0 | pixelated Voronoi cell dissolve + radial sphere mask (SGX543 simplification: pure-ALU 3x3 Voronoi hash + triangle wave + squared distance) |
| `Shader Graphs/SpriteBlur` pass 0 | 5-tap sprite blur (centre + 4 diagonals) scaled by `100 / _Size * _Float` in half precision, tinted by `_Color` |
| `2DxFX_Extra_Shaders/ColorOnly` pass 0 | half-precision lerp of sampled RGB toward `_FillColor_Color_1.rgb` by `_FillColor_Color_1.a`, alpha × `_SpriteFade`, times vertex colour (character silhouettes for `LightMaskCamera` / `MaskCamera`) |
| `2DxFX_Extra_Shaders/DoodleDraw`, `Brightness`, `LiquidWave`, `Distortion`, `RoarDistortion` pass 0 | exact translations of each 2DxFX extra shader's DXBC (`DoodleDraw` draws UI dialogue/prompt boxes such as the "Talk" prompt background; `RoarDistortion` samples `_MainTex` directly, not a GrabPass) |
| `2DxFX/Standard/GrassFX`, `2DxFX/Standard/Liquid`, `2DxFX/AL/Color` pass 0 | wind-swayed foliage (`GrassFX`), liquid ripple (`Liquid`, SGX543 simplification: 2-wave ripple replacing the original 27 `cos()` calls), and lit-sprite colour fill (`AL/Color`) |
| `Alpha Masked/Sprites Alpha Masked - World Coords`, `Unlit Alpha Masked - World Coords` pass 0 | world-space (or object-space under `_SCREEN_SPACE_UI`) `_AlphaTex` mask multiply for `ToJ.Mask` FocusAiming cone |
| `UI/Fire` pass 0 | procedural UI flame matching `Shader Graphs/Fire` with 2-octave periodic pure-ALU value noise, vertex-computed screen phase, and optional `UNITY_UI_CLIP_RECT` / `UNITY_UI_ALPHACLIP` |
| `TextMeshPro/Bitmap` pass 0 | pixel-snapped bitmap glyph rendering (`_FaceTex` RGB × vertex colour, `_MainTex` glyph alpha) with optional `UNITY_UI_CLIP_RECT` / `UNITY_UI_ALPHACLIP` |
| `Particles/Standard Unlit` pass 1, `Legacy Shaders/Particles/Additive (Soft)`, `Focus/Particles/Alpha Blended (Instanced)` pass 0 | vertex-coloured unlit particles (alpha blend, alpha premultiply, soft additive; `EFFECT_BUMP` scales alpha by Unity's GrabPass base-blend weight `saturate(c.a - _DistortionBlend)` and discards when `<= 0.001`, so pure-refraction distortion materials such as `ParticleMat_Distortion` and `GlitchFrame_Distortion` draw nothing instead of opaque black quads on all layers including UI/TitleMenu, and `VitaLowCuts` disables emission on non-UI/non-sub-emitter pure-distortion systems on Vita, keeping `stopAction != None` playback intact with zero emitted particles) |
| `Hovl/Particles/Blend_CenterGlow`, `Add_CenterGlow`, `AddTrail`, `Blend_TwoSides` pass 0 | multi-texture flow-distorted particles, ribbon trails, and two-sided Fresnel cutout particles |
| `Custom/TilemapMaskWriter`, `Custom/SpriteMasked` pass 0 | alpha-cutout stencil writer (`ColorMask 0`) and stencil-masked premultiplied sprite with optional 10-slot `CHANGECOLOR_ON` palette swap |
| `AllIn1SpriteShader` (`AllIn1SpriteShader`, `ScaledTime`, `UiMask`) | `DISTORT_ON` (`ATLAS_ON`) plus `CHROMABERR_ON`, `GREYSCALE_ON`, `COLORRAMP_ON`, `HITEFFECT_ON`, `OUTBASE_ON`/`ONLYOUTLINE_ON`, `GRADIENT_ON`/`GRADIENT2COL_ON`/`RADIALGRADIENT_ON`, `FADE_ON`, and `GLOW_ON` in the exact DXBC evaluation order (`GREYSCALE_ON` and `HITEFFECT_ON` before `GRADIENT_ON`), using `half` colour/blend arithmetic (keeping UV, `pow`, `sqrt`, and fade math in `float`) |
| `BlendModes/{SpriteDefault, UIDefault, ParticleDefault}/{Grab, GrabShared0..3, UnifiedGrab}` pass 1 | PC reads the real GrabPass (since radical#162); GXM has none, so each mode the blend unit can draw gets a program and the blend it draws with (`cg-programs.txt`'s seventh field, Radical's `docs/vita-shaders.md`, "Blend modes without GrabPass"; "BlendModes on the Vita" below): the light modes (Overlay, SoftLight, HardLight, VividLight, LinearLight, PinLight, HardMix) as the Switch build's doubled multiply (`blendmodes-light2x`, `Blend DstColor SrcColor`), Multiply, ColorBurn, LinearBurn and DarkerColor as a multiply and Darken as a min (`blendmodes-to-white`), Screen, ColorDodge and LighterColor as a screen, LinearDodge as an add and Lighten as a max (`blendmodes-to-black`), the target's alpha kept; Difference, Exclusion, Subtract and Divide draw a normal straight-alpha blend. All discard `alpha < 0.01` as the DXBC does |
| `Hidden/Amplify Color/Mask` passes 0, 2, 18, 20 | the 1024x32 LUT, blended by 1 - `_MaskTex` (LightingMap), single-tap Mobile LUT in half precision (passes 0/2 routed to Mobile, matching passes 18/20), with `_Exposure` on HDR passes 2/20 |
| `Hidden/Amplify Color/Base`, `Blend`, `MaskBlend`, `BlendCache`, `ProcessOnly` passes 0, 2, 18, 20 | unmasked LUT (`Base`), LUT blend (`BlendCache` + `Blend` / `MaskBlend`, used by FocusAiming), and exposure/copy (`ProcessOnly`), single-tap Mobile LUT in half precision (passes 0/2 routed to Mobile, matching passes 18/20) |
| `Hidden/X-PostProcessing/RapidVignetteV2` passes 0, 1 | exact translation of X-PostProcessing's ClassicMode and ColorMode vignette (`PlagueRootLevel` opening and corridor/memory scenes), with signed `_RenderViewportScaleFactor` Y-flip for zero-copy direct-to-backbuffer output; PPv2's `Hidden/PostProcessing/Uber` `VIGNETTE` subset comes generically from Radical's built-in Cg registry. On Vita, `RubCompat.PostFx` runs in lightweight profile (`s_VitaWhitelist`: `Vignette`, `RapidVignetteV2`, `EdgeDetectionRoberts`, and all 6 `Glitch*` effects, with `quadVignette` enabled by default, no dithering, `OnRenderImage` disabled on frames/cameras with no active effect, and final pass drawn directly into `dst` with zero temp RT and zero trailing blit), skipping expensive passes (`Bloom`, `ColorGrading`, `Grain`, `LensDistortion`, `ColorReplace`); set `RUBINITE_POSTFX=0` to disable |

Every fragment program that does colour arithmetic does it in `half`, by the rule in Radical's `docs/vita-shaders.md` ("Precision", radical#476): texture results as `(half4)tex2D(...)`, vertex colours as `half4 COLOR0`, and what is computed from them, while texture coordinates, pixel and world distances, `_Time`, procedural noise and the LUT coordinates stay `float` and uniforms are converted where used. The compiler's `fastprecision` option is not a substitute (it also lowers UV, time and world math), and casting a `float4` result through `half4` is dropped by the compiler, so the source itself computes in half. Only the procedural programs whose colour is a uniform times an ALU result (`water-caustic`, `ui-water-caustic`, `dotted-line`, `ui-fire`, `saveslot-fire`), the Amplify LUT blend cache (1024x32) and copy stay `float`. Earlier, thirteen of them (`water`, `fire`, `sprite-blur`, `second-mask-emission`, `sprite`, `color-only`, `particles-unlit`, `allin1-base`, `allin1-distort`, and the four `amplify-{base,blend,mask,maskblend}-lut` Mobile shaders, with passes 0/2 routed to the Mobile LUTs and the four redundant `amplify-*-lut-std` files removed) had gone half together with SGX543MP4+-friendly tap/ALU counts. On the console see "Half-precision colour" below.

Real PS Vita A-B-B-A (`RADICAL_CG_PROGRAMS` switching between `main` `3278399` and these shaders on the same VPK binary, `radical` `036251a`, `Low` quality, pre-compiled `app0:shader-cache.bin`, 181 steady frames per run):
- `TutorialSpecialAttackLevel` (full-screen `WaterShader` + campfire `Fire` + `ShadowBlurMaster` + `AllIn1` + `Amplify Color`, A-B-B-A): `work_ms` p50 **`35.42 → 30.48 ms` (`-4.95 ms`, `-14.0%`)**, p95 **`49.76 → 45.06 ms` (`-9.4%`)**, `gpu_wait_ms` p50 **`1.60 → 0.03 ms`**, wall **`47.34 → 42.16 ms` (`21.1 → 23.7 fps`, `+12.3%`)**, 0 errors.
- `NestlingLevel` (six HDR `CandleFire` + burning `OnFire` horizon + `AllIn1` + `Amplify Color`, A-B-B-A; CPU-bound, `gpu_wait_ms` p50 `0.03 ms`): `work_ms` p50 `46.66 → 46.90 ms` (`+0.5%`), 0 errors.
- `TitleMenu` (HDR `TitleLogo_ForGlow` `SecondMaskEmission` + `Amplify Color/Mask` + `ColorGradient`; VSync-capped at 60 Hz): `work_ms` p50 `16.40 → 16.39 ms`, wall `16.75 → 16.65 ms` (`59.7 → 60.1 fps`), 0 errors.
- `BeastLevel` (boss arena + `AllIn1` + `Amplify Color`; CPU-bound, `gpu_wait_ms` p50 `0.03 ms`): `work_ms` p50 `32.34 → 32.28 ms` (`-0.2%`), p95 `64.60 → 59.31 ms` (`-8.2%`), 0 errors.

Stand-ins and deliberately skipped shaders:
- **Stand-ins:** AllIn1's remaining unimplemented keywords draw the base sprite with the implemented effects above; BlendModes' Difference, Exclusion, Subtract and Divide draw as normal blend; `Hidden/Amplify Color/Mask`'s unused linear/dither/tonemapping passes (odd passes, 6–17, and 24–35) fall back to copying the source (`amplify-copy.frag.cg`), while `Base`/`Blend`/`MaskBlend`/`ProcessOnly` implement Gamma passes 0, 2, 18, and 20 only.
- **Skipped (never visibly drawn or GrabPass-only):**
  - `Standard` pass 0: only used by 3 placeholder/inactive materials (`defaultMat`, `Default-Material`, `Additive`, e.g. inactive `Dimon_Mesh` in `PrisonCell`), never visibly drawn in 2D gameplay.
  - `Game/Distortion`, `Game/Distortion_NamedGrab`, `Custom/VignetteBlur`, `Particles/Standard Surface` (`EFFECT_BUMP`): screen-space GrabPass effects (`_GrabTexture`/`_GrabTex`). Radical has no GrabPass, and `Game/Distortion` uses `Blend One Zero`, so compiling it with an unbound `_GrabTexture` would draw solid black quads over effects. (`Particles/Standard Unlit` `EFFECT_BUMP` has a Cg pass shared with non-distortion variants; `particles-unlit.frag.cg` scales alpha by `saturate(c.a - _DistortionBlend)` and discards pure-refraction fragments across all layers including UI/TitleMenu, while `VitaLowCuts` disables emission on non-UI/non-sub-emitter pure-distortion systems with `_DistortionBlend >= 0.999` on Vita, preserving `stopAction != None` playback with zero emitted particles.)
  - Shader Graph `ShadowCaster` passes (pass 1) and unused `Hidden/Amplify Color/*` linear/dither/tonemapping passes: never rendered during 2D Gamma gameplay (only logged during warmup if queried).

## First-use list

Rubinite loads much of its data the first time it needs it: `Resources.Load` of the data overviews
(`LevelDataOverview` at the intro's end, the SaveMenu's `TalismanDataOverview` and friends), a boss's attack sprites
and effects the first time they play, each fight's object pool. On the console each is a run of cold reads on a visible
frame. Radical loads them during the scene's own load instead (its docs/first-use.md), from `recovered/first-use.txt`,
which the stager ships as `Data/radical-first-use.txt`.

The list is generated, never edited by hand. `tools/first_use_list.py` runs the fourteen fights' win routes ([fights.md](fights.md)), `story-tutorial`,
`savemenu-open` (the SaveMenu's first open with the save the story route wrote) and the fourteen fights as
`RubFightBench` starts them (the warp the console's scoreboard measures) on PC, hidden and silent at
`RADICAL_FIXED_DT=50` with `RADICAL_FIRST_USE_TRACE`, and merges the traces with Radical's `tools/first_use.py`,
together with traces recorded on the Vita (`--device-traces`):

```
# on the console, one bench run per fight with the trace on (run.py game ... --env
# RADICAL_FIRST_USE_TRACE=ux0:data/radical-game/RUBI00001/first-use-trace.tsv); each run's folder gets the trace
RADICAL_ROOT=<radical> RUBINITE_FMOD_EVENTS=<events.json> python -I tools/first_use_list.py \
    --radical <radical.exe> --schemas <radical main checkout>/work/typetrees --device-traces <the 14 traces>
```

The list names shader variants too (`var` lines, Radical's docs/first-use.md): the Vita reads a variant's part of
its shader's program blob from the card the first time the variant is drawn, and the scene's shader warm-up only
makes the variants of the materials loaded by then. The hit-stop's first frame drew `Particles/Standard Surface` pass
2 (the hit overlay's distortion, which has no Vita Cg program and draws nothing) and the post-process `Uber` with
`VIGNETTE`: 8–27 ms of reads on that frame in all thirteen fights that had a hit-stop in the bench. The device traces
carry what only the Vita does: the Low preset's `distort` copies of AllIn1 materials draw `WAVEUV_ON`-only variants
(PlagueRoot's worms, 33 ms of reads at their creation), and textures the Vita's scene prewarm leaves to their first
draw for its fast-memory budget.

The list names FMOD banks too (`bank` lines, Radical's docs/first-use.md). The first clip from a bank opens it: the
RIFF chunk headers and the FSB5 header table, seven small reads with two cold seeks, about 9 ms on the console's card,
once a run. In the benches that was the fight's first boss sounds (EyesTree.bank at EyesTree's f72, PlagueSource.bank
and WitchCore.bank + Guardian.bank at f40 of PlagueRoot and Witch_FirstRun) and later ones (Dimon.bank at EyesTree's
f422, PlagueRoot.bank at f501). The banks a fight first opens on a game frame are opened at the end of its load
instead; a bank its own load opens (Beast.bank, Nestling.bank, MasterMT.bank, Memory.bank) isn't listed.
On the console (2026-12-11, one profiled bench run per fight with the trace on, the list before and after the bank
lines on one VPK) a bank's first open took 7–37 ms on the main thread, 4–12 ms of it reads; the frames it fell in went
from 39.0 to 16.6 ms (EyesTree f71), 65.0 to 15.0 (EyesTree f421), 35.4 to 16.5 (Ghost f739) and 225.7 to 187.7
(PlagueRoot f500). PlagueRoot's and Witch_FirstRun's first banks open on the frame after the load, already seconds
long. No bank opens in the game's frames with the list. The header tables cost 6–34 KiB of C heap a fight.

Audit (2026-12-11, `radical` first-use variants PR + this list, one profiled bench run per fight on the console with
the trace on, `first_use.py lazy`): the storage reads in the game's frames went from 20–133 a fight (old list) to
1–19, and the hit-stop's first frame from 80–101 ms of work with 8–27 ms of reads to 16–45 ms with none. What's left:
the FMOD banks' first open (7 small reads, about 9 ms, for each of a fight's banks: `io` rows; the list now opens
them during the load, above), the game's ScriptableObjects (`S`, never loaded ahead:
their loads run game code), and a few textures the fast-memory budget left to their first draw.

Run it again when the routes, the game's data or what this port changes in the game (passes, compat) change. The same
routes give the same list. The stager stages it with the data (`--first-use` for another file). It replaces the
hand-written `RADICAL_PRELOAD_RESOURCES` the pack's `vita.env` had. That one loaded the SaveMenu's overviews (ScriptableObjects)
at TitleMenu's load, which changed the warp routes: an overview's `OnEnable` saw the game's state at another moment.
The list only reads such objects' bytes ahead.

The list in the repo is from Steam build `27284952`, recorded on Windows (D3D11, hidden window) from the fourteen fights' win routes, `story-tutorial`, `savemenu-open` and the fourteen benches, merged with one bench run per fight on the console: 20016 lines, 3286 of them textures (2483 `LP`, 803 `L`), 683 shader variants (`var`) and 17 FMOD banks (`bank`). Record it on a device that draws. The null renderer (a device-less Linux or Colab run) never reads texels, so its traces have no texture lines. The first list for this build was made that way: 13840 lines, all objects. Every texture a fight first drew in play, such as the hit-stop overlay `BreakFrame_Distortion` (20–45 ms on the console, the first frame of each fight's first hit-stop), was then read and decoded on a visible frame. It also listed objects the scene's own load reaches through its texture prewarm, which doesn't run without a device; a device run loads those during the load. Radical's `tools/first_use.py make` now refuses such traces. The engine checks every line against the data.

## Memory

*(Historical early Vita3K baseline before the memory cuts, texture substitution pack, and dynamic TLSF C heap — see [vita-memory-budget.md](vita-memory-budget.md) for current budgets; Radical now uses a dynamic TLSF C heap that reserves nothing up front, and `recovered/build.py` sets `VITA_HEAP_MB = 128` as a soft speculative cache budget.)* dn2cpp's metadata and the asset database (104 files, 728,172 objects) took 58 MiB of the C heap before the first
scene. In TitleMenu, at frame 999: C heap 180 MiB in use (245.7 MiB taken), GC heap 36.3 MiB, GXM CDRAM 65.6 MiB,
LPDDR 16 MiB, kernel user memory free 42.4 MiB, CDRAM free 36.5 MiB. With Radical's default 192 MiB heap the first
TitleMenu frame ran out of C heap (Radical's host now logs the failing `operator new` with a backtrace), so the
wrapper originally built with 256 MiB. Eight BC7 textures and two DXT5 ones whose sides aren't powers of two were decoded to
RGBA8 at upload (GXM has no BC7, and its block formats need power-of-two sides), about 20 MiB of device memory.

`recovered/game-pack.json` opts into `vita.env.RADICAL_VITA_GXM_PREWARM_LPDDR_MIB = "16"` (emitted to `app0:radical-game.txt`; overridable via `run.txt`). Radical defaults LPDDR prewarm to `0` (`radical#349`) because GXM LPDDR shares the kernel user partition with Boehm GC, whereas with the wrapper's soft 128 MiB speculative C-heap budget (`VITA_HEAP_MB` in `recovered/build.py`, under Radical's dynamic TLSF heap) Rubinite peaks at ~15.2 MiB LPDDR with ~109 MiB free kernel user RAM (`PlagueRootLevel`, real console: eliminates two 54 ms runtime shared-LPDDR block allocations at `-4.0 MiB` steady-state free user RAM vs `0` MiB prewarm, with neutral fps and `work_ms` p50).

## Frame times (Vita3K, not the console)

Vita3K on the Vita host (dynarmic JIT, lavapipe), `RADICAL_FIXED_DT=1`: frame 0 ends 57 s after the process starts, 37 s of it
compiling 457 GXP programs with an empty shader cache (each run clears it by default), GameStartup's intro 44 ms p50 / 62 ms p99, TitleMenu (frames
700-999) 132 ms p50 / 165 ms p99 of work. Console numbers will differ.

## Input

InControl has no Windows-platform profile for Radical's `"PS Vita"` joystick (its built-in Vita profile only loads on
`PSM` / `PSP2OS`, and omits triggers), so without port wiring it falls back to `UnknownDevice` where holding any button
flips `ApplicationCore` into dead `JoyStick` mode and breaks D-pad navigation.

`recovered/passes/VitaInput.cs` and `recovered/compat/Pad.cs` attach a native `InControl.RubVitaInputDevice`
(`PlayStationVita` style, 14 button controls with L/R mapped to both bumpers and triggers as `"L1"`/`"R1"` and Select as
`"Share"`, plus left and right sticks) and disable `ApplicationCore`'s touch-to-keyboard switching while starting in
`JoyStick` mode:

- Active automatically on PS Vita (`Radical.Runtime.Target() == "vita"`), and on PC when joystick 1 is named `"PS Vita"`
  before `InControlManager.OnEnable` (e.g. `frame -1 connect joystick1 "PS Vita"` in
  `tools/reference-capture/routes/vita-pad-prologue.txt`).
- `RUBINITE_VITA_PAD=1` or `0` forces the native Vita pad device on or off. The choice is evaluated once at InControl
  startup.

### Button prompts

With the native Vita pad active, `ControlIconSetting.GetDataForJoystickController` uses the port's
`RubCompat.VitaPadGlyphs` for pause (**START**), the player menu (**SELECT**) and the shoulders (**L** and **R**).
Both the bumper bindings used for paging and the trigger bindings used in combat show the same physical key.
The bindings and the other icons stay unchanged. Each replacement has four press frames for both UI and world
prompts. The port creates them once on demand, so rebuilding the game assembly or VPK is enough. The texture
substitution pack and staged data need no changes.

## LiveArea

The PS Vita bubble icon, LiveArea background, start gate, and launch splash are declared in `recovered/livearea.json`
and generated at build time by `tools/rubinite_livearea.py` from Rubinite's SHA-256-pinned Steam store artwork
(app `1845250`: `library_600x900_2x.jpg`, `library_hero.jpg`, `logo_2x.png`, `capsule_616x353.jpg`, cached under
`work/livearea-store/` and never committed). Outputs are quantized to 8-bit indexed PNGs with k-means palette refinement
(`kmeans = 8`) and validated against Radical's `tools/web-builder/livearea.py`:

- `sce_sys/icon0.png` (128x128 opaque): Ruby crop `[0, 255, 405, 660]` from `library.jpg`.
- `sce_sys/livearea/contents/bg0.png` (840x500 opaque): crop `[700, 0, 1742, 620]` from `hero.jpg` (frames Ruby to the left of the centered start gate).
- `sce_sys/livearea/contents/startup.png` (280x158 transparent `tRNS`): shadowed `logo_2x.png` at 0.92 scale.
- `sce_sys/pic0.png` (960x544 opaque): cover crop from `capsule.jpg`.
- `sce_sys/livearea/contents/template.xml`: Radical's `style="a1"` template.
- `sce_sys/param.sfo`: `TITLE_ID=RUBI00001`, `TITLE=Rubinite`, `STITLE=Rubinite` (from `recovered/game-pack.json`'s
  `vita` section).

`recovered/build.py --arch armv7` generates `work/livearea/` and passes `--vita-livearea` automatically when building
the `vpk` stage (`--no-livearea` skips it; an explicit `--vita-livearea <dir>` overrides it). Note that Colab `vita`
builds (`colab_build.py vita`) bypass `recovered/build.py`, so their VPKs do not include LiveArea assets unless injected
afterwards. For an already-built (or Colab-built) VPK, `python -I tools/rubinite_livearea.py --pack-vpk <vpk>` generates
and injects the validated LiveArea set atomically.

## Vita Switch cuts & mask throttling

`recovered/passes/VitaSwitchCuts.cs` and `recovered/compat/VitaSwitchCuts.cs` restore the six compiled-out `#if UNITY_SWITCH` performance cuts from `Assembly-CSharp` as reflection-free, Vita-only defaults (PC stays unchanged; every switch is overridable with `RUBINITE_*` or `RADICAL_GAME_*`):

- **LightMask every 2nd frame (`RUBINITE_LIGHTMASK_EVERY=2`):** skips alternate `LightMaskCamera.LateUpdate` renders and disables the camera on skipped frames (state tracked per throttled camera).
- **FocusBar throttle (`RUBINITE_FOCUS_THROTTLE=1`):** updates `FocusBar` UI redraws at reduced cadence.
- **Cosmetic animator idle sleep (`RUBINITE_IDLE_SLEEP=1`):** sleeps idle cosmetic `Animator`s when outside transitions/motion.
- **Cosmetic animator half-rate (`RUBINITE_ANIM_HALFRATE=1`):** steps cosmetic `Animator`s every 2nd frame with `2*dt`.
- **PlagueRoot mask camera throttle (`RUBINITE_MASK_THROTTLE=switch`):** throttles `PlagueRootLevel` secondary mask camera renders.
- **PlagueRoot caustic disable (`RUBINITE_CAUSTIC_DISABLE=1`):** disables the `PlagueRootLevel` water caustic overlay.

### Real PS Vita console A-B-B-A (`radical` `036251a` + `rubinite-radical` `0b03763`, `444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, `RADICAL_GAME_SWITCH_AB=all:10`, balanced `(seg0+seg3)/2` vs `(seg1+seg2)/2`)

| Scene | A (`OFF`) wall avg | B (`ON`) wall avg | Wall delta | `work_ms` p95 (A → B) | Errors |
|---|---:|---:|---:|---:|---:|
| `TutorialLevel` | 50.91 ms (19.8 fps) | **44.46 ms (22.5 fps)** | **-6.45 ms (-12.7%)** | 49.84 → 49.86 ms | 0 |
| `BeastLevel` | 67.86 ms (15.8 fps) | **58.28 ms (17.5 fps)** | **-9.58 ms (-14.1%)** | **95.69 → 65.82 ms (-31.2%)** | 0 |
| `PlagueRootLevel` | 17.91 ms (55.8 fps) | **17.27 ms (57.9 fps)** | **-0.64 ms (-3.6%)** | **19.45 → 17.96 ms (-7.7%)** | 0 |
| `EyesTreeLevel` | 113.22 ms | **108.34 ms** | **-4.88 ms (-4.3%)** | **268.3 → 224.4 ms (-16.4%)** | 0 |

## Vita script & animator cuts

`recovered/passes/VitaScriptCuts.cs` and `recovered/compat/VitaScriptCuts.cs` apply 12 reflection-free, Vita-only script and animator optimizations across `Assembly-CSharp.dll`, `Assembly-CSharp-firstpass.dll`, and `InControl.dll` (adapted from MIT `rubinite-vita`, attributed in `THIRD_PARTY_NOTICES`; PC behavior is unchanged and every cut is overridable via `RUBINITE_*` / `RADICAL_GAME_*`):

- **Input & culling:** `NoKeyboardReads` (unconditionally skips `InControl` keyboard polling when enabled), `RouteSpriteCulling` (disables custom `CullSpriteRenddereByCamera` loops in favor of engine culling).
- **Script hot spots:** `LighterFocusItems` (`FocusItem` wall-check every 4th frame), `ThrottleBlendChecks` (checks blend state every 4th frame), `CacheMaskees` (`ToJ.Mask` re-collects maskees every 30th frame), `ScalerFreeze` (freezes static `CanvasScaler`s until resolution changes), `RouteBurnParticles`, `QuietHiddenIcons`. (`CanvasIdleDisabler` is handled directly by `VitaArenaScriptCuts` with a zero-Dictionary per-instance cache.)
- **Animator idle sleep:** `SleepIdleLavas` (`NestlingLava`), `SleepIdleEyes` (`SmallEye`), `SleepScrubbedHud` (`BossUI` / `PlayerUI` / `BloodDustDisplayWithAnimator`), using Unity 6's `keepAnimatorStateOnDisable` and waking only animators put to sleep by the cut.
- **Frame number:** the Vita cuts read the frame number through `RubCompat.FrameClock.Count`: a PlayerLoop system right after `TimeUpdate.WaitForLastPresentationAndUpdateTime` reads `Time.frameCount` once a frame, so the cuts' per-object hooks don't each make an engine call. It is `Time.frameCount` itself whenever the system isn't running (PC, before it is in, after a `SetPlayerLoop` dropped it; the cuts' runners notice and put it back). `RUBINITE_FRAME_CLOCK=0|1` overrides the default (on on the PS Vita).

### Real PS Vita console A-B-B-A (`radical` `10e21cb` + `rubinite-radical` `b2a1e84`, `444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, `RADICAL_GAME_SCRIPT_AB=all:10`, balanced `(seg0+seg3)/2` vs `(seg1+seg2)/2`, on top of merged `#80` + `#81`)

| Scene | A (`OFF`) wall avg | B (`ON`) wall avg | Wall delta | `work_ms` p50 / p95 (A → B) | Cut errors |
|---|---:|---:|---:|---:|---:|
| `TutorialSpecialAttackLevel` | 28.83 ms (34.7 fps) | **27.20 ms (36.8 fps)** | **-1.63 ms (-5.6%)** | 25.74 → 25.72 / 35.03 → 34.87 ms | 0 |
| `BeastLevel` | 74.93 ms (13.3 fps) | **43.30 ms (23.1 fps)** | **-31.63 ms (-42.2%)** | 32.93 → 36.58 / **74.45 → 49.51 ms (-33.5%)** | 0 |
| `PlagueRootLevel` (60 Hz VSync) | 17.02 ms (58.8 fps) | 17.27 ms (57.9 fps) | +0.25 ms (+1.5%) | 16.30 → 16.29 / 17.28 → 17.29 ms | 0 |
| `NestlingLevel` *(seg 0 walk-in; seg 1–3 active)* | seg 3: 55.23 ms (55.77 p50) | seg 1–2: 59.28 ms (**49.78–52.75 p50**) | seg 1–2 p50 **-3.0 to -6.0 ms** vs seg 3 | seg 0–3 pooled: 42.73 → 52.31 (walk-in alias) | 0 |

## Graphics quality, PC settings cleanup, and RenderTexture caps

`recovered/passes/VitaQuality.cs` and `recovered/compat/VitaQuality.cs` apply three Vita-only defaults (PC stays completely untouched — zero scene-load hooks, zero `FindObjectsOfTypeAll` scans, zero RT resizes; every switch is overridable with `RUBINITE_*` or `RADICAL_GAME_*`):

1. **Force `GraphicQuality = Low (2)` on Vita (`DataSaver.GetGraphicQuality` + `GraphicData.SetDefault`):**
   - In Rubinite's `Assembly-CSharp`, `GraphicQuality` controls only `DataSaver.GetRenderScale()` (`High = 0 -> 1.0`, `Medium = 1 -> 0.5`, `Low = 2 -> 0.25`), consumed by `RenderTextureResizeWithScreen.ApplySize()`.
   - Fresh Vita saves default to `Low` (`240x136` masks instead of `960x544`) and `FrameRateMode.VSync` (`0`, 60 fps target), and the Vita read path (`DataSaver.GetGraphicQuality` -> `GetRenderScale`) always returns `Low` regardless of what `SettingData.json` stores (so legacy saves with `"graphicQuality": 0` still run at `Low` without rewriting the save file, and saves remain PC-compatible). `RUBINITE_GRAPHIC_QUALITY` / `RADICAL_GAME_GRAPHIC_QUALITY` (`high|medium|low|save`) remains supported as an explicit override for A/B testing.
2. **Hide PC-only Graphics menu rows & `GraphicQuality`, force VSync (`RUBINITE_PC_SETTINGS=0` on Vita):**
   - Hides the `fullScreen`, `resolution`, `frameRate`, and `graphicQuality` rows in `GraphSettingPaper` (leaving only `Display Equipped Talismans`, moved into the top row slot, selected on entry with `selectOnUp = null` and `selectOnDown` preserved to `Default` unless pointing at a hidden row), and hides the Keyboard/Mouse tab in `SettingMenu.Init`, adapted from `rubinite-vita`'s `Menus.cs` (MIT).
   - Forces `DataSaver.GetFrameRateMode()` to `FrameRateMode.VSync` (`0`, 60 fps). (`radical#331` pins `Screen.width/height` to `960x544` on Vita, so no `ApplyResolution` guard is needed.)
3. **Cap fixed-size `1920x1080` RenderTexture assets & downgrade HDR/D32 formats (`RUBINITE_RT_CAP=1`, `RUBINITE_RT_HALF=1` on Vita):**
   - Scales oversized fixed-size RT assets (`1920x1080` -> `960x544`, screen-space masks `<= 0.5x` or quality scale, keeping `FoucsTutorial` readable at `0.5x` = `360x240` regardless of quality, skipping RTs owned by `RenderTextureResizeWithScreen` which `MaskScale` already sizes, and leaving `1024x32` LUT strips untouched) and converts `R16G16B16A16_SFloat` -> `R8G8B8A8_UNorm` and `D32_SFloat_S8_UInt` -> `D24_UNorm_S8_UInt` before GXM allocates GPU memory (clearing any already-created RT after recreation).
   - Optional RT inventory dump (`RUBINITE_RT_DUMP=1`) and benchmark harness (`RUBINITE_QUALITY_BENCH=1` + `RUBINITE_QUALITY_AB` / `RUBINITE_WARP_SCENE`) are strictly opt-in behind port environment variables.

### Real PS Vita `High` vs `Low` visual & perf check (`RADICAL_GAME_GRAPHIC_QUALITY=high` vs `low`)

Measured on real PS Vita hardware (`444/222/166 MHz`, `RADICAL_FIXED_DT=50`, shipped `RT_CAP=1` + `RT_HALF=1`, where `High` renders `LightMaskCamera` / `AimingMask` at `480x272` and `Low` at `240x136`, saves sandboxed via `RADICAL_TEST_CALLS`):

| Scene (same-frame `960x544` backbuffer pairs) | Frames | Per-shot MAE (`/255`) | Max channel diff (`/255`) | Pixels `>2` / `>10` | Visible difference |
|---|---:|---:|---:|---:|---|
| `TutorialLevel` (misty water + campfire) | `1100, 1650, 1740` | `0.0027–0.0031` | `4–7` | `0.013–0.020%` / `0.000%` | Imperceptible |
| `TutorialSpecialAttackLevel` (water + campfire + mask) | `1050, 1180, 1270` | `0.0030–0.0031` | `6–7` | `0.016–0.018%` / `0.000%` | Imperceptible |
| `BeastLevel` (dark forest arena + boss) | `1150, 1310, 1390` | `0.0102–0.0253` | `1–2` | `0.000%` / `0.000%` | Imperceptible |
| `EyesTreeLevel` (arena + active Focus Aim `f1710`) | `1250, 1600, 1710` | `0.0699–0.0939` | `3–10` | `0.003–0.014%` / `0.000%` | Imperceptible (`Focus` corridor draws on `UICamera` at `960x544`) |
| `NamelessChurch` (stained-glass light beams + Focus `f1270`) | `1050, 1180, 1270` | `0.0564–0.0618` | `3–4` | `0.002–0.005%` / `0.000%` | Imperceptible (sub-step softening along soft diagonal light edges) |

Because `GraphicQuality` only scales smooth, low-frequency screen-space masks (`LightingMap`, `AimingMask`, `CharacterMask`) sampled bilinearly by `Amplify Color` — never the `960x544` backbuffer, pixel art, or UI — players cannot distinguish `Low` (`240x136`) from `High` (`480x272`) on the Vita screen.

Un-shot fps and GPU memory (1 run each, `RADICAL_FIXED_DT=50`, `RT_HALF=1`):

| Scene | `High` (`480x272` masks) fps / `work_ms` p50 (p90) | `Low` (`240x136` masks) fps / `work_ms` p50 (p90) | Peak CDRAM (`High → Low`) | Peak LPDDR (`High → Low`) |
|---|---:|---:|---:|---:|
| `TutorialLevel` (`f1600–2199`, `n=600`) | `60.68 fps` / `16.47 ms` (`16.53`) | `60.69 fps` / `16.47 ms` (`16.55`) | `40.00 → 39.10 MiB` (`-0.90 MiB`) | `13.50 → 12.40 MiB` (`-1.10 MiB`) |
| `BeastLevel` (`RUB_PERF_SEG`, `n=884–885`) | `58.91 fps` / `16.43 ms` (`17.70`, `p99 24.42`) | `58.94 fps` / `16.43 ms` (`17.66`, `p99 23.99`) | `41.70 → 40.80 MiB` (`-0.90 MiB`) | `11.60 → 10.50 MiB` (`-1.10 MiB`) |

### RenderTexture inventory & Vita3K memory before/after (`TutorialLevel`, 3,500 frames)

Measured on `radical` `036251a` + `rubinite-radical` `0b03763`, `TutorialLevel` (historical `RADICAL_FIXED_DT=1` tutorial route, 3,500 frames, `--clear-saves`):

| Metric | Before (`main`: High, 1080p) | After (`perf-quality-rt`: Low + RT cap) | Delta |
|---|---:|---:|---:|
| Peak RenderTextures device memory (13 RTs) | **36.1 MiB** | **5.0 MiB** | **-31.1 MiB (-86.1%)** |
| Peak GXM CDRAM | **40.3 MiB** | **24.7 MiB** | **-15.6 MiB (-38.7%)** |
| Peak GXM LPDDR | **24.6 MiB** | **9.0 MiB** | **-15.6 MiB (-63.4%)** |
| Kernel free CDRAM / user RAM | 58.0 / 173.4 MiB | **74.0 / 189.3 MiB** | +16.0 / +15.9 MiB |

Per-RT breakdown in `TutorialLevel` (Vita3K `Low`, 9,950 frames through Focus aim, `RenderTexture 5.1 MiB device` across 14 RTs, 0 shader misses):

| # | RenderTexture | Before (`main` High, pre-`radical#331`) | After (`Low` + RT cap) | Created |
|---:|---|---|---|---|
| 0 | `FoucsTutorial` | `720x480` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | `360x240` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`0.5x` on all qualities) | 0 |
| 1 | `CharacterMask` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | owned by `RenderTextureResizeWithScreen` (`960x544` when created; released on scene load when inactive) | 0 |
| 2 | `AimingMask_MissionFailed` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | **`240x136`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 1 |
| 3 | `SliceScreenTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 4 | `SliceScreenLightMaskTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 5 | `CamMask_MemoryTransition` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 6 | `LightingMap` | **`1920x1080`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 7 | `AimingMask` | **`1920x1080`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 8–11 | `MidBlendLut` ×2, `BlendCacheLut` ×2 | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | 1 |
| 12–13 | `TempBuffer 1/2 960x544` (camera temp) | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` | 1 |

*(Fixed-size `1920x1080` `D32_SFloat_S8_UInt` assets not owned by `RenderTextureResizeWithScreen` — such as Fog/Poison scene masks — are scaled and converted by the same scene-load pass; any already-created RT recreated on Vita is immediately cleared via `GL.Clear`.)*

### The kill silhouette and the pixel grid (2026-12-11)

Two things a playtest on the console showed: the red-and-white silhouette when a boss dies was blocky, and the saving
icon had stray pixels at its edge. Both come from drawing at the Vita's 960x544 what the game made for 1920x1080.

**The silhouette (`RUBINITE_RT_SHOWN`, on by default on the Vita).** `CharacterMaskCamera` draws the killed character
into `CharacterMask`, and a `RawImage` (`RowImage`) puts that texture over the whole screen. Its
`RenderTextureResizeWithScreen` is `switchOnly` with `ignoreGraphicQuality` and `extraScale = Half`: on the Switch the
game keeps it at half the screen whatever the quality; elsewhere it follows the quality. The Vita forces `Low` (0.25),
so it was 240x136 (4x4-pixel blocks), and keeping it at `0.5x` (480x272) still produced visible 2x2 pixelation and pink
bilinear fringes along white-on-red silhouette edges on the Vita's 960x544 screen. The masks Amplify Color blends with
stay soft at low resolution; a mask shown directly as an image doesn't. Now a resizer's render texture that some
`RawImage` shows keeps full native screen size (`ShownMinScale = 1.0f`, 960x544, and `CharacterMask` is excluded from
`HalfMaskNames`), whatever the quality: `VitaQuality.MaskScale` gets the resizer and finds the shown textures with one
`FindObjectsOfTypeAll<RawImage>` per scene load. `CharacterMaskCamera` is inactive during all combat (0 ms combat GPU
cost, `created=0`), and `VitaQuality` calls `Release()` on any created resizer-owned shown RT on `SceneManager.sceneLoaded`
and at the end of `GameWinEffect.Reset()` / `DisableMask()` when no active camera targets it and no visible `RawImage`
displays it — reclaiming the 4.08 MiB CDRAM as soon as the next scene resets `GameWinEffect` so tight-CDRAM fights like
`GhostLevel` keep their full headroom even after earlier boss defeats (Radical/Unity recreates the RT automatically the
next time `CharacterMaskCamera` renders into it).

| `CharacterMask` | memory (RGBA8 + D24S8) | at 960x544 |
|---|---:|---|
| 240x136 (initial Low) | 0.25 MiB | blocky: 4x4-pixel steps along every edge |
| 480x272 (prior `0.5x` floor) | 1.04 MiB | visible 2x2-pixel steps and pink bilinear fringes along white-on-red edges |
| **960x544 (now)** | **4.08 MiB** *(active only; 0 MiB after scene load)* | crisp 1:1 native silhouettes matching PC 1080p |

Which render textures are shown as images (`RawImage.texture` in the data): `CharacterMask` (26 `RowImage`s: the win
screen in `GamePlayCore`, the execution cutscenes in `PrisonCell` and `level42`, the witch's final strike, red and
white, in `Witch_FirstRunLevel`) and `FoucsTutorial` (30 `VideoDisplay`s, a fixed 720x480 asset the RT cap already
keeps at 360x240). `SliceScreenTexture` (full size) and `SliceScreenLightMaskTexture` (0.5) reach the screen through
`Unlit/Texture` materials and were already at least half. `LightingMap`, `AimingMask`, `AimingMask_MissionFailed`,
`CamMask_MemoryTransition` and the fog, poison and shadow masks are blended, and keep following the quality.

**The saving icon (`RUBINITE_UI_PIXEL_SNAP`, on by default on the Vita).** The icon is a 30x35 frame of
`UI_SavingIcon` (a 120x175 sheet of 18 frames with no gutter, point-filtered, kept lossless by the texture pack) drawn
at 3x on a canvas scaled to 1920x1080. At 960x544 that is 45x52.5 pixels, and its left edge lands at x = 898.5,
exactly on a pixel centre: that pixel samples u = the frame's left edge, which rounds to the texel before it. The last
frame of the animation (`UI_SavingIcon_1`) then shows `UI_SavingIcon_0`'s feather tip as a one-pixel line left of the
book. Radical on the console, Radical on PC and the real game at 960x544 (`tools/reference-capture/capture.py --width
960 --height 544`) draw the very same pixels; at 1920x1080 every edge is on whole pixels and there is no line. It's
the class, not the icon: the whole UI is laid out for 1920x1080 and drawn at half that, so every odd-sized or
odd-placed element has edges half way across pixels, and its point-filtered texels come out one and two pixels wide.
576 point-filtered sheets in the data have sprites whose neighbour has content on the shared edge, 22 of them drawn
by uGUI `Image`s (the Intro's `IntroSheet_1`..`5` panels, the skill book, the skill and boss-destroyed screens,
`BossIcon_LoadSaveButton`, `SkillsTreeIcon_2`, the map's level icons, ...).

Unity's own fix is `Canvas.pixelPerfect`, which puts every `Graphic`'s rect on whole pixels
(`Graphic.GetPixelAdjustedRect`); the game already ticks it on 68 of its 770 screen-space canvases. On the Vita,
`VitaQuality` now ticks it on every root screen-space canvas (and their prefab assets, so later instances are too) at
each scene load and rebuilds those canvases' graphics once. Radical's `RectTransformUtility.PixelAdjustRect` returned
the rect unsnapped, so it did nothing before; radical#516 implements it as Unity does (corners rounded half up,
conformance probe `pixeladjust`), which also fixes those 68 canvases on PC.

Not done here: the texture pack resamples big point-filtered sheets to powers of two and compresses them
(`IntroSheet_3` 1743x1304 to 2048x1024 DXT1A, `UI_SkillBook_v2` 1920x1080 to 2048x1024 DXT5), which mixes texels
across neighbouring frames along their shared edges too. A builder that kept such sheets at their own size (or
padded each frame) would cost memory; nothing on screen has shown it yet.

### `distort` on the real PS Vita (PlagueRootLevel, 2026-12-11)

`radical` `5a7b1a8` + `rubinite-radical` `vita/plagueroot-gpu-cuts` on `9d98913`, one VPK (`--precompile-shaders`, 1,116
GXPs, 0 runtime compiles), `RubFightBench` warp with `routes/bench/PlagueRootLevel.txt`, `RADICAL_FIXED_DT=50`, saves
sandboxed, separate processes, order A B B A. A is main's preset (`glow,ambient,light-nestling,aim-ui,particles,bursts`),
B the default with `distort`. GPU ms from a `RADICAL_GPU_PROFILE=gpu` set (it makes the CPU wait for the GPU, so its fps
are not comparable); fps and frame times from a second set without profiling.

| | A | B | Δ |
|---|---:|---:|---:|
| GPU frame ms p50 | 19.47 / 19.48 | 14.59 / 14.57 | **−4.9** |
| Main Camera scene ms p50 | 15.43 / 15.46 | 10.55 / 10.52 | −4.9 |
| post-process ms p50 | 4.02 / 4.02 | 4.03 / 4.03 | 0 |
| fps (`RUB_PERF_SEG`) | 53.35 / 53.57 | 57.34 / 57.21 | **+3.8** |
| `work_ms` p50 / p90 / p99 | 16.78 / 22.7 / 33.3 | 16.50 / 19.6 / 26.0 | −0.3 / −3.1 / −7.3 |
| longest frame (load stalls) | 71.6 / 70.1 | 72.7 / 72.7 | ≈ |

With the GPU at 14.6 ms the fight is CPU-bound again (`work_ms` p50 16.5). What is left on the GPU's side: the
`ShadowInWater`/`ShadowInPlatform` and `PoisonGround` composites (about 2.9 ms each in round 4's per-draw dump), the two
water `SpriteMask` stencil writes (about 1.8 ms each), and Amplify Color's light mask pass (about 2.8 ms). They show the
player's and the worm's shadows, the poison hazard, the water region the worm draws in and the level's lighting, so
they stay; they are plain one- and two-texture full-screen passes, the engine's general full-screen cost.

### Half-precision colour on the real PS Vita (2026-12-11)

The port's programs went half by radical#476's rule (above, "Shaders"); in PlagueRootLevel that covers the
`ShadowInWater`/`ShadowInPlatform` and `PoisonGround` composites, `2DxFX_Extra_Shaders/Brightness`, `RapidVignetteV2`
and the `BlendModes` normal/multiply stand-ins (the water `SpriteMask` writes are Radical's built-in `Sprites/Mask`,
half since radical#476). Radical `b761bf0` + this port, two VPKs with the same eboot (A: `main`'s programs, B: half),
`--precompile-shaders` (1,116 GXPs each, 0 runtime compiles), `RubFightBench`, `RADICAL_FIXED_DT=50`, sandboxed saves
cleared, separate processes on one console. GPU ms from an A B B A set with `RADICAL_GPU_PROFILE=gpu`
(`RADICAL_GPU_PROFILE_WINDOW=600-1200`), fps and frame times from a B A A B set without profiling.

| | PlagueRoot A | PlagueRoot B | EyesTree A | EyesTree B | DarkRuby A | DarkRuby B |
|---|---:|---:|---:|---:|---:|---:|
| GPU frame ms p50 | 14.30 / 14.25 | **13.57 / 13.55** | 13.82 / 11.35 | 11.61 / 13.94 | 14.57 / 14.60 | 14.55 / 14.56 |
| Main Camera scene ms p50 | 10.30 / 10.26 | **9.58 / 9.55** | 9.68 / 7.23 | 7.52 / 9.83 | 11.7 | 11.7 |
| fps (`RUB_PERF_SEG`) | 56.76 / 56.94 | 56.88 / 56.81 | 57.52 / 57.30 | 57.12 / 57.69 | 54.95 / 54.09 | 54.48 / 54.28 |
| `work_ms` p50 / p90 | 16.5 / 19.4 | 16.5 / 19.5 | 16.5 / 19.8 | 16.5 / 19.7 | 16.5 / 21.0 | 16.5 / 20.6 |
| longest frame | 72.4 / 73.1 | 69.6 / 71.5 | 67.3 / 64.8 | 64.2 / 71.6 | 85.2 / 74.2 | 74.1 / 75.2 |

- PlagueRoot's GPU frame drops 0.7 ms, all of it in the main camera. The fight was already paced at 60 Hz
  (`work_ms` p50 16.5 ms in both), so fps and frame times don't move; the GPU has the 0.7 ms more headroom.
- EyesTree's profiled window falls on two phases of the fight (one pair of runs around 13.9 ms, the other around
  11.5); within each phase A and B are level. DarkRuby's main camera is AllIn1, WaterShader and Sprites/Default
  (already half) plus four ColorGradient quads, and doesn't change.
- The look: shots at frames 150, 300, 450 and 600 of PlagueRoot (the corridor walk-in, with the vignette), EyesTree
  and DarkRuby are byte-identical between A and B (EyesTree within 2/255). TitleMenu differs in 0.1% of its pixels by
  at most 6/255 (the ColorGradient light shafts). Fight frames later on differ between any two runs, A or B, by
  timing; DarkRuby's dark gradients, stretched, band the same in both (the bands come from Amplify Color's LUT).

### AllIn1's fade at rest (DarkRubyLevel, 2026-12-11)

`DarkRubyLevel`'s arena was GPU-bound (bench #5: 55.43 fps, 269 dropped frames a minute). A per-draw split of one fight
frame on the console (each draw in its own GXM scene, a temporary `RADICAL_GPU_PROFILE` mode, not merged) put about 70%
of the arena's `Main Camera` scene in the 32 `GroundVain` vein sprites (`AllIn1SpriteShader` with `FADE_ON`,
`GRADIENT2COL_ON`, `GREYSCALE_ON`). Turning their keywords off one at a time (the same VPK, `GPU_PROFILE=gpu`) showed it
is the fade: without `FADE_ON` the scene went from 14.6 to 8.2 ms; without the gradient and greyscale it didn't move;
with the veins hidden it was 5.0 ms.

The veins ship with `_FadeAmount = -0.1`. At or below `-0.01 - max(_FadeBurnTransition - 0.01, 0.002)` the fade is an
exact no-op: the alpha factor is 1 for every fade texel and the burn colour is 0. The programs still read `_FadeTex` and
`_FadeBurnTex` for every pixel. `allin1.frag.cg` now skips the fade (both reads and its
math) behind a branch on the uniform, so the picture is the same and a later dissolve (`SetDissolveFX` animates
`_FadeAmount` on some sprites) still draws. 27 of the game's 52 `FADE_ON` materials ship at rest.

Real PS Vita (second console), `radical` `5b6e242` + this port on `90c981e` (#144's half precision in both), VPKs with
`--precompile-shaders` (0 shaders compiled at run time in every run), `RubFightBench` warp, `RADICAL_FIXED_DT=50`,
sandboxed saves, separate processes, A B B A, window = `RUB_PERF_SEG`:

| | A (main) | B (fade at rest skipped) |
|---|---:|---:|
| GPU frame ms, average (`RADICAL_GPU_PROFILE=gpu`) | 19.59 | 14.98 |
| `Main Camera` scene ms | 15.25 | 9.13 |
| wall fps | 54.56 / 54.08 | **58.79 / 59.27** |
| dropped frames a minute | 319.7 / 351.3 | **67.9 / 40.2** |
| `work_ms` p50 / p90 / p99 | 16.43 / 20.99 / 33.31, 16.43 / 31.38 / 33.36 | 16.42 / 16.59 / 33.06, 16.43 / 16.58 / 22.59 |
| frames over 33 ms | 59 / 70 | 12 / 7 |

What's left: the slice effect (`SliceScreenCore`). For about a second after a slice, `EnemyRendererCamera` or
`PlayerRendererCamera` renders the arena a second time into `SliceScreenTexture`, with a view twice as wide as the main
camera's (on PC as on the Vita). That scene costs 11.6 ms. Most of it is the water around the island
(`Shader Graphs/WaterShader`, 350x350 point-filtered caustic textures with no mip chain) and one large background sprite.
GPU frames in those bursts are 18-20 ms, and they cause most of B's dropped frames (14 of 22 spikes over 33 ms
are present waits, `tools/spikes.py`).

### The slice screen's water (DarkRubyLevel, 2026-12-11)

The slice screen's second render (above) was the water's caustics. Measured on the second console with
`RADICAL_GPU_PROFILE=gpu` over the fight (`RubFightBench`, `RADICAL_FIXED_DT=50`, frames 2600-3550), one run per
variant, each a VPK with `--precompile-shaders` (0 shaders compiled at run time). The first four rows ran on `radical`
`b33ebcc` + port `549f7a0`, the last two on `radical` `86c9a74` + port `31c98f6`; the fight's state differs between runs:

| Variant (temporary test builds, except the last) | `EnemyRendererCamera` scene (ms) | `Main Camera` scene (ms) | GPU frame on slice frames (ms) |
|---|---:|---:|---:|
| as on main | 12.11 | 9.37 | 20.3 |
| `SliceScreenTexture` at 0.75 of its size (720x408, `RUBINITE_SLICE_RT_SCALE=0.75`) | 7.52 | 9.18 | 15.7 |
| `SliceScreenTexture` at 0.5 (480x272) | 4.66 | 9.14 | 12.8 |
| water without caustics everywhere | 6.67 | 7.58 | 14.8 |
| caustic coordinates from the vertex stage (non-dependent reads, no wave per pixel; static) | 9.62 | 8.64 | 17.8 |
| **`slice-water`: only the slice screen's water without caustics (this change)** | **7.96** | 9.21 | **16.1** |

- **What it costs.** The pass is fill-bound: a smaller texture cuts it in proportion. Most of its fill is
  `Shader Graphs/WaterShader` on the water tilemap around the island, and most of that is the caustics: two dependent
  reads of `CausticTexture`/`CausticTextureHighlights` (stored 512x512 DXT5) and the wave arithmetic, per pixel. Moving
  the coordinates to the vertex stage takes 2.5 ms off the pass, but a port's vertex program can't read `_Time` or the
  material's constants (the game's vertex stage doesn't reflect them), so it can't animate them there.
- **Not mips.** The slice camera (orthographic size 10 against the main camera's 5.5, into a 960x544 texture) draws
  the caustics at about 1.5:1 to 2:1 and the large background sprite (`Roy_MemoryScene_GrassGround_Separated`, DXT1) at
  about 1.4:1; the water tile atlas (`Water_Tile`, 24 texels to the unit) is magnified. Radical's GPU bench
  (`docs/vita-engine.md`, "When a chain pays") measures no cost for DXT without mips up to 3.8:1, so a chain would buy
  these nothing and cost a third more memory. `RUBINITE_LOW_DUMP_DRAWS` now prints each sprite's texture and texels per
  target pixel (`minify=`) for the main camera and for the cameras drawing into textures.
- **Not a smaller texture by default.** During the split the screen shows `SliceScreenTexture` magnified about 1.5
  times; at 0.75 the pixel art goes soft and at 0.5 blocky. `RUBINITE_SLICE_RT_SCALE` (0.25-1, default 1) stays for
  A/B runs. One run at 0.875 had a 200 ms frame at a slice, so it isn't a default either.
- **What this change does.** The water program skips the caustics when both caustic colours' alpha are 0, where they
  change nothing (an exact no-op, a branch on uniforms). The Low preset's new `slice-water` part (on by default on the
  Vita, off on PC; `recovered/compat/VitaLowSlice.cs`) sets those alphas to 0 on the scene's `WaterShader` materials
  while a camera draws into `SliceScreenTexture` (`Camera.onPreRender`) and puts them back after it
  (`Camera.onPostRender`). The main camera's water keeps its caustics. The caustics are a 4-18% brightening of the grey
  water, and the split screen shows them for a second: screenshots of `SliceScreenTexture` with and without them look
  the same. Gameplay is untouched.

Real PS Vita (second console), `radical` `86c9a74` (main, with radical#493) + port `31c98f6` (main, A) and this
branch (B), one VPK each with `--precompile-shaders` (0 runtime compiles in every run), `RubFightBench` warp,
`RADICAL_FIXED_DT=50`, sandboxed saves, separate processes, A B B A, window = `RUB_PERF_SEG`:

| | A (main) | B (`slice-water`) |
|---|---:|---:|
| wall fps | 58.92 / 59.34 | **59.45 / 59.65** |
| dropped frames a minute | 59.9 / 36.0 | **28.0 / 16.0** |
| 1% low (fps, `frame_ms`) | 26.6 / 28.9 | **29.7 / 33.0** |
| frames over 33 ms | 9 / 4 | 2 / 2 |
| `work_ms` p99 | 27.30 / 20.84 | 21.49 / 21.56 |
| slice frames in the window (draws >= 150) | 115 / 61 | 89 / 57 |
| dropped frames within 2 of a slice frame | 11 / 7 | 5 / 3 |
| peak CDRAM / LPDDR (MiB), texture spill | 32.2 / 16.7, 0 | 32.2 / 16.7, 0 |
| kernel free user / CDRAM at exit (MiB) | 119 / 42 | 119 / 42 |

No memory changes: nothing new is allocated. The slices themselves still drop a few frames: the slice frames' GPU
time is 16.1 ms on average, up to 17.6 ms.

What's left in DarkRubyLevel:
- **The slice pass is 8 ms.** Beyond the water: the veins (`GroundVain`, AllIn1), the background sprite, the water
  shadow tilemap and the masks, each 1-1.5 ms in it. Caustics computed in the vertex stage would need an engine hook
  letting a port's vertex program read the constants the game's fragment stage has (`_Time`, the material's); measured
  above at 2.5 ms of the slice pass and 0.7 ms of the main camera, here and in every scene with `WaterShader`.
- **A burst at the fight's start.** For about 15 frames from f2758 the main camera's scene runs 16-18.5 ms, falling
  back to 13 ms. It isn't the slice; `RADICAL_GPU_PROFILE=gpu-split` doesn't split the main camera's scene, so what it
  is still needs a per-draw split.

## Vita Render cuts (`ShareGrass`)

`recovered/passes/VitaRenderCuts.cs` and `recovered/compat/VitaRenderCuts.cs` port `ShareGrass` from `xob0t/rubinite-vita`'s `Render.cs` (MIT, attributed in `THIRD_PARTY_NOTICES`; `RUBINITE_GRASS_SHARE=static` on Vita, `0` on PC):

- **`RUBINITE_GRASS_SHARE=static|share|0` (Vita default: `static`; PC default: `0`):** owns grass optimization on Vita (Low preset keeps grass visible). After `SceneTransition` unloads (~5 frames after load), collapses per-sprite `2DxFX/Standard/GrassFX` materials with identical `(Heat, _Alpha, Speed, renderQueue, shaderKeywords)` into shared canonical materials (`176 -> 3` in `BeastLevel`), then applies one of two modes:
  - **`static` (Vita default):** disables all active `_2dxFX_GrassFX` components (`176` in `BeastLevel`, `201` in `EyesTreeLevel`) and `_2dxFX_GrassFXManager` while guarding `_2dxFX_GrassFX.OnDisable()` via `ShouldSkipGrassDisable()` so `SpriteRenderer`s keep their initialized shared GrassFX material without swapping or leaking materials (`0` grass `Update()` crossings/frame; static grass in its initial pose).
  - **`share` (opt-in swaying):** re-registers active grass blades with `_2dxFX_GrassFXManager` and defers `RebuildPrimary()` out of `Register`/`Unregister` to a single O(n) rebuild in `Update()` via zero-reflection Cecil hooks (eliminating the O(n²) ~15k `GetComponent` burst). Visual-only trade-off in `share` mode: blades share one `windTime` starting at `0` (one-time sway phase reset ~5 frames after transition) and advance by the first primary's `Speed`.
  - Gameplay is unchanged; PC default is `0` (zero runner, zero subscriptions, zero hooks active).
- **Skipped `Render.cs` cuts:** `StaticAbove` (superseded by Radical `#339` static sprite caching/batching; `Transform.hasChanged` always returns `true` in Radical), `LayoutFilter` (Radical does not fire `RectTransform.reapplyDrivenProperties`), and `DarkFold` (superseded by Radical's zero-copy `screen_accum` handoff and O(1) `culling_mask == 0` skip).

### Real PS Vita console benchmark (`radical` `7bb4265` + `rubinite-radical` `4099b20`, separate processes, interleaved 2 runs/state, `RADICAL_FIXED_DT=50`, `RADICAL_GAME_GRAPHIC_QUALITY=low`, no `RADICAL_LOG_SYNC`, `0` runtime shader compiles)

#### `OFF` vs `share` (swaying) vs `static` (Vita default) — same VPK & console

| Scene (window) | `OFF` `work_ms` p50 / p90 (draws) | `share` p50 / p90 (draws) | `static` p50 / p90 (draws) | `static` vs `OFF` (`static` vs `share`) | `gpu_wait` p50 | `RUB_RENDER_CUTS` registration (`frame=44`) |
|---|---:|---:|---:|---|---:|---|
| `BeastLevel` (`f134–435`, `n=299`) | `28.07` (`27.82, 28.32`) / `34.54` (`239.5`) | `24.24` (`24.50, 23.98`) / `32.61` (`160.5`) | **`23.69`** (`23.18, 24.19`) / **`31.80`** (`165.0`) | **`-4.38 ms` (`-15.6%`)** / `-2.74 ms` p90 (`-0.55 ms` p50, `-0.81 ms` p90 vs `share`) | `0.03 ms` | `share`: `15.7–15.8 ms` (`41.5–42.3 ms` frame); `static`: `17.1–32.9 ms` (`46.9–56.2 ms` frame; `173` swapped, `176` parked) |
| `EyesTreeLevel` (`f200–600`, `n=400`) | `35.14` (`35.32, 34.96`) / `43.38` (`219.0`) | `35.20` (`35.05, 35.34`) / `41.93` (`219.0`) | **`35.20`** (`34.86, 35.53`) / `42.22` (`222.0`) | `+0.06 ms` p50 / **`-1.16 ms`** p90 (`0.00 ms` vs `share`, `0` grass `Update()`/f) | `0.03 ms` | `share`: `2.53–2.54 ms` (`33.7–35.0 ms` frame); `static`: `3.20–3.34 ms` (`30.5–30.6 ms` frame; `201` parked) |

#### Rebased `port#94` (`26.6 MiB` Beast CDRAM) check (`OFF` vs `share`, including `NestlingLevel` 0-grass control)

| Scene (window) | `OFF` p50 / p90 (draws) | `share` p50 / p90 (draws) | Delta p50 | Peak mem CDRAM / LPDDR / C / GC (MiB, `OFF → ON`) |
|---|---:|---:|---:|---|
| `BeastLevel` (`f134–435`, `n=302`) | `27.85` / `35.13` (`244.0`) | `25.29` / `33.71` (`160.0`) | **`-2.56 ms` (`-9.2%`), `-84.0` dr** | `27.1 / 12.5 / 54.0 / 39.3 → 26.6 / 12.5 / 55.3 / 39.3` (`0` stalls) |
| `EyesTreeLevel` (`f200–600`, `n=400`) | `35.33` / `42.71` (`219.0`) | `35.56` / `42.25` (`225.0`) | `+0.23 ms` (`-0.46 ms` p90) | `28.3 / 12.5 / 59.5 / 39.3 → 28.4 / 12.5 / 61.1 / 39.3` |
| `NestlingLevel` (`f220–600`, `n=381`) | `35.11` / `38.61` (`530.5`) | `36.03` / `38.43` (`558.5`) | `+0.92 ms` (0 grass; fight variance) | `21.7 / 12.5 / 48.9 / 39.3 → 21.4 / 12.5 / 48.3 / 39.8` |

### Static sprite meshes (`VitaStaticSprites`)

`recovered/compat/VitaStaticSprites.cs` brings back `Render.cs`'s static sprites, which the line above skipped: Radical's static batch cache cuts the draws, but every active `SpriteRenderer` is still culled, sorted and checked each frame. `NestlingLevel` has 633 active sprites; its 211 candle flames and their 211 `LightMask` sprites never change. On the console those cost `render: scene_sprites` + `render: cull_and_sort` ~2.3 ms of a 17 ms fight frame.

- **`RUBINITE_STATIC_SPRITES=1|0` (Vita default `1`, PC `0`):** in each scene's load frame (`sceneLoaded`, before `Start` and the first visible frame, so the cost hides behind the load), sprites with nothing on or above them but Transforms, `SpriteRenderer`s and 2D colliders become one `MeshRenderer` per (root, layer, sorting layer and order, material, texture), parented to the group's deepest common ancestor; their `SpriteRenderer`s are turned off. Sprites `VitaLowCuts`' scan turns off a few frames later (`VitaLowCuts.WillHide`: glows, grass, `_MaskTex` users) stay sprites and are watched. Whatever only becomes static after the load stays a sprite until the next load. Only a (sorting layer, order) with at least `RUBINITE_STATIC_SPRITES_WORTH` (48) static sprites is looked at.
- **Draw order:** Radical draws one sorting layer and order in creation order, and a new mesh is the newest renderer, so a group is merged only if nothing that could move draws after its members, a static sprite left out after them doesn't overlap them, and interleaved groups don't overlap where their order flips; only layers some camera draws together count. Renderers of the bucket that don't draw now and are newer than a member are watched.
- **Changes:** once the scene has settled (`SceneTransition` gone, `VitaLowCuts.ScanBusy` false), every member and watched renderer is checked once at ≤1.5 ms a frame; after that 3 members (`RUBINITE_STATIC_SPRITES_CHECK`) and 1 watched renderer are checked a frame; a member turned on, off, moved, recoloured, re-sorted or given another sprite or material, or a watched renderer drawing, puts its group back as sprites for the scene.
- `NestlingLevel` gets 2 groups (422 sprites); skeletons stay sprites (a few candle bases after them overlap). The merge runs in the load frame: 160 ms on the console (candidates 79, renderer scan 50, plan and meshes 32), inside the load stall (it cost a visible 146 ms hitch 8 frames after the load before).

Real PS Vita (the second console), `RubFightBench` `NestlingLevel`, game build 27284952 (`radical` `701bf41` + this port), one VPK built with `--precompile-shaders` (0 runtime compiles), separate processes, sandboxed saves cleared, `RADICAL_FIXED_DT=50`, window = `RUB_PERF_SEG`:

| State | fps (runs) | `work_ms` mean / p50 / p90 / p99 | `gpu_wait` p50 | draws p50 |
|---|---:|---:|---:|---:|
| `RADICAL_GAME_STATIC_SPRITES=0` | **57.98** (58.08, 57.88) | 16.93 / 16.43 / 19.31 / 27.3 | 0.9–1.5 | 49–51 |
| default (on) | **59.27** (59.47, 59.07) | 16.59 / 16.41 / 18.07 / 23.3 | 3.4–4.0 | 47–49 |

Profiled window on game build 26734516 (`RADICAL_PROFILE_WINDOW=400-1000`, `RADICAL_PROFILE_ICALLS=0`): `render: scene_sprites` 2.50 → 1.31 ms/f, `render: cull_and_sort` 2.11 → 1.00 ms/f.

## Vita Low-preset cosmetic pruning & `ParkCosmeticScripts`

`recovered/passes/VitaLowCuts.cs`, `recovered/compat/VitaLowCuts.cs`, and `recovered/compat/VitaLowRules.cs` port the `Low.cs` cosmetic preset (split into independently switchable parts) and `Perf8.cs`'s `ParkCosmeticScripts` (`EyeMoveController`, `MoveOnWaterFX`) from `xob0t/rubinite-vita` (MIT, attributed in `THIRD_PARTY_NOTICES`; PC unchanged by default):

- **`RUBINITE_LOW_PRESET=on` (Vita) / `off` (PC):** Vita default (`on`) enables only the parts that measured as a real win on PS Vita hardware: **`glow,ambient,light-nestling`**:
  - **`glow` (default on Vita):** hides static decorative `BlendModes/*` / glow sprites (`35`/`40`/`243`); measured a win in all three scenes (`-0.47 ms` Beast, `-1.03 ms` EyesTree, **`-8.12 ms` Nestling**).
  - **`ambient` (default on Vita):** stops decorative ambient dust/cloud/light `ParticleSystem`s (`stopAction == None`, non-fire); measured **`-4.46 ms`** in `EyesTreeLevel`.
  - **`light-nestling` (default on Vita):** applies flat darkness LUT (`0.5`) and disables `LightMaskCamera` **only in `NestlingLevel`** (where it saves **`-3.75 ms`** and `-114` draws), while every other scene keeps the game's real lighting (`LightMaskCamera` + `LightingMap` LUT). Leaving `NestlingLevel` (via `OnSceneUnloaded` / `OnSceneLoaded` / `TitleMenu` revert) immediately restores `AmplifyColor_Dark.MaskTexture`, re-enables `LightMaskCamera`, and clears `VitaSwitchCuts.LowForceLightMaskOff`. `RUBINITE_LOW_PRESET` overrides in both directions (`off` or `glow,ambient` disables Nestling flat lighting; `light-flat` / `glow,ambient,light-flat` enables flat lighting globally).
  - **`distort` (default on Vita; `recovered/compat/VitaLowDistort.cs`):** an `AllIn1SpriteShader` sprite with `DISTORT_ON` that covers at least 10% of the main camera's view draws without the distortion: the renderer gets a copy of its material with `DISTORT_ON` off (one copy per material). On the Vita GPU the distortion is a second texture fetch plus a dependent read of the sprite texture for every pixel, and these sprites are full-screen water layers and large overlays. The sprites stop wobbling; nothing else changes. Actors, pooled effects, colliders, UI, telegraph/warning names, masks and sprites only a mask camera draws keep their material; leaving for `TitleMenu` puts the originals back. It touches `PlagueRootLevel` (27: the underwater floor, the submerged platform and its darkening, the 14 dark blurs under platforms, pillar bases and lights), `MasterLevel` and `MasterSceneCamp` (15 each: the blood-sea water and waves, the submerged pillars), `QueenLevel` (10 mist covers), `WitchLevel` (3 mist covers), `EndingSea` (6 sky reflections) and `DarkRubyLevel` (1 mist cover); no other fight scene has such a sprite. The stripped materials select the game's own variants without `DISTORT_ON` (`<none>`, `WAVEUV_ON`), so they run `allin1.frag.cg` without distortion from the pre-compiled cache. `RUBINITE_LOW_DUMP_DRAWS=<frame>,...` logs what covers the main camera's view on those frames (share of the view, renderer, material, shader, keywords, sorting), to find the next full-screen costs.
  - **`slice-water` (default on Vita; `recovered/compat/VitaLowSlice.cs`):** while a camera draws into `SliceScreenTexture` (the slice screen's second render of the arena), the scene's `Shader Graphs/WaterShader` materials have their caustic colours' alpha at 0, which the port's water program skips as a no-op; the values are put back after that camera, so the main camera's water keeps its caustics. Measured in "The slice screen's water" above.
  - **`mask-wave` (default on Vita; `recovered/compat/VitaLowMaskWave.cs`):** a `2DxFX_Extra_Shaders/Distortion` material that the scene scan finds only on renderers no main camera draws (layers outside `Camera.main`'s culling mask: the light-mask sprites) gets `_Effect_Fade` 0, the shader's own "no distortion" value, and the port's `distortion-2dxfx.frag.cg` skips the wave and its dependent read there (the same pixels as the lerp at 0). The material changes in place, so lights a later phase turns on follow; a material any main-camera renderer uses is left alone, and leaving for `TitleMenu` puts the values back. Only `GhostLevel` has such a material (`Distortion_ForAirTwist` on its `light_mask` sprites, drawn by `LightMaskCamera` and the slice screen's `LightMaskRendererCamera`). Measured in "GhostLevel's final phase" below.
  - **Opt-in parts (off by default on Vita and PC; code and switches kept):** `particles` (decorative allowlist only; measured `+1.39 ms` in `BeastLevel`), `shadows`/`masks` (water/platform shadow mask cameras & `PoisonGroundMaskCamera` interval 6; within noise), `light-flat`/`lighting-flat`/`lighting` (global flat LUT; breaks `DarkRuby`/`Witch` lighting), `light-off`, `ui`/`ui-fold` (no win; grades HUD), `aim` (no win; removes FocusAiming spotlight), and `grass` (renderer-only; `#91` `ShareGrass` owns grass on Vita).
  - Actors, attacks, hazards/telegraphs, hit FX, HUD, and `TitleMenu` stay untouched; renderers re-enabled by the game are relinquished rather than re-hidden; zero runner or hooks when off.
- **`RUBINITE_COSMETIC_OFF=0` (opt-in on Vita and PC):** parks purely cosmetic `EyeMoveController` (11 instances in `EyesTreeLevel`) and `MoveOnWaterFX` (14 instances) scripts on first `Update()` after verifying zero `Collider2D`s under the moved transforms. Kept opt-in because real-console measurements showed no gain over noise (`+0.12 / +0.95 / +0.07 ms`).
- **`ThrottleParticleReads` rejected:** `PoisonSmoke.Update` disables its hazard collider based on `particleSystem.isPlaying`, and Radical's `get_isPlaying`/`get_particleCount` are O(1) C++ field reads with no job-sync stall.

### Real PS Vita console benchmark

#### Final Vita default (`glow,ambient,light-nestling`, `cosmetic=0`) vs `OFF` (`radical` `373e7ce` + `rubinite-radical` `d43bae5`, separate processes, 2 runs/state, `RADICAL_FIXED_DT=50`, `RADICAL_GAME_GRAPHIC_QUALITY=low`, no `RADICAL_LOG_SYNC`, `0` runtime shader compiles)

| Scene (window) | `OFF` `work_ms` p50 / p90 (draws) | Vita default (`ON`) p50 / p90 (draws) | Delta p50 (draws) | Effective lighting (`RUB_LOW light`) | Load-time scan (`RUB_LOW scan`) |
|---|---:|---:|---:|---|---|
| `NestlingLevel` (`f220–600`, `n=381`) | `33.95` (`34.38, 33.51`) / `37.14` (`547.0`) | **`21.07`** (`21.16, 20.98`) / **`27.10`** (`196.0`) | **`-12.88 ms` (`-37.9%`), `-351.0` dr** | `mode=flat lightMask=off maskTex=RubLowFlatMask flatLut=1 switchOff=1` | `215–231 ms` / `26`f (`offR=243, offC=1`) |
| `EyesTreeLevel` (`f200–600`, `n=400`) | `33.17` (`32.99, 33.35`) / `40.42` (`212.0`) | **`25.77`** (`26.35, 25.20`) / **`35.47`** (`162.0`) | **`-7.40 ms` (`-22.3%`), `-50.0` dr** | `mode=game lightMask=on maskTex=LightingMap flatLut=0 switchOff=0` | `220 ms` / `16`f (`offR=40, stopPs=12`) |
| `BeastLevel` (`f134–435`, `n=300`) | `21.87` (`22.01, 21.72`) / `28.96` (`164.0`) | **`21.16`** (`21.12, 21.21`) / `30.21` (`133.0`) | **`-0.70 ms` (`-3.2%`), `-31.0` dr** | `mode=game lightMask=on maskTex=LightingMap flatLut=0 switchOff=0` | `239–242 ms` / `26`f (`offR=35`) |

*(All scenes remain CPU-bound with `gpu_wait` p50 `0.03–0.04 ms`. Real-console scene-transition check `NestlingLevel` [`f=803`: `mode=flat lightMask=off maskTex=RubLowFlatMask flatLut=1 switchOff=1`] → Pause → `TitleMenu` [`f=1749`: reverted] → `TutorialLevel` [`f=2229`: `mode=game lightMask=on maskTex=LightingMap flatLut=0 switchOff=0`] confirmed normal lighting restores cleanly upon leaving `NestlingLevel`.)*

#### Per-part isolated breakdown (basis for the defaults above; each part measured alone vs same-console `OFF`, 2 runs/state, `radical` `7bb4265` + `port#94`)

| Part | Default on Vita? | `BeastLevel` delta p50 (draws) | `EyesTreeLevel` delta p50 (draws) | `NestlingLevel` delta p50 (draws) | Visible change & decision |
|---|---|---:|---:|---:|---|
| `glow` | **Yes** | `-0.47 ms` (`-1.9%`), `-28.5` | `-1.03 ms` (`-2.9%`), `-28.0` | **`-8.12 ms` (`-22.6%`), `-220.0`** | Hides static decorative `BlendModes/*` / glow sprites (`35`/`40`/`243`); win in all 3 scenes |
| `ambient` | **Yes** | `+0.27 ms` (`+1.5`, `0` stopped) | **`-4.46 ms` (`-12.6%`), `-14.0`** (`12` stopped) | `-0.06 ms` (`-18.5`, `0` stopped) | Stops decorative ambient dust/cloud/light particles (`stopAction == None`, non-fire); big win in EyesTree |
| `light-flat` (`light-nestling`) | **Nestling only** | `-0.61 ms` (`-2.5%`), `-29.0` | `-1.39 ms` (`-3.9%`), `-45.5` | **`-3.75 ms` (`-10.5%`), `-114.0`** | Flattens darkness LUT (`0.5`) & disables `LightMaskCamera`; default only in `NestlingLevel` (breaks `DarkRuby`/`Witch` if global) |
| `particles` | **Opt-in** | `+1.39 ms` (`+6.5`, `23` halved) | `-0.16 ms` (`-4.5`, `15` halved) | `+0.23 ms` (`-1.0`, `0` halved) | Halves decorative allowlist particle systems only; regressed Beast (+1.39 ms) |
| `shadows` (`masks`) | **Opt-in** | `+0.45 ms` (`+3.0`) | `-0.02 ms` (`-2.5`) | `+0.22 ms` (`+26.5`) | Disables water/platform shadow mask cameras & throttles PoisonGroundMask 1/6; within noise |
| `cosmetic` | **Opt-in** | `+0.12 ms` (`+1.0`) | `+0.95 ms` (`-1.5`; `11` parked) | `+0.07 ms` (`+1.5`) | Parks `EyeMoveController` / `MoveOnWaterFX`; no win over noise |
| `ui-fold` (`ui`) | **Opt-in** | `+0.15 ms` (`0.0`) | `+0.56 ms` (`-1.0`) | `+0.45 ms` (`+20.0`) | Runs HUD through `AmplifyColor` (dimmer boss title / Focus diamonds); zero win |
| `aim` | **Opt-in** | `-0.05 ms` (`0.0`) | `+1.15 ms` (`-3.0`) | `+0.20 ms` (`-1.5`) | Removes FocusAiming tunnel spotlight; zero steady-state win |

## Vita 60 fps scoreboard

Real PS Vita console measurements (`444/222/166 MHz`, pre-compiled `app0:shader-cache.bin`, target `16.67 ms/frame` = `60 fps`).

Benches #1–#4 covered 9 of the game's 14 fights. From bench #5 on, the scoreboard adds `PlagueLevel`,
`CultLevel`, `GuardianLevel2`, `Witch_FirstRunLevel` and `DarkRubyLevel`, with the same `RubFightBench` protocol (18
scenes). [fights.md](fights.md) lists every fight and how the bench starts it; the walk-in pad scripts are in
`tools/reference-capture/routes/bench/`, and `CultLevel` and `DarkRubyLevel` need none (the bench walks in itself).
`bench/traversal.txt` is the `TutorialLevel` / `Map` traversal.

### Stutter: what every bench reports (from bench #5 on)

Average fps is no longer what the player notices; long frames and dropped frames are. `work_ms` alone misreads them both ways: it includes the main thread's wait for a full display queue (`gpu_wait_ms`: the GPU or the display behind, not CPU work), and the display queue hides part of a slow frame. Every bench row adds what the screen showed, from Radical's `frames.tsv` (`radical` `docs/vita-game.md`, "Per-frame telemetry"):

- **Dropped frames a minute**: the vblanks that repeated a picture (`disp_missed`, counted by the display queue's callback from the vblank each buffer latched at), per minute of the window.
- **1% low** (fps over the slowest 1% of frames, by `frame_ms`: wall time between frame ends) and the **longest frame** (`frame_ms` max, and `disp_max_ms`: the longest a picture stayed on screen).
- Frames over 33 and 50 ms (`frame_ms`).

`tools/vita-console/run.py` prints them for every `game` run (`stutter ...` in `console-run.txt`) and each A/B state (`dropped=…/min 1%low=…fps`). `tools/frames.py <frames.tsv> <window>` gives the same line for any run. A bench table gets three more columns: `dropped/min`, `1% low`, `max frame` (`frame_ms` / on screen).

To say why a fight stutters, run each fight once more with `RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0 RADICAL_PROFILE_SLOW_MS=25` and classify its slow frames with Radical's `tools/spikes.py <run folders> --ms 33 [--frames]`: each frame over 33 ms (and the frame behind each missed vblank) is split among GPU/display wait, first-use I/O, GC, Instantiate and scene activation, FixedUpdate catch-up, Physics2D, UI canvas rebuilds, device memory, audio, a named script, rendering and destroys, and the classes are ranked by their time over the median frame. A screenshot (`RADICAL_RENDER_SHOT`) holds the display for about a second; its frame and the three after are left out of the dropped-frame figures (`excluded_ms`, or the run's `run.txt`).

#### Stutter on build 27284952 (`radical` `vita/stutter-metrics` `2c9cfb9` on `a1508a0`, port `abb619e`, 2026-12-11)

One profiled run per fight on one console (`RubFightBench` warp, `RADICAL_FIXED_DT=50`, `RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0 RADICAL_PROFILE_SLOW_MS=25`, sandboxed saves cleared, VPK with `--precompile-shaders`: 0 shaders compiled at run time in every run, full-arena screenshots correct, only the known `ObjectPooler.Start` warp exception). Window = `RUB_PERF_SEG`. Profiling adds a little to every frame, so `work_ms` reads slightly high; dropped frames are what the display counted.

| Fight | Window | Dropped frames | Dropped / min | 1% low (fps, `frame_ms`) | `frame_ms` p99 | Longest frame (`frame_ms` / on screen, ms) | Frames > 33 ms | `work_ms` p50 / p99 |
|---|---|---:|---:|---:|---:|---|---:|---|
| `PlagueRootLevel` | f501-1197 | 124 | 545.8 | 18.4 | 33.5 | 79.1 / 150.2 | 11 | 18.1 / 33.2 |
| `EyesTreeLevel` | f262-1013 | 47 | 212.9 | 21.7 | 28.0 | 65.3 / 66.7 | 6 | 16.5 / 27.8 |
| `MasterLevel` | f1656-2481 | 13 | 56.0 | 23.2 | 23.2 | 67.0 / 66.7 | 4 | 16.4 / 23.0 |
| `GhostLevel` | f1647-2539 | 8 | 31.9 | 27.3 | 23.1 | 59.7 / 50.0 | 3 | 16.4 / 22.8 |
| `NestlingLevel` | f325-1145 | 7 | 30.5 | 40.4 | 21.9 | 30.7 / 33.4 | 0 | 16.4 / 21.6 |
| `GuardianLevel` | f250-1084 | 1 | 4.3 | 45.5 | 20.9 | 25.0 / 33.4 | 0 | 16.4 / 20.7 |
| `BeastLevel` | f250-1078 | 0 | 0.0 | 44.7 | 20.1 | 31.0 / 16.7 | 0 | 16.4 / 19.8 |
| `WitchLevel` | f329-1164 | 0 | 0.0 | 43.9 | 20.7 | 24.9 / 16.7 | 0 | 16.4 / 20.4 |
| `QueenLevel` | f916-1750 | 0 | 0.0 | 41.0 | 18.4 | 30.2 / 16.7 | 0 | 16.4 / 18.1 |

The five arenas #137 added, the same way (VPK on port `9d98913`, one run each, 0 shaders compiled at run time; the 1% low column gives `frame_ms` / on screen):

| Fight | Window | Dropped frames | Dropped / min | 1% low (fps) | `frame_ms` p99 | Longest frame (`frame_ms` / on screen, ms) | Frames > 33 ms | `work_ms` p50 / p99 |
|---|---|---:|---:|---:|---:|---|---:|---|
| `DarkRubyLevel` | f2739-3563 | 75 | 299.7 | 22.4 / 26.6 | 33.6 | 85.1 / 50.0 | 48 | 16.4 / 33.3 |
| `GuardianLevel2` | f231-1042 | 27 | 116.2 | 20.7 / 20.8 | 28.2 | 150.1 / 133.5 | 4 | 16.4 / 26.4 |
| `PlagueLevel` | f239-1062 | 6 | 26.1 | 30.7 / 34.2 | 21.0 | 93.5 / 83.4 | 1 | 16.4 / 20.8 |
| `Witch_FirstRunLevel` | f257-1087 | 3 | 13.0 | 35.4 / 43.6 | 20.5 | 48.2 / 50.0 | 2 | 16.4 / 20.1 |
| `CultLevel` | f805-1704 | 1 | 4.0 | 36.5 / 53.9 | 18.4 | 47.6 / 33.4 | 3 | 16.4 / 18.0 |

DarkRuby is GPU-bound: 65 of its 72 spikes are present waits. The other four arenas' worst frames are first draws: `render: scene_sprites` 124 ms self with 3 ms of reads (GuardianLevel2 f383), 40 ms plus `scene_particles` 18 ms and 18 ms of reads (PlagueLevel f1003), and 34 ms plus 14 ms of reads (DarkRuby f2860). Each is a texture's texels decoded and uploaded on its first draw. Smaller ones: `SwitchLightMaskCameraThrottle.LateUpdate` 34 ms once (Witch_FirstRunLevel f416).

Beast, Witch and Queen showed no dropped frame in their windows and Guardian one: their slowest frames (up to 31 ms of `frame_ms`) were absorbed by the display queue's two frames. Their 1% low of 41–45 fps comes from that `frame_ms` jitter, and the screen didn't show it. The stutter is in PlagueRoot (GPU-bound: most of its 124 repeats follow frames that waited for the display queue), EyesTree, Master and Ghost.

Spike classes over all nine runs (`tools/spikes.py --ms 33`: frames over 33 ms of work, plus the frame behind each missed vblank; time over each run's median frame):

| Class | Spikes | Total ms | Worst | What |
|---|---:|---:|---|---|
| over-budget | 91 | 339 | 8.2 (EyesTree f450) | Steady frames a few ms over the vblank whose repeat the queue couldn't absorb: PlagueRoot and EyesTree's frame rate, not bursts. |
| gpu-wait | 41 | 333 | 15.1 (PlagueRoot f615) | The present waited for the display queue (`gpu_wait_ms`): PlagueRoot's GPU (19.8 ms a frame, round 4). |
| render | 14 | 303 | 49.7 (Master f2205) | `render: scene_sprites` / `scene_canvases` 17–30 ms in one frame (Master f2205, f2246; EyesTree f449 26.7 ms), with no object loaded: most likely a texture's first draw reading its texels (below). |
| ui + catch-up (the hit-stop pair) | 4 + 4 | 132 + 117 | 43.8 (Master f2376), 60.0 (PlagueRoot f582) | A hit's first frame: `render: overlay_canvases` 18–22 ms self plus `io: read` 7–23 ms inside it (the `BreakFrame_Distortion` overlay's texels read on first draw). The next frame then runs 15–30 FixedUpdate steps: `TimeScaleManager` shrank `fixedDeltaTime` to 0.016 × 0.02 s, and the fixed time already owed is caught up in those tiny steps. Seen in EyesTree (f365/366), Ghost (f1796/1797), Master (f2376/2377), PlagueRoot (f581/582). |
| other | 5 | 79 | 29.4 (PlagueRoot f507) | `PlagueRootBodyManager` / body spawn frames (round 4's area). |
| script | 4 | 67 | 38.4 (EyesTree f489) | `RubCompat.RubVideoDriver.Update` 38 ms (a video's first frame), `RubFmod.FmodHost.LateUpdate` 4–6 ms. |
| physics | 2 | 60 | 51.1 (PlagueRoot f501) | `physics2d: sync (structural)` 16 ms: the worm's bodies created at the fight's start. |
| io | 1 | 43 | 43.0 (Ghost f1796) | The same overlay's read. |
| audio | 4 | 30 | 17.1 (EyesTree f732) | `player: audio frame end` 2–8 ms. |

One mid-fight GXM CDRAM block (16 MiB, 26.5 ms to allocate and map) landed in Master f2370; the other fights' blocks came during their loads.

**The first-use list has no textures.** `recovered/first-use.txt` for build 27284952 was traced on a Linux VM with the null renderer, which draws nothing and so never reads texels: all 13840 lines are objects, and every texture a fight first draws in play is read and decoded on a visible frame. That covers the hit-stop overlay (`BreakFrame_Distortion_ 1`, read at Ghost f4219 on PC), the effects behind the `render` spikes and the video stills. Retracing on Windows lists them again (#139).

A/Bs on the console (one VPK, one process per run, A B B A):
- **The retraced list** (`GhostLevel`; A = the staged list, B = `RADICAL_FIRST_USE=` #139's):
  - The load reads 141 textures' texels ahead (37 in the scene's list).
  - The load's stall frame drops from 7018 / 6807 ms to 6337 / 6356 ms.
  - The first-draw spikes after the load drop: f825 from 111 / 92 to 47 / 45 ms, f1066 from 169 / 182 to 155 / 156 ms, and f1090's 43 ms goes away.
  - The C heap peak rises from 77.3 / 75.8 to 78.8 / 80.8 MiB. Kernel free memory is the same (108 MiB user, 26 MiB CDRAM).
  - The fight window has 1 dropped frame in all four runs.
- **The hit-stop step debt** (`EyesTreeLevel`; A = `RADICAL_GAME_STEP_DEBT=game`, B = `absorb`, the Vita's default in #140; #140 was closed without merging, so `main` reads no `RADICAL_GAME_STEP_DEBT`):
  - A's hit-stop frame runs 15 FixedUpdate steps in 42.2 / 41.7 ms.
  - In B no frame has more than one step, and that frame takes 18–22 ms.
  - The display repeats around it drop from 4 to 2.
  - The window's dropped frames (44, 47 vs 48, 46) are the fight's frame rate, not this.

### Phase-complete fight bench (from bench #7 on)

Benches #1–#6 measured one window from the start of each fight (`RADICAL_GAME_BENCH_AB=none:30:1`: 3 s of warm-up,
then 30 s), and their bot takes 2–4 minutes to bring a boss through its HP. So a phase later in a fight was never
measured. `WitchLevel`'s fire phase (under 490 of 660 HP, `Shader Graphs/Fire_BakedNoise`) drops the console to
8–12 fps for long stretches ([vs-unity.md](vs-unity.md)), and the scoreboard said 59.7 fps. From bench #7 on, every
fight runs through all of its phases:

- **`RADICAL_GAME_BENCH_PHASES=<seconds>[:<transition>[:<cap>]]`** (with `RADICAL_GAME_BENCH_SCENE`; `1` for the
  defaults `30:5:90`) replaces the A/B windows. When the fight starts, the bench reads the boss's phases from its own
  code and data and drives it through each one: [fights.md](fights.md), "The bosses' phases", has how and the phases
  of all 14 fights. Each phase gets a transition segment (from setting its HP until its trigger is in and the player
  can move again, at least `<transition>` game seconds, at most `<cap>`) and a phase segment of `<seconds>` game
  seconds (unscaled time: frames × 0.02 s at `RADICAL_FIXED_DT=50`); a one-phase fight gets twice that. A boss intro
  before the first phase is skipped as before; a phase's own cutscene (the Witch's final phase) plays, with its
  dialogue paged. Every frame of a segment counts, cutscenes included.
- **The log.** `RUB_BENCH_PHASE plan` gives the HP cuts and where each came from; `RUB_BENCH_PHASE state` each change
  of the boss's own state; one `RUB_PERF_SEG ... cut=phases kind=transition|phase phase=p<n> range=hp<hi>-<lo>
  state=<boss state> frames=<lo>-<hi>` line per segment; `RUB_PERF_PHASES` when done.
- **The report.** `python -I tools/bench_phases.py summary <run folders>` gives, per phase, the fps, dropped frames a
  minute, 1% low, `frame_ms` p99, the longest frame (`frame_ms` / on screen), `gpu_wait` p50 / p90 and the main
  thread's own work (`work_ms − gpu_wait_ms`) p50, from `frames.tsv` through Radical's `tools/frames.py`. **A fight's
  verdict is its worst phase** (most dropped frames a minute), not its average. A phase that drops over 30 frames a
  minute and whose late frames (over 1.25 vblanks) wait for the display queue longer than they work (medians of
  `gpu_wait_ms` and `work_ms − gpu_wait_ms` over those frames) is flagged GPU-bound. The phase's whole `gpu_wait`
  doesn't say it: at 60 fps every frame waits out its slack.
- **Effect coverage.** `python -I tools/bench_phases.py coverage <run folders>` lists, per fight, the shaders, materials
  and particle systems the scene can draw (from its data: everything the scene's file reaches through object references,
  the prefabs and ScriptableObjects its scripts name included) that the bench never drew in its windows, from the run's
  `draw-log.tsv` (Radical's `RADICAL_DRAW_LOG=1`: every renderer and material a camera drew, with the frames). A
  fire phase the bench misses shows up as `shader Shader Graphs/Fire_BakedNoise: never benched`. On PC, `python -I
  tools/bench_phases.py pc [<scene>...]` runs the same phase-complete benches for the 14 fights (hidden, silent,
  `RADICAL_FIXED_DT=50`, with the draw log) and prints the summary and the holes, no console needed. The draw log isn't
  turned on in console scoreboard runs.
- **The player's kit, the attack cover and the death segment (from bench #8 on).** The bot uses the player's whole kit
  (every skill, the all-in-one strike skill, all 32 talismans: Blood Blade, Blood Needle, Detonate Blood, the special
  attack, the charged shot, BloodFire's fire on the boss), the bosses' judges are given the attacks they haven't made
  yet in a phase whenever the attack's own condition holds, and after the last phase a death segment (`kind=death`,
  30 s) kills the boss and plays its execution: [fights.md](fights.md), "The bench's player and the bosses' attacks".
  `RADICAL_GAME_BENCH_KIT=basic`, `RADICAL_GAME_BENCH_ATTACKS=natural` and `RADICAL_GAME_BENCH_DEATH=0` give bench
  #7's bench back.
- **Known, not holes.** The coverage report sets aside what the bench doesn't measure on purpose, each with a reason
  key (`tools/bench_phases.py`, `PATH_RULES` and `NAME_RULES`; the reasons print after the report): a hole is known
  when every chain of references to it starts at a scene object the rules set aside (`intro`: the boss's intro
  cutscene; `boss-name`; `cutscene`: the level's own `[Cutscene]/` copies of the boss and player; `second-run`:
  `*_SecondRun` objects; `test-objects`: `Test/`, `OldThings/`; `level-end`: `[LevelProcess]/Execution/`, after the
  death segment; `cube-mode`: a boss's `Pivot/Animator/Prototype` placeholder art, which only its
  `IsCubeModeChecker` turns on), a scene's own path rule names it (`SCENE_PATH_RULES`; `unused-attack`: an effect
  that only an Animator state no node of the level's behaviour tree plays turns on), the game's own data can never
  show it (`never-on`: a GameObject inactive in the scene or under its prefab's root with no Animator curve that turns
  it on and nothing outside it that names it, or a disabled renderer nothing enables; `disabled-script`: named only by
  a script that is disabled with nothing to enable it), or its name matches a rule (`fire-default`: the Combustion
  debuff's `Fire_Normal`, swapped for the fire type's material by the first fire; `font-fallback`: TextMeshPro
  fallback fonts for other languages; `world-text`: the dialogue boxes' and the boss-name title's text). Anything else
  stays a hole. `python -I
  tools/bench_phases.py inventory <scene> --why <name>` prints the chains of references from the scene to a hole,
  the ones through set-aside objects left out (`--all-chains` for all), so a hole can be traced to the prefab or script
  that brings it in.

### Phase-complete bench #8: the player's full kit, the bosses' attack cover and a death segment (`radical` `b5d221d` + this port's `bench/coverage-holes` on `93801f4`, 2026-12-12)

Bench #7's effect coverage report listed content no bench had drawn: Blood Blade in all 14 fights, attacks the bosses
rarely pick, death-only effects. Bench #8 runs the phase bench with the player's full kit, the attack cover and the
death segment ("Phase-complete fight bench" above; [fights.md](fights.md), "The bench's player and the bosses'
attacks"). One run per fight on the second console (bench #7's), one process per run, under its lock, in two batches.
- The port at `93801f4` (bench #7's), before #170's fire-phase cuts (below, "The fire phases"): the fire phases here
  are bench #7's code.
- Build: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, LiveArea injected), `dn2cpp` `1ecfcb0` +
  Radical's patch, `1,116/1,116` pre-compiled GXPs; `0` shaders compiled at run time in all 14 runs. Staged data as
  bench #7 (`745a92f2`), Steam build 27284952.
- Runtime: shipped Vita defaults, `RADICAL_FIXED_DT=50`, `RADICAL_GAME_BENCH_PHASES=30:5` with the new defaults
  (`KIT=full`, all 32 talismans, `ATTACKS=cover`, `DEATH=30`), no profiling, no draw log, no screenshots. `run.py`'s
  defaults: screen-off black buffer, saves sandboxed and cleared. The four pad-script arenas take their
  `routes/bench/` scripts as `--input`.
- Every run logged only the known errors: the empty sandbox save and the `ObjectPooler.Start` NRE at the warp. The
  real saves under `ux0:data/radical/` (44 files) hashed the same before the first run and after the last. `run.py`
  reports each run as `FAIL: ... frames completed, not 40000`: the bench quits itself when its death segment ends.
- **The kit is an upper bound**, not a player's loadout: every talisman at once (no player has more than the notch
  limit), Blood Blade and Blood Needle up 4–20 s of each 30 s phase, BloodFire's fire on the boss. Bench #8 doesn't
  replace bench #7's numbers for a plain player; it measures the heaviest the game can draw.

#### The scoreboard: each fight's worst phase

| Fight | Worst phase (HP) | fps | Dropped / min | `frame_ms` p99 | Longest frame (ms) | `gpu_wait` p50 / p90 | Own work p50 | Verdict | Bench #7's worst phase |
|---|---|---:|---:|---:|---:|---|---:|---|---|
| `Witch_FirstRunLevel` | p2 `Second` (270-0) | **8.50** | **3086** | 650.6 | 667.4 | 5.64 / 254.65 | 17.13 | GPU-bound | p2 Second: 11.94 fps, 2880 / min |
| `WitchLevel` | p2 `Second` (490-250) | **11.27** | **2920** | 483.8 | 567.3 | 3.68 / 230.21 | 15.34 | GPU-bound | p2 Second: 11.30 fps, 2918 / min |
| `GhostLevel` | p2 `Final` (180-0) | **24.93** | **2101** | 83.5 | 218.8 | 13.72 / 47.07 | 19.78 | misses 60 | p2 Final: 26.08 fps, 2031 / min |
| `PlagueRootLevel` | p3 `s1+s1+s1` (stage1) | **41.52** | **1105** | 37.0 | 47.2 | 0.04 / 0.07 | 23.04 | misses 60 | p3 s1×3: 44.25 fps, 940 / min |
| `GuardianLevel2` | p3 `StageTwo` (150-0) | **42.04** | **1073** | 46.2 | 89.5 | 0.04 / 0.13 | 21.35 | misses 60 | p2 StageTwo: 52.95 fps, 419 / min |
| `BeastLevel` | p1 `StageOne` (200-100) | **45.73** | **853** | 39.9 | 128.3 | 0.04 / 4.60 | 17.68 | misses 60 | p2 StageTwo: 59.77 fps, 10 / min |
| `PlagueLevel` | p1 `-` (300-0) | **48.26** | **701** | 38.4 | 61.6 | 0.04 / 2.86 | 18.78 | misses 60 | p1: 59.10 fps, 50 / min |
| `DarkRubyLevel` | p1 `-` (300-0) | **48.60** | **681** | 39.1 | 117.4 | 0.30 / 7.14 | 15.62 | misses 60 | p1: 59.86 fps, 4 / min |
| `MasterLevel` | p1 `First` (500-250) | **51.49** | **507** | 38.0 | 75.9 | 5.40 / 9.35 | 12.07 | misses 60 | p2 Final: 59.50 fps, 29 / min |
| `NestlingLevel` | p1 `First` (400-200) | **54.97** | **301** | 34.7 | 49.5 | 1.43 / 6.17 | 14.32 | misses 60 | p2 Final: 20.99 fps, 2337 / min |
| `CultLevel` | p1 `Alone` (300-270) | **55.27** | **283** | 36.0 | 95.5 | 4.17 / 7.73 | 12.17 | misses 60 | p1 Alone: 59.85 fps, 0 / min |
| `EyesTreeLevel` | p3 `Final` (90-0) | **55.43** | **271** | 28.0 | 61.3 | 0.04 / 2.44 | 16.71 | misses 60 | p2 LazerTime: 58.31 fps, 98 / min |
| `QueenLevel` | p1 `-` (420-210) | **55.53** | **264** | 34.9 | 126.5 | 5.92 / 8.24 | 10.55 | misses 60 | p2: 59.93 fps, 0 / min |
| `GuardianLevel` | p2 `StageTwo` (120-0) | **57.97** | **118** | 27.1 | 51.7 | 6.13 / 8.69 | 10.34 | misses 60 | p2 StageTwo: 59.82 fps, 7 / min |

What changed against bench #7:
1. **The kit costs CPU in every fight.** The first phases that ran at 60 in bench #7 now miss it: `BeastLevel` p1 45.7
   fps (own work 17.7 ms a frame, bench #7 10.7), `PlagueLevel` 48.3 (18.8 against 11.6), `DarkRubyLevel` 48.6, `Witch`
   p1 48.9 and its first run's 52.9, `MasterLevel` p1 51.5, `CultLevel` 55.3, `QueenLevel` 55.5; `GuardianLevel2` p3
   42.0 (21.4 ms own work). `gpu_wait` p50 stays near 0 in all of them: the main thread, not the GPU. Blood Blade's
   effect itself doesn't stall the GPU at 60 fps. Which part of the kit costs what (the 32 talismans' `Process`,
   Blood Blade's emission and trail, BloodFire's fires) isn't split yet: the next step is a same-console A/B with
   `RADICAL_GAME_BENCH_TALISMANS=none` and `RADICAL_GAME_BENCH_KIT=basic`.
2. **The fire phases are as slow as before:** `Witch_FirstRunLevel` p2 8.5 fps, `WitchLevel` p2 11.3, `GhostLevel` p2
   24.9, GPU-bound.
3. **`NestlingLevel`'s `Final` phase ran at 59.0** (bench #7: 21.0). The attack cover changed what Nestling does in
   it (it forced its shield mode and roll attack), and its slowest stretch moved to the death segment: 11.6 fps for
   about 6 s (frames 4200–4500) around the boss's death (the bench's kill landed at frame 4363, 10 s into the
   segment, once the boss could be hurt). Which of its attacks made
   bench #7's p2 slow needs a look (`RUB_BENCH_ATTACKS` in both runs' logs).
4. **New, the death segments** (not in the verdict): `QueenLevel` 29.9 fps over 50 s, CPU-bound (own work 39 ms,
   the Queen's death sequence); `GhostLevel` 30.2 and `NestlingLevel` 31.5, GPU-bound; `DarkRubyLevel` 54.0,
   GPU-bound. `MasterLevel` and `Witch_FirstRunLevel` each have one 3.2–3.7 s frame when the level leaves the scene
   after the boss's death (a scene load behind the transition mask, not a fight frame).

#### Every phase and death segment

| Fight | Segment | Boss state | HP | Frames | fps | Dropped / min | 1% low | `frame_ms` p99 | Longest (`frame_ms` / on screen) | `gpu_wait` p50 / p90 | Own work p50 | |
|---|---|---|---|---|---:|---:|---:|---:|---|---|---:|---|
| `BeastLevel` | p1 (worst) | StageOne | 200-100 | 346–1846 | 45.73 | 853.4 | 18.6 | 39.9 | 128.3 / 116.8 | 0.04 / 4.60 | 17.68 | **misses 60** |
| `BeastLevel` | p2 | StageTwo | 100-0 | 2097–3597 | 58.24 | 104.8 | 35.2 | 24.3 | 38.7 / 33.4 | 1.50 / 5.04 | 14.15 | **misses 60** |
| `BeastLevel` | d (death) | StageTwo | dead | 3597–5097 | 59.12 | 49.7 | 32.3 | 23.0 | 61.3 / 50.0 | 7.69 / 8.92 | 8.72 | **misses 60** |
| `CultLevel` | p1 (worst) | Alone | 300-270 | 877–2377 | 55.27 | 282.9 | 22.1 | 36.0 | 95.5 / 116.8 | 4.17 / 7.73 | 12.17 | **misses 60** |
| `CultLevel` | p2 | Apostle | 270-0 | 2733–4233 | 58.29 | 102.5 | 34.0 | 25.6 | 41.3 / 33.4 | 3.08 / 6.29 | 13.24 | **misses 60** |
| `CultLevel` | d (death) | Alone | dead | 4233–5733 | 58.65 | 77.4 | 28.7 | 25.2 | 66.0 / 50.0 | 8.06 / 9.42 | 8.38 | **misses 60** |
| `DarkRubyLevel` | p1 (worst) | - | 300-0 | 2837–5837 | 48.60 | 681.2 | 19.6 | 39.1 | 117.4 / 116.8 | 0.30 / 7.14 | 15.62 | **misses 60** |
| `DarkRubyLevel` | d (death) | - | dead | 5837–7337 | 54.04 | 354.5 | 29.4 | 33.4 | 41.7 / 33.4 | 8.31 / 23.24 | 8.46 | GPU-bound |
| `EyesTreeLevel` | p1 | First | 400-180 | 364–1864 | 55.45 | 270.5 | 23.8 | 30.1 | 80.5 / 66.7 | 0.03 / 2.44 | 16.48 | **misses 60** |
| `EyesTreeLevel` | p2 | LazerTime | 180-90 | 2115–3615 | 55.82 | 249.9 | 33.1 | 27.3 | 38.1 / 33.4 | 0.04 / 3.51 | 16.11 | **misses 60** |
| `EyesTreeLevel` | p3 (worst) | Final | 90-0 | 3866–5366 | 55.43 | 270.5 | 29.9 | 28.0 | 61.3 / 33.4 | 0.04 / 2.44 | 16.71 | **misses 60** |
| `EyesTreeLevel` | d (death) | Final | dead | 5366–6866 | 58.22 | 102.5 | 23.9 | 24.9 | 114.6 / 100.1 | 7.82 / 8.75 | 8.63 | **misses 60** |
| `GhostLevel` | p1 | First | 360-180 | 1318–2818 | 57.47 | 149.4 | 22.2 | 32.8 | 89.3 / 100.1 | 4.80 / 7.04 | 11.49 | **misses 60** |
| `GhostLevel` | p2 (worst) | Final | 180-0 | 3965–5465 | 24.93 | 2100.8 | 10.5 | 83.5 | 218.8 / 233.6 | 13.72 / 47.07 | 19.78 | **misses 60** |
| `GhostLevel` | d (death) | Final | dead | 5465–6965 | 30.16 | 1786.7 | 18.3 | 50.3 | 76.1 / 50.0 | 21.45 / 32.31 | 9.73 | GPU-bound |
| `GuardianLevel` | p1 | StageOne | 200-120 | 344–1844 | 58.44 | 88.8 | 25.4 | 28.2 | 77.1 / 83.4 | 0.26 / 6.18 | 13.73 | **misses 60** |
| `GuardianLevel` | p2 (worst) | StageTwo | 120-0 | 2095–3595 | 57.97 | 118.3 | 32.1 | 27.1 | 51.7 / 50.0 | 6.13 / 8.69 | 10.34 | **misses 60** |
| `GuardianLevel` | d (death) | StageTwo | dead | 3595–5095 | 59.41 | 30.9 | 31.8 | 22.1 | 66.2 / 50.0 | 8.99 / 9.71 | 7.44 | **misses 60** |
| `GuardianLevel2` | p1 | StageOne | 460-230 | 344–1844 | 52.29 | 460.0 | 19.6 | 41.4 | 88.5 / 100.1 | 0.04 / 5.19 | 15.54 | **misses 60** |
| `GuardianLevel2` | p2 | StageTwo | 230-150 | 2095–3595 | 46.37 | 814.2 | 22.8 | 40.9 | 52.5 / 50.0 | 0.04 / 3.31 | 19.76 | **misses 60** |
| `GuardianLevel2` | p3 (worst) | StageTwo | 150-0 | 3846–5346 | 42.04 | 1073.2 | 18.1 | 46.2 | 89.5 / 83.4 | 0.04 / 0.13 | 21.35 | **misses 60** |
| `GuardianLevel2` | d (death) | StageTwo | dead | 5346–6846 | 58.14 | 111.6 | 28.4 | 26.6 | 64.7 / 66.7 | 7.53 / 9.64 | 8.88 | **misses 60** |
| `MasterLevel` | p1 (worst) | First | 500-250 | 1439–2939 | 51.49 | 506.7 | 22.0 | 38.0 | 75.9 / 83.4 | 5.40 / 9.35 | 12.07 | **misses 60** |
| `MasterLevel` | p2 | Final | 250-0 | 4238–5738 | 53.12 | 410.0 | 19.5 | 50.0 | 66.7 / 66.7 | 1.52 / 6.47 | 14.74 | **misses 60** |
| `MasterLevel` | d (death) | left | dead | 5738–7081 | 48.83 | 661.6 | 2.9 | 33.4 | 3658.7 / 3620.3 | 8.19 / 9.22 | 8.24 | **misses 60** |
| `NestlingLevel` | p1 (worst) | First | 400-200 | 406–1906 | 54.97 | 301.2 | 25.9 | 34.7 | 49.5 / 50.0 | 1.43 / 6.17 | 14.32 | **misses 60** |
| `NestlingLevel` | p2 | Final | 200-0 | 2334–3834 | 59.00 | 56.6 | 39.5 | 23.6 | 29.7 / 33.4 | 1.76 / 5.01 | 14.30 | **misses 60** |
| `NestlingLevel` | d (death) | Final | dead | 3834–5334 | 31.49 | 1706.9 | 4.4 | 216.8 | 233.7 / 233.6 | 6.49 / 59.59 | 10.28 | GPU-bound |
| `PlagueLevel` | p1 (worst) | - | 300-0 | 348–3348 | 48.26 | 700.7 | 23.6 | 38.4 | 61.6 / 66.7 | 0.04 / 2.86 | 18.78 | **misses 60** |
| `PlagueLevel` | d (death) | - | dead | 3348–4848 | 58.62 | 82.1 | 29.0 | 24.2 | 69.9 / 66.7 | 8.09 / 9.16 | 8.35 | **misses 60** |
| `PlagueRootLevel` | p1 | s3 | stage3 | 754–2254 | 54.29 | 341.0 | 28.3 | 30.7 | 57.5 / 66.7 | 0.03 / 2.14 | 16.67 | **misses 60** |
| `PlagueRootLevel` | p2 | s1+s2 | stage2 | 2505–4005 | 45.61 | 859.0 | 26.5 | 35.4 | 43.3 / 50.0 | 0.03 / 0.09 | 21.33 | **misses 60** |
| `PlagueRootLevel` | p3 (worst) | s1+s1+s1 | stage1 | 4256–5756 | 41.52 | 1104.7 | 25.2 | 37.0 | 47.2 / 50.0 | 0.04 / 0.07 | 23.04 | **misses 60** |
| `PlagueRootLevel` | d (death) | - | dead | 5756–7256 | 56.96 | 182.2 | 20.3 | 35.4 | 136.2 / 116.8 | 9.94 / 10.47 | 6.51 | **misses 60** |
| `QueenLevel` | p1 (worst) | - | 420-210 | 1013–2513 | 55.53 | 264.3 | 20.9 | 34.9 | 126.5 / 116.8 | 5.92 / 8.24 | 10.55 | **misses 60** |
| `QueenLevel` | p2 | - | 210-0 | 2764–4264 | 59.90 | 2.4 | 42.3 | 19.2 | 49.3 / 33.4 | 5.84 / 7.89 | 10.53 |  |
| `QueenLevel` | d (death) | - | dead | 4264–5764 | 29.91 | 1801.8 | 13.9 | 59.1 | 132.2 / 133.5 | 0.04 / 11.05 | 39.33 | **misses 60** |
| `WitchLevel` | p1 | First | 660-490 | 436–1936 | 48.86 | 666.5 | 22.9 | 39.0 | 80.2 / 83.4 | 0.11 / 5.14 | 15.68 | **misses 60** |
| `WitchLevel` | p2 (worst) | Second | 490-250 | 2187–3687 | 11.27 | 2920.0 | 1.9 | 483.8 | 567.3 / 567.2 | 3.68 / 230.21 | 15.34 | GPU-bound |
| `WitchLevel` | p3 | Final | 250-200 | 6285–7785 | 51.08 | 535.1 | 21.1 | 34.0 | 98.7 / 83.4 | 0.03 / 4.18 | 17.79 | **misses 60** |
| `WitchLevel` | p4 | Final | 200-0 | 8036–9536 | 57.16 | 166.9 | 32.7 | 27.2 | 38.8 / 33.4 | 0.04 / 4.91 | 15.60 | **misses 60** |
| `WitchLevel` | d (death) | Final | dead | 9536–11036 | 58.12 | 106.9 | 20.5 | 33.2 | 74.2 / 66.7 | 6.61 / 7.79 | 9.82 | **misses 60** |
| `Witch_FirstRunLevel` | p1 | First | 520-270 | 350–1850 | 52.92 | 425.2 | 22.8 | 39.8 | 67.1 / 50.0 | 0.04 / 2.86 | 16.49 | **misses 60** |
| `Witch_FirstRunLevel` | p2 (worst) | Second | 270-0 | 2101–3601 | 8.50 | 3086.2 | 1.5 | 650.6 | 667.4 / 667.3 | 5.64 / 254.65 | 17.13 | GPU-bound |
| `Witch_FirstRunLevel` | d (death) | left | dead | 3601–4849 | 50.29 | 573.2 | 3.0 | 22.0 | 3193.9 / 3169.8 | 4.46 / 7.62 | 12.01 | **misses 60** |

Transitions (not in the verdict) that drop over 300 frames a minute:
- `BeastLevel` t1: 47.6 fps for 5.3 s, longest 91 ms
- `CultLevel` t2: 48.1 fps for 7.4 s, longest 45 ms
- `DarkRubyLevel` t1: 46.7 fps for 5.4 s, longest 118 ms
- `EyesTreeLevel` t1: 44.7 fps for 5.6 s, longest 86 ms
- `EyesTreeLevel` t2: 43.8 fps for 5.7 s, longest 85 ms
- `GhostLevel` t2: 33.9 fps for 33.9 s, longest 216 ms
- `GuardianLevel` t1: 53.1 fps for 4.7 s, longest 50 ms
- `GuardianLevel` t2: 53.0 fps for 4.7 s, longest 78 ms
- `GuardianLevel2` t1: 45.8 fps for 5.5 s, longest 63 ms
- `GuardianLevel2` t2: 52.2 fps for 4.8 s, longest 110 ms
- `GuardianLevel2` t3: 45.3 fps for 5.5 s, longest 45 ms
- `NestlingLevel` t1: 56.1 fps for 4.5 s, longest 119 ms
- `NestlingLevel` t2: 54.9 fps for 7.8 s, longest 70 ms
- `PlagueLevel` t1: 46.3 fps for 5.4 s, longest 97 ms
- `PlagueRootLevel` t1: 46.3 fps for 5.4 s, longest 66 ms
- `PlagueRootLevel` t2: 42.7 fps for 5.9 s, longest 245 ms
- `PlagueRootLevel` t3: 44.4 fps for 5.7 s, longest 165 ms
- `WitchLevel` t1: 47.2 fps for 5.3 s, longest 89 ms
- `WitchLevel` t2: 14.1 fps for 17.8 s, longest 250 ms
- `WitchLevel` t3: 50.8 fps for 51.1 s, longest 56 ms
- `WitchLevel` t4: 54.9 fps for 4.6 s, longest 35 ms
- `Witch_FirstRunLevel` t1: 46.7 fps for 5.4 s, longest 106 ms
- `Witch_FirstRunLevel` t2: 23.8 fps for 10.5 s, longest 117 ms

#### Effect coverage: the holes closed and the ones left

`tools/bench_phases.py pc` with the same build (the PC runs, `RADICAL_FIXED_DT=50`, the draw log; bench #7's PC run
against bench #8's):

| Fight | Shaders drawn | Materials drawn | Particle systems drawn | Shader holes | Material holes | Particle holes | Known, not holes |
|---|---|---|---|---|---|---|---:|
| `BeastLevel` | 6 → 11 of 19 | 8 → 16 of 46 | 22 → 34 of 61 | 6 → 0 | 17 → 4 | 39 → 21 | 13 |
| `CultLevel` | 7 → 11 of 24 | 10 → 17 of 52 | 10 → 20 of 44 | 8 → 3 | 18 → 7 | 34 → 12 | 18 |
| `DarkRubyLevel` | 7 → 10 of 21 | 20 → 25 of 62 | 10 → 13 of 31 | 5 → 1 | 22 → 10 | 21 → 13 | 15 |
| `EyesTreeLevel` | 11 → 15 of 26 | 19 → 26 of 52 | 24 → 30 of 46 | 5 → 2 | 12 → 3 | 22 → 9 | 12 |
| `GhostLevel` | 11 → 12 of 19 | 29 → 36 of 72 | 22 → 33 of 50 | 2 → 0 | 20 → 6 | 28 → 12 | 13 |
| `GuardianLevel` | 8 → 16 of 25 | 12 → 24 of 60 | 7 → 14 of 38 | 9 → 2 | 24 → 11 | 31 → 20 | 7 |
| `GuardianLevel2` | 13 → 16 of 24 | 19 → 27 of 59 | 12 → 18 of 39 | 5 → 2 | 18 → 7 | 27 → 16 | 8 |
| `MasterLevel` | 15 → 19 of 31 | 24 → 41 of 107 | 17 → 51 of 137 | 8 → 2 | 54 → 19 | 120 → 48 | 58 |
| `NestlingLevel` | 9 → 12 of 20 | 16 → 25 of 52 | 12 → 23 of 34 | 3 → 0 | 14 → 2 | 22 → 7 | 10 |
| `PlagueLevel` | 8 → 12 of 19 | 15 → 22 of 49 | 27 → 40 of 54 | 5 → 0 | 14 → 3 | 27 → 10 | 10 |
| `PlagueRootLevel` | 11 → 13 of 21 | 22 → 26 of 52 | 22 → 23 of 61 | 3 → 0 | 11 → 4 | 39 → 13 | 29 |
| `QueenLevel` | 7 → 14 of 21 | 13 → 26 of 58 | 4 → 24 of 40 | 7 → 0 | 24 → 4 | 36 → 8 | 16 |
| `WitchLevel` | 14 → 16 of 25 | 32 → 39 of 100 | 18 → 25 of 61 | 4 → 2 | 44 → 31 | 43 → 14 | 29 |
| `Witch_FirstRunLevel` | 7 → 10 of 18 | 16 → 22 of 70 | 9 → 14 of 27 | 4 → 0 | 20 → 9 | 18 → 13 | 7 |

Closed:
- **Blood Blade in all 14 fights**: `Shader Graphs/SecondMaskEmission` (`Ruby_BloodBlade_MaskEmission`) and
  `Shader Graphs/TrailShader` (`BloodBlade_Trail`), with Blood Needle, Detonate Blood, the special attack and the
  charged shot.
- **`Shader Graphs/Fire` and `Game/Distortion` in every fight**: BloodFire sets the boss on fire (its `Combustion`
  debuff, `Fire_Blood`). That was the "known noise" of bench #7: it is reachable in every fight through a talisman.
  It depends on the strikes' path length (`SpawnerByDistance`), so a run with only short strikes can miss it:
  `GuardianLevel2` drew it in one of the last two PC runs.
- `GuardianLevel`: the slice screen (`SliceScreenFX`, from the critical strike), the scene smoke. `MasterLevel`:
  the vignette blur, `MaskEmission`, `Legacy Shaders/Particles/Alpha Blended` (`FollowSlash`, `MasterTrail`), 51 of 137
  particle systems (bench #7: 17), the strike attack's charge (its prerequisite given). `QueenLevel`: 24 of 40 (4),
  `Default-Line` (the Queen's dagger trail). `CultLevel`, `EyesTreeLevel`, `WitchLevel`: most of their particle holes.
  `DarkRubyLevel`: the vignette blur. The execution cutscenes' blood (`FX_CutNeck_Blood`, `FX_CutLeg_Blood`, ...).
- Set aside as known, with the reason key: the intro cutscenes and the boss-name text, the level's `[Cutscene]/`
  copies, second-run and test objects, the level's ending, the Combustion's default `Fire_Normal`, TextMeshPro fallback
  fonts and world text.

Left (each with its reason; `inventory --why` gives the chain):
- **Attacks whose effects don't draw although the attack ran**: `GuardianLevel`'s falling attack (`FallingAttackFX`:
  `Shader Graphs/SpriteBlur` `ShadowBlurMaster`, `Particle_Scene_Smoke_Mat`; `Attack4` forced in both phases),
  `MasterLevel`'s strike attack's execute effects (`MasterStrikeAttackEffect`, `StrikeAttack_FX` `a2`; forced once in
  p2, only its charge drew), and the bosses' `AttackWarningSignal` / `GrabAttackSignal` (`ReadyIcon`) in every fight.
  Not a Radical gap and not a bench gap: the real game never shows them either ("The attack holes the game never
  shows" below).
- **Attacks whose conditions never held in a phase** (`RUB_BENCH_ATTACKS ... never_held`): the Master's knife throw
  (`ThrowingKnife`, `Hovl/Particles/Blend_TwoSides` `TwoSides9`), EyesTree's underground roots (`Attack3Condition`:
  only in `LazerTime` while no root is attacking; the `add` smoke, `EyesTree_Roots_UnderGround_*`), Nestling's shield-
  mode end and Ghost's in-puppet attack.
- **`CultLevel`'s tornado** (`CultLevel_GamePlay/Tornado`: `Focus/Particles/Alpha Blended (Instanced)` `a1`,
  `Mobile/Particles/Alpha Blended` `a2`, `LeafEffect`, `GroundEffect*`): no script names it, and the Priest's
  `Inhalation` (picked twice in p2) doesn't turn it on; an animation or timeline probably does. Its trigger isn't
  traced yet.
- **Scenery and level events the fight doesn't reach** (their triggers aren't traced yet): `GuardianLevel`'s sky
  (`GuardianLevel_Art/Sky`, `Shader Graphs/ColorGradient` `Sky`; `GuardianLevel2`'s `Sky_2` is drawn),
  `WitchLevel`'s sanctuary set (`Witch1Level/Sanctuary_Art`: the eye barrier's dissolve, `Shader Graphs/SpriteDissolve`
  `EyeBarrier`, the door barriers, the potion bottles), the campfires' going-out smoke (`Hovl/Particles/AddTrail`
  `Campfire_NoFireSmoke`, `WitchLevel` and `DarkRubyLevel`; drawn before the first window in the latter),
  `EyesTreeLevel`'s `BoleFX/Mask` (`Unlit/Transparent`).
- **The kit's rarer pieces**: the focus ring at full marks (`RoundCircle`; the bot strikes at one mark), the
  `SpecialStrikeAngle` talisman's success slash (`Particle System_Slash_X`), the critical strike's distance warning
  (`Particle_Glow_White_VolumUp_2`), the Combustion's light particles (`Particle System Light` / `LightMask`; drawn in
  `NestlingLevel` only).
- **The execution's last part**: the dummy player's item pick-up in the execution cutscene (`GotItem`:
  `Particle_Glow_White_Purple_*`, `Particle_Round`, `Effect`, `AttackEffect`) and `BeastLevel`'s head cut
  (`FX_CutBeastHeadBlood`): not reached within the 30 s death segment (the execution's later prompts).
- `CultLevel`'s `addtive` (`Mobile/Particles/Additive`) is drawn before the first window (the arena's ground splash at
  the walk-in).

#### The attack holes the game never shows (2026-12-12)

Bench #8's "attack ran but not drawn" holes were traced in the game's data (each boss's Animator clips'
`m_IsActive` curves, every reference to the objects, the behaviour trees' nodes) and checked in the real game
(`tools/reference-capture/capture.py --probe`, the `master-win` and `beast-fight` routes). Radical draws what the
game shows; the report listed what the game's data never turns on:
- **`AttackWarningSignal`** (the white sparkle over a boss before an attack): the clips of Master, Ghost (and its
  puppet), Nestling and Plague turn it on, and Radical draws it in those fights (the Master's at frames 3509, 3789,
  4191, 4552, ... of `master-win`; the real game shows it at the same moments, same place). In Beast, Guardian (both),
  Cult (Apostle, Priest), Queen, Witch (both) and Dark Ruby nothing does: no clip curve, no script field, no Timeline
  binding. The real game's Beast fight (40 probes, frames 2500-4450 of `beast-fight`, the boss attacking) never has it
  on.
- **`GrabAttackSignal` / `ReadyIcon`**: never turned on under `FXs/` in any fight; the clips that turn on a
  `ReadyIcon` (Witch's `0_GrabAttack`, Priest's `0_Eat`, Nestling's `0_GripAttack`) turn on the one under the boss's
  `Pivot/Animator/Prototype`, the cube-mode placeholder art, which is off in the fight. The real game's Master and
  Beast fights never have one on.
- **`GuardianLevel`'s `FallingAttackFX`**: only `0_FlowerAttack` (state `Attack10`, played by
  `GuardianNode.FlowerAttack`) turns it on, and the first Guardian fight's behaviour tree has no `FlowerAttack`; the
  bench's `Attack4` plays `Attack00` (`0_Attack4`).
- **`MasterLevel`'s strike**: `FXs/MasterStrikeAttackEffect` is turned on by `0_StrikeAttack` and its parts
  (`KnifeMarks`, `Master_Shadows`, `Feather`, `Dust`, `Wind_*`) draw in Radical; its own particle renderer is disabled
  in the data.
  The ready and execute particles (`MasterStrikeAttackReadyEffect`: `StrikeAttack_FX`, `a2`) would be spawned by
  `MasterStrikeAttackEffectFunc`, which is disabled in the scene, so its `Update` never runs.

The coverage report now sets these aside with their reasons (`never-on`, `disabled-script`, `cube-mode`,
`unused-attack`; "Known, not holes" above). Of the 134-143 set-asides each of the bench #8 PC runs and three earlier
PC batches add, none was drawn at any frame of any run. The same PC runs (bench #8's), holes before and after:

| Fight | Shader holes | Material holes | Particle holes | Known, not holes |
|---|---|---|---|---:|
| `BeastLevel` | 0 → 0 | 4 → 2 | 21 → 14 | 13 → 22 |
| `CultLevel` | 3 → 2 | 7 → 3 | 12 → 5 | 18 → 30 |
| `DarkRubyLevel` | 1 → 1 | 10 → 5 | 13 → 4 | 15 → 29 |
| `EyesTreeLevel` | 2 → 1 | 3 → 1 | 9 → 8 | 12 → 16 |
| `GhostLevel` | 0 → 0 | 6 → 5 | 12 → 10 | 13 → 16 |
| `GuardianLevel` | 2 → 1 | 11 → 6 | 20 → 14 | 7 → 19 |
| `GuardianLevel2` | 2 → 2 | 7 → 4 | 16 → 11 | 8 → 16 |
| `MasterLevel` | 2 → 1 | 19 → 15 | 48 → 28 | 58 → 83 |
| `NestlingLevel` | 0 → 0 | 2 → 1 | 7 → 4 | 10 → 14 |
| `PlagueLevel` | 0 → 0 | 3 → 3 | 10 → 5 | 10 → 15 |
| `PlagueRootLevel` | 0 → 0 | 4 → 4 | 13 → 8 | 29 → 34 |
| `QueenLevel` | 0 → 0 | 4 → 2 | 8 → 5 | 16 → 21 |
| `Witch_FirstRunLevel` | 0 → 0 | 9 → 4 | 13 → 5 | 7 → 20 |
| `WitchLevel` | 2 → 0 | 31 → 13 | 14 → 6 | 29 → 57 |
| all 14 | 14 → 8 | 120 → 68 | 216 → 127 | 245 → 392 |

`MasterLevel`'s `a2` is left: it is also reached through the challenge mode's execution Timeline
(`ExecutionCutScene_Challenge`), which the bench doesn't play.

### Bench #8's findings broken down: the kit's cost and the death segments (2026-12-12)

One console (bench #8's), under its lock; VPKs with `--precompile-shaders` (0 shaders compiled at run time in every
run), `RADICAL_FIXED_DT=50`, `RADICAL_GAME_BENCH_PHASES=30:5`, saves sandboxed (the real saves under
`ux0:data/radical/` hashed the same in the first and last backup). Own work = `work_ms − gpu_wait_ms`, p50.

#### The kit's cost: the talismans

`BeastLevel` p1 (bench #8's worst phase there: 45.7 fps, own work 17.7 ms against 10.7 in bench #7), bench #8's VPK,
one process per run, A B C D D C B A (`--frames 1900`: the window is p1, frames 346–1846):

| Kit | fps | Dropped / min | Own work p50 (ms) |
|---|---:|---:|---:|
| Full kit, all 32 talismans (bench #8) | 57.51 / 44.92 | 145 / 904 | 15.29 / 17.69 |
| Full kit, a 10-notch loadout (`BloodFire,BloodFly,WichiHat`: 4 + 3 + 3) | 59.27 / 54.13 | 38 / 349 | 14.01 / 15.41 |
| Full kit, no talisman (`RADICAL_GAME_BENCH_TALISMANS=none`) | 59.90 / 59.66 | 2 / 17 | 11.49 / 11.81 |
| Basic kit, no talisman (bench #7's bot) | 59.86 / 59.90 | 5 / 2 | 11.18 / 10.94 |

- The skills, Blood Blade, Blood Needle, Detonate Blood, the special attack and the charged shot cost 0.3–0.6 ms. The
  talismans cost the rest: 4–6 ms with all 32 equipped. The two runs of a state differ by up to 2.4 ms: the boss and
  the bot don't do the same things in each.
- A player can't equip all 32: the notch limit is 10 (`talismanNotchesMax`, which `ChallengeSave` sets to 10; each
  talisman costs 1–6 notches, and the bench's log now prints each one's cost: `RUB_BENCH_KIT talismans ...`). The
  loadout above is the one with the most effects a player can equip: BloodFire's fire, BloodFly's flies, the Wichihat.
  It costs 2.5–4 ms.
- Where the 5.3 ms of all 32 go (`RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0`, frames 400–1800, against the same run with
  no talisman; ms a frame): the scene's sprites +0.95 (12,188 sprite passes against 6,733), the culls +0.56, particles
  +0.97 (draw and update), `ColliderTrigger.Update` +0.79, the overlay and canvas passes +0.65, Physics2D's triggers
  +0.57 (pairs and events), the animators +0.44, the FMOD shim +0.24, the trails +0.11, `BloodDust` +0.10. That's more
  of everything rather than one hot spot, apart from one engine cost: `ColliderTrigger`'s `Collider2D.Overlap`
  (`overlap_collider`) costs 188 µs a query on the console (3.2 a frame, 0.6 ms) against 5 µs on PC, a ratio twice
  any other: a Radical follow-up.

#### `QueenLevel`'s death: the WhiteLine strings (`RUBINITE_CHAIN_BONES`)

The Queen's death segment ran at 29.9 fps, CPU-bound: own work 39 ms against 10.5 in her fight. The profile
(`RADICAL_PROFILE=1`, frames 4400–5700) puts 2 × 2.7 ms in PinePie's `ChainBones.Update` and 2 × 1 ms in the port's
`SpriteSkin.LateUpdate`: the Queen's WhiteLine strings, chains of 89 nested bones with a pinned end. Every world
position, rotation and `localToWorldMatrix` the two ask for walks the bone's parents to the root, so a chain costs
O(n²) parent steps a frame; Unity walks the same way, so this is the game's own hot spot on the Vita's CPU. The cut
(`recovered/compat/VitaChainBones.cs`, `recovered/passes/VitaChainBones.cs`; on by default on the Vita only):
- `ChainBones.UpdateRig` (the aim pass and the pinned end's FABRIK pass) works on the chain's local pose, read once,
  with the world transforms carried down from bone to bone and only the bones that changed written back;
- `SpriteSkin` carries a bone's matrix from its parent bone instead of asking each bone for `localToWorldMatrix`;
- both compose `Matrix4x4.TRS` in managed code.
The strings draw the same within float rounding (PC screenshots of the death, the cut off and on); no collider or script
reads them.

A B B A, A = `RADICAL_GAME_CHAIN_BONES=0`:

| Segment | fps A | fps B | Dropped / min A | Dropped / min B | Own work p50 A | Own work p50 B |
|---|---:|---:|---:|---:|---:|---:|
| Death | 29.61 / 24.89 | **53.02 / 53.24** | 1820 / 2101 | 412 / 398 | 39.31 / 39.59 | **18.43 / 18.35** |
| p1 (control) | 56.65 / 56.68 | 56.51 / 56.22 | 197 / 195 | 206 / 223 | 10.87 / 10.83 | 10.81 / 10.58 |
| p2 (control) | 59.93 / 58.38 | 59.11 / 59.07 | 0 / 93 | 50 / 52 | 10.78 / 10.83 | 10.65 / 10.83 |

#### The other death segments

- **`MasterLevel` and `Witch_FirstRunLevel`'s 3.2–3.7 s frame** is the level change after the execution, behind the
  transition mask; most of it is Radical's `Resources.UnloadUnusedAssets` (2.8 s on the console). Radical's
  `assets/unload-unused-fast` makes the frame 2.5 s (Master) and 2.0 s (Witch's first run): its `docs/vita-engine.md`,
  "`Resources.UnloadUnusedAssets` at a scene change". The same call at every level's load drops from 2.0–2.2 s to 1.1 s.
- **`NestlingLevel`'s death** (bench #8: 31.5 fps, 11.6 fps for 6 s) was BloodFire's `Combustion` on the dying boss,
  `Shader Graphs/Fire` over 2–3 million pixels a frame (the PC's GPU estimate, `RADICAL_GPU_COST`: 50–110 ms). #170's
  `RUBINITE_FIRE_BAKED` switches that material too: on port `6694ce4` the death segment runs at 57.3 fps on the
  console.
- **`GhostLevel`'s death** is still GPU-bound, 24.4 fps (`gpu_wait` p50 19.5 ms). `RADICAL_GPU_PROFILE=gpu-split`: 37.7
  ms of GPU a frame, Main Camera's scene 30.6 ms, the same as its `Final` phase (34.3 ms): the class bench #7's fire
  work left, the `BlendModes` grab-pass lights in Main Camera ("The fire phases", "What's left in these phases"), plus
  ~3 ms of clear-only scenes. Not changed here.

### Phase-complete bench #7: all 14 fights through every phase (`radical` #573 on `e552b2f` + this port's `bench/phase-complete`, 2026-12-12)

The first bench with every boss phase in it ("Phase-complete fight bench" above). One run per fight on the second
console (bench #5's and #6's), one process per run, under its lock.
- Build: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, LiveArea injected), `1,116/1,116`
  pre-compiled GXPs; `0` shaders compiled at run time in all 14 runs. Staged data `745a92f2` (as bench #6), Steam build
  27284952.
- Runtime: shipped Vita defaults, `RADICAL_FIXED_DT=50` (as bench #6), `RADICAL_GAME_BENCH_PHASES=30:5` (30 game
  seconds a phase, 1,500 frames; 60 for a one-phase fight), no profiling, no draw log, no screenshots. `run.py`'s
  defaults: screen-off black buffer, saves sandboxed and cleared. The four pad-script arenas take their
  `routes/bench/` scripts as `--input`.
- Every run logged only the known `ObjectPooler.Start` NRE at the warp. The real saves under `ux0:data/radical/` hashed
  the same before the first run and after the last.
- `run.py` reports each run as `FAIL: the icall report says N frames completed, not 40000`: the bench quits itself when
  its last phase ends, before the `--frames` cap. The runs are complete.

#### The scoreboard: each fight's worst phase

| Fight | Phases | Worst phase (HP) | fps | Dropped / min | `frame_ms` p99 | Longest frame (ms) | `gpu_wait` p50 / p90 | Verdict | Bench #6 (first 30 s) |
|---|---:|---|---:|---:|---:|---:|---|---|---:|
| `WitchLevel` | 4 | p2 `Second`, the fire (490–250) | **11.30** | **2,918** | 517.1 | 550.6 | 6.82 / 201.35 | GPU-bound | 59.73 |
| `Witch_FirstRunLevel` | 2 | p2 `Second`, the fire (270–0) | **11.94** | **2,880** | 549.4 | 550.6 | 4.68 / 184.48 | GPU-bound | 59.74 |
| `NestlingLevel` | 2 | p2 `Final` (200–0) | **20.99** | **2,337** | 250.3 | 267.0 | 7.77 / 134.19 | GPU-bound | 59.06 |
| `GhostLevel` | 2 | p2 `Final` (180–0) | **26.08** | **2,031** | 83.5 | 88.8 | 12.86 / 49.39 | misses 60 (CPU and GPU) | 59.93 |
| `PlagueRootLevel` | 3 | p3, three stage-1 worms | **44.25** | **940** | 34.9 | 41.7 | 0.04 / 0.06 | misses 60 (CPU) | 56.12 |
| `GuardianLevel2` | 3 | p2 `StageTwo` (230–150) | **52.95** | **419** | 39.2 | 55.5 | 0.10 / 6.58 | misses 60 (CPU) | 58.28 |
| `EyesTreeLevel` | 3 | p2 `LazerTime` (180–90) | 58.31 | 98 | 26.9 | 40.1 | 1.50 / 4.62 | misses 60 | 58.88 |
| `PlagueLevel` | 1 | p1 (300–0, 60 s) | 59.10 | 50 | 22.1 | 47.0 | 4.75 / 7.74 | misses 60 | 59.91 |
| `MasterLevel` | 2 | p2 `Final` (250–0) | 59.50 | 29 | 22.4 | 36.4 | 4.63 / 6.58 | 60 | 59.60 |
| `BeastLevel` | 2 | p2 `StageTwo` (100–0) | 59.77 | 10 | 21.1 | 29.1 | 5.26 / 7.47 | 60 | 59.84 |
| `GuardianLevel` | 2 | p2 `StageTwo` (120–0) | 59.82 | 7 | 21.6 | 30.5 | 5.67 / 8.58 | 60 | 59.91 |
| `CultLevel` | 2 | p1 alone (300–270) | 59.85 | 0 | 17.2 | 53.9 | 8.20 / 10.38 | 60 | 59.93 |
| `DarkRubyLevel` | 1 | p1 (bench HP 300–0, 60 s) | 59.86 | 4 | 20.2 | 54.7 | 4.54 / 5.99 | 60 | 59.51 |
| `QueenLevel` | 2 | p2 (210–0) | 59.93 | 0 | 17.0 | 23.7 | 8.12 / 9.94 | 60 | 59.94 |

Each fight's first phase measures the part of the fight bench #6's window did, on newer code (`radical` `e552b2f`
against `a4586f6`): within 0.9 fps of it in 13 fights (Witch p1 59.90 against 59.73, Nestling 59.62 against 59.06),
and `PlagueRootLevel` 1.6 fps higher (57.73 against 56.12, `radical#552`/`#554` since). The difference is the later
phases.

#### Every phase

| Fight | Phase | Boss state | HP | Frames | fps | Dropped / min | 1% low | `frame_ms` p99 | Longest (`frame_ms` / on screen) | `gpu_wait` p50 / p90 | Own work p50 | |
|---|---|---|---|---|---:|---:|---:|---:|---|---|---:|---|
| `WitchLevel` | p1 | First | 660-490 | 436–1936 | 59.90 | 2.4 | 44.0 | 19.4 | 33.8 / 33.4 | 5.50 / 7.39 | 10.88 |  |
| `WitchLevel` | p2 (worst) | Second | 490-250 | 2187–3687 | 11.30 | 2918.2 | 1.9 | 517.1 | 550.6 / 550.5 | 6.82 / 201.35 | 12.18 | GPU-bound |
| `WitchLevel` | p3 | Final | 250-200 | 6183–7683 | 52.88 | 425.2 | 22.8 | 33.4 | 63.2 / 66.7 | 0.03 / 2.64 | 16.92 | **misses 60** |
| `WitchLevel` | p4 | Final | 200-0 | 7934–9434 | 56.09 | 228.8 | 25.0 | 32.9 | 57.1 / 50.0 | 0.04 / 5.44 | 14.94 | **misses 60** |
| `Witch_FirstRunLevel` | p1 | First | 520-270 | 350–1850 | 59.86 | 4.8 | 41.5 | 20.8 | 51.1 / 33.4 | 3.93 / 6.23 | 12.44 |  |
| `Witch_FirstRunLevel` | p2 (worst) | Second | 270-0 | 2101–3601 | 11.94 | 2879.8 | 1.8 | 549.4 | 550.6 / 550.5 | 4.68 / 184.48 | 14.28 | GPU-bound |
| `NestlingLevel` | p1 | First | 400-200 | 406–1906 | 59.62 | 19.1 | 41.4 | 21.3 | 39.1 / 33.4 | 4.14 / 6.42 | 12.26 |  |
| `NestlingLevel` | p2 (worst) | Final | 200-0 | 2157–3657 | 20.99 | 2336.9 | 4.0 | 250.3 | 267.0 / 266.9 | 7.77 / 134.19 | 9.74 | GPU-bound |
| `GhostLevel` | p1 | First | 360-180 | 1318–2818 | 59.55 | 23.8 | 28.8 | 20.4 | 113.2 / 100.1 | 7.27 / 9.08 | 9.10 |  |
| `GhostLevel` | p2 (worst) | Final | 180-0 | 3912–5412 | 26.08 | 2031.4 | 11.8 | 83.5 | 88.8 / 83.4 | 12.86 / 49.39 | 18.16 | **misses 60** |
| `PlagueRootLevel` | p1 | s3 | stage3 | 754–2254 | 57.73 | 133.9 | 32.0 | 29.0 | 34.2 / 33.4 | 0.80 / 4.16 | 14.59 | **misses 60** |
| `PlagueRootLevel` | p2 | s1+s2 | stage2 | 2505–4005 | 51.66 | 494.0 | 29.8 | 31.1 | 38.1 / 33.4 | 0.03 / 0.10 | 18.33 | **misses 60** |
| `PlagueRootLevel` | p3 (worst) | s1+s1+s1 | stage1 | 4256–5756 | 44.25 | 940.3 | 27.1 | 34.9 | 41.7 / 50.0 | 0.04 / 0.06 | 21.48 | **misses 60** |
| `GuardianLevel2` | p1 | StageOne | 460-230 | 344–1844 | 58.94 | 59.0 | 33.2 | 25.6 | 36.6 / 33.4 | 1.84 / 7.37 | 13.07 | **misses 60** |
| `GuardianLevel2` | p2 (worst) | StageTwo | 230-150 | 2095–3595 | 52.95 | 419.4 | 23.3 | 39.2 | 55.5 / 50.0 | 0.10 / 6.58 | 14.78 | **misses 60** |
| `GuardianLevel2` | p3 | StageTwo | 150-0 | 3846–5346 | 56.82 | 188.7 | 27.3 | 31.9 | 41.4 / 50.0 | 2.03 / 6.82 | 13.36 | **misses 60** |
| `EyesTreeLevel` | p1 | First | 400-180 | 364–1864 | 59.64 | 19.1 | 36.9 | 22.4 | 55.3 / 50.0 | 2.72 / 5.31 | 13.48 |  |
| `EyesTreeLevel` | p2 (worst) | LazerTime | 180-90 | 2115–3615 | 58.31 | 98.0 | 33.2 | 26.9 | 40.1 / 33.4 | 1.50 / 4.62 | 14.30 | **misses 60** |
| `EyesTreeLevel` | p3 | Final | 90-0 | 3866–5366 | 58.27 | 95.6 | 26.7 | 24.6 | 159.4 / 150.2 | 0.20 / 4.07 | 15.01 | **misses 60** |
| `PlagueLevel` | p1 (worst) | - | 300-0 | 348–3348 | 59.10 | 49.7 | 41.0 | 22.1 | 47.0 / 33.4 | 4.75 / 7.74 | 11.61 | **misses 60** |
| `MasterLevel` | p1 | First | 500-250 | 1439–2939 | 59.62 | 19.1 | 32.2 | 22.3 | 59.1 / 66.7 | 5.90 / 9.05 | 10.48 |  |
| `MasterLevel` | p2 (worst) | Final | 250-0 | 4238–5738 | 59.50 | 28.6 | 39.2 | 22.4 | 36.4 / 33.4 | 4.63 / 6.58 | 11.73 |  |
| `BeastLevel` | p1 | StageOne | 200-100 | 346–1846 | 59.93 | 0.0 | 47.9 | 18.9 | 34.0 / 16.7 | 5.64 / 7.40 | 10.72 |  |
| `BeastLevel` | p2 (worst) | StageTwo | 100-0 | 2097–3597 | 59.77 | 9.6 | 42.7 | 21.1 | 29.1 / 33.4 | 5.26 / 7.47 | 11.13 |  |
| `GuardianLevel` | p1 | StageOne | 200-120 | 344–1844 | 59.95 | 0.0 | 45.6 | 21.3 | 23.1 / 16.7 | 6.51 / 9.33 | 9.87 |  |
| `GuardianLevel` | p2 (worst) | StageTwo | 120-0 | 2095–3595 | 59.82 | 7.2 | 40.8 | 21.6 | 30.5 / 33.4 | 5.67 / 8.58 | 10.70 |  |
| `DarkRubyLevel` | p1 (worst) | - | 300-0 | 2836–5836 | 59.86 | 3.6 | 43.4 | 20.2 | 54.7 / 50.0 | 4.54 / 5.99 | 11.85 |  |
| `CultLevel` | p1 (worst) | Alone | 300-270 | 877–2377 | 59.85 | 0.0 | 44.0 | 17.2 | 53.9 / 16.7 | 8.20 / 10.38 | 8.24 |  |
| `CultLevel` | p2 | Apostle | 270-0 | 2680–4180 | 59.96 | 0.0 | 48.5 | 18.7 | 26.2 / 16.7 | 6.00 / 9.03 | 10.38 |  |
| `QueenLevel` | p1 | - | 420-210 | 1013–2513 | 59.94 | 0.0 | 54.6 | 17.0 | 21.7 / 16.7 | 8.48 / 10.29 | 7.93 |  |
| `QueenLevel` | p2 (worst) | - | 210-0 | 2764–4264 | 59.93 | 0.0 | 53.3 | 17.0 | 23.7 / 16.7 | 8.12 / 9.94 | 8.27 |  |

Transitions (the frames from setting a phase's HP until its trigger is in and the player can move again; not in the
verdict) that drop over 300 frames a minute: the fire's start in `WitchLevel` (t2: 21.7 fps for 11.6 s) and
`Witch_FirstRunLevel` (t2: 17.9 fps for 14.1 s), `GhostLevel`'s switch to `Final` (t2: 33.9 fps for 32.3 s, while
the boss is under 180 HP and hasn't polled `IsFinalCondition` yet), the Witch's final-phase cutscene and first moments
(t3: 50.5 fps for 49.4 s; t4: 49.2 fps), PlagueRoot's splits (t2: 235 ms longest frame; t3: 167 ms), `EyesTreeLevel`'s
laser start and `GuardianLevel2`'s fight start.

#### The phases under 60 fps: the next perf work

What each slow phase draws that its fight's first phase doesn't, from the same phase benches on PC with Radical's draw
log (`tools/bench_phases.py pc`):
1. **The fire phases, GPU-bound: `WitchLevel` p2 (11.3 fps), `Witch_FirstRunLevel` p2 (11.9), `NestlingLevel` p2
   (21.0), `GhostLevel` p2 (26.1).** All four light many `Shader Graphs/Fire` sprites at once, the procedural flame
   (two octaves of ALU value noise a pixel): the Witch 7 `FireStick`s plus `GroundFire_BakedNoise` particles (12
   `FireStick`s in the first run), Nestling 69 `CandleFire`s plus `GroundFire` particles, `Distortion_FireAir` and a grab
   particle, Ghost about 15 fires and five `BlendModes` grab-pass lights. Frames of 85–550 ms wait on the GPU. One
   class: a cheaper `Fire` on the Vita (baked noise, or the flame as a sprite sheet) would cover all four, and the
   grab-pass lights with it.
2. **`PlagueRootLevel` by worm stage, CPU-bound:** 57.7 fps with one worm, 51.7 with two, 44.3 with three (own work
   14.6 → 18.3 → 21.5 ms a frame, `gpu_wait` 0). Each worm adds its bodies, under-water sprites and camera-rendered
   shadows (`Shadow_AllWhiteForCamRender`), so the cost per worm is what to cut. Bench #6 only ever saw one worm.
3. **`GuardianLevel2` p2 (`StageTwo`, 53.0 fps) and p3 (56.8), CPU:** own work 14.8 ms with frames to 55 ms. Its
   stage-two attacks; not yet broken down.
4. **The Witch's final phase, CPU:** p3 52.9 fps and p4 56.1 (own work 16.9 / 14.9 ms).
5. Smaller: `EyesTreeLevel` p2/p3 (58.3, about 96 dropped a minute; a 159 ms frame in p3), `PlagueLevel` (59.1, 50
   a minute over its 60 s).

#### Effect coverage

`tools/bench_phases.py pc` on the same build: what the 14 scenes can draw and the phase benches didn't (the full lists
come from the tool; the classes that matter):
- **The player's Blood Blade, in every fight**: `Shader Graphs/SecondMaskEmission` (`Ruby_BloodBlade_MaskEmission`)
  and `Shader Graphs/TrailShader` (`BloodBlade_Trail`). The bench's bot never uses the special attack, so no bench has
  measured it.
- `GuardianLevel`: `Shader Graphs/SliceScreenFX` (`SliceLine`), `Shader Graphs/SpriteBlur` (`ShadowBlurMaster`), the
  scene smoke (`Legacy Shaders/Particles/Additive (Soft)`), `Shader Graphs/ColorGradient` (`Sky`).
- `MasterLevel`: `Hovl/Particles/Blend_TwoSides`, `Legacy Shaders/Particles/Alpha Blended` (`FollowSlash`,
  `MasterTrail`), `Shader Graphs/MaskEmission`, `Custom/VignetteBlur`, `PuppetEye_Trail`; 17 of its 137 particle
  systems drawn.
- `CultLevel`: `Focus/Particles/Alpha Blended (Instanced)`, `Mobile/Particles/Alpha Blended`. `QueenLevel`: `Default-Line`;
  4 of its 40 particle systems drawn. `WitchLevel`: `Shader Graphs/SpriteDissolve` (`EyeBarrier`),
  `Hovl/Particles/AddTrail`. `DarkRubyLevel`: `Custom/VignetteBlur`. `EyesTreeLevel`: `Mobile/Particles/Additive`,
  `Unlit/Transparent`.
- Known noise: `TextMeshPro/Distance Field` is drawn only outside the windows (the boss-name intro); `Shader
  Graphs/Fire`, `Game/Distortion` (`Distortion_FireAir`) and the campfire materials are reachable from most scenes
  through shared prefabs and drawn in few of them.

`Shader Graphs/Fire_BakedNoise` is drawn in the Witch's p2 window now.

Bench #8 (above) closed the Blood Blade holes and most of the attack ones, and found that the "noise" `Shader
Graphs/Fire` isn't: the `BloodFire` talisman sets any boss on fire.

### The fire phases: cropped flame quads and baked fire (`radical#579` + this port, 2026-12-12)

Bench #7's four GPU-bound phases (Witch p2, Witch first run p2, Nestling p2, Ghost p2) have one class of cause: flames
drawn on big, mostly transparent quads with the flame shader graphs. Console GPU profiles
(`RADICAL_GPU_PROFILE=gpu-split`, Radical's docs/vita-engine.md):
- **`WitchLevel` p2.** Main Camera's scene took 146.9 ms of GPU at the fire's start. The cause is the Witch's
  `FlameCircle`: its `FireRippleFX` particles (`GroundFire_BakedNoise`) emit ~1,630 a second for 1.2 s, each a 5-unit
  billboard, and only ~8% of each quad holds the flame (u 0.43–0.58, v 0.48–1.0). At the ring's widest it draws ~1,100
  of them at once.
- **The Switch build's fix is in the data.** `FireRippleFX` (the `FlameCircle` and `FireRipple` prefabs, so the Witch's
  ring and Nestling's ground fire) carries `SwitchParticleCroppedQuad`, whose mesh `FireRippleFlameQuad` is the
  billboard cropped to the flame (vertices = UV − 0.5, UVs unchanged). The component's code is compiled out of the PC
  build.
- **The rest of the class:** `Shader Graphs/Fire` sprites in all four fights (the Witch's 7–12 `FireStick`s, Nestling's
  69 `CandleFire`s and its `GroundFire` particles, Ghost's ~56 `FireOnGround`), two octaves of ALU value noise a pixel.

What this port does on the Vita (each its own switch, both on by default on the Vita and off on PC,
`recovered/compat/VitaSwitchCuts.cs`):
- **`RUBINITE_CROPPED_QUAD`**: `SwitchParticleCroppedQuad.Awake` (added by the `VitaSwitchCuts` pass) sets its
  renderer to Mesh mode with the component's own cropped quad. It needs Radical's Mesh render mode (`radical#579`).
  The flames cover the same pixels, and the transparent rest of each quad isn't shaded.
- **`RUBINITE_FIRE_BAKED`**: at every scene load, every loaded `Shader Graphs/Fire` material switches in place to its
  twin `Shader Graphs/Fire_BakedNoise`, with `Resources/FireBakedNoiseTemplate`'s noise texture. That's the same flame
  mask and bands, with the noise from one texture lookup. In place, so pool clones, material instances made later and
  the burning debuff's overlay follow. This is the switch the game's Switch build made for its ground flames
  (`FireBakedNoiseSwitch`), and the one `rubinite-vita` made for all flames (`-rub-fire baked`).
- **`fire-baked-noise.frag.cg`**: the flame and circle masks are squared-distance tests, without the `length()` /
  `|ddx|+|ddy|` edge AA. The flame is quantized to `_PixelateAmount` cells a few pixels wide, so its edges were hard
  already. Colour math is in half precision.
- **`fire-baked-noise.vert.cg`** (2026-12-13): what the fragment program worked out at every pixel from uniforms alone
  (`_Color`'s sRGB conversion, `_Angle`'s sine and cosine, `1 / _Size`, the UV scale and offset, the phase seed) comes
  from the vertex program through the interpolators, and the screen phase is two coefficients times `wpos`: 98 cycles
  a pixel down to 52 (`psp2shaderperf`), the same colour. The material's constants aren't in the game's vertex shader,
  so the vertex program reads them through Radical's cross-stage uniforms (its docs/vita-shaders.md, "Constants only
  the fragment stage has").

PC check (`RADICAL_FIXED_DT=50`, the D3D11 programs, so it checks the switches, not the Cg): the Witch's black-fire ring
and flame field, Nestling's candles and ground-fire ring, and Ghost's violet ground fires draw the same with both
switches on as off, at different moments of each fight (screenshots on the PR). Every flame still reads as a hazard.

#### The real PS Vita, A B B A

One VPK (`radical#579` on `feaea92` + this port, `--precompile-shaders`, 1,116 GXPs; 0 shaders compiled at run time
in every run). `run.py ab`, one console under its lock, saves sandboxed; the real saves under `ux0:data/radical/`
hashed the same in the first and last backup of the session. `RADICAL_FIXED_DT=50`, `RADICAL_GAME_BENCH_PHASES=30:5`
(bench #7's settings), Ghost with its pad script. A: `RADICAL_GAME_CROPPED_QUAD=0 RADICAL_GAME_FIRE_BAKED=0`; B: both
on (the default). Both A and B run the new `fire-baked-noise` program. Numbers from `tools/bench_phases.py summary`,
each fight's worst phase, runs 1 and 4 (A) and 2 and 3 (B):

| Fight, phase | fps A | fps B | Dropped / min A | Dropped / min B | `frame_ms` p99 A | p99 B | Longest A (ms) | Longest B (ms) | Verdict B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `WitchLevel` p2, the fire | 14.07 / 14.57 | **44.27 / 44.89** | 2,752 / 2,722 | 940 / 903 | 383.7 / 434.2 | 66.7 / 50.1 | 400.9 / 483.9 | 151.7 / 81.1 | misses 60 |
| `Witch_FirstRunLevel` p2, the fire | 16.05 / 6.94 | **45.42 / 44.53** | 2,634 / 3,180 | 872 / 925 | 383.7 / 517.1 | 66.7 / 66.8 | 417.4 / 533.9 | 68.7 / 67.0 | misses 60 |
| `NestlingLevel` p2, `Final` | 20.48 / 20.37 | **59.92 / 49.84** | 2,368 / 2,374 | 0 / 606 | 250.3 / 250.2 | 19.7 / 44.6 | 267.0 / 266.9 | 26.0 / 57.6 | 60 / misses 60 |
| `GhostLevel` p2, `Final` | 23.75 / 22.69 | **31.91 / 31.74** | 2,171 / 2,235 | 1,681 / 1,690 | 83.5 / 83.5 | 51.8 / 50.4 | 84.4 / 155.2 | 164.6 / 265.9 | misses 60 |

The other phases didn't change (Witch p1 59.74–59.90, p3 52.7–53.4, p4 55.8–57.1; Nestling p1 59.5–59.6; Ghost p1
59.7–59.8). Nestling's two B runs differ by whether the ground-fire ring was on screen for long.

Before the four-fight set, two smaller A B B As on `WitchLevel`, real time (no `RADICAL_FIXED_DT`, the bench's 90 s
window, the boss set to 70% HP so the whole window is the fire):
- the cropped quad alone (`RADICAL_GAME_CROPPED_QUAD=0/1`): 35.9 / 27.9 → 50.3 / 48.6 fps, p99 250 / 450 → 67 / 66 ms,
  longest frame 699 / 651 → 98 / 84 ms;
- the `fire-baked-noise` program alone (two VPKs with the same eboot, cropped quad on): 47.9 / 45.2 → 53.2 / 49.0 fps,
  p99 67 / 67 → 50 / 53 ms.

Fewer flames (`EllipseParticleCountControl.particleAmont` halved) measured nothing beyond the noise on
`Witch_FirstRunLevel` (density 1: 37.7 / 43.2 fps, 0.5: 36.8 / 44.6), so it isn't in.

#### What's left in these phases

GPU profiles of the B build over each phase (`gpu-split`, 1,500 frames):
- **`Witch_FirstRunLevel` p2:** 18.8 ms of GPU a frame on average (Main Camera 10.1, max 50; PostProcess 3.6).
  The own-work p50 is 13–16 ms. What's left is bursts plus CPU, not the flames.
- **`GhostLevel` p2:** 38.9 ms a frame (Main Camera 25.2). In a frame mid-phase, Main Camera's 89 draws include 9–11
  `BlendModes` grab-pass lights (`Grab`, `GrabShared0/1`, `UnifiedGrab`, most of them 1,021-triangle light meshes), and
  the fires are small (`Fire_BakedNoise`, 2–30 triangles a draw). Own work p50 is 20–21 ms, so the phase is CPU-bound
  too.
- **Clear-only scenes** (both fights): a 960x544 RGBA8 target is cleared in a scene that draws nothing in it.
  `LightMaskCamera` (whose mask itself is 240x136) costs 2.2–2.9 ms each time, plus `CharacterMaskCamera` and
  `AmplifyColor_Dark`, which is 2.3 ms each. That's up to ~6 ms of GPU a frame in Ghost p2. This is a Radical/engine
  follow-up.

### The ring's bursts: its collider and the flame's per-draw values (`radical#586`, `#588` + this port, 2026-12-13)

After #170, the fire phases ran at 60 outside the FlameCircle ring's bursts (about 3 s, once or twice a phase). In a
burst the main thread came first, with own work 35–39 ms. Most of that was the Witch's `EllipsePolygonCollider`, which
sets the ring's `PolygonCollider2D` every frame while it grows: Radical's convex decomposition merged its triangles in
O(T² log T) (radical#586 makes it near-linear: 0.61 → 0.20 ms a frame on PC). Then came the GPU: `Fire_BakedNoise`
over ~600 kpx a frame at 98 cycles a pixel, about 40 of them uniform-only maths. That maths now runs in
`fire-baked-noise.vert.cg` through radical#588's cross-stage uniforms (52 cycles; "The fire phases" above).

The real PS Vita, A B B A, one console under its own lock, one process per run, saves sandboxed (the real saves under
`ux0:data/radical/`, 44 files, hashed the same before the first run and after the last). A = radical `7c61fc9` + this
port's `34310cb`, B = radical `1f7929c` (#586 + #588) + this change (`c5b3116`, on `34310cb`). Both VPKs were built
with `--precompile-shaders --dn2cpp-trim-reflection --vita-test-controls` (1,116 and 1,124 GXPs), and 0 shaders were
compiled at run time in any run. Bench #7's settings: `RADICAL_FIXED_DT=50 RADICAL_GAME_BENCH_PHASES=30:5
RADICAL_GAME_BENCH_KIT=basic RADICAL_GAME_BENCH_ATTACKS=natural RADICAL_GAME_BENCH_DEATH=0`, Ghost with its pad
script. Runs 1 and 4 are A, runs 2 and 3 are B; own work is `work_ms − gpu_wait_ms`, p50:

| Fight, phase | fps A | fps B | Dropped / min A | Dropped / min B | 1% low A | 1% low B | Own work A (ms) | Own work B (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Witch_FirstRunLevel` p2 (the fire) | 43.98 / 34.90 | **54.04 / 52.05** | 957 / 1,502 | 354 / 473 | 18.0 / 15.1 | 28.9 / 20.0 | 14.4 / 16.4 | 13.4 / 14.0 |
| `WitchLevel` p2 (the fire) | 45.00 / 44.54 | **53.03 / 52.33** | 896 / 924 | 412 / 456 | 16.0 / 15.9 | 19.9 / 24.7 | 12.7 / 12.1 | 12.7 / 11.6 |
| `WitchLevel` p3 (`Final`) | 51.17 / 52.43 | **55.75 / 54.00** | 528 / 451 | 254 / 359 | 25.5 / 26.7 | 29.8 / 24.9 | 18.3 / 17.5 | 15.4 / 16.2 |
| `WitchLevel` p4 | 56.70 / 56.59 | **57.69 / 58.69** | 193 / 199 | 132 / 73 | 30.4 / 26.5 | 30.7 / 31.5 | 15.3 / 15.2 | 14.8 / 14.3 |
| `GhostLevel` p2 (`Final`, its fires) | 31.47 / 34.21 | **39.05 / 39.77** | 1,708 / 1,544 | 1,251 / 1,209 | 13.8 / 18.3 | 15.0 / 15.1 | 20.6 / 17.2 | 20.7 / 18.4 |
| controls: Witch first run p1, Witch p1, Ghost p1 | 59.86–59.94, 59.70–59.74, 59.66–59.70 | 59.93–59.94, 59.66–59.70, 59.73–59.78 | 0–17 | 0–17 | | | | |

The bursts in 100-frame bins (`frames.tsv`), first run p2 f2301–2600 and Witch p2 f2387–2686:
- A: 124–150 missed vblanks a bin, own work p50 35–39 ms, then a GPU tail (`gpu_wait` p90 31–39 ms).
- B: 28–86 missed a bin, own work p50 21–27 ms, and a smaller GPU tail.

Main Camera's GPU time over each p2 (`RADICAL_GPU_PROFILE=gpu-split`, one run per state, the window from run 1):

| Fight, phase | Main Camera A: ms a frame (max) | Main Camera B: ms a frame (max) | All scenes A | All scenes B |
|---|---|---|---:|---:|
| `Witch_FirstRunLevel` p2 | 11.12 (46.65) | **8.12 (28.09)** | 17.92 | 14.59 |
| `WitchLevel` p2 | 10.51 (48.99) | **8.04 (25.38)** | 17.97 | 14.63 |
| `GhostLevel` p2 | 33.21 (65.10) | **18.73 (32.84)** | 46.77 | 29.91 |

Nestling's candles (`CandleFire`, `_Color` (47.09, 0.426, 0), 5.20 in sRGB: the HDR colour reaches the flame through a
float interpolator) draw the same yellow core and orange tip in a back-buffer read-back of each VPK at f650
(`RADICAL_RENDER_SHOT=650`).

What's left: the bursts' own work is still 21–27 ms. The ring's rebuild after #586 is mostly the decomposition and
Box2D's fixture churn and wake queries; the rest of that time hasn't been split on the console yet
(`RADICAL_PROFILE=1` over the burst is next). Ghost p2 is now 39–40 fps. Its own work is 18–21 ms and its Main
Camera 18.7 ms, so it is CPU-bound and GPU-bound at once.

### The ring's collider: one rebuild in five, each cheaper (`radical#592` + this port, 2026-12-13)

After the flame program (above), the bursts still had 21–27 ms of own work. A console profile of a burst
(`RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0`, `Witch_FirstRunLevel` f2301–2600 against f2701–3000) put 4.6 ms a frame
in `EllipsePolygonCollider.Update`, the rings' `PolygonCollider2D` rebuilt ~1.4 times a frame at 3.3 ms each. That
splits into the polygon decomposition 1.28 ms, the broad-phase wake walks 1.04 ms (one per fixture, 29 fixtures,
twice) and Box2D's fixture churn 0.85 ms. The particles came next: drawing 2.1 ms, simulation 1.1 ms, and the game's
`ParticleLimiter` (`GetParticles` of the whole ring every frame) 0.5 ms.
- **radical#592**: one broad-phase walk for the wake, the same bodies woken; the decomposition makes
  87 allocations instead of 321 for the same pieces. On the console a wake takes 0.09 ms instead of 0.52, and a
  decomposition 0.88 ms instead of 1.28.
- **`RUBINITE_RING_TOLERANCE`** (`VitaSwitchCuts`, on by default on the Vita): the rings' prefabs ask for a
  0.2-unit rebuild tolerance on the Switch only (`toleranceSwitchOnly`). The Vita takes it too.
  `TryTakeRebuildSlot` defers a competing collider but lets it rebuild on the next frame, so it does not enforce
  a strict one-ring-per-frame limit. On the shipped Witch curves at 30/50/60 Hz, outer-boundary lag is roughly
  0.20–0.27 units; added inner-edge lag stayed below the prefab's 0.15-unit inset, and damaging triggers are
  disabled during rapid inner-edge motion. Nothing drawn changes.
  Rebuilds in the burst window: 424 → 96 (console), 382 → 90 decompositions (PC).

The ring's script and rebuild together cost 4.57 → 0.65 ms a frame in the burst (console profiles).

The real PS Vita, one console under its own lock, A B C C B A, one process per run, saves sandboxed (the real saves,
44 files, hashed the same before and after). A = radical `93e4c3b` + port `9127a00`. B = the engine PR + this
change, with the tolerance on (the Vita default). C = B's VPK with `RADICAL_GAME_RING_TOLERANCE=0`, the engine change
alone. 0 shaders compiled at run time. Bench #7's settings as above. Runs 1 and 6 are A, 2 and 5 are B, 3 and 4 are C.

| Fight, phase | fps A | fps B | fps C | Dropped / min A | B | C |
|---|---:|---:|---:|---:|---:|---:|
| `Witch_FirstRunLevel` p2 | 52.90 / 52.17 | **54.67 / 52.84** | 52.32 / 53.88 | 423 / 465 | 315 / 427 | 456 / 364 |
| `WitchLevel` p2 | 48.69 / 54.12 | **56.38 / 54.95** | 50.39 / 56.05 | 674 / 351 | 216 / 299 | 574 / 233 |
| `WitchLevel` p3 | 56.08 / 54.29 | 55.26 / 55.79 | 56.44 / 55.33 | 233 / 341 | 283 / 252 | 212 / 279 |
| `WitchLevel` p4 | 58.98 / 58.29 | 58.52 / 59.41 | 57.57 / 58.75 | 54 / 96 | 82 / 31 | 138 / 70 |
| p1 controls | 59.78–59.95 | 59.50–59.93 | 59.55–59.93 | 0–10 | 0–26 | 0–24 |

The burst windows' own work, p50 (`frames.tsv`; first run f2301–2600, Witch f2387–2686):

| Fight | A | B | C |
|---|---|---|---|
| `Witch_FirstRunLevel` | 20.5 / 23.8 ms | **16.1 / 18.7** | 21.5 / 21.0 |
| `WitchLevel` | 19.6 / 20.6 ms | **15.7 / 16.5** | 19.1 / 18.4 |

The engine change alone takes about 1 ms off a burst frame, and with the tolerance about 4. The p2 averages move
less: the burst is a few seconds of the 30-second phase, and two runs of a state differ by as much as A and B do.
What's left in the burst is the ring's ~1,100 particles (3.7 ms: drawing for Main Camera and again for
LightMaskCamera, the simulation, and `ParticleLimiter`'s `GetParticles`) and a GPU tail (`gpu_wait` p90 ~25 ms in its
second half).

### BlendModes on the Vita: the lights draw with the blend unit (2026-12-13)

Bench #8 and the fire work pointed at `GhostLevel`'s final phase (31–33 fps after #170) and at its `BlendModes`
"grab-pass lights": 9–11 a frame in Main Camera, most of them 1,021-triangle meshes. On the Vita those lights grab
nothing: Radical has no mid-frame GrabPass on GXM, and this port's programs for `BMOverlay` and `BMDarken` discarded
every pixel. So the lights cost a discard each and drew nothing, and the other modes drew a stand-in.

**What they cost.** Console GPU profiles of Ghost p2 (`RADICAL_GPU_PROFILE=gpu-split`, frames 3990–5460, the B build
below), with Radical's `RADICAL_GXM_SKIP_DRAWS` diagnostic leaving out one group of draws:

| Run | GPU a frame (sum of scenes) | Main Camera |
|---|---:|---:|
| everything drawn | 33.7 ms | 21.1 ms |
| `BlendModes` draws left out | 34.6 ms | 21.4 ms |
| `Fire_BakedNoise` draws left out | 24.0 ms | 12.4 ms |

The lights cost nothing measurable. The flames (`FireOnGround`, about 45 small quads of `Fire_BakedNoise`, 107
instructions a pixel) are about 9 ms of Main Camera's 21. The rest of the frame's GPU time is `PostProcess` (Amplify's
mask pass over the screen, 3.7 ms), the `AmplifyColor_Dark` clear (2.3 ms) and `LightMaskCamera` (4.4 ms a scene for
about 4,200 triangles into 240x136, every second frame).

**What changed** (`recovered/cg`, Radical's manifest blend field from radical#590, its `docs/vita-shaders.md`, "Blend modes without
GrabPass"): every `BlendModes` mode the blend unit can draw now has a program and the blend it draws with, the target's
alpha kept:
- Overlay, SoftLight, HardLight, VividLight, LinearLight, PinLight, HardMix: the game's Switch build's doubled multiply
  (its `Overlay2xMultiply`, gains 0.9 above mid grey and 1 below, SoftLight 0.6), `Blend DstColor SrcColor`
  (`blendmodes-light2x`). Overlay is exact where the screen is darker than mid grey.
- Multiply, ColorBurn, LinearBurn, DarkerColor: a multiply (`Blend DstColor Zero`); Darken: `BlendOp Min`
  (`blendmodes-to-white`, `lerp(1, colour, alpha)`).
- Screen, ColorDodge, LighterColor: a screen (`Blend OneMinusDstColor One`); LinearDodge: an add; Lighten:
  `BlendOp Max` (`blendmodes-to-black`, `colour * alpha`).
- Difference, Exclusion, Subtract, Divide: a normal blend, as before.

`radical.exe --probe programs` (with this manifest) gives every `BM*` variant of the 14 `BlendModes` shaders in the
data a program. Every fight draws `BlendModes` (`RADICAL_DRAW_LOG` of the PC phase benches); the Low preset's `glow`
part still hides the decorative ones, among them Ghost's `GlobalLight` and `Phase_GoGoOut` lights.

**The real PS Vita, A B B A** (one console under its lock, `--precompile-shaders` VPKs, 0 shaders compiled at run
time, saves sandboxed; the real saves under `ux0:data/radical/`, 44 files, hashed the same before the first run and
after the last). `RADICAL_FIXED_DT=50`, `RADICAL_GAME_BENCH_PHASES=30:5`, bench #8's player. A: the previous VPK
(`radical` `2610045` + this port at #174's code), the lights discarding; B: this change (`radical#590`
+ this branch; its VPK also had the `GrabPassSharer` gate below on, which measured nothing).
Runs 1 and 4 are A:

| Fight, phase | fps A | fps B | Dropped / min A | Dropped / min B | Own work p50 A | Own work p50 B |
|---|---:|---:|---:|---:|---:|---:|
| `GhostLevel` p1 | 56.6 / 56.6 | 57.0 / 57.1 | 201 / 204 | 178 / 171 | 11.8 / 11.8 | 11.6 / 11.7 |
| `GhostLevel` p2 | 32.6 / 33.3 | 32.8 / 29.4 | 1,642 / 1,595 | 1,630 / 1,831 | 23.7 / 21.3 | 21.2 / 20.5 |
| `BeastLevel` p1 | 48.1 / 43.7 | 57.2 / 56.7 | 712 / 976 | 167 / 199 | 16.9 / 18.9 | 15.3 / 15.8 |
| `BeastLevel` p2 | 58.7 / 58.7 | 58.2 / 58.3 | 75 / 80 | 109 / 98 | 15.0 / 13.7 | 14.4 / 13.9 |

The lights draw at no measurable cost. Beast's p1 swings 44–57 fps from run to run whatever the build (four more runs
of B: 44.8–47.0), so its column says nothing about the change. Ghost's final phase stays about 32 fps, and it is
mostly CPU: `gpu_wait` p50 is 0.04–0.12 ms and the main thread's own work 20–24 ms a frame. Its GPU share is the
flames above.

The screenshots (Vita3K and the console, against PC with the Vita's Low preset and PC as it ships) are on the PR. Ghost's
wall is lit again where the remaining lights fall, close to PC with the same preset; the full game's lavender wash comes
from the `glow` part's hidden lights.

**The `glow` part's lights, now that they would draw.** Ghost, B with the `glow` part off
(`RADICAL_GAME_LOW_PRESET=ambient,light-nestling,aim-ui,particles,bursts,distort,slice-water`), A B B A on the console:
p2 31.0 / 32.1 fps with `glow` on, 27.1 / 29.4 without (dropped 1,740 / 1,672 against 1,975 / 1,834 a minute, `gpu_wait`
p50 3–5 against 11–16 ms). Ghost's `GlobalLight` and the phase lights are full-screen and GPU-bound there, so the default
stays.

**Tried, measured, not kept: `GrabPassSharer` off on the Vita.** The game's `GrabPassSharer` groups `BlendModes` lights
and distortions under a shared named GrabPass every frame (`Camera.onPreCull`) and scans each scene at load. The Vita
has no GrabPass, so a pass gating its `Bootstrap` was tried (`RADICAL_GAME_GRAB_SHARE`). A B B A on B's VPK: Ghost p2
34.0 / 32.5 fps with it, 35.4 / 31.9 without; Beast p1 46.7 / 44.8 with, 47.0 / 46.7 without. No difference past the
run-to-run spread, so it isn't in.

### GhostLevel's final phase: the main thread, and the light masks' wave (2026-12-13)

On the console, Ghost p2 (`Final`) runs at about 32 fps with the main thread's own work at 20-24 ms a frame (p50), against
11.8 ms in p1 (bench #8 and radical#590's profile, frames 3965-5465). Its GPU frame is about 34 ms (`gpu-split`):
Main Camera 21.1 (the flames about 9 of it), PostProcess 3.7, `LightMaskCamera` 4.4 ms each time it draws (every
second frame), and the slice screen's `LightMaskRendererCamera` 26 ms on the 43 frames it draws.

**Where the main thread goes.** The same phase bench on PC with the Vita's code paths (a local Radical build that
reports the Vita as its target, `RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0`, windows f1400-2800 and f4000-5400).
Each counter is scaled by its own console/PC ratio, taken from a console profile of BeastLevel's bench
(`RADICAL_PROFILE_WINDOW=400-1800`). The scaled p2 total, 26.3 ms, is close to the console's measured 24-26 ms mean,
and p2 − p1 is +10.5 ms against the console's +10-12:

| Subsystem | PC p1 | PC p2 | console est. p1 | console est. p2 | p2 - p1 |
|---|---:|---:|---:|---:|---:|
| other scripts + dispatch | 0.227 | 0.319 | 4.72 | 6.93 | +2.21 |
| particles (draw + step) | 0.031 | 0.148 | 0.53 | 2.31 | +1.78 |
| sprite draws | 0.172 | 0.372 | 1.53 | 3.31 | +1.77 |
| cull + sort | 0.021 | 0.059 | 0.64 | 1.83 | +1.19 |
| physics + trigger scripts | 0.033 | 0.072 | 0.98 | 2.14 | +1.16 |
| animators | 0.035 | 0.067 | 1.23 | 2.37 | +1.14 |
| UI canvases (prepare, world, overlay) | 0.104 | 0.155 | 1.60 | 2.52 | +0.92 |
| render, rest (passes, effects, present) | 0.336 | 0.367 | 4.08 | 4.40 | +0.32 |
| other engine | 0.017 | 0.019 | 0.41 | 0.45 | +0.04 |
| **total** (FMOD, audio mix and the bench left out) | 0.976 | 1.579 | 15.73 | 26.26 | +10.53 |

- **The growth is objects, not one hot spot.** p2 spawns the Ghost's fires (`FireOnGround`: 25-70 at once) and its 3-4
  puppets. Each fire brings a `Fire_BakedNoise` sprite with a property block (its own draw, about 25 µs of console CPU),
  an Animator (about 17 µs), `FireFXController` plus two `ColliderTrigger`s (each frame's overlap queries), the
  `BurntOnGroundFX` and `LightParticle_` particle systems, and a looping FMOD event (`GP_Puppet_Item_Fire_Loop_Space`,
  at most 4 instances). Update calls go from 90 to 245 a frame (`FireFXController` 70, `PooledObjectReturnByTime` 46).
  The puppets add world-space HP and focus canvases (9 canvases) and about 175 µs of Animator each.
- **The engine paths these objects use are at the floor the earlier experiments found** (Radical's
  `docs/vita-engine.md`: sprite cull and submission, merging draws, particle and Animator jobs). Per-system particle steps
  already take the no-module fast path, the Animator skips sampling a held clip, canvases replay cached draws.
  Two smaller generic costs this profile found, not fixed here:
  - dn2cpp boxes a value-type key on every `Dictionary<int, …>` lookup: the BCL's `if (key == null)` emits a `box`, and
    the transpiler folds the branch but keeps the allocation. That is about 0.6% of the PC main thread here, and most of
    the console's 1.5 KiB of GC allocations a frame.
  - The fires' property blocks (a random `_Seed` per fire) keep 25-70 identical-material sprites from batching.
- The audio worker threads take 16.6 ms of CPU a frame in p2 (8.4 in p1) and the mix 7.6 ms, on the other cores.

**The light masks' wave (`mask-wave`, on by default on the Vita).** The light masks are drawn with `light_mask`
sprites whose material, `Distortion_ForAirTwist`, uses `2DxFX_Extra_Shaders/Distortion`. That is a sin/cos wave on the
UVs and a dependent texture read at every pixel, for a wobble of a few texels in a blurred 240x136 mask. GhostLevel is
the only fight with that material (bench #8's draw logs). The part sets `_Effect_Fade` 0 on it, and the program skips
the wave (Vita Low preset above). PC check, the phase bench to f2010 with and without the part:
- `RADICAL_STATE_HASH`: identical on every frame.
- The mask (`LightingMap`): mean absolute difference 0.9-1.2 /255, max 10-14.
- The screen: 0.5-0.8 /255, max 5-8. Side by side, no difference is visible.

**Real PS Vita A B B A.** The same VPK ran all four 5,500-frame passes (`radical` `93e4c3b`, Rubinite `a1963a4`).
A used the Vita Low preset with `mask-wave` omitted. B used the full preset. The phase bench measured 1,500 frames
per run in Ghost's final phase (p2). Values below follow run order within each state. Own work is
`work_ms - gpu_wait_ms`.

| Ghost p2 | A (wave on) | B (wave cut) |
|---|---:|---:|
| Wall fps | 35.17 / 32.86 | **38.46 / 44.89** |
| Own work p50 (ms) | 20.60 / 22.30 | 21.53 / 19.12 |
| GPU wait p90 (ms) | 15.29 / 16.04 | **8.89 / 8.49** |
| Dropped frames/min | 1,487 / 1,623 | **1,288 / 903** |

Mean p2 wall fps rose from 34.02 to 41.68 (+22.5%). The first B run had the longest frame, 246.8 ms.

**Hardware GPU split** in separate A and B runs over p2 frames 3990–5460 (1,471 frames each).

| GPU measurement | A (wave on) | B (wave cut) |
|---|---:|---:|
| `LightMaskCamera` (736 scenes, ms/scene) | 5.17 | **1.35** |
| `LightMaskRendererCamera` (43 scenes, ms/scene) | 30.11 | **5.41** |
| `Main Camera` (1,471 scenes, ms/scene) | 27.20 | 19.58 |
| Hardware GPU total (ms/frame) | 41.109 | 30.264 |

The two light-mask passes together saved 2.63 ms per profiled frame. `LightMaskRendererCamera` drew the same
5,149 triangles per scene in both runs. Main Camera averaged 123.1 draws in A and 94.7 in B, so the scene workload
also changed between the two profiles.

All six runs completed with zero shader compilation or cache misses and logged `maskWave=0` in A and
`maskWave=1` in B. The runs used sandboxed saves. All 44 real save files matched by path, size, and SHA-256 before
and after. See [PR #177](https://github.com/xob0t/rubinite-radical/pull/177) for the run details.

### Batched bench #6: all 18 scenes (`radical` `a4586f6` + `rubinite-radical` `cfebfc3` + `#157`, 2026-12-11)

Covers what merged since bench #5:
- `radical`:
  - `#509`: deterministic float transcendentals (`det_math`).
  - `#488`, `#496`: cheaper FixedUpdate catch-up steps (burst rounds 2 and 3).
  - `#495`, `#501`: hit-stop first-use (shader variants traced and warmed).
  - `#510`: FMOD banks in the first-use list.
  - `#486`, `#493`, `#504`, `#517`, `#532`, `#543`: script lifecycle (Unity's first frame, start order, Destroy timing, lazy Start, `[DefaultExecutionOrder]`, scripts enabled mid-frame).
  - `#491`: engine components Radical doesn't model keep their managed class and enabled state.
  - `#541`: the SFX Reverb bus effect, off on the Vita.
  - `#533`–`#537`: the render and animator file splits.
- Port:
  - `#144`: half-precision Cg.
  - `#146`, `#149`: Dark Ruby's GPU cuts (AllIn1 fade at rest, the slice screen's water).
  - `#147`, `#148`: the first-use list with shader variants and FMOD banks.
  - `#150`: the kill silhouette at half the screen.
  - `#153`, `#156`: the hot, boss and arena script cuts write when the target differs.
  - `#155`: FMOD reverbs and sends.
  - `#157`: the bench's cutscene skip (below).

Full commits: `radical` `a4586f6ed89d`, `rubinite-radical` `cfebfc3aa3` with `#157` (`6ad13f5`) on top. Steam build 27284952.

Build and runtime config, as bench #5:
- ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, LiveArea injected), `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`.
- `0` shaders compiled at run time in all 36 scoreboard runs and the 18 A/B and profiled runs.
- Texture pack unchanged (manifest `54724e60`, `1,883` textures, `89.6 MiB`). Staged data `745a92f2`, `561.3 MiB`, with `#147`/`#148`'s first-use list (shader variants and banks: 3,628 items read ahead in a `TitleMenu` run against bench #5's 2,084).
- Shipped Vita defaults, `RADICAL_FIXED_DT=50`, no `RADICAL_LOG_SYNC`, no profiling in scoreboard runs.
- `run.py`'s defaults: screen-off black buffer, saves sandboxed and cleared, `RADICAL_SYSTEM_LANGUAGE=English`.

Every scene ran twice, one process per run, on the second console, the one bench #5 used. Protocol, windows, screenshot frames (`RADICAL_RENDER_SHOT` before the segment in run 1, after it in run 2) and the analysis are bench #5's. All 36 screenshots show the scene drawn, and run 2's show every arena in play.

**The bench's cutscene skip.** The first batch on `cfebfc3` started the Beast, Witch, Nestling, EyesTree and Guardian segments about 1,500 frames late (Beast `f1726` against bench #5's `f173`): the boss intros played out. The game's `SkipCheck` arms only after it has seen Start up once since it was enabled, then skips after a 1 s hold. The bench held Start through every cutscene. That worked only while Radical ran `RubFightBench` after InControl's update, a frame behind. `radical#532` honours the class's `[DefaultExecutionOrder(-29000)]`, as Unity does, so InControl reads the pad the frame the bench writes it and Start never reads up. PC runs with cached builds put the change between `ed6ba73` (`#537`, the fight starts at `f94`) and `1e7178d` (`#532`, `f1560`). `#157` lets go of Start for 3 frames in every 90. Players aren't affected. That batch is not in the tables; with `#157` every window starts where bench #5's did, within about 40 frames.

#### All 18 scenes (ranked by dropped frames a minute)

| Scene | Window (run 1, run 2) | Wall fps (r1 / r2) | `work_ms` p50 / p90 / p99 | Dropped / min (r1 / r2) | 1% low (fps) | Longest frame (ms, `frame_ms` / on screen) | Frames > 33 ms | `gpu_wait` p50 (ms) | Draws p50 | Peak C / CDRAM / LPDDR (MiB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | f503–1344, f503–1345 | **56.12** (56.09 / 56.15) | 16.6 / 20.1 / 24.6 | **245.1** (247.2 / 242.9) | 27.9 | 55.0 / 83.4 | 5 | 0.03 | 59 | 94.6 / 40.8 / 11.6 |
| `GuardianLevel2` | f162–1039, f250–1124 | **58.28** (58.37 / 58.19) | 16.4 / 19.8 / 24.7 | **99.8** (96.0 / 103.7) | 27.1 | 93.8 / 83.4 | 5 | 2.89 | 81 | 77.5 / 50.8 / 10.5 |
| `EyesTreeLevel` | f182–1062, f269–1110 | **58.88** (58.57 / 59.19) | 16.4 / 18.9 / 23.2 | **65.7** (75.9 / 54.9) | 32.9 | 61.9 / 50.0 | 4 | 0.14 | 85 | 69.5 / 47.7 / 11.5 |
| `NestlingLevel` | f266–1153, f332–1219 | **59.06** (59.06 / 59.07) | 16.4 / 18.4 / 24.1 | **52.0** (51.9 / 52.0) | 35.3 | 49.3 / 33.4 | 2 | 3.23 | 49 | 63.5 / 46.0 / 10.5 |
| `DarkRubyLevel` | f2672–3568, f2752–3643 | **59.51** (59.69 / 59.34) | 16.4 / 16.6 / 22.1 | **24.0** (12.0 / 35.9) | 37.4 | 37.2 / 33.4 | 3 | 3.99 | 70 | 61.8 / 32.2 / 16.7 |
| `MasterLevel` | f1298–2194, f1367–2246 | **59.60** (59.67 / 59.53) | 16.4 / 16.6 / 23.2 | **20.2** (16.0 / 24.4) | 33.1 | 40.9 / 50.0 | 5 | 7.39 | 50 | 68.0 / 64.1 / 16.4 |
| `WitchLevel` | f274–1169, f343–1224 | **59.73** (59.59 / 59.87) | 16.4 / 16.8 / 20.6 | **12.1** (20.0 / 4.1) | 34.4 | 111.8 / 100.1 | 2 | 3.97 | 73 | 73.8 / 62.6 / 10.5 |
| `Witch_FirstRunLevel` | f192–1090, f264–1160 | **59.74** (59.81 / 59.68) | 16.4 / 17.5 / 21.2 | **10.0** (8.0 / 12.0) | 41.6 | 30.5 / 33.4 | 0 | 2.07 | 132 | 65.1 / 55.7 / 10.5 |
| `BeastLevel` | f170–1068, f259–1129 | **59.84** (59.80 / 59.87) | 16.4 / 16.6 / 20.0 | **6.1** (8.0 / 4.1) | 37.4 | 52.1 / 33.4 | 3 | 5.26 | 56 | 62.2 / 53.1 / 10.5 |
| `TutorialLevel` | f1600–2199 (both) | **59.84** (59.84 / 59.84) | 16.5 / 16.5 / 16.6 | **6.0** (6.0 / 6.0) | 45.4 | 39.4 / 33.4 | 2 | 10.17 | 66 | 56.3 / 45.8 / 12.4 |
| `PlagueLevel` | f191–1091, f266–1165 | **59.91** (59.94 / 59.87) | 16.4 / 16.6 / 19.0 | **2.0** (0.0 / 4.0) | 43.8 | 41.4 / 33.4 | 2 | 5.66 | 65 | 59.9 / 50.3 / 10.5 |
| `GuardianLevel` | f165–1064, f254–1139 | **59.91** (59.88 / 59.94) | 16.4 / 17.5 / 20.9 | **2.0** (4.0 / 0.0) | 41.5 | 37.7 / 33.4 | 2 | 5.88 | 55 | 73.3 / 46.1 / 10.5 |
| `CultLevel` | f732–1632, f807–1707 | **59.93** (59.91 / 59.94) | 16.4 / 16.5 / 17.2 | **2.0** (4.0 / 0.0) | 45.9 | 46.0 / 33.4 | 1 | 7.63 | 52 | 60.4 / 42.7 / 10.5 |
| `GhostLevel` | f1174–2074, f1241–2135 | **59.93** (59.91 / 59.94) | 16.4 / 16.6 / 20.6 | **0.0** | 44.1 | 31.0 / 16.7 | 0 | 6.84 | 49 | 78.5 / 51.9 / 10.5 |
| `Map` | f1600–2199 (both) | **59.94** (59.94 / 59.94) | 16.5 / 16.5 / 16.6 | **0.0** | 59.6 | 16.9 / 16.7 | 0 | 12.69 | 30 | 56.3 / 40.2 / 10.5 |
| `QueenLevel` | f890–1790, f944–1813 | **59.94** (59.94 / 59.94) | 16.4 / 16.5 / 17.4 | **0.0** | 50.6 | 25.0 / 16.7 | 0 | 7.89 | 42 | 61.1 / 52.4 / 10.5 |
| `TitleMenu` | f750–1199 (both) | **59.94** (59.94 / 59.94) | 16.5 / 16.5 / 16.5 | **0.0** | 59.6 | 16.8 / 16.7 | 0 | 13.19 | 39 | 53.7 / 39.2 / 10.3 |
| `NamelessChurch` | f242–1143, f304–1204 | **59.97** (60.00 / 59.94) | 16.4 / 16.5 / 16.6 | **0.0** | 56.6 | 19.8 / 16.7 | 0 | 6.56 | 76 | 64.1 / 37.8 / 10.5 |

*Notes:*
- **Most of the stutter is in one scene.** `PlagueRootLevel` drops 245 frames a minute. `GuardianLevel2` drops 100, `EyesTreeLevel` 66 and `NestlingLevel` 52. Every other scene drops at most 24, and 11 of the 18 drop at most 10.
- **Memory.** No run spilled textures to LPDDR. Kernel user memory free stays `>= 117 MiB`. Kernel CDRAM free drops to `10 MiB` in `MasterLevel` (bench #5: `WitchLevel`); every other scene keeps `>= 26 MiB`. The C heap peak is higher in every scene (below).
- The longest GC stop in any window is `3.5 ms`.
- Every run logged only the two known exceptions: the `ObjectPooler.Start` NRE at the warp, and `DataSaver` finding no first save in a fresh sandbox.

#### Against bench #5

Same console, same protocol. Bold: a change of at least `0.3 fps`.

| Scene | Bench #5 fps (r1 / r2) | Bench #6 fps | Δ fps | Δ `work_ms` p90 / p99 (ms) | Dropped / min (#5 → #6) | 1% low (#5 → #6) | Δ `gpu_wait` p50 (ms) | Δ peak C heap (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `GuardianLevel2` | 59.06 (58.91 / 59.20) | 58.28 | **-0.78** | +0.9 / +0.8 | 52 → 100 | 31.1 → 27.1 | -0.72 | +3.6 |
| `NestlingLevel` | 59.43 (59.45 / 59.40) | 59.06 | **-0.36** | +1.3 / +1.6 | 30 → 52 | 35.5 → 35.3 | -0.48 | +3.3 |
| `PlagueRootLevel` | 56.44 (56.48 / 56.40) | 56.12 | **-0.32** | +0.4 / +0.1 | 272 → 245 | 23.0 → 27.9 | +0.00 | +1.7 |
| `Witch_FirstRunLevel` | 59.82 (59.81 / 59.82) | 59.74 | -0.08 | +0.8 / +0.8 | 6 → 10 | 37.0 → 41.6 | -1.15 | +2.1 |
| `MasterLevel` | 59.67 (59.67 / 59.67) | 59.60 | -0.07 | +0.0 / +3.5 | 16 → 20 | 34.5 → 33.1 | -0.42 | +4.8 |
| `TutorialLevel` | 59.84 (59.84 / 59.84) | 59.84 | -0.00 | +0.0 / +0.0 | 6 → 6 | 45.4 → 45.4 | -0.31 | +2.2 |
| `Map` | 59.94 (59.94 / 59.94) | 59.94 | +0.00 | +0.0 / -0.0 | 0 → 0 | 59.6 → 59.6 | -0.05 | +2.2 |
| `TitleMenu` | 59.94 (59.94 / 59.94) | 59.94 | +0.00 | -0.0 / -0.0 | 0 → 0 | 59.7 → 59.6 | -0.13 | +2.1 |
| `CultLevel` | 59.89 (59.99 / 59.79) | 59.93 | +0.03 | -0.0 / +0.3 | 4 → 2 | 45.1 → 45.9 | +0.18 | +0.7 |
| `QueenLevel` | 59.91 (59.94 / 59.87) | 59.94 | +0.03 | +0.0 / -0.9 | 2 → 0 | 38.6 → 50.6 | -0.13 | +3.3 |
| `NamelessChurch` | 59.93 (59.94 / 59.91) | 59.97 | +0.05 | -0.0 / +0.0 | 0 → 0 | 55.2 → 56.6 | -0.58 | +2.5 |
| `GuardianLevel` | 59.83 (59.72 / 59.94) | 59.91 | +0.08 | +0.9 / +0.1 | 6 → 2 | 38.3 → 41.5 | -0.55 | +4.6 |
| `BeastLevel` | 59.73 (59.53 / 59.94) | 59.84 | +0.10 | -0.0 / -0.6 | 12 → 6 | 33.6 → 37.4 | +0.52 | +2.0 |
| `GhostLevel` | 59.77 (59.81 / 59.74) | 59.93 | +0.15 | +0.0 / +0.9 | 10 → 0 | 37.8 → 44.1 | -0.52 | +3.0 |
| `WitchLevel` | 59.47 (59.26 / 59.67) | 59.73 | +0.26 | +0.1 / -1.6 | 28 → 12 | 24.9 → 34.4 | -0.60 | +3.1 |
| `PlagueLevel` | 58.83 (59.85 / 57.80) | 59.91 | **+1.08** | -0.7 / -3.9 | 68 → 2 | 36.6 → 43.8 | +0.35 | +2.3 |
| `EyesTreeLevel` | 57.75 (58.28 / 57.23) | 58.88 | **+1.13** | -0.3 / -2.2 | 133 → 66 | 21.2 → 32.9 | +0.10 | +0.7 |
| `DarkRubyLevel` | 55.43 (54.93 / 55.94) | 59.51 | **+4.08** | -1.0 / -11.3 | 269 → 24 | 25.1 → 37.4 | -0.65 | +0.7 |

- **`DarkRubyLevel` stopped stuttering:** `55.43 → 59.51 fps`, 269 → 24 dropped frames a minute, and 108 → 3 frames over 33 ms. That is port `#146` (AllIn1's fade at rest) and `#149` (the slice screen's water), which took GPU work out of the arena's scene. No GPU profile this time.
- **`EyesTreeLevel` and `PlagueLevel` gained about 1 fps.** `EyesTreeLevel` drops half as many frames (133 → 66 a minute), `PlagueLevel` 2 a minute instead of 68. Bench #5's runs of both disagreed by 1–2 fps, so part of that is bench #5's spread.
- **13 of the 14 fights run at `>= 58.2 fps`, 12 at `>= 58.8`.** `PlagueRootLevel` (56.1) is the one under 58.
- **`gpu_wait` p50 fell in 12 of the 18 scenes**, by 0.1–1.2 ms: the main thread does a little more each frame, and the display queue absorbs it where a scene has slack.
- **Three scenes lost more than their runs' spread:** `GuardianLevel2` (`-0.78 fps`, dropped frames doubled), `NestlingLevel` (`-0.36`) and `PlagueRootLevel` (`-0.32`, with fewer dropped frames). The A/B below says which of those is the code.

#### The three regressions: same-console A/B

A = bench #5's VPK (`radical` `2d0f5dc` + port `ddbbee0`), B = this bench's VPK, both on this bench's staged data, run A B B A in one session, one process per run, no screenshots. Bench #5's engine reads the first-use list's object and texture lines and skips the shader-variant and bank lines it doesn't know.

| Scene | A fps (r1 / r2) | B fps (r1 / r2) | Δ fps | `work_ms` p90 / p99, A → B | Dropped / min, A → B | `gpu_wait` p50, A → B | Peak C heap, A → B (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `GuardianLevel2` | 59.01 (58.94 / 59.09) | 57.32 (57.51 / 57.13) | **-1.69** | 18.7 / 23.0 → 20.5 / 28.5 | 56 → 154 | 3.71 → 1.17 | 72.7 → 77.6 |
| `PlagueRootLevel` | 56.86 (56.80 / 56.91) | 56.28 (56.62 / 55.93) | **-0.58** | 19.3 / 23.5 → 20.0 / 24.5 | 245 → 233 | 0.03 → 0.03 | 94.2 → 94.6 |
| `NestlingLevel` | 58.73 (59.06 / 58.41) | 59.09 (59.09 / 59.09) | +0.36 | 18.3 / 23.8 → 17.9 / 24.0 | 70 → 48 | 3.48 → 3.57 | 61.0 → 62.6 |

- **`NestlingLevel` is not the code.** Bench #5's VPK runs it at 58.4–59.1 fps on today's console and data, the same as bench #6. Its drop against bench #5 is run-to-run spread.
- **`GuardianLevel2` is the code.** `tools/spikes.py --ms 33` over the four runs: A has 22 over-budget frames (139 ms over the median) and 2 unexplained; B has 55 (429 ms) and 9. It's steady frames running a few ms over the vblank more often, not a new burst.
- **`PlagueRootLevel` is the code too, by less.**

CPU profiles, one run per VPK and scene (`RADICAL_PROFILE=1 RADICAL_PROFILE_SLOW_MS=25`, windows `300–1000` and `550–1250`, 701 frames each), plus one more `GuardianLevel2` pair with `RADICAL_PROFILE_ICALLS=1`:
- **`GuardianLevel2`:** the main thread does `+0.34 ms` a frame in all, and `render: present` waits `1.0 ms` less. The cost is spread over many zones. Script calls are the same (169 → 172 a frame) and each costs more: script self time `3.71 → 4.25 ms` a frame (`+15%`), in 65 scripts slower in both pairs against 43 faster. The ones that grew in both pairs:
  - `FMODUnity.RuntimeManager.Update` `+0.08–0.11 ms` and `RubFmod.FmodHost.LateUpdate` `+0.06–0.08 ms`: the port's FMOD runtime, which `#155` (reverbs and sends) and `#148` (banks opened at the load) changed.
  - `Cinemachine.CinemachineBrain.LateUpdate` `+0.04–0.08 ms`.
  - The icalls `Behaviour.get_enabled` (31 a frame, `1.7 → 4.4 µs` a call) and `Behaviour.get_isActiveAndEnabled` (22 a frame, `1.9 → 4.0 µs`): `+0.13 ms` a frame. Since `radical#491` both first ask `object_cast<Placeholder>(self)`, and `Placeholder` has no `ObjectCastTraits`, so that is a full `dynamic_cast` on every call (`runtime/bindings/core.cpp`, `behaviour_placeholder`).
  - `anim: animators` `+0.08–0.16 ms`.
- **`PlagueRootLevel`:** `physics2d: fixed_update` is `1.0 ms` a frame cheaper (`#488`, `#496`), and Update and LateUpdate cost `0.6 ms` more (`FrameCallbackHub/Runner.LateUpdate` `+0.17 ms`, which `#532` now runs last for its `[DefaultExecutionOrder(32000)]`; `FMODUnity.RuntimeManager.Update` `+0.05`). The frame interval still rose (`frame_ms` p50 `16.77 → 16.9`), so the scoreboard loses `0.3–0.6 fps`.

What's left:
- `Behaviour.enabled`'s placeholder check wants a `class_id` cast (`RADICAL_OBJECT_CAST_CLASS_ID(Placeholder, ClassID::Placeholder)`) instead of RTTI. That's `0.13 ms` a frame in `GuardianLevel2`, and every script that reads `enabled` pays it.
- The port's FMOD runtime costs `0.15–0.19 ms` a frame more in `GuardianLevel2`. An A/B of `#155`'s sends against `cfebfc3^` would say whether it's the sends or the banks.
- The rest (`+0.1–0.2 ms` a frame over many scripts) needs a per-commit bisect on the console.

#### The C heap

The peak is `+0.7` to `+4.8 MiB` higher in every scene, `TitleMenu` included (`51.6 → 53.7`). The A/B puts it on the code: B against A on the same data is `+4.9 MiB` in `GuardianLevel2`, `+1.6` in `NestlingLevel` and `+0.4` in `PlagueRootLevel`. In `GuardianLevel2`'s end-of-run breakdown:
- Objects take `+0.96 MiB`: the same 187k blocks, 204 bytes each instead of 195. Per-object state grew since bench #5.
- The banks `#148` opens are `9.6 KiB` of header tables. They aren't it.
- The rest isn't in the breakdown. The heap Radical doesn't account for goes from `-2.9` to `+4.4 MiB`. A follow-up should account the new tables (the `GameObject.Find` name index, the first-use shader variants) so the breakdown names them.

Kernel user memory free is the same as bench #5's (`>= 117 MiB` in every run).

#### Follow-up: the FMOD runtime and the C heap (2026-12-12)

**The FMOD runtime's +0.15 to +0.19 ms was `#155`'s bus bookkeeping, and it is gone.**
- With the reverbs off (the Vita's default), every send still got a mixer bus and its returns their effect chains, and `UpdateBuses` re-applied every bus each frame while any snapshot was alive.
- Now, with the reverbs off, there are no sends or returns. Only the buses that hold reverbs or sends are reset and visited. A snapshot's intensity marks the buses dirty only when it changes.
- `RADICAL_GAME_FMOD_LEAN=0` turns this off for A/Bs.
- Measured on `GuardianLevel2` (one VPK, profiled A B B A, per frame):
  - `FMODUnity.RuntimeManager.Update`: `0.42–0.46` → `0.29–0.35 ms`.
  - `RubFmod.FmodHost.LateUpdate`: `0.14` → `0.05–0.06 ms`.

**`det_math` (`radical#509`) isn't the rest.** The same VPK with newlib's float functions in its place measured the same, within the runs' spread.

**The heap.** `radical#554` names the engine's tables in the memory breakdown, holds the first-use list compactly and shrinks `MonoBehaviour`. On the console:
- The C heap at frame 0 drops from `48.7–48.9` to `46.3 MiB`.
- `GuardianLevel2`'s peak drops from `84.0 / 82.7` to `83.4 / 80.1 MiB`.
- `PlagueRootLevel` runs `56.73 → 57.86 fps` (`247–252 → 179–183` dropped a minute) with `radical#552` and both PRs.
- Its peak is higher because the load now uploads the boss name's TMP atlas (`SILVER SDF BossName Atlas`, 4 MiB, readable, so its texels stay). Bench #5 did that too. A player pays it at the boss intro, which the bench warps past.

#### TitleMenu load

From the two `TitleMenu` runs (empty sandbox, no input; `work_ms`, as bench #5). The load is one frame later than bench #5's (`radical#486`: Unity's first frame).

| | run 1 | run 2 | bench #5 |
|---|---:|---:|---:|
| Frame before the transition (f682) | 801 ms | 831 ms | 778 / 774 ms |
| SceneTransition frame (f683) | 1,900 ms | 1,902 ms | 1,926 / 1,927 ms |
| TitleMenu load frame (f684) | **8,212 ms** | **8,279 ms** | 8,184 / 8,246 ms |
| Whole load (f682–685) | **10.94 s** | **11.04 s** | 10.91 / 10.97 s |

The load is unchanged. Nothing after the title appears takes longer than `30 ms`.

### Batched bench #5: all 18 scenes, with stutter (`radical` `2d0f5dc` + `rubinite-radical` `ddbbee0`, 2026-12-11)

Covers what merged since bench #4:
- `radical`:
  - `#426`, `#437`, `#447`, `#460`/`#467`, `#466`/`#474`: physics, texture upload, animator binding, queries.
  - `#428`: the first-use list, now with textures.
  - `#434`/`#436`: the CJK atlas unload.
  - `#476`: half-precision built-in shaders.
  - `#461`: the stutter metrics.
  - `#462`: screen-off mode.
  - `#470`: the dn2cpp pin bump.
  - `#478`: cheaper tiny FixedUpdate steps.
  - `#464`: 14 fights in `RubFightBench`.
- Port:
  - `#126`: the vignette bake.
  - `#127`/`#139`: the first-use list, retraced with textures.
  - `#131`: the sprite rules.
  - `#134`: static sprites.
  - `#137`: the five new arenas.
  - `#141`: the distortion cut.

Full commits: `radical` `2d0f5dcda6a0`, `rubinite-radical` `ddbbee030cbc`, Steam build 27284952. Later merges (`radical#477`, `#479`, `#481`, `#482`) are not in this build.

Build and runtime config:
- ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, LiveArea injected), `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`.
- `0` shaders compiled at run time in all 42 runs; `libshacccg.suprx` was never loaded.
- Texture substitution pack with #131's rules: manifest `54724e60`, `1,883` textures, `89.6 MiB` stored. Staged data `469a0554`, `561.0 MiB`, with #139's first-use list.
- Shipped Vita defaults, `RADICAL_FIXED_DT=50`, no `RADICAL_LOG_SYNC`, no profiling in scoreboard runs.
- `run.py`'s defaults: screen-off black buffer, saves sandboxed and cleared, `RADICAL_SYSTEM_LANGUAGE=English`.

Every scene ran twice, one process per run, on the second console. Bench #4's scoreboard ran on the first console, which another agent was using. That makes 36 scoreboard runs, plus 3 CPU-profiled and 3 GPU-profiled runs on the same console.

Protocol: as bench #4 (below), with these differences:
- The `TutorialLevel` / `Map` traversal is now kept as `bench/traversal.txt`, rebuilt from bench #4's description.
- **Wall fps** for every scene is the window's frame count over its summed `frame_ms` (the wall time between frame ends), without the screenshot frames. For the fights it matches the `RUB_PERF_SEG` stopwatch fps within `0.15 fps`. For `TutorialLevel`, `Map` and `TitleMenu` it replaces bench #4's `1000 / mean(work_ms + host_ms)`, which read about `0.7 fps` above the vblank cap.
- **Screenshots:** each fight took one `RADICAL_RENDER_SHOT` per run, outside the measured stutter figures.
  - Run 1 shot about 60–100 frames before the segment.
  - Run 2 shot after the segment, with `RADICAL_GAME_BENCH_QUIT=0`.
  - A shot holds the display for about 1.1 s, and the segment is 15 s of real time. Run 1's shot moved run 2's segment about 65 frames later, so in 9 of the 18 second runs (the older fights) the shot landed on the segment's next-to-last frame. That cut those segments short by about 10 frames.
  - The stutter figures and wall fps leave the shot frame and the three after it out (`tools/frames.py`'s `tooling_frames`).
  - All 18 scenes' screenshots show the scene drawn. The second runs show every fight's arena in play.
- `work_ms` p50/p90/p99 are over both runs' window frames without stalls (`> 50 ms`).
- Dropped frames a minute, the 1% low and frames over 33 ms come from `tools/frames.py`'s `stutter()` (both runs pooled; the 1% low by `frame_ms`). The longest frame is `frame_ms` / the longest a picture stayed on screen.
- Peaks are over the whole run.

#### All 18 scenes (ranked by dropped frames a minute)

| Scene | Window (run 1, run 2) | Wall fps (r1 / r2) | `work_ms` p50 / p90 / p99 | Dropped / min (r1 / r2) | 1% low (fps) | Longest frame (ms, `frame_ms` / on screen) | Frames > 33 ms | `gpu_wait` p50 (ms) | Draws p50 | Peak C / CDRAM / LPDDR (MiB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | f501–1351, f501–1350 | **56.44** (56.48 / 56.40) | 16.5 / 19.7 / 24.5 | **271.8** (277.2 / 266.4) | 23.0 | 72.2 / 333.7 | 8 | 0.03 | 60 | 93.0 / 40.4 / 11.6 |
| `DarkRubyLevel` | f2678–3503, f2744–3584 | **55.43** (54.93 / 55.94) | 16.4 / 17.6 / 33.4 | **269.4** (299.4 / 239.5) | 25.1 | 69.0 / 50.0 | 108 | 4.64 | 78 | 61.1 / 31.9 / 16.6 |
| `EyesTreeLevel` | f173–1048, f270–1109 | **57.75** (58.28 / 57.23) | 16.4 / 19.2 / 25.5 | **133.5** (99.9 / 167.9) | 21.2 | 143.9 / 150.2 | 8 | 0.04 | 92 | 68.8 / 47.6 / 10.5 |
| `PlagueLevel` | f195–1093, f262–1130 | **58.83** (59.85 / 57.80) | 16.4 / 17.3 / 22.9 | **67.9** (12.0 / 123.7) | 36.6 | 54.4 / 33.4 | 3 | 5.31 | 73 | 57.6 / 50.7 / 10.5 |
| `GuardianLevel2` | f180–1064, f249–1138 | **59.06** (58.91 / 59.20) | 16.4 / 18.8 / 23.8 | **51.9** (59.9 / 43.9) | 31.1 | 75.1 / 66.7 | 2 | 3.61 | 74 | 73.9 / 50.7 / 10.5 |
| `NestlingLevel` | f265–1158, f331–1219 | **59.43** (59.45 / 59.40) | 16.4 / 17.1 / 22.5 | **30.0** (27.9 / 32.1) | 35.5 | 59.1 / 50.0 | 2 | 3.71 | 48 | 60.1 / 44.1 / 10.5 |
| `WitchLevel` | f272–1162, f338–1223 | **59.47** (59.26 / 59.67) | 16.4 / 16.6 / 22.2 | **28.1** (39.9 / 16.2) | 24.9 | 150.4 / 133.5 | 8 | 4.57 | 76 | 70.7 / 64.0 / 10.5 |
| `MasterLevel` | f1288–2184, f1355–2245 | **59.67** (59.67 / 59.67) | 16.4 / 16.5 / 19.7 | **16.0** (16.0 / 16.1) | 34.5 | 53.9 / 33.4 | 5 | 7.81 | 46 | 63.2 / 63.4 / 16.4 |
| `BeastLevel` | f173–1067, f255–1128 | **59.73** (59.53 / 59.94) | 16.4 / 16.6 / 20.6 | **12.2** (23.9 / 0.0) | 33.6 | 56.0 / 66.7 | 4 | 4.74 | 64 | 60.2 / 53.1 / 10.5 |
| `GhostLevel` | f1175–2073, f1241–2134 | **59.77** (59.81 / 59.74) | 16.4 / 16.6 / 19.6 | **10.0** (8.0 / 12.1) | 37.8 | 58.3 / 50.0 | 3 | 7.36 | 48 | 75.5 / 51.4 / 10.5 |
| `GuardianLevel` | f180–1077, f254–1138 | **59.83** (59.72 / 59.94) | 16.4 / 16.7 / 20.8 | **6.0** (12.0 / 0.0) | 38.3 | 52.6 / 50.0 | 3 | 6.43 | 56 | 68.7 / 46.1 / 10.5 |
| `Witch_FirstRunLevel` | f191–1090, f261–1159 | **59.82** (59.81 / 59.82) | 16.4 / 16.7 / 20.5 | **6.0** (8.0 / 4.0) | 37.0 | 54.5 / 33.4 | 3 | 3.22 | 126 | 62.9 / 56.2 / 10.5 |
| `TutorialLevel` | f1600–2199 (both) | **59.84** (59.84 / 59.84) | 16.5 / 16.5 / 16.6 | **6.0** (6.0 / 6.0) | 45.4 | 37.3 / 33.4 | 2 | 10.48 | 66 | 54.1 / 43.9 / 12.4 |
| `CultLevel` | f731–1633, f804–1702 | **59.89** (59.99 / 59.79) | 16.4 / 16.5 / 16.9 | **4.0** (0.0 / 8.0) | 45.1 | 71.5 / 50.0 | 1 | 7.45 | 53 | 59.7 / 41.9 / 10.5 |
| `QueenLevel` | f851–1751, f920–1812 | **59.91** (59.94 / 59.87) | 16.4 / 16.5 / 18.3 | **2.0** (0.0 / 4.0) | 38.6 | 39.8 / 33.4 | 4 | 8.02 | 42 | 57.8 / 52.4 / 10.5 |
| `NamelessChurch` | f241–1141, f301–1201 | **59.93** (59.94 / 59.91) | 16.4 / 16.5 / 16.6 | **0.0** | 55.2 | 23.9 / 16.7 | 0 | 7.14 | 70 | 61.6 / 36.9 / 10.5 |
| `Map` | f1600–2199 (both) | **59.94** (59.94 / 59.94) | 16.5 / 16.5 / 16.6 | **0.0** | 59.6 | 16.8 / 16.7 | 0 | 12.74 | 27 | 54.1 / 40.0 / 10.5 |
| `TitleMenu` | f750–1199 (both) | **59.94** (59.94 / 59.94) | 16.5 / 16.5 / 16.6 | **0.0** | 59.7 | 16.8 / 16.7 | 0 | 13.32 | 39 | 51.6 / 39.1 / 10.3 |

*Notes:*
- **Stutter is in three scenes.** `PlagueRootLevel`, `DarkRubyLevel` and `EyesTreeLevel` drop 130–270 frames a minute. Every other scene drops at most 68 a minute, and 11 of the 18 drop at most 16. The first frame of `PlagueRootLevel`'s window (f501) is the worms' creation, and the display repeated 19 and 15 vblanks behind it. That one frame is the window's 333 ms on screen. Without f501–502, PlagueRoot drops about 190 a minute.
- **Runs disagree.** `PlagueLevel` dropped 12 a minute in run 1 and 124 in run 2, and `EyesTreeLevel` 100 and 168. With two runs, the per-scene dropped figures are good to about a factor of two below 70 a minute.
- **Memory.** No run spilled textures to LPDDR (`0.0 MiB`). Kernel user memory free stays `>= 117 MiB`. Kernel CDRAM free drops to `10 MiB` in `WitchLevel`'s second run; every other scene keeps `>= 26 MiB`.
- **The first-use list with textures costs C heap.** #139's list reads textures' texels ahead. The C heap peak rose against bench #4:
  - `PlagueRootLevel` `83.6 → 93.0 MiB`
  - `GhostLevel` `69.8 → 75.5`
  - `WitchLevel` `61.9 → 70.7`
  - `EyesTreeLevel` `61.9 → 68.8`
  - `GuardianLevel` `63.0 → 68.7`
- The longest GC stop in any window is `3.2 ms`.
- Every run logged only the two known exceptions: the `ObjectPooler.Start` NRE at the warp, and `DataSaver` finding no first save in a fresh sandbox. None came during a fight.

#### The nine older fights against bench #4

Different consoles, the same protocol. Wall fps, `work_ms` p50 and p99:

| Fight | Bench #4 fps | Bench #5 fps | Δ fps | Δ p50 (ms) | Δ p99 (ms) |
|---|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | 47.69 | 56.44 | **+8.75** | −3.1 | −11.2 |
| `EyesTreeLevel` | 52.83 | 57.75 | **+4.92** | −1.0 | −6.4 |
| `NestlingLevel` | 56.85 | 59.43 | **+2.58** | −0.1 | −3.9 |
| `MasterLevel` | 58.53 | 59.67 | +1.14 | −0.1 | −10.8 |
| `BeastLevel` | 59.14 | 59.73 | +0.59 | 0.0 | −3.0 |
| `GuardianLevel` | 59.61 | 59.83 | +0.22 | 0.0 | −3.1 |
| `GhostLevel` | 59.57 | 59.77 | +0.20 | 0.0 | −1.2 |
| `QueenLevel` | 59.91 | 59.91 | 0.00 | −0.1 | −0.1 |
| `WitchLevel` | 59.64 | 59.47 | −0.17 | 0.0 | −0.8 |

- No fight lost more than `0.2 fps`. `WitchLevel`'s `−0.17` is inside its two runs' spread (`59.26` / `59.67`), and its p99 is lower.
- **9 of the 14 fights now run at `>= 59.4 fps`, 11 at `>= 58.8`**, and all 14 at `>= 55.4`.
- `NamelessChurch` is unchanged (`59.94 → 59.93`, p99 `17.1 → 16.6 ms`).
- `TutorialLevel`, `Map` and `TitleMenu` stay at the vblank cap. Bench #4's formula gives `60.58` / `60.63` / `60.61`, against bench #4's `60.47` / `60.54` / `60.52`.
- Bench #4 had no stutter figures. The stutter section above measured profiled runs on build 27284952, so its numbers read a little high. Against it:
  - `PlagueRootLevel` drops `546 → 272` a minute.
  - `EyesTreeLevel` drops `213 → 134`.
  - `MasterLevel` drops `56 → 16`.
  - `GuardianLevel2` drops `116 → 52`.
  - `DarkRubyLevel` drops `300 → 269`.

#### TitleMenu load

From the two `TitleMenu` runs (empty sandbox, no input):

| | run 1 | run 2 | bench #4 |
|---|---:|---:|---:|
| Frame before the transition (f681) | 778 ms | 774 ms | not recorded |
| SceneTransition frame (f682) | 1,926 ms | 1,927 ms | 1,841–1,848 ms |
| TitleMenu load frame (f683) | **8,184 ms** | **8,246 ms** | 10,814–10,817 ms |
| First frame after the load (f684) | 25 ms | 25 ms | 51.5–52.3 ms |
| Whole load (f681–684) | **10.91 s** | **10.97 s** | 12.71 s (f682–684) |

The TitleMenu load frame is `~2.6 s` shorter. Nothing after the title appears takes longer than `30 ms`. Bench #4 measured the load on the other console. The SaveMenu's first open wasn't measured this time.

#### The three worst scenes by dropped frames: what they cost

Profiled runs:
- **CPU:** `RADICAL_PROFILE=1 RADICAL_PROFILE_ICALLS=0 RADICAL_PROFILE_SLOW_MS=25 RADICAL_PROFILE_WINDOW=<lo>-<hi>`, one run each. The windows are 691–721 frames inside the fight segment, with no frame left out as a stall.
- **GPU:** `RADICAL_GPU_PROFILE=gpu` with `RADICAL_GPU_PROFILE_WINDOW`, one run each. Hardware scene times, synchronous, so these runs run at about half speed.

Spike classes come from Radical's `tools/spikes.py --ms 33` over the scoreboard runs and the profiled runs.

| | `PlagueRootLevel` | `DarkRubyLevel` | `EyesTreeLevel` |
|---|---|---|---|
| Bound by | **CPU**: GPU `14.1 ms/f` (scene `9.3`, post + UI `3.8`); `gpu_wait` p50 `0.03 ms` | **GPU**: `19.0 ms/f` of GPU scenes per frame; 123 of 132 scoreboard spikes are present waits | **CPU**: GPU `11.3 ms/f` (scene `6.3`, post + UI `4.1`, light mask `0.9`) |
| Spikes (scoreboard runs) | 87 over-budget (steady frames 1–13 ms over), 7 unexplained without profiling (below) | 123 gpu-wait, 5 over-budget | 42 over-budget, 8 unexplained without profiling (below) |
| Top self time (ms/frame in the window) | `render: scene_sprites` 1.41 · `render: overlay_canvases` 0.91 · `anim: animators` 0.75 · `physics2d: sync (pose)` 0.74 · `render: cull_and_sort` 0.73 · `physics2d: trigger_pairs` 0.69 · `physics2d: b2World::Step` 0.61 · `GamePlayCore.Update` 0.61 · `physics2d: step colliders` 0.56 · `render: prepare_canvases` 0.46 | `render: present` **4.89** (the wait for the GPU) · `render: scene_sprites` 1.63 · `render: cull_and_sort` 1.29 · `anim: animators` 1.09 · `render: scene_tilemaps` 0.91 · `InControlManager.Update` 0.38 · `render: image_effects` 0.33 · `render: scene_particles` 0.33 | `render: scene_sprites` **2.57** · `render: cull_and_sort` 1.57 · `render: overlay_canvases` 0.92 · `anim: animators` 0.83 · `render: present` 0.78 · `GamePlayCore.Update` 0.61 · `FocusItem.Update` 0.51 · `TreeRoot.Update` 0.42 · `InControlManager.Update` 0.42 · `physics2d: sync (pose)` 0.38 |
| Totals | `physics2d: fixed_update` **6.41 ms/f** (total), `player: render` 5.54, Update dispatch 4.62, LateUpdate dispatch 2.12 | `player: render` 10.82 (with `present`), Update dispatch 2.77 | `player: render` **7.87**, Update dispatch 4.10, `physics2d: fixed_update` 3.12 |
| GPU scenes (ms per frame) | `Main Camera` 9.26 (36 draws, 11.8k triangles a scene), post + UI 3.78, `LightMaskCamera` 0.41 | `Main Camera` (with and without `LightMaskCamera`) 6.1 + 6.1 (14.7 ms a scene, 65 draws, 14.8k triangles, on 381 of 457 frames), post + UI 3.64, `EnemyRendererCamera` 1.67 (13.6 ms a scene, 146 draws, 26.4k triangles, on 56 frames) | `Main Camera` 6.26, post + UI 4.11, `LightMaskCamera` 0.90 (31k triangles a scene) |
| Worst single frames (profiled) | f501 73 ms: the worms' creation (`physics2d` 15.5 ms structural sync, `PlagueRootBodyManager.Start` 5.7 ms); f526 79 ms: `render` 44.8 ms self; the hit-stop pair f581 57 ms (`ui` 13.7 + `io` 13.1: the overlay's first draw) and f582 75 ms (30 FixedUpdate steps of catch-up, 44 ms) | f2947: present waits up to 17 ms over the median, every frame the arena's two `Main Camera` passes run | the hit-stop pair f362 65 ms (`ui` 15.8 + `io` 14.7) and f363 40 ms (15 steps of catch-up); `TreeRoot.Update` 6.5–13 ms (f737); `RubTrace.LateUpdate` 6.9 ms (f377, the bench's own trace) |

What's left, by scene:
- **`PlagueRootLevel`:** the steady frame is a few ms over budget (`frame_ms` p50 `16.77`–`16.78`, `work_ms` p90 `19.7`), on the CPU. Physics costs `6.4 ms/f` in all: pose sync, trigger pairs, the Box2D step and collider steps. Rendering adds `~3.5 ms/f` (`scene_sprites`, `overlay_canvases`, `cull_and_sort`, `prepare_canvases`), and `anim: animators` `0.75`. The GPU has `~2.5 ms` of headroom.
- **`DarkRubyLevel`:** the GPU. The arena's `Main Camera` scene costs `14.7 ms`, so most frames wait `~5 ms` in `present`, and 52–56 frames a run are over 33 ms. The cut belongs in what that scene draws: 65 draws, 14.8k triangles a scene.
- **`EyesTreeLevel`:** CPU rendering (`scene_sprites` `2.57` + `cull_and_sort` `1.57`, `player: render` `7.9 ms/f` in all) and the tree's scripts (`FocusItem`, `TreeRoot`).
- **In `PlagueRootLevel` and `EyesTreeLevel`, the hit-stop pair is still there.** The overlay's first draw still reads on the frame (`io` 13–15 ms inside it), so the retraced list didn't take that read off the frame. The next frame still runs 15–30 tiny FixedUpdate steps: #478 made each step cheaper, but the step debt is still caught up in one frame (port `#140`'s `absorb` isn't in this build).

### Batched bench #4: all 13 scenes (`radical` `66c7d37` + `rubinite-radical` `d8cef8f`, 2026-12-10)

Covers what merged since bench #3 (PR #111): `radical` `#404`–`#422` (GXM F16 cutoff, particle bounds cache, Tutorial spikes, per-callback tick dispatch, `PlayableDirector`/`Animator` binding, GXM stencil/discard/cull, particles, scene sprites, UI canvases, post-load dt cap, console save sandbox, `RADICAL_SYSTEM_LANGUAGE`, animation entry pulses, TitleMenu/SaveMenu first-open costs) and `rubinite-radical` `#112`–`#122` (`WaterShader` triangle wave, sprite-quality restore with the larger texture pack, cosmetic particle cuts, audio fixes, Vita forced `Low` quality, SaveMenu warm-up in the TitleMenu load frame). Full commits: `radical` `66c7d37c0064a1ebaf941617fae54fa9013e119e`, `rubinite-radical` `d8cef8ff8b0211da95fbb2bcbf3de5c60fad3e68`. Later merges (`radical#423` entry-time sampling, port `#123`/`#124`) are not in this build.

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`, `0` runtime shader compiles in every run, `libshacccg.suprx` never loaded, LiveArea injected), slim texture substitution pack from `#113`'s rules (manifest `b4cd7aed`, `1,883` textures, `85.7 MiB` stored; staged data `432507c1`, `556.0 MiB`), shipped Vita defaults, `RADICAL_FIXED_DT=50`, no `RADICAL_LOG_SYNC`, no profiling for scoreboard runs, saves in `run.py`'s sandbox (`RADICAL_TEST_CALLS`), `RADICAL_SYSTEM_LANGUAGE=English` (`run.py`'s default since `radical#419`). Every scene ran twice, one process per run, on the same console; `26` scoreboard runs plus `4` profiled runs and `2` TitleMenu→SaveMenu runs on the second console.

Protocol, as benches #1–#3 ran it:
- **Bosses and `NamelessChurch`:** `RubFightBench` warp (`RADICAL_GAME_BENCH_SCENE`, `RADICAL_GAME_BENCH_AB=none:15:1`, `RADICAL_GAME_BENCH_WARMUP=3`, `RADICAL_GAME_BENCH_QUIT=1`), `RubTrace.Install(15)` at frame 2 through the test calls, and a walk-in pad script for the four arenas whose fight starts at a trigger: `PlagueRootLevel` (stick right f110–450), `MasterLevel` (up from f110 to f1100, left `0.4` f110–180), `QueenLevel` (up f110–650), `GhostLevel` (right f110–2010, up/down `0.6` every 500 frames). The window is the `RUB_PERF_SEG` segment (`frames=LO-HI`) and wall fps is its `Stopwatch` fps.
- **`TutorialLevel` and `Map`:** `VitaQuality` warp (`RADICAL_GAME_QUALITY_BENCH=1`, `RADICAL_GAME_WARP_SCENE`), 2,200 frames, window `f1600–2199`, a 26-event traversal pad script (Cross every 60 frames f1000–1485, then right f1560–1670, R1 f1700–1765, left f1820–1920, right f1960–2100). **`TitleMenu`:** 1,200 frames, window `f750–1199`, no input. Wall fps for these three is `1000 / mean(work_ms + host_ms)`.
- `work_ms` p50/p90/p99 are over both runs' window frames without the stall frames (`> 50 ms`); `>16.7 ms` and `>33 ms` count every window frame; the stall column's maximum is the longest window frame.

#### All 13 scenes (ranked slowest → fastest)

| Scene | Active window (2 runs) | Wall fps (r1 / r2) | Δ vs bench #3 (fps / p50 / p99) | `work_ms` p50 / p90 / p99 | `>16.7 ms` | `>33 ms` | Stalls `>50 ms` (r1 / r2, max) | Peak C / CDRAM / LPDDR (MiB) | Draws p50 | `gpu_wait` p50 (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | `f501–1222` (`n=722`), `f501–1212` (`n=712`) | **47.69** (48.04 / 47.33) | +8.50 / -4.5 / -9.1 ms | **19.6** / 24.9 / 35.7 | 88.9% | 2.4% | 2 / 5 (99 ms) | 83.6 / 34.7 / 11.6 | 58 | 0.03 |
| `EyesTreeLevel` | `f236–1032` (`n=797`), `f235–1025` (`n=791`) | **52.83** (53.06 / 52.60) | +4.23 / -1.8 / -8.6 ms | **17.4** / 22.8 / 31.9 | 60.8% | 1.3% | 5 / 5 (113 ms) | 61.9 / 48.9 / 11.5 | 90 | 0.03 |
| `NestlingLevel` | `f311–1161` (`n=851`), `f310–1167` (`n=858`) | **56.85** (56.57 / 57.13) | +0.56 / -0.2 / -0.4 ms | **16.5** / 21.1 / 26.4 | 43.2% | 0.1% | 0 / 0 (35 ms) | 56.6 / 44.1 / 10.5 | 51 | 0.04 |
| `MasterLevel` | `f1356–2230` (`n=875`), `f1356–2239` (`n=884`) | **58.53** (58.21 / 58.86) | -0.08 / +0.1 / +1.1 ms | **16.5** / 17.0 / 30.5 | 16.4% | 0.9% | 4 / 1 (91 ms) | 59.9 / 65.7 / 16.4 | 45 | 7.24 |
| `BeastLevel` | `f235–1125` (`n=891`), `f236–1122` (`n=887`) | **59.14** (59.28 / 59.01) | +0.73 / +0.0 / -2.0 ms | **16.4** / 17.6 / 23.6 | 27.2% | 0.3% | 2 / 3 (67 ms) | 56.0 / 53.6 / 10.5 | 63.5 | 4.12 |
| `GhostLevel` | `f1237–2131` (`n=895`), `f1237–2131` (`n=895`) | **59.57** (59.60 / 59.54) | +0.60 / +0.0 / -2.9 ms | **16.4** / 17.3 / 20.8 | 25.3% | 0.3% | 1 / 3 (65 ms) | 69.8 / 54.2 / 10.5 | 49 | 5.79 |
| `GuardianLevel` | `f235–1130` (`n=896`), `f233–1127` (`n=895`) | **59.61** (59.62 / 59.59) | +0.82 / +0.0 / -0.5 ms | **16.4** / 18.5 / 23.9 | 27.8% | 0.0% | 0 / 0 (31 ms) | 63.0 / 46.8 / 10.5 | 54.5 | 5.04 |
| `WitchLevel` | `f314–1211` (`n=898`), `f316–1210` (`n=895`) | **59.64** (59.74 / 59.55) | +1.03 / +0.0 / -1.9 ms | **16.4** / 18.5 / 23.0 | 31.8% | 0.0% | 0 / 0 (31 ms) | 61.9 / 61.5 / 10.5 | 73.5 | 2.72 |
| `QueenLevel` | `f920–1820` (`n=901`), `f920–1819` (`n=900`) | **59.91** (59.94 / 59.88) | +0.57 / +0.1 / -6.0 ms | **16.5** / 17.0 / 18.4 | 15.7% | 0.1% | 0 / 0 (36 ms) | 53.7 / 53.8 / 10.5 | 41.75 | 7.56 |
| `NamelessChurch` | `f301–1201` (`n=901`), `f305–1205` (`n=901`) | **59.94** (59.94 / 59.94) | +0.00 / +0.1 / +0.1 ms | **16.5** / 16.6 / 17.1 | 4.9% | 0.0% | 0 / 0 (19 ms) | 60.0 / 36.8 / 10.5 | 71 | 6.18 |
| `TutorialLevel` | `f1600–2199` (`n=600`), `f1600–2199` (`n=600`) | **60.47** (60.47 / 60.48) | +9.19 / +0.0 / -15.9 ms | **16.5** / 16.5 / 17.3 | 2.0% | 0.2% | 0 / 0 (35 ms) | 49.0 / 42.2 / 12.4 | 67 | 10.52 |
| `TitleMenu` | `f750–1199` (`n=450`), `f750–1199` (`n=450`) | **60.52** (60.52 / 60.52) | -0.09 / +0.0 / +0.0 ms | **16.5** / 16.5 / 16.6 | 0.0% | 0.0% | 0 / 0 (17 ms) | 46.8 / 38.7 / 10.3 | 35 | 13.28 |
| `Map` | `f1600–2199` (`n=600`), `f1600–2199` (`n=600`) | **60.54** (60.54 / 60.54) | +1.77 / +0.0 / -0.1 ms | **16.5** / 16.6 / 16.6 | 0.4% | 0.0% | 0 / 0 (17 ms) | 49.0 / 39.4 / 10.5 | 28 | 12.80 |

*Notes:*
- **No regressions:** no scene lost more than `0.1 fps` or gained more than `1.1 ms` of p99 against bench #3 (`MasterLevel` `58.61 → 58.53 fps`, p99 `29.4 → 30.5 ms`, within run-to-run spread: `58.21` / `58.86`). **11 of 13 scenes now run at `>= 56.8 fps`, 10 at `>= 58.5 fps`.**
- **Biggest gains:** `PlagueRootLevel` **`39.19 → 47.69 fps`** (p50 `24.1 → 19.6 ms`, `>33 ms` frames `5.4% → 2.4%`), `TutorialLevel` **`51.28 → 60.47 fps`** (`>33 ms` frames `17.0% → 0.2%`, `gpu_wait` p50 now `10.5 ms`: the `WaterShader` rewrite (`#112`) took it off the GPU limit), `EyesTreeLevel` **`48.60 → 52.83 fps`** (p99 `40.5 → 31.9 ms`). `Map` reaches 60 fps with no stall in the window (bench #3's single `363 ms` `f1924` frame is gone).
- **Texture memory after `#113` (sprite-quality restore):** `0.0 MiB` LPDDR texture spill in all 32 runs, peak LPDDR unchanged (`10.5 MiB`; `16.4` in `MasterLevel`, `12.4` in `TutorialLevel`). Peak CDRAM rose where the preserved sheets live: `BeastLevel` `40.8 → 53.6 MiB`, `NestlingLevel` `35.1 → 44.1`, `Map` `30.2 → 39.4`, `TitleMenu` `33.7 → 38.7`, `TutorialLevel` `37.3 → 42.2`, `GuardianLevel` `43.4 → 46.8`; `MasterLevel` stays the highest at `65.7 MiB` (`64.5` before) with `10 MiB` of kernel CDRAM still free at its lowest; every other arena keeps `>= 26 MiB` free. Kernel user memory free stays `>= 108 MiB`.
- **Caveat for `TutorialLevel`, `Map` and `TitleMenu`:** bench #3's runs left no record of their pad script. The 26-event traversal script above is the one a later `TutorialLevel` run with the same 2,200 frames and window used (port `#117`'s A/B), so these three rows compare closely but not exactly with bench #3's. The boss and church rows use the exact settings recovered from bench-era console logs.
- **GC:** `gc_stop_max` `0.00 ms` in every window except `PlagueRootLevel` (`2.7 ms`, both runs). Exceptions: the known benign `ObjectPooler.Start` NRE at `f11` of the warp (plus the `DataSaver` missing-first-save message on a fresh sandbox); none in the fights.

#### TitleMenu load and the first SaveMenu open (`radical#421` + port `#122`)

Two runs on the second console, empty sandbox, Cross on the title at f1000 (opens the save menu), unprofiled:

| | run 1 | run 2 | before `#421`/`#122` (same console type, 12-09) |
|---|---:|---:|---:|
| SceneTransition frame before the TitleMenu (`f682`) | `1,841 ms` | `1,848 ms` | `2,009–2,017 ms` |
| TitleMenu load frame (`f683`, scene + texture prewarm `3.54 s` + Resources preload `1.42–1.48 s` + SaveMenu warm-up) | `10,817 ms` | `10,814 ms` | `7,801–8,922 ms` |
| First frame after the load (`f684`) | `51.5 ms` | `52.3 ms` | `300–2,109 ms` |
| Whole load (`f682–684`) | `12.71 s` | `12.71 s` | `10.1–13.0 s` |
| First SaveMenu open (Cross at f1000) | one `82.9 ms` frame (`f1016`) | one `83.6 ms` frame | `175 + 78 ms` (`#421`'s before) |

The first SaveMenu open is now one frame of `83 ms` with empty slots (`#421` measured `52 ms` on its console), and nothing after the TitleMenu appears takes longer than `52 ms`. The load frame is `~2–3 s` longer, as `#421` expected: the hitch moved behind the transition.

#### Top self-time zones on the 3 slowest scenes (`RADICAL_PROFILE=1`, `RADICAL_PROFILE_SLOW_MS=22`, 1 run each on the second console, slow frames `≤100 ms` in the window, summed from each slow frame's breakdown)

| Rank | `PlagueRootLevel` (`f501–1011`, `n=174`, avg `30.5 ms`, `34.0 fps` prof) | `EyesTreeLevel` (`f201–816`, `n=119`, avg `29.6 ms`, `41.0 fps` prof) | `NestlingLevel` (`f288–1028`, `n=127`, avg `26.1 ms`, `49.3 fps` prof) |
|---:|---|---|---|
| 1 | `render: scene_sprites` — **1.56 ms/f** (`4.7` c/f) | `physics2d: b2World::Step` — **3.21 ms/f** (`0.7` c/f) | `render: scene_sprites` — **2.44 ms/f** (`3.3` c/f) |
| 2 | `anim: animators` — **1.53 ms/f** (`2.07` tot) | `render: scene_sprites` — **2.92 ms/f** (`5.6` c/f) | `render: cull_and_sort` — **2.30 ms/f** (`2.0` c/f) |
| 3 | `render: prepare_canvases` — **1.16 ms/f** (`1.95` tot) | `render: cull_and_sort` — **2.26 ms/f** (`2.6` c/f) | `anim: animators` — **2.10 ms/f** (`2.18` tot) |
| 4 | `render: overlay_canvases` — **1.13 ms/f** | `render: overlay_canvases` — **1.16 ms/f** (`1.37` tot) | `render: prepare_canvases` — **1.54 ms/f** (`2.63` tot) |
| 5 | `physics2d: fixed_update` — **1.02 ms/f** (`8.89` tot) | `anim: animators` — **1.04 ms/f** (`1.70` tot) | `render: overlay_canvases` — **1.24 ms/f** |
| 6 | `physics2d: sync (pose)` — **1.02 ms/f** | `player: render` — **0.88 ms/f** (`9.47` tot) | `player: render` — **0.56 ms/f** (`10.14` tot) |
| 7 | `physics2d: b2World::Step` — **0.93 ms/f** | `io: read` — **0.84 ms/f** (`0.1` c/f) | `player: audio frame end` — **0.49 ms/f** |
| 8 | `script: PostProcessLayer.LateUpdate` — **0.91 ms/f** | `script: PostProcessLayer.LateUpdate` — **0.68 ms/f** | `script: InControlManager.Update` — **0.47 ms/f** (`0.55` tot) |
| 9 | `script: FrameCallbackHub/Runner.LateUpdate` — **0.86 ms/f** (`1.45` tot) | `render: scene_particles` — **0.57 ms/f** (`1.9` c/f) | `script: TextAutoSetRectSize.LateUpdate` — **0.38 ms/f** |
| 10 | `io: read` — **0.79 ms/f** (`0.1` c/f) | `script: FocusItem.Update` — **0.56 ms/f** (`1.16` tot, `4.8` c/f) | `physics2d: b2World::Step` — **0.34 ms/f** |

#### Biggest remaining costs per slow scene (`<58 fps`)

- **`PlagueRootLevel` (47.69 fps, `19.6 ms` p50, CPU-bound, `gpu_wait` `0.03 ms`):** `~3 ms` p50 above 60 fps, spread over CPU rendering (`scene_sprites` + `prepare_canvases` + `overlay_canvases` + `cull_and_sort` `~4.6 ms/f`), physics (`fixed_update` `8.89 ms/f` total: `sync (pose)` `1.02`, `b2World::Step` `0.93`, `trigger_pairs` `0.56`), `anim: animators` (`1.53`), and the game's `PostProcessLayer.LateUpdate` (`0.91`) and `FrameCallbackHub/Runner.LateUpdate` (`1.45` tot). `render: scene_particles` (bench #3's #1, `1.65 ms/f`) is out of the top 10 after `#114`'s cuts.
- **`EyesTreeLevel` (52.83 fps, `17.4 ms` p50, CPU-bound):** `physics2d: b2World::Step` is now the top zone (**`3.21 ms/f`**, `0.7` calls per slow frame: the Box2D step itself, on the frames that run a fixed step), ahead of `scene_sprites` (`2.92`) and `cull_and_sort` (`2.26`). `io: read` (`0.84 ms/f`, lazy reads mid-fight) is back in the top 10.
- **`NestlingLevel` (56.85 fps, `16.5 ms` p50, p90 `21.1 ms`):** CPU rendering (`scene_sprites` `2.44`, `cull_and_sort` `2.30`, canvases `2.78 ms/f`) and `anim: animators` (`2.10 ms/f`).

### Batched bench #3: all 13 scenes (`radical` `0a0cfb6` + `rubinite-radical` `8dcad78`, 2026-12-09)

Covers the merged batch since bench #2 (PR #108): `radical` `#390`–`#397`, `#400`–`#405` (static sprite batch caching & 20B verts, `dn2cpp` metadata indexing, trail/line strip batching, DontDestroyOnLoad prewarm, incremental `trigger_pairs`, `Animator` hot/cold slots & bind cache/same-pose fast path, solid-contact/far-origin physics fixes, tilemap secondary-texture batching, GXM direct uniform packing & state fast paths, `cull_and_sort` optimization, F16 subnormal rounding, particle bounds invalidation) and `rubinite-radical` `#106` (`VitaArenaScriptCuts`), `#107` (`aim-ui` Focus corridor on `UICamera`), `#109` (`LightMask` throttle during smooth panning), `#110` (analytic in-camera PostProcess vignette quad). Full commits: `radical` `0a0cfb61f59ea30ef00b06e9ae71ab20284fd643`, `rubinite-radical` `8dcad78cdd9dc8ee8c7f29be4e9335348250af3e`.

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`, `0` runtime shader compiles across all 29 runs, `libshacccg.suprx` never loaded, LiveArea injected), port#94 slim texture substitution pack (`2c857bd6`, ~545 MiB; `TutorialLevel` on PR #86 packed `.rvid` stills; pre-run build/shader/data integrity checks passed before every run), **shipped Vita defaults** (`VitaQuality` `Low` + `960x544` RT caps, `VitaSwitchCuts` `lightmask_every=2`, `VitaScriptCuts` all ON, `VitaRenderCuts` `ShareGrass=static`, `VitaLowCuts` `glow,ambient,light-nestling,aim-ui`, `VitaHotScriptCuts` ON, `VitaBossScriptCuts` ON, `VitaArenaScriptCuts` ON, `PostFx` analytic vignette quad, `RUB_PERF` `fixed_step=auto(max=0.0333)` `unitask_idle=skip` `elide_locks=1`, `RADICAL_VITA_GXM_PREWARM_LPDDR_MIB=16`), `RADICAL_FIXED_DT=50`, **no** `RADICAL_LOG_SYNC`, **no** profiling for scoreboard runs, saves sandboxed via `RADICAL_TEST_CALLS`. Every scene was measured over **2 unprofiled runs** in separate processes (`26` unprofiled + `3` profiled = `29` runs total; `0` gameplay managed exceptions; `1` benign `ObjectPooler.Start` NRE at `f11` during `RubFightBench` warp), using the exact same protocol, scripts, and windows as bench #2 (PR #108).

#### All 13 scenes (ranked slowest → fastest by distance from 60 fps)

| Scene | Active window (2 runs) | Wall fps (r1 / r2) | Δ vs bench #2 (fps / p50 / p99) | `work_ms` p50 / p90 / p99 | `>16.7 ms` | `>33 ms` | Stalls `>50 ms` (r1 / r2, max) | Peak C / CDRAM / LPDDR (MiB) | Draws p50 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | `f501–1089` (`n=589`), `f501–1090` (`n=590`) | **39.19** (39.14 / 39.24) | **+5.86** / **-5.1** / **-2.5 ms** | **24.1** / 29.3 / 44.8 | 100.0% | 5.4% | 6 / 5 (130 ms) | 84.8 / 33.1 / 10.9 | 70 |
| `EyesTreeLevel` | `f233–982` (`n=750`), `f229–939` (`n=711`) | **48.60** (49.91 / 47.30) | **+3.05** / **-1.4** / +0.5 ms | **19.2** / 25.4 / 40.5 | 80.7% | 2.3% | 5 / 4 (125 ms) | 64.8 / 46.1 / 10.5 | 106 |
| `TutorialLevel` *(traversal)* | `f1600–2199` (`n=600` ×2) | **51.28** (51.28 / 51.27) | **+0.34** / 0.0 / -0.1 ms | **16.5** / 33.2 / 33.2 | 18.6% | 17.0% | 1 / 1 (64 ms) | 50.4 / 37.3 / 12.3 | 91 |
| `NestlingLevel` | `f308–1173` (`n=866`), `f307–1132` (`n=826`) | **56.29** (57.61 / 54.97) | **+2.75** / **-0.7** / **-1.6 ms** | **16.7** / 20.7 / 26.8 | 45.2% | 0.1% | 0 / 0 (39 ms) | 57.4 / 35.1 / 10.5 | 62 |
| `BeastLevel` | `f233–1111` (`n=879`), `f232–1108` (`n=877`) | **58.41** (58.47 / 58.36) | **+1.05** / -0.1 / **-7.4 ms** | **16.4** / 17.8 / 25.6 | 22.0% | 0.2% | 2 / 2 (72 ms) | 58.1 / 40.8 / 10.5 | 65 |
| `MasterLevel` | `f1355–2237` (`n=883`), `f1356–2234` (`n=879`) | **58.61** (58.72 / 58.51) | **+2.53** / -0.1 / **-4.2 ms** | **16.4** / 17.1 / 29.4 | 16.6% | 0.8% | 1 / 2 (64 ms) | 59.0 / **64.5** / **16.4** | 66 |
| `WitchLevel` | `f308–1191` (`n=884`), `f302–1178` (`n=877`) | **58.61** (58.83 / 58.40) | **+3.02** / -0.2 / **-8.3 ms** | **16.4** / 19.0 / 24.9 | 31.3% | 0.1% | 1 / 0 (60 ms) | 65.1 / 59.4 / 10.5 | 87 |
| `Map` | `f1600–2199` (`n=600` ×2) | **58.77** (58.87 / 58.68) | **+0.10** / 0.0 / 0.0 ms | **16.5** / 16.5 / 16.7 | 1.0% | 0.2% | 1 / 1 (363 ms) | 47.3 / 30.2 / 10.5 | 26 |
| `GuardianLevel` | `f221–1106` (`n=886`), `f223–1103` (`n=881`) | **58.79** (58.94 / 58.64) | **+3.81** / -0.1 / **-8.8 ms** | **16.4** / 19.3 / 24.4 | 32.0% | 0.1% | 0 / 0 (35 ms) | 66.9 / 43.4 / 10.8 | 67 |
| `GhostLevel` | `f1255–2140` (`n=886`), `f1257–2143` (`n=887`) | **58.97** (58.94 / 59.01) | **+1.86** / 0.0 / **-9.8 ms** | **16.4** / 18.3 / 23.7 | 31.3% | 0.2% | 2 / 2 (61 ms) | 70.4 / 55.1 / 10.5 | 57 |
| `QueenLevel` | `f919–1813` (`n=895`), `f920–1808` (`n=889`) | **59.34** (59.54 / 59.14) | **+1.13** / 0.0 / **-8.8 ms** | **16.4** / 17.2 / 24.4 | 17.9% | 0.3% | 0 / 1 (58 ms) | 54.4 / 54.0 / 10.5 | 47 |
| `NamelessChurch` | `f302–1201` (`n=900`), `f305–1205` (`n=901`) | **59.94** (59.93 / 59.94) | 0.00 / 0.0 / -0.1 ms | **16.4** / 16.5 / 17.0 | 5.3% | 0.0% | 0 / 0 (20 ms) | 61.3 / 34.2 / 10.5 | 89 |
| `TitleMenu` | `f750–1199` (`n=450` ×2) | **60.61** (60.61 / 60.61) | +0.06 / 0.0 / 0.0 ms *(60 Hz VSync)* | **16.5** / 16.5 / 16.6 | 0.7% | 0.0% | 0 / 0 (17 ms) | 48.3 / 33.7 / 10.3 | 44 |

*Notes:*
- **Zero regressions** (no scene regressed by `>1 fps` or `>2 ms` p99 vs bench #2): every scene improved or held steady at 60 Hz VSync. **Nine of 13 scenes now run at `>= 58.4 fps`** with positive `gpu_wait` p50 (`1.90–12.91 ms`), and **10 of 13 are `>= 56.3 fps`**. Tail latency (`work_ms` p99) dropped **`4.2–9.8 ms`** across `Beast`, `Master`, `Witch`, `Guardian`, `Ghost`, and `Queen`, bringing `>33 ms` frames down to `<= 0.8%` on all 10 fast scenes.
- **Memory & zero LPDDR spill:** `peak LPDDR tex spill` was **`0.0 MiB`** across all 29/29 runs, and steady-state `gc_stop_max_ms` was `0.00 ms` across all 26 active windows. Eliminating PostProcess vignette temp RTs (`#110`) and compacting sprite verts (`#390`) cut peak CDRAM by `~2.0–3.9 MiB` and LPDDR by `~1.7–2.0 MiB` (`12.5 → 10.5 MiB`) across most arenas; peak C heap rose modestly (`+0.6` to `+8.0 MiB`, max `84.8 MiB` in `PlagueRootLevel` of the `128 MiB` heap) from the new static-batch and animator caches.
- **Stalls:** `MasterLevel` max stall fell `255 → 64 ms` (`3/2 → 1/2`), `PlagueRootLevel` `217 → 130 ms` (`5/5 → 6/5`), `NestlingLevel` `80 → 39 ms` (`1/0 → 0/0`), `WitchLevel` `88 → 60 ms` (`2/2 → 1/0`), and `GuardianLevel` `40 → 35 ms` (`0/0`).

#### Top 8 self-time zones on the 3 slowest scenes (`RADICAL_PROFILE=1`, `SLOW_MS=22`, 1 run each, steady frames `≤100 ms`)

| Rank | `PlagueRootLevel` (`f501–947`, `n=185`, avg `32.8 ms`, `29.7 fps` prof) | `EyesTreeLevel` (`f200–831`, `n=118`, avg `25.9 ms`, `42.1 fps` prof) | `TutorialLevel` (`f1600–2199`, `n=109`, avg `33.5 ms`, `51.4 fps` prof) |
|---:|---|---|---|
| 1 | `render: scene_particles` — **1.65 ms/f** (`4.7` c/f) | `render: scene_sprites` — **3.00 ms/f** (`5.2` c/f) | `render: present` — **20.74 ms/f** *(GPU/VSync wait)* |
| 2 | `render: scene_sprites` — **1.55 ms/f** (`7.6` c/f) | `render: cull_and_sort` — **2.28 ms/f** (`2.5` c/f) | `render: overlay_canvases` — **1.24 ms/f** (`1.53` tot) |
| 3 | `player: Update dispatch` — **1.37 ms/f** (`9.14` tot) | `render: overlay_canvases` — **1.09 ms/f** | `render: scene_sprites` — **0.94 ms/f** (`4.4` c/f) |
| 4 | `render: overlay_canvases` — **1.35 ms/f** (`1.41` tot) | `anim: animators` — **0.91 ms/f** (`1.00` tot) | `render: cull_and_sort` — **0.73 ms/f** (`2.4` c/f) |
| 5 | `anim: animators` — **1.17 ms/f** (`1.24` tot) | `player: Update dispatch` — **0.89 ms/f** (`8.03` tot) | `render: scene_particles` — **0.66 ms/f** (`2.0` c/f) |
| 6 | `render: prepare_canvases` — **1.07 ms/f** (`1.82` tot) | `player: render` — **0.80 ms/f** (`8.81` tot) | `render: scene_tilemaps` — **0.63 ms/f** (`1.0` c/f) |
| 7 | `physics2d: fixed_update` — **0.99 ms/f** (`8.43` tot) | `script: InControlManager.Update` — **0.56 ms/f** (`0.65` tot) | `player: render` — **0.52 ms/f** (`26.49` tot) |
| 8 | `physics2d: sync (pose)` — **0.96 ms/f** (`0.96` tot) | `render: scene_particles` — **0.52 ms/f** (`1.7` c/f) | `particles: update` — **0.50 ms/f** (`1.0` c/f) |

#### Biggest remaining costs per slow scene (`<58 fps`)

- **`PlagueRootLevel` (39.19 fps, `24.1 ms` p50, CPU-bound, `gpu_wait` `0.03 ms`):** After `#394` dropped `physics2d: trigger_pairs` and `#403` dropped `cull_and_sort` out of the top 8 (and `#395`/`#400` cut `anim: animators` `1.94 → 1.17 ms/f`), the remaining `~7.4 ms` above 60 fps is spread evenly across CPU rendering (`scene_particles` `1.65`, `scene_sprites` `1.55`, `overlay_canvases` + `prepare_canvases` `2.42 ms/f` combined), managed script ticks (`Update dispatch` `9.14 ms/f` total, led by `FrameCallbackHub/Runner.LateUpdate` `1.28` tot, `PlagueRootBodyManager.Update` `0.69` tot, `PostProcessLayer.LateUpdate` `0.44` tot), `physics2d: fixed_update` + `sync (pose)` (`8.43` tot / `1.95` self), and `anim: animators` (`1.17 ms/f`).
- **`EyesTreeLevel` (48.60 fps, `19.2 ms` p50, CPU-bound, `gpu_wait` `0.03 ms`):** Only `2.5 ms` p50 above 60 fps (`io: read` vanished from top 8 after `#393`; `cull_and_sort` dropped `2.73 → 2.28 ms/f` and `animators` `1.33 → 0.91 ms/f`). Remaining costs are `render: scene_sprites` (`3.00 ms/f`), `render: cull_and_sort` (`2.28 ms/f`), managed scripts (`Update dispatch` `8.03 ms/f` total, led by `FocusItem.Update` `0.97` tot and `InControlManager.Update` `0.65` tot), `overlay_canvases` (`1.09 ms/f`), and `anim: animators` (`0.91 ms/f`).
- **`TutorialLevel` (51.28 fps, `16.5 ms` p50 / `33.2 ms` p90, GPU-bound on misses):** `#401` cut `render: scene_tilemaps` by **77%** (`2.79 → 0.63 ms/f`) and draws by **47%** (`172 → 91`), leaving `cpu_act` p50 at just **`8.96 ms`** even on the `17.0%` `>33 ms` frames while `gpu_wait` p50 on those slow frames is **`24.22 ms`** (`render: present` `20.74 ms/f` in profile). Reaching 60 fps in `TutorialLevel` now requires cutting SGX543 fragment/fillrate cost (e.g. water/full-screen passes) rather than CPU work.
- **`NestlingLevel` (56.29 fps, `16.7 ms` p50, `gpu_wait` `0.04 ms`):** Only `0.03 ms` p50 above 60 fps after `#106` (`VitaArenaScriptCuts`) and `#390`/`#402` (`62` draws/f, `0` stalls `>50 ms`); closing the last `~3.7 fps` is pure marginal CPU trim on active-phase bursts (`p90` `20.7 ms`).

### Batched bench #2: all 13 scenes (`radical` `9b0cc96` + `rubinite-radical` `8b43016`, 2026-12-09)

Covers the merged batch since bench #1's main 13-scene sweep (`radical` `#376`, `#378`, `#381`, `#383`–`#389` on top of `#366`/`#369`/`#372`/`#377`/`#379`/`#382`; `rubinite-radical` `#103` `VitaBossScriptCuts` + `#105` event-driven `VitaLowCuts` runner). Full commits: `radical` `9b0cc9613ee6a2eb8e67237ed6e57d724f322e97`, `rubinite-radical` `8b430166ddeb9414b9e9e3d41bd269161b87721d`.

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`, `0` runtime shader compiles across all 29 runs, `libshacccg.suprx` never loaded, LiveArea injected), port#94 slim texture substitution pack (`2c857bd6`, ~545 MiB; `TutorialLevel` on PR #86 packed `.rvid` stills; pre-run build/shader/data integrity checks passed before every run), **shipped Vita defaults** (`VitaQuality` `Low` + `960x544` RT caps, `VitaSwitchCuts` `lightmask_every=2`, `VitaScriptCuts` all ON, `VitaRenderCuts` `ShareGrass=static`, `VitaLowCuts` `glow,ambient,light-nestling`, `VitaHotScriptCuts` ON, `VitaBossScriptCuts` ON, `RUB_PERF` `fixed_step=auto(max=0.0333)` `unitask_idle=skip` `elide_locks=1`, `RADICAL_VITA_GXM_PREWARM_LPDDR_MIB=16`), `RADICAL_FIXED_DT=50`, **no** `RADICAL_LOG_SYNC`, **no** profiling for scoreboard runs, saves sandboxed via `RADICAL_TEST_CALLS`. Every scene was measured over **2 unprofiled runs** in separate processes (`26` unprofiled + `3` profiled = `29` runs total; `0` gameplay managed exceptions; `1` benign `ObjectPooler.Start` NRE at `f11` during `RubFightBench` warp), using the exact same protocol, scripts, and windows as bench #1 (PR #104).

#### All 13 scenes (ranked slowest → fastest by distance from 60 fps)

| Scene | Active window (2 runs) | Wall fps (r1 / r2) | Δ vs bench #1 (fps / p50)\* | `work_ms` p50 / p90 / p99 | `>16.7 ms` | `>33 ms` | Stalls `>50 ms` (r1 / r2, max) | Peak C / CDRAM / LPDDR (MiB) | Draws p50 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | `f501–1000` (`n=500`), `f501–1003` (`n=503`) | **33.33** (33.22 / 33.43) | **+4.54** / **-4.3 ms** | **29.2** / 33.4 / 47.3 | 100.0% | 11.6% | 5 / 5 (217 ms) | 76.8 / 37.0 / 12.6 | 80 |
| `EyesTreeLevel` | `f220–901` (`n=682`), `f215–901` (`n=687`) | **45.55** (45.40 / 45.71) | **+15.51** / **-10.5 ms** *(+0.93 / 0.0 vs f/u)* | **20.6** / 26.1 / 40.0 | 95.1% | 2.4% | 7 / 4 (93 ms) | 61.8 / 48.1 / 12.5 | 118 |
| `TutorialLevel` *(traversal)* | `f1600–2199` (`n=600` ×2) | **50.94** (50.93 / 50.94) | **+0.69** / 0.0 ms | **16.5** / 33.2 / 33.3 | 19.6% | 17.4% | 1 / 1 (66 ms) | 49.6 / 37.0 / 12.3 | 172 |
| `NestlingLevel` | `f300–1104` (`n=805`), `f274–1077` (`n=804`) | **53.54** (53.59 / 53.49) | **+1.27** / **-0.3 ms** | **17.4** / 22.7 / 28.4 | 62.0% | 0.3% | 1 / 0 (80 ms) | 55.7 / 37.1 / 12.5 | 78 |
| `GuardianLevel` | `f213–1035` (`n=823`), `f207–1036` (`n=830`) | **54.98** (54.78 / 55.19) | **+8.38** / **-3.3 ms** | **16.5** / 21.8 / 33.3 | 31.6% | 5.1% | 0 / 0 (40 ms) | 62.1 / 45.4 / 12.5 | 76 |
| `WitchLevel` | `f298–1138` (`n=841`), `f297–1126` (`n=830`) | **55.59** (55.94 / 55.24) | **+1.36** / **-0.2 ms** *(+1.09 / -0.1 vs f/u)* | **16.6** / 20.5 / 33.2 | 47.4% | 1.6% | 2 / 2 (88 ms) | 62.5 / 61.9 / 12.5 | 106 |
| `MasterLevel` | `f1345–2185` (`n=841`), `f1346–2190` (`n=845`) | **56.08** (55.94 / 56.21) | **+2.75** / 0.0 ms | **16.5** / 17.3 / 33.6 | 17.6% | 3.0% | 3 / 2 (255 ms) | 56.4 / **64.3** / **16.4** | 68 |
| `GhostLevel` | `f1249–2106` (`n=858` ×2) | **57.11** (57.12 / 57.11) | **+0.03** / 0.0 ms | **16.4** / 19.0 / 33.5 | 29.9% | 2.5% | 2 / 1 (60 ms) | 68.7 / 57.1 / 12.5 | 58 |
| `BeastLevel` | `f221–1081` (`n=861`), `f219–1081` (`n=863`) | **57.36** (57.29 / 57.43) | **+16.25** / **-5.9 ms** | **16.5** / 19.1 / 33.0 | 31.3% | 1.4% | 2 / 3 (76 ms) | 56.1 / 42.8 / 12.5 | 76 |
| `QueenLevel` | `f916–1789` (`n=874`), `f911–1786` (`n=876`) | **58.21** (58.14 / 58.28) | **+0.05** / 0.0 ms | **16.4** / 16.9 / 33.2 | 12.7% | 3.0% | 0 / 1 (57 ms) | 53.3 / 56.2 / 12.5 | 48 |
| `Map` | `f1600–2199` (`n=600` ×2) | **58.67** (58.61 / 58.73) | **+0.50** / 0.0 ms | **16.5** / 16.5 / 16.7 | 1.1% | 0.2% | 1 / 1 (364 ms) | 46.6 / 33.9 / 12.5 | 27 |
| `NamelessChurch` | `f301–1201` (`n=901`), `f302–1201` (`n=900`) | **59.94** (59.94 / 59.93) | **+1.13** / 0.0 ms | **16.4** / 16.6 / 17.1 | 5.8% | 0.0% | 0 / 0 (22 ms) | 59.8 / 36.1 / 12.5 | 95 |
| `TitleMenu` | `f750–1199` (`n=450` ×2) | **60.55** (60.54 / 60.55) | -0.04 / 0.0 ms *(60 Hz VSync)* | **16.5** / 16.5 / 16.6 | 0.5% | 0.0% | 0 / 0 (17 ms) | 47.7 / 33.7 / 10.3 | 44 |

*\* Notes:*
- **Δ vs bench #1:** compares against bench #1's full 13-scene sweep (`e96e7fd+d634a02`); for `EyesTreeLevel` and `WitchLevel`, `vs f/u` also shows the delta against bench #1's `#384`/`#103` follow-up (`c8b2724+466b2ba`).
- **Zero regressions:** every non-VSync-capped scene improved (`TitleMenu` `60.59 → 60.55 fps`, `-0.04 fps`, is pure 60 Hz VSync jitter with `gpu_wait` p50 `12.67 ms` and `work_ms` p50/p90/p99 `16.5 / 16.5 / 16.6 ms`). Ten of the 13 scenes now sit at `>= 53.5 fps` with `work_ms` p50 `<= 17.4 ms` (`9` at `16.4–16.6 ms`, VSync-paced).
- **CDRAM & zero LPDDR spill (`radical#389` + `#378` + `#376`):** `peak LPDDR tex spill` was **`0.0 MiB`** across all 29/29 runs. `MasterLevel` dropped from `80.0 / 28.7 MiB` CDRAM/LPDDR to **`64.3 / 16.4 MiB`** (`-15.7` / `-12.3 MiB`, `0.0 MiB` texture spill), `WitchLevel` from `75.0 → 61.9 MiB` CDRAM (`-13.1 MiB`), `TutorialLevel` from `57.1 → 37.0 MiB` (`-20.1 MiB`), `Map` from `53.3 → 33.9 MiB` (`-19.4 MiB`), and `GhostLevel` from `68.8 → 57.1 MiB` (`-11.7 MiB`). Steady-state `gc_stop_max_ms` was `0.00 ms` across all 26 active windows.
- **Stalls:** `GuardianLevel` (`5/4 → 0/0`, max `146 → 40 ms`), `NamelessChurch` (`1/1 → 0/0`, max `197 → 22 ms`), `NestlingLevel` (`1/1 → 1/0`, max `112 → 80 ms`), `TutorialLevel` (`4/4 → 1/1`, max `77 → 66 ms`), `Map` (`4/4 → 1/1`, remaining single `f1924` `346–364 ms` transition frame), `BeastLevel` (`7/7 → 2/3`, max `132 → 76 ms`), `EyesTreeLevel` (`6/6 → 7/4`, max `150 → 93 ms`), and `WitchLevel` (`3/2 → 2/2`, max `144 → 88 ms`) all improved; `PlagueRootLevel` (`5/5`, max `217 ms` vs `211 ms`) and `MasterLevel` (`3/2`, max `255 ms` vs `248 ms` at `f2023`/`f2027`) have fewer or equal stalls with `0 ms` GC stop and `0 ms` GXM block alloc.

#### Top 8 self-time zones on the 3 slowest scenes (`RADICAL_PROFILE=1`, `SLOW_MS=22`, 1 run each, steady frames `≤100 ms`)

| Rank | `PlagueRootLevel` (`f501–876`, `n=180`, avg `35.6 ms`, `24.9 fps` prof) | `EyesTreeLevel` (`f176–708`, `n=120`, avg `31.2 ms`, `35.4 fps` prof) | `TutorialLevel` (`f1600–2199`, `n=112`, avg `32.9 ms`, `50.7 fps` prof) |
|---:|---|---|---|
| 1 | `physics2d: trigger_pairs` — **2.11 ms/f** (`0.8` c/f) | `render: scene_sprites` — **3.17 ms/f** (`5.6` c/f) | `render: present` — **17.02 ms/f** *(VSync/GPU wait)* |
| 2 | `render: scene_sprites` — **1.95 ms/f** (`7.8` c/f) | `render: cull_and_sort` — **2.73 ms/f** (`3.8` c/f) | `render: scene_tilemaps` — **2.79 ms/f** (`1.0` c/f) |
| 3 | `anim: animators` — **1.94 ms/f** (`2.04` tot) | `io: read` — **1.57 ms/f** (`0.1` c/f) | `render: overlay_canvases` — **1.31 ms/f** |
| 4 | `render: scene_particles` — **1.48 ms/f** (`4.6` c/f) | `render: overlay_canvases` — **1.43 ms/f** (`1.65` tot) | `render: scene_sprites` — **1.12 ms/f** (`4.5` c/f) |
| 5 | `player: Update dispatch` — **1.41 ms/f** (`9.37` tot) | `anim: animators` — **1.33 ms/f** (`2.75` tot) | `render: cull_and_sort` — **0.80 ms/f** (`3.5` c/f) |
| 6 | `render: overlay_canvases` — **1.35 ms/f** (`1.49` tot) | `player: render` — **0.89 ms/f** (`10.22` tot) | `render: scene_particles` — **0.70 ms/f** (`2.0` c/f) |
| 7 | `render: cull_and_sort` — **1.31 ms/f** (`3.4` c/f) | `physics2d: b2World::Step` — **0.87 ms/f** (`0.5` c/f) | `player: render` — **0.56 ms/f** (`25.48` tot) |
| 8 | `render: prepare_canvases` — **1.07 ms/f** (`1.80` tot) | `player: Update dispatch` — **0.86 ms/f** (`8.34` tot) | `particles: update` — **0.52 ms/f** (`1.0` c/f) |

*(In `PlagueRootLevel`, `render: scene_sprites` dropped `5.50 → 1.95 ms/f` after `#384`, and `render: prepare_canvases` dropped `1.48 → 1.07 ms/f` after `#383`/`#386`. In `EyesTreeLevel`, `VitaLowCuts/LowCutsRunner.Update` — previously #7 at `0.83 ms/f` self / `1.94` tot — vanished after port `#105`. In `TutorialLevel`, the `17.4%` `>33 ms` frames are narrow 60 Hz VSync misses [`render: present` `17.02 ms/f`], leaving `~15.9 ms` of CPU work led by `render: scene_tilemaps` `2.79 ms/f` and `render: overlay_canvases` `1.31 ms/f`.)*

### Batched bench #1: all 13 scenes (`radical` `e96e7fd` + `rubinite-radical` `d634a02`) + `#384`/`#103` follow-up (`radical` `c8b2724` + `rubinite-radical` `466b2ba`, 2026-12-08)

Covers the merged batch after PR #101 (`radical` `#357`, `#359`, `#362`, `#366`–`#369`, `#371`–`#375`, `#377`, `#379`, `#380`, `#382`; `rubinite-radical` `#97`, `#102`), plus a follow-up pass on `radical` `c8b2724` (`#383` CanvasRenderer mesh reuse + `#384` `kMaxSpriteBatchVertices` cap fixing `#380`'s Vita LightMask regression) + `rubinite-radical` `466b2ba` (`#103` `VitaBossScriptCuts` for `EyesTreeLevel` & `WitchLevel`).

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`, `0` runtime shader compiles across all 33 runs, `libshacccg.suprx` never loaded, LiveArea injected), port#94 slim texture substitution pack (`2c857bd6`, ~545 MiB; `TutorialLevel` on PR #86 packed `.rvid` stills; verified on-device at boot via `radical#382`), **shipped Vita defaults** (`VitaQuality` `Low` + `960x544` RT caps, `VitaSwitchCuts` `lightmask_every=2`, `VitaScriptCuts` all ON, `VitaRenderCuts` `ShareGrass=static`, `VitaLowCuts` `glow,ambient,light-nestling`, `VitaHotScriptCuts` ON, `VitaBossScriptCuts` ON on `466b2ba`, `RUB_PERF` `fixed_step=auto(max=0.0333)` `unitask_idle=skip` `elide_locks=1`, `RADICAL_VITA_GXM_PREWARM_LPDDR_MIB=16`), `RADICAL_FIXED_DT=50`, **no** `RADICAL_LOG_SYNC`, **no** profiling for scoreboard runs, saves sandboxed via `RADICAL_TEST_CALLS`. Every scene was measured over **2 unprofiled runs** in separate processes (`0` gameplay managed exceptions; `1` benign `ObjectPooler.Start` NRE at `f11` during `RubFightBench` warp), with the exact same windows and protocol as PR #101.

#### All 13 scenes (ranked slowest → fastest on `e96e7fd` + `d634a02`, with `c8b2724` + `466b2ba` follow-up)

| Scene (build) | Active window (2 runs) | Wall fps (r1 / r2) | Δ vs `#101` (fps / p50) | `work_ms` p50 / p90 / p99 | `>16.7 ms` | `>33 ms` | Stalls `>50 ms` (r1 / r2, max) | Peak C / CDRAM / LPDDR (MiB) | Draws p50 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` (`e96e7fd+d634a02`) | `f501–935` (`n=435`), `f501–932` (`n=432`) | **28.79** (28.89 / 28.69) | **+3.48** / **-3.3 ms** | **33.5** / 38.1 / 70.1 | 100.0% | 56.2% | 5 / 9 (211 ms) | 78.3 / 39.0 / 12.6 | 68 |
| `EyesTreeLevel` (`e96e7fd+d634a02`) | `f186–639` (`n=454`), `f180–629` (`n=450`) | **30.04** (30.20 / 29.87) | **-3.88** / +5.2 ms *(reg. #380)* | **31.1** / 38.9 / 50.6 | 100.0% | 36.8% | 8 / 5 (170 ms) | 60.4 / 49.8 / 12.5 | 83 |
| ↳ `EyesTreeLevel` (`c8b2724+466b2ba`) | `f219–887` (`n=669`), `f206–877` (`n=672`) | **44.62** (44.52 / 44.71) | **+10.70** / **-5.3 ms** | **20.6** / 27.3 / 44.4 | 93.9% | 3.1% | 6 / 6 (150 ms) | 61.4 / 50.1 / 12.5 | 117 |
| `BeastLevel` (`e96e7fd+d634a02`) | `f165–783` (`n=619`), `f165–781` (`n=617`) | **41.11** (41.18 / 41.03) | **-2.96** / +2.1 ms *(reg. #380*)* | **22.4** / 28.6 / 54.2 | 99.8% | 3.1% | 7 / 7 (132 ms) | 56.1 / 44.7 / 12.5 | 70 |
| `GuardianLevel` (`e96e7fd+d634a02`) | `f177–878` (`n=702`), `f179–877` (`n=699`) | **46.60** (46.70 / 46.50) | **-1.26** / +1.9 ms *(reg. #380)* | **19.8** / 26.9 / 37.8 | 82.5% | 3.2% | 5 / 4 (146 ms) | 60.8 / 47.4 / 12.5 | 65 |
| `TutorialLevel` *(traversal)* | `f1600–2199` (`n=600` ×2) | **50.25** (50.26 / 50.25) | **+1.14** / **-0.9 ms** | **16.5** / 33.2 / 41.5 | 22.7% | 17.4% | 4 / 4 (77 ms) | 54.3 / 57.1 / 12.1 | 172 |
| `NestlingLevel` (`e96e7fd+d634a02`) | `f290–1076` (`n=787`), `f284–1067` (`n=784`) | **52.27** (52.39 / 52.16) | **+9.46** / **-3.9 ms** | **17.7** / 23.8 / 30.9 | 69.2% | 0.8% | 1 / 1 (112 ms) | 54.3 / 39.1 / 12.5 | 74 |
| `MasterLevel` (`e96e7fd+d634a02`) | `f1343–2139` (`n=797`), `f1343–2149` (`n=807`) | **53.33** (53.04 / 53.62) | **+0.40** / +0.1 ms | **16.5** / 21.9 / 46.1 | 25.4% | 4.8% | 5 / 8 (248 ms) | 57.7 / **80.0** / **28.7** | 68 |
| `WitchLevel` (`e96e7fd+d634a02`) | `f278–1104` (`n=827`), `f277–1079` (`n=803`) | **54.23** (55.03 / 53.43) | **+18.14** / **-8.3 ms** | **16.8** / 21.2 / 33.4 | 51.5% | 1.5% | 2 / 2 (146 ms) | 62.4 / **75.0** / 12.5 | 108 |
| ↳ `WitchLevel` (`c8b2724+466b2ba`) | `f282–1093` (`n=812`), `f282–1107` (`n=826`) | **54.50** (54.04 / 54.97) | **+18.41** / **-8.4 ms** | **16.7** / 21.3 / 33.2 | 48.5% | 2.0% | 3 / 2 (144 ms) | 63.6 / **75.1** / 12.5 | 102 |
| `GhostLevel` (`e96e7fd+d634a02`) | `f1250–2106` (`n=857`), `f1249–2107` (`n=859`) | **57.08** (57.01 / 57.14) | **+1.96** / 0.0 ms | **16.4** / 19.2 / 33.3 | 31.4% | 2.2% | 2 / 1 (64 ms) | 69.2 / 68.8 / 12.5 | 56 |
| `QueenLevel` (`e96e7fd+d634a02`) | `f910–1784` (`n=875`), `f910–1782` (`n=873`) | **58.16** (58.22 / 58.09) | **+2.25** / 0.0 ms | **16.4** / 16.9 / 33.2 | 13.4% | 3.0% | 0 / 1 (52 ms) | 52.5 / 58.2 / 12.5 | 47 |
| `Map` (`e96e7fd+d634a02`) | `f1600–2199` (`n=600` ×2) | **58.17** (58.28 / 58.07) | -0.42 / 0.0 ms | **16.5** / 16.5 / 24.6 | 2.2% | 0.7% | 4 / 4 (365 ms) | 51.5 / 53.3 / 12.5 | 27 |
| `NamelessChurch` (`e96e7fd+d634a02`) | `f283–1166` (`n=884`), `f284–1167` (`n=884`) | **58.81** (58.81 / 58.81) | **+8.63** / **-2.1 ms** | **16.4** / 16.6 / 23.0 | 7.1% | 0.2% | 1 / 1 (197 ms) | 60.0 / 38.1 / 12.5 | 94 |
| `TitleMenu` (`e96e7fd+d634a02`) | `f750–1199` (`n=450` ×2) | **60.59** (60.59 / 60.58) | 0.00 / 0.0 ms | **16.5** / 16.5 / 16.6 | 0.4% | 0.0% | 0 / 0 (17 ms) | 47.5 / 35.7 / 10.3 | 44 |

*\* Regressions & memory notes:*
- **LightMask batching regression (`radical#380`) fixed in `radical#384`:** On `e96e7fd`, `EyesTreeLevel` (-3.88 fps), `BeastLevel` (-2.96 fps), and `GuardianLevel` (-1.26 fps) regressed from CPU-transform batching of high-vertex `LightMaskCamera` sprites. On `c8b2724` + `466b2ba`, `EyesTreeLevel` jumped **+14.58 fps** (`30.04 → 44.62 fps`, `+10.70` vs `#101`), and even a **profiled** `BeastLevel` run on `c8b2724` hit **46.08 fps** (exceeding `e96e7fd`'s unprofiled `41.11 fps`).
- **Stalls vs CDRAM (`radical#369` scene prewarm):** Mid-fight `>50 ms` stalls dropped sharply everywhere (`PlagueRoot` max `556 → 211 ms`, `EyesTree` `440 → 150 ms`, `Witch` `427 → 144 ms`, `Ghost` `443 → 64 ms`, `Queen` `1,974 → 52 ms`, `Tutorial` `172 → 77 ms`; `0.00 ms` GC stop max in all active windows), while peak CDRAM rose across all scenes — reaching **`75.0 MiB`** in `WitchLevel` and **`80.0 MiB`** CDRAM + **`28.7 MiB`** LPDDR spill in `MasterLevel` (worth watching against the Vita's CDRAM ceiling).
- **`Map`:** `-0.42 fps` vs `#101` (`58.59 → 58.17 fps`) from a slightly higher `f1924` stall (`300 → 365 ms`); steady `p50`/`p90` remain `16.5 / 16.5 ms` (`gpu_wait` `11.7 ms`).

#### Top 8 self-time zones on the slowest bosses (`RADICAL_PROFILE=1`, 1 run each, steady frames `≤100 ms`)

| Rank | `PlagueRootLevel` (`e96e7fd+d634a02`, `f501–935`, `n=134`, avg `42.2 ms`) | `EyesTreeLevel` (`c8b2724+466b2ba`, `f184–705`, `n=92`, avg `32.9 ms`) | `BeastLevel` (`c8b2724+466b2ba`, `f167–859`, `n=115`, avg `30.2 ms`, `46.1 fps` prof) |
|---:|---|---|---|
| 1 | `render: scene_sprites` — **5.50 ms/f** (`7.7` c/f) | `render: scene_sprites` — **3.04 ms/f** (`5.7` c/f) | `render: scene_sprites` — **2.32 ms/f** (`5.5` c/f) |
| 2 | `physics2d: trigger_pairs` — **2.10 ms/f** | `render: cull_and_sort` — **2.70 ms/f** (`3.8` c/f) | `render: cull_and_sort` — **1.95 ms/f** (`4.2` c/f) |
| 3 | `anim: animators` — **2.03 ms/f** (`2.09` tot) | `render: overlay_canvases` — **1.39 ms/f** | `script: VitaLowCuts/LowCutsRunner.Update` — **1.82 ms/f** (`4.12` tot) |
| 4 | `render: scene_particles` — **1.50 ms/f** | `anim: animators` — **1.38 ms/f** (`2.30` tot) | `io: read` — **1.71 ms/f** (`0.1` c/f) |
| 5 | `render: prepare_canvases` — **1.48 ms/f** (`2.86` tot) | `io: read` — **1.04 ms/f** (`0.2` c/f) | `render: overlay_canvases` — **1.36 ms/f** |
| 6 | `render: overlay_canvases` — **1.47 ms/f** | `player: Update dispatch` — **0.87 ms/f** (`10.49` tot) | `anim: animators` — **1.24 ms/f** (`2.79` tot) |
| 7 | `render: cull_and_sort` — **1.40 ms/f** | `script: VitaLowCuts/LowCutsRunner.Update` — **0.83 ms/f** (`1.94` tot) | `physics2d: fixed_update` — **0.94 ms/f** (`5.43` tot) |
| 8 | `player: Update dispatch` — **1.37 ms/f** (`10.39` tot) | `render: scene_particles` — **0.83 ms/f** (`player: render` `0.81`, `trigger_pairs` `0.81`) | `Component::GetComponentFastPath` — **0.88 ms/f** (`350.6` c/f) |

*(New actionable hot spot exposed by per-script profiling: `RubCompat.VitaLowCuts/LowCutsRunner.Update` takes **1.82 ms/f** self / `4.12 ms/f` total in `BeastLevel` and **0.83 ms/f** self / `1.94 ms/f` total in `EyesTreeLevel`.)*

### PR #101 baseline: all 9 boss fights + 4 key scenes (`radical` `4d56fd8` + `rubinite-radical` `77ed3ac`, 2026-12-08)

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,116/1,116` precompiled GXPs in `app0:shader-cache.bin`, `0` runtime shader compiles across all runs, `libshacccg.suprx` never loaded, LiveArea injected), port#94 slim texture substitution pack (`2c857bd6`, ~545 MiB; `TutorialLevel` on PR #86 packed `.rvid` stills), **shipped Vita defaults** (`VitaQuality` `Low` + `960x544` RT caps, `VitaSwitchCuts` all ON with `lightmask_every=2`, `VitaScriptCuts` all ON, `VitaRenderCuts` `ShareGrass=static`, `VitaLowCuts` `glow,ambient,light-nestling`, `RUB_PERF` `fixed_step=auto(max=0.0333)` `unitask_idle=skip` `elide_locks=1`, `RADICAL_VITA_GXM_PREWARM_LPDDR_MIB=16`), `RADICAL_FIXED_DT=50`, **no** `RADICAL_LOG_SYNC`, **no** profiling, saves sandboxed via `RADICAL_TEST_CALLS`. Every scene was measured over **2 unprofiled runs** in separate processes (`26` runs total, `0` gameplay managed exceptions; `1` benign `ObjectPooler.Start` NRE at `f11` during `RubFightBench` warp). Wall fps is `RUB_PERF_SEG` real `Stopwatch` fps (15 s active segment after 3 s warmup) for the 9 bosses and `NamelessChurch`, and `1000 / mean(work_ms + host_ms)` for `TutorialLevel`, `Map`, and `TitleMenu`.

#### All 13 scenes (ranked slowest → fastest by distance from 60 fps)

| Scene | Active window (2 runs) | Wall fps (r1 / r2) | Δ fps vs `12-07` | `work_ms` p50 / p90 / p99 | `>16.7 ms` | `>33 ms` | Stalls `>50 ms` (r1 / r2, max) | Peak C / CDRAM / LPDDR (MiB) | Draws p50 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `PlagueRootLevel` | `f501–880` (`n=380`), `f501–883` (`n=383`) | **25.31** (25.22 / 25.40) | **+7.6** (+43%) | **36.8** / 42.5 / 73.8 | 100.0% | 79.7% | 17 / 13 (556 ms) | 77.1 / 23.4 / 12.6 | 85 |
| `EyesTreeLevel` | `f178–687` (`n=510`), `f177–687` (`n=511`) | **33.92** (33.88 / 33.95) | **+9.9** (+41%) | **25.9** / 34.6 / 67.4 | 100.0% | 14.7% | 7 / 8 (440 ms) | 62.5 / 27.5 / 12.5 | 166 |
| `WitchLevel` | `f248–788` (`n=541`), `f246–789` (`n=544`) | **36.09** (36.00 / 36.19) | **+2.8** (+8%) | **25.1** / 31.7 / 73.6 | 100.0% | 7.8% | 11 / 13 (427 ms) | 60.4 / 29.5 / 12.5 | 145 |
| `NestlingLevel` | `f243–884` (`n=642`), `f243–888` (`n=646`) | **42.81** (42.68 / 42.95) | **+18.1** (+73%) | **21.6** / 28.0 / 50.9 | 97.2% | 4.0% | 9 / 6 (107 ms) | 51.8 / 21.8 / 12.5 | 188 |
| `BeastLevel` | `f157–811` (`n=655`), `f162–831` (`n=670`) | **44.07** (43.56 / 44.58) | **+14.6** (+49%) | **20.3** / 27.4 / 57.5 | 93.8% | 4.3% | 9 / 8 (175 ms) | 57.6 / 29.3 / 12.5 | 106 |
| `GuardianLevel` | `f165–894` (`n=730`), `f161–821` (`n=661`) | **47.86** (48.57 / 47.14) | **+2.7** (+6%) | **17.9** / 28.9 / 50.7 | 61.3% | 6.2% | 9 / 7 (1,022 ms*) | 62.6 / 25.4 / 12.5 | 96 |
| `TutorialLevel` *(traversal)* | `f1600–2199` (`n=600` ×2) | **49.11** (49.08 / 49.15) | **+0.3** (+1%) | **17.4** / 28.8 / 46.2 | 70.7% | 3.4% | 5 / 5 (172 ms) | 50.4 / 29.9 / 11.2 | 185 |
| `NamelessChurch` | `f250–781` (`n=532`), `f246–1003` (`n=758`) | **50.18** (49.92 / 50.44) | *new* | **18.6** / 21.0 / 30.2 | 100.0% | 0.7% | 4 / 1 (2,618 ms*) | 60.9 / 23.7 / 12.5 | 158 |
| `MasterLevel` | `f1339–2149` (`n=811`), `f1338–2117` (`n=780`) | **52.93** (53.98 / 51.88) | -1.0 (-2%) | **16.4** / 21.0 / 46.0 | 25.6% | 2.5% | 6 / 10 (412 ms) | 59.5 / 45.5 / 16.4 | 72 |
| `GhostLevel` | `f1227–2055` (`n=829`), `f1221–2047` (`n=827`) | **55.12** (55.17 / 55.06) | **+0.8** (+2%) | **16.4** / 20.0 / 33.2 | 35.6% | 1.4% | 2 / 3 (443 ms) | 67.8 / 31.7 / 12.5 | 64 |
| `QueenLevel` | `f861–1723` (`n=863`), `f864–1507` (`n=644`) | **55.91** (57.41 / 54.42) | -1.1 (-2%) | **16.4** / 17.4 / 34.6 | 17.9% | 3.2% | 2 / 5 (1,974 ms*) | 54.8 / 31.8 / 12.5 | 66 |
| `Map` | `f1600–2199` (`n=600` ×2) | **58.59** (58.50 / 58.67) | *new* | **16.5** / 16.5 / 23.8 | 2.0% | 0.7% | 4 / 4 (300 ms) | 47.9 / 34.6 / 12.5 | 30 |
| `TitleMenu` | `f750–1199` (`n=450` ×2) | **60.59** (60.59 / 60.60) | +0.1 (VSync) | **16.5** / 16.5 / 16.6 | 0.3% | 0.0% | 0 / 0 (17 ms) | 40.8 / 17.7 / 10.3 | 59 |

*\* One-off `>1 s` console OS/storage pauses occurred in a single run each of `NamelessChurch` r1 (`f648` `2,618 ms`, `f659` `1,782 ms`; r2 max was `200 ms` with `1` stall), `QueenLevel` r2 (`f1494` `1,974 ms`, `f1491` `1,245 ms`; r1 max was `73 ms` with `2` stalls), and `GuardianLevel` r2 (`f164` `1,022 ms`; r1 max was `128 ms`), with `0` GC, audio, texture, or GXM-block time logged on those frames. `RubFightBench` excludes `realDt > 1.0 s` samples from `Stopwatch` fps. Steady-state GC stop-the-world max was `0.00 ms` across all 26 active windows (`peak GC heap` `39.3–47.8 MiB`). `BeastLevel` and `WitchLevel`'s `2.7–3.5 s` readable-texture freezes and `74.5 MiB` CDRAM exhaustion from `12-07` are completely gone after port#94 (`CDRAM` now `29.3 / 29.5 MiB`, `C heap` `57.6 / 60.4 MiB`).*

#### Top 8 self-time zones on the 3 slowest bosses (`RADICAL_PROFILE=1`, 1 run each, steady in-fight frames `≤100 ms`)

| Rank | `PlagueRootLevel` (`f501–880`, `n=169`, avg `47.9 ms`) | `EyesTreeLevel` (`f160–544`, `n=112`, avg `42.2 ms`) | `WitchLevel` (`f229–663`, `n=45`, avg `36.8 ms`) |
|---:|---|---|---|
| 1 | `player: Update and LateUpdate` — **11.56 ms/f** (`21.98` tot) | `player: Update and LateUpdate` — **8.37 ms/f** (`21.59` tot) | `player: Update and LateUpdate` — **7.66 ms/f** (`16.35` tot) |
| 2 | `render: scene_sprites` — **5.57 ms/f** (`7.8` c/f) | `render: scene_sprites` — **7.02 ms/f** (`5.3` c/f) | `render: scene_sprites` — **4.83 ms/f** (`6.2` c/f) |
| 3 | `physics2d: trigger_pairs` — **3.31 ms/f** | `io: read` — **5.02 ms/f** *(lazy sheet loads on 46/112 f)* | `render: overlay_canvases` — **2.29 ms/f** |
| 4 | `anim: animators` — **2.56 ms/f** (`3.45` tot) | `physics2d: trigger_pairs` — **2.46 ms/f** | `render: scene_shapes` — **2.13 ms/f** |
| 5 | `render: scene_particles` — **2.29 ms/f** | `render: cull_and_sort` — **2.45 ms/f** | `render: cull_and_sort` — **2.10 ms/f** |
| 6 | `render: cull_and_sort` — **2.15 ms/f** | `render: overlay_canvases` — **1.66 ms/f** | `io: read` — **1.96 ms/f** *(lazy sheet loads on 12/45 f)* |
| 7 | `render: overlay_canvases` — **1.95 ms/f** | `anim: animators` — **1.43 ms/f** (`6.73` tot) | `anim: animators` — **1.33 ms/f** (`3.49` tot) |
| 8 | `render: prepare_canvases` — **1.41 ms/f** (`2.46` tot) | `player: render` — **0.85 ms/f** (`physics2d: sync` `0.84`, `scene_particles` `0.82`) | `player: render` — **0.84 ms/f** (`prepare_canvases` `0.92` on pure-CPU f) |

*(Excluding frames with lazy `io: read >= 1 ms`, pure-CPU steady frames average `46.6 ms` on `PlagueRoot` [`n=154`, #8 `physics2d: b2World::Step` `1.28 ms/f`], `36.6 ms` on `EyesTree` [`n=66`: `Update/LateUpdate` `8.51`, `scene_sprites` `5.85`, `cull_and_sort` `2.53`, `trigger_pairs` `2.52`, `overlay_canvases` `1.55`, `animators` `1.39`, `scene_particles` `1.15`, `sync (pose)` `0.82`], and `32.9 ms` on `Witch` [`n=33`: `Update/LateUpdate` `7.56`, `scene_sprites` `3.82`, `scene_shapes` `2.13`, `cull_and_sort` `2.10`, `overlay_canvases` `2.09`, `animators` `1.31`, `prepare_canvases` `0.92`, `sync (pose)` `0.85`].)*

#### Biggest remaining costs per slow scene (`<52 fps`, all CPU-bound with `gpu_wait` p50 `0.03–0.04 ms`)

- **`PlagueRootLevel` (25.3 fps, `36.8 ms` p50):** Managed script ticks (`11.6 ms/f` self — `BezierPoint.Update` 25.4/f, per-segment `PlagueRootBody.{FixedUpdate,Update,LateUpdate}` 9.1–9.4/f each, `Shaker.Update` 9.1/f), `render: scene_sprites` (`5.6 ms/f`), `physics2d: trigger_pairs` (`3.3 ms/f`, plus `b2World::Step` `1.2` and `sync` `1.1`), `anim: animators` (`2.6 ms/f`), `render: scene_particles` (`2.3 ms/f`), `cull_and_sort` (`2.2 ms/f`), and static HUD canvas rebuilds (`overlay_canvases` + `prepare_canvases` `3.4 ms/f`).
- **`EyesTreeLevel` (33.9 fps, `25.9 ms` p50):** `player: Update and LateUpdate` (`8.4 ms/f` self — `BrokenExplosion.Update` 24.0/f, `SwitchAnimatorIdleSleep.LateUpdate` 13.2/f, `ParallaxObject.LateUpdate` 11.3/f, `BlendModeEffect.LateUpdate` 9.5/f, `EyeMoveController.Update` 9.4/f), `render: scene_sprites` (`5.9–7.0 ms/f` at 166 draws/f), lazy first-use sprite sheet `io: read` during attacks (`5.0 ms/f` across logged frames; spikes to `440 ms`), `cull_and_sort` (`2.5 ms/f`), `physics2d: trigger_pairs` (`2.5 ms/f`), and `overlay_canvases` (`1.6 ms/f`).
- **`WitchLevel` (36.1 fps, `25.1 ms` p50):** `player: Update and LateUpdate` (`7.7 ms/f` self — `BrokenExplosion.Update` 17.3/f, `Variable{String,Bool,Int}.Update` 16.8/f combined), `render: scene_sprites` (`3.8–4.8 ms/f` at 145 draws/f), `overlay_canvases` (`2.1–2.3 ms/f`), `render: scene_shapes` (`2.1 ms/f` — unique to Witch), `cull_and_sort` (`2.1 ms/f`), and lazy attack-sheet `io: read` (`2.0 ms/f`, spikes to `427 ms`).
- **`NestlingLevel` (42.8 fps, `21.6 ms` p50):** Down from `522 → 188` draws/f and `39.0 → 21.6 ms` after port#90, leaving `4.9 ms` to 60 fps — dominated by `ColliderTrigger.Update` (`70.1/f`, `Physics2D.OverlapCollider` every frame), `AroundPoint.Update` (`19.1/f`), `BezierPoint.Update` (`7.6/f`), remaining `scene_sprites` (`188` draws/f), and `overlay_canvases`.
- **`BeastLevel` (44.1 fps, `20.3 ms` p50):** Only `3.6 ms` above 60 fps after ShareGrass + port#94 (`230 → 106` draws/f, `74.5 → 29.3 MiB` CDRAM); remaining costs are `BrokenExplosion.Update` (`50.5/f`), `ParallaxObject.LateUpdate` (`19.0/f`), `Variable*.Update` (`16.8/f`), `scene_sprites`, and `overlay_canvases`.
- **`GuardianLevel` (47.9 fps, `17.9 ms` p50, `28.9 ms` p90):** Only `1.2 ms` p50 above 60 fps, with p90 spikes from sword-spawn bursts (`ParallaxObject.LateUpdate` 12.4/f, `BehaviourTreeComponent.{Update,FixedUpdate}` 13.2/f, `overlay_canvases`).
- **`TutorialLevel` (49.1 fps, `17.4 ms` p50, `28.8 ms` p90):** `0.7 ms` p50 above 60 fps (`185` draws/f: `scene_tilemaps`, `scene_canvases`, `FloatEffect.Update` 5.9/f, `RenderTextureResizeWithScreen.Update` 3.3/f).
- **`NamelessChurch` (50.2 fps, `18.6 ms` p50, `21.0 ms` p90):** Very flat frame times just `1.9 ms` above 60 fps (`158` draws/f, `Variable{Bool,Int,String}.Update` 30.3/f, `BlendModeEffect.LateUpdate` 6.8/f, `overlay_canvases`).

### Previous baseline: all 9 boss fights + 4 key scenes (`radical` `1817803` + `rubinite-radical` `f062c45`, 2026-12-07)

Build & runtime config: ARMv7 `dn2cpp` VPK (`--heap-mb 128 --trim-reflection --test-controls`, `1,105/1,105` precompiled GXPs, `0` runtime shader compiles, `libshacccg.suprx` never loaded), default Vita settings (`VitaQuality` `Low` quality + `960x544` RT caps, `VitaSwitchCuts` all ON with `lightmask_every=2`, `VitaScriptCuts` all ON, `RUB_PERF` `fixed_step=auto(max=0.0333)` `unitask_idle=skip` `elide_locks=1`), `RADICAL_FIXED_DT=50`, **no** `RADICAL_LOG_SYNC`, saves sandboxed via `RADICAL_TEST_CALLS`. Unprofiled runs measure wall fps (`RUB_PERF_SEG` real `Stopwatch` for boss runs; `1000 / mean(work_ms + host_ms)` for non-bench scenes); matching `RADICAL_PROFILE=1` runs were collected separately for breakdown.

#### Boss fights (sorted worst → best by `work_ms` p50)

| Boss scene | Fight verification (first fight frame, active window) | Wall fps | `work_ms` p50 / p90 / p99 | `gpu_wait` / `cpu_act` p50 | Draws p50 | Bound | Peak mem CDRAM / LPDDR / C / GC (MiB) | GC stop max (ms) | Hitches `>50 ms` (max) |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|
| `PlagueRootLevel` | Verified (`f501`, `f510–1000`, `n=491`): `PlagueRootBodyManager_3` active & slithering across arena | **17.7** | **54.1** / 70.8 / 86.3 | 0.04 / 54.1 | 94 | **CPU** (166 MHz A/B) | 28.7 / 12.6 / 77.0 / 48.0 | 5.19 (win 0.00) | 317 (203.5 ms) |
| `NestlingLevel` | Egg arena (`f152`, `f204–575`, `n=372`): `NestlingCore` active (`Appear`), 522 draws/f *(egg pushed into north lava ring `(0.53,6.86)` in a separate pure Vita-pad run `f1700–2199`, `n=500`: **20.1 fps**, `work_ms` **49.8** / 66.5 / 86.3 ms, 507 draws/f)* | **24.7** | **39.0** / 43.2 / 86.5 | 0.03 / 39.0 | **522** | **CPU** (166 MHz A/B) | 27.2 / 12.5 / 53.5 / 40.0 | 2.12 (win 2.12) | 11 (110.3 ms) |
| `EyesTreeLevel` | Verified (`f113`, `f163–524`, `n=362`): `EyesTree` `Attack2`/`NoisyAttack`, HP `400→390.4`, player `100→70`, 66 attacks | **24.0** | **37.6** / 48.4 / 110.8 | 0.03 / 37.6 | 212 | **CPU** (166 MHz A/B) | 30.1 / 12.5 / 51.8 / 40.0 | 2.14 (win 0.00) | 32 (229.0 ms) |
| `BeastLevel` | Verified (`f92`, `f134–451`, `n=318`): `BeastCore` `FindingPlayer`/`Attack1`, HP `200→195.2`, player `100→65`, 26 attacks | **29.5** | **30.5** / 39.6 / 106.6 | 0.03 / 30.4 | 230 | **CPU** | **74.5** (`0.0` free) / 12.5 / **100.6** / 40.0 | 2.11 (win 0.00) | 23 (**2,707.6 ms**) |
| `WitchLevel` | Verified (`f182`, `f230–632`, `n=403`): `WitchCore` `SubTreeNode`, HP `660→649.2`, player `100→50`, 49 attacks | **33.3** | **26.9** / 34.2 / 99.1 | 0.03 / 26.9 | 130 | **CPU** | 49.0 / 12.5 / 76.7 / 39.3 | 3.85 (win 0.00) | 19 (**2,953.5 ms**) |
| `GuardianLevel` | Verified (`f92`, `f144–823`, `n=680`): `Guardian` `SpawnSword`/`SwordBack`, HP `200→188`, 59 attacks | **45.2** | **19.0** / 27.9 / 83.7 | 0.03 / 18.9 | 108 | **CPU** | 25.8 / 12.5 / 58.4 / 40.0 | 2.53 (win 2.53) | 19 (120.3 ms) |
| `GhostLevel` | Verified (`f1097`, `f1201–2016`, `n=816`): `Ghost` `IntoPuppet` (Knight Puppet stage), moving & damaging player, 51 attacks | **54.3** | **17.7** / 20.9 / 24.3 | 0.03 / 17.7 | 69 | **CPU** (near 60) | 31.9 / 10.5 / 65.2 / 39.9 | 2.16 (win 0.00) | 3 (108.6 ms) |
| `MasterLevel` | Verified (`f1176`, `f1324–2133`, `n=810`): `MasterCore` Phase 1 `Struggle`/`Attack1`, grab `SpecialAnimation`, player `100→60`, 68 attacks | **53.9** | **16.5** / 21.8 / 46.9 | 0.03 / 16.1 | 84 | **CPU** (near 60) | 46.7 / 16.4 / 59.8 / 40.0 | 2.09 (win 0.00) | 6 (255.6 ms) |
| `QueenLevel` | Verified (`f742`, `f843–1699`, `n=857`): `KingCore` `WaitingForPuppetAttack`/`GrabAttack`, HP `420→406.8`, player `100→50`, 69 attacks | **57.0** | **16.4** / 18.1 / 51.3 | 0.87 / 14.4 | 67 | **VSync / light CPU** | 40.6 / 10.5 / 58.8 / 40.0 | 2.13 (win 0.00) | 11 (96.4 ms) |

#### Key non-boss scenes

| Scene | Window | Wall fps | `work_ms` p50 / p90 / p99 | `gpu_wait` / `cpu_act` p50 | Draws p50 | Bound | Peak mem CDRAM / LPDDR / C / GC (MiB) | GC stop max (ms) | Hitches `>50 ms` (max) |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|
| `SettingsMenu` | `f1000–1799` (`n=800`): `Game` 44.7 / `Audio` 42.0 / `Graphics` 44.1 fps | **43.1** | **16.5** / 33.2 / 33.2 *(mean 23.2)* | **6.14** / 11.1 | 80 | **GPU** (166 MHz A/B) | 28.1 / 10.3 / 45.6 / 39.4 | 2.14 (win 0.00) | 2 (211.4 ms, tab switches) |
| `TutorialLevel` | `f1600–2199` (`n=600`): live tutorial room | **48.8** | **18.8** / 25.9 / 33.2 | 0.03 / 18.6 | 185 | **CPU** | 34.0 / 11.2 / 49.1 / 39.5 | 2.15 (win 0.00) | 3 (206.7 ms) |
| `Intro` | `f1600–2199` (`n=600`): opening cutscene | **53.8** | **16.5** / 33.1 / 33.2 *(mean 18.5)* | 3.47 / 13.1 | 105 | **VSync / light GPU** | 30.3 / 10.5 / 44.4 / 39.4 | 2.15 (win 0.00) | 0 (33.2 ms) |
| `TitleMenu` | `f750–1199` (`n=450`): idle title screen | **60.5** | **16.5** / 16.5 / 16.6 | 10.70 / 5.8 | 57 | **60 Hz VSync** | 17.7 / 10.3 / 41.8 / 39.5 | 2.13 (win 0.00) | 0 (16.6 ms) |

#### GPU vs CPU bound check (`222 MHz` vs `166 MHz` GPU clock A/B, same VPK)

| Scene | `222 MHz` wall fps (mean / p50 ms) | `166 MHz` wall fps (mean / p50 ms) | Mean delta | `gpu_wait` p50 (222 → 166) | `cpu_act` p50 (222 → 166) | Verdict |
|---|---:|---:|---:|---:|---:|---|
| `PlagueRootLevel` | 17.7 fps (55.53 / 54.09) | 17.7 fps (55.83 / 54.96) | +0.5% | 0.04 → 0.04 ms | 54.05 → 54.93 ms | **CPU-bound** |
| `NestlingLevel` | 24.7 fps (40.16 / 39.02) | 24.6 fps (40.48 / 39.21) | +0.8% | 0.03 → 0.03 ms | 38.98 → 39.18 ms | **CPU-bound** |
| `EyesTreeLevel` | 24.0 fps (41.30 / 37.59) | 23.1 fps (42.84 / 39.19) | +3.7% | 0.03 → 0.03 ms | 37.55 → 39.14 ms | **CPU-bound** |
| `SettingsMenu` | **43.1 fps** (23.15 / 16.50) | **32.6 fps** (30.62 / 33.15) | **+32.3%** | **6.14 → 21.64 ms** | 11.05 → 11.18 ms | **GPU-bound** (222/166 = +33.7%) |

#### Key findings from `RADICAL_PROFILE=1` and steady-state diagnostics

- **All 9 boss fights are CPU-bound** (`gpu_wait_ms` p50 `0.03–0.04 ms` on the 8 slowest bosses; `0.87 ms` on `QueenLevel`). Only `SettingsMenu` is GPU-bound (the full `TitleMenu` scene — `LightMask`, HDR `TitleLogo`, `Amplify Color` LUT — keeps rendering behind the opaque full-screen parchment overlay, pushing SGX543 over 16.67 ms at 222 MHz).
- **GC is not a bottleneck:** steady-state allocation is only `0.4–1.9 KiB/frame`, `0–1` GC collections per fight window, and max stop-the-world pause is `2.09–5.19 ms` across all 13 runs (including scene loads).
- **Major mid-fight hitches (`> 50 ms`) are synchronous I/O and GXM block allocations, not GC:**
  - **2.7–3.5 s freezes** in `BeastLevel` (`f146` `3,087 ms`, `f235` `1,602 ms`, `f357` `1,617 ms`) and `WitchLevel` (`f283` `3,532 ms`): synchronous `io: read` inside `anim: animators` / `render: scene_sprites` lazily loading massive uncompressed readable boss sprite sheets kept out of the texture pack for `Combustion_Debuff` (also exhausting CDRAM in `BeastLevel` at `74.5 MiB` used, `0.0 MiB` free).
  - **50–150 ms spikes** across fights: first-play synchronous `Radical.Audio::CreateFsb5Clip` (`io: open` + `io: read` `30–85 ms` on the main thread) and GXM `gxm_block_ms` (`31–55 ms`).
  - **UI tab-switch spikes** in `SettingsMenu`: `243 ms` (`f1240`: `render: overlay_canvases` `121 ms` + `prepare_canvases` `22 ms` + `SetActive` `19 ms`) and `162 ms` (`f1460`: `SetActive` `69 ms`).
- **Idle-thread CPU (`CPU by thread`):** `radical_log` (`0.3–0.8%`), `radical_console` (`0.1–0.5%`), `radical_resume` (`0.04–0.05%`), and `radical_frames` (`0.0–0.1%`) are quiet. The SCE bootstrap thread `RUBI00001` (`pthread_join` in `hosts/vita/game_main.cpp`) accounts for `7.1–8.3%` of one core and an idle prio-191 `pthread` accounts for `1.5%`.
- **Top remaining steady-state CPU costs:**
  - *Engine (generic `radical`):* `player: Update and LateUpdate` self (`6–15 ms/f`), `render: scene_sprites` (`18.0 ms/f` in `NestlingLevel` at **522 draws/f**; `5.9–8.4 ms/f` in `PlagueRoot`/`EyesTree`/`Beast`/`Witch`), `player: FixedUpdate` (`14.1 ms/f` in `PlagueRoot`, `6.3–6.4 ms/f` in `EyesTree`/`Beast`), `anim: animators` (`10.1 ms/f` in `PlagueRoot`, `4.3 ms/f` in `Nestling`), `render: cull_and_sort` (`4.9 ms/f` in `Nestling`, `2.0–3.2 ms/f` in `PlagueRoot`/`EyesTree`/`Beast`/`Witch`), `render: overlay_canvases` (`2.0–4.6 ms/f` every frame across all fights — rebuilds HUD canvas vertex batches even when static), `render: scene_particles` (`2.5–3.5 ms/f` in `PlagueRoot`/`EyesTree`/`Witch`), `render: scene_shapes` (`2.1 ms/f` in `Witch`), `render: scene_tilemaps` (`5.2 ms/f` in `TutorialLevel`), `render: scene_canvases` (`4.1–6.4 ms/f` in `TutorialLevel`/`Intro`), `GameObject::SetActive` / `FindObjectsByType` / `Internal_CloneSingle`.
  - *Game code (port rewrite candidates):* `_2dxFX_GrassFX.Update` (`178/f` in `EyesTree`, `156/f` in `Beast` → `711–797` `Material::SetFloatImpl` + `180` `Renderer::GetSharedMaterial` calls/frame), `ColliderTrigger.Update` (`68.7/f` in `Nestling` → `Physics2D.OverlapCollider` every frame), `BezierPoint.Update` (`28/f` run-wide / ~`60/f` in `PlagueRoot` fight) + per-segment `PlagueRootBody.{Update,FixedUpdate,LateUpdate}` + `Shaker.Update`, `BrokenExplosion.Update` (`50/f` in `Beast`, `27/f` in `EyesTree`, `20/f` in `Witch` → `SpriteRenderer.get_color` + `AnimationCurve.Evaluate`), `BlendModes.BlendModeEffect.LateUpdate` (`12–45/f`), `AroundPoint.Update` (`18.5/f` in `Nestling`), `ParallaxObject.LateUpdate` (`8–18/f` calling `Camera.main`), `RenderTextureResizeWithScreen.Update` + `VariableString/Int/Bool.Update` (`~20–25/f` everywhere), `FloatEffect.Update` (`TutorialLevel`), `ChangeAllInOneValue.Update` (`Intro`), and `SettingsMenu` pausing/hiding the background `TitleMenu` camera while the opaque settings sheet is open.

### `perf/vita-quality-menu-and-rt-sizes` A-B-B-A (`High` vs `Low` and emulated pre-PR `1920x1088`)

*(Historical pre-scoreboard A-B-B-A from PR #79, with `RADICAL_LOG_SYNC=1`.)*

1. **Updated post-merge console A-B-B-A** (on top of merged `#69`, `#80`, `#81`, `#82`, and `radical#331`, `RADICAL_GAME_QUALITY_BENCH=1`, `RADICAL_GAME_QUALITY_AB=quality:10`, 0 errors, 0 shader misses):
   - **`TutorialLevel` (`High` `960x544` vs `Low` `240x136` masks, A-B-B-A):**
     - `A (High)`: `706` frames in `19.99 s` (`28.31 ms` wall, `35.3 fps`), `work_ms` p50 `23.42 ms` / avg `26.06 ms`, steady CDRAM `27.42 MiB`.
     - `B (Low)`: `714` frames in `20.02 s` (`28.04 ms` wall, `35.7 fps`, `-1.0%`), `work_ms` p50 `23.45 ms` / avg **`24.71 ms` (`-1.35 ms`, `-5.2%`)**, steady CDRAM **`23.24 MiB` (`-4.18 MiB`)**.
   - **`BeastLevel` (`High` `960x544` vs `Low` `240x136` masks, live arena segs 1–3 after intro texture streaming):**
     - `B (Low)` (segs 1–2): `work_ms` p50 `31.14–31.75 ms`, p95 **`33.60–38.84 ms`**, wall `33.20–38.56 ms` (`25.9–30.1 fps`), CDRAM **`58.0–59.2 MiB`**.
     - `A (High)` (seg 3): switching masks back to `960x544` pushes CDRAM to **`68.2 MiB` (peak `81.4 MiB`, `0.0 MiB` free CDRAM)**, spilling GXM to LPDDR and spiking `work_ms` p95 to **`94.99 ms`** and wall to **`64.26 ms` (`15.6 fps`)**.
2. **Pre-merge baseline console A-B-B-A** (`TutorialLevel`, before `#69`/`#80`/`#81`/`#82` and `radical#331`):
   - **`High` (`960x544`) vs `Low` (`240x136`) alone:** `work_ms` p50 **`42.80 ms` → `41.39 ms` (`-1.41 ms`, `-3.3%`)**, CDRAM **`25.0 → 21.3 MiB`** (`-3.7 MiB`), LPDDR **`14.7 → 11.0 MiB`** (`-3.7 MiB`).
   - **Emulated pre-PR (`High`, `1920x1088` RTs before `radical#331`) vs Post-PR (`Low`, `240x136` RTs):** `work_ms` p50 **`49.74 ms` → `41.62 ms`** (`-8.12 ms`, `-16.3%`; wall `16.8–19.5 fps` → `23.7–24.0 fps`), peak CDRAM **`44.9 → 21.4 MiB`** (`-23.5 MiB`), peak LPDDR **`34.6 → 11.2 MiB`** (`-23.4 MiB`).
