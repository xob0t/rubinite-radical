# Rubinite on the PS Vita (Radical)

The full game (`RUBI00001`, dn2cpp ARMv7) boots to TitleMenu on Vita3K and draws it: the sanctuary background with
AmplifyColor's darkness, the logo, the three menu buttons, the version text and the Discord icon (2026-12-04, run
`work/vita/emu/20261204-040741-i44`, `shot-999-backbuffer.png`; `RESULT exit 0`, 1000 frames). It hasn't run on a
console yet.

Where the console's memory goes (the eboot, the C and GC heaps, GXM), the budget per scene and the cuts ranked:
[vita-memory-budget.md](vita-memory-budget.md).

## Repeat it

```
# the user's data, the FMOD events table (made from the install's banks) and the 6000.3.23f1 schema to the Vita host
# (build identity check first)
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --schemas <radical main checkout>/work/typetrees
# the pipeline: recover .. vpk (the wrapper adds --vita-heap-mb 128 and generates LiveArea art for armv7)
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection
# standalone LiveArea generation or injection into an already-built VPK:
RADICAL_ROOT=<radical> python -I tools/rubinite_livearea.py [--pack-vpk work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk]
# run on Vita3K (instance 44 by default), holding the Data and typetrees versions stage.request names
RADICAL_ROOT=<radical> python -I scripts/vita/run.py --frames 1000 --seconds 420 \
    --env RADICAL_RENDER_SHOT=700,850,999 --env RADICAL_FIXED_DT=1 --clear-saves
```

`run.py` runs Radical's `tools/recovered/vita_emu.sh` on `work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk`
(`--vpk` for another) into `work/vita/emu`; every other option goes to `vita_emu.sh`.

GameStartup (build index 0) plays its intro for about 640 frames under `RADICAL_FIXED_DT=1`, then its LevelLoader
loads TitleMenu; frames 700 on show the title.

## The data

`scripts/vita/stage_data.py` (adapted from t2d-radical's, MIT) puts `Rubinite_Data` without `Managed` and `Plugins`
at `ux0:radical-data/rubinite/Data`, slim with the texture pack ("Textures", below: 747.0 MiB; `--full` sends the
game's 3.9 GB as it is), the FMOD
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
  `export_fmod_events`, into `work/fmod/events.json`), so staging needn't wait for a build. Without banks it stops
  rather than stage data the FMOD shim would play nothing from. `--fmod-events <file>` sends a given table.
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

`tools/textures/build_pack.py` makes a texture substitution pack (Radical's `docs/texture-subst.md`) of the game's
Texture2Ds, 1770 of them, in about 60 s (3 to 8 minutes with `--jobs 2`):

```
RADICAL_ROOT=<radical> python -I tools/textures/build_pack.py      # into work/textures/pack
```

What each becomes is `tools/textures/rules.py`, adapted from rubinite-vita's measured rules (MIT, its commit `ab4b882`):
at most 2048 on the longer side for point-filtered pixel-art sprites, cutscenes and UI (`VITA_MAX_POINT_TEXTURE`), at
most 1024 for bilinear textures (`VITA_MAX_TEXTURE`), 1024 for the finishing moves and the water splash; Alpha8 font
atlases at most 2048, SILVER at 1024 and NotJamOldStyle11 and Butler_Black at 512 (48 texels to an em); `smooth_factor`'s
round trip for fades, glows and gradients (2, 4 or 8 times smaller than the measured image, RGBA8 at 4 and 8); DXT1,
DXT1 with one-bit alpha (rubinite-vita's `binary_alpha`) or DXT5 by the game's own alpha, at powers of two with the
asset's mips. This port's own: colour-grading LUTs (1024x32, AmplifyColor's) exactly as they are (DXT1 on `amp_light_red`
shifted every colour of the title), and RGBA8 for anything under 4 texels on a side (`White1px`, the 4x1 palettes; D3D11
makes block textures only of whole blocks). `Cubic_11_1 Atlas` (8192², 64 MiB, which no Vita texture can hold) is A8 at
2048, 4 MiB.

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
  such a sheet as a serialized shape texture.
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

The result: **117 textures, 240.2 MiB, stay full.** The readable flags are deliberate. They are the burnable bosses'
and Ruby's sprite sheets (Beast_Attack4 48.8 MiB, Beast_Opening 32.7, Beast_Execution 25.0, Alcina_Attack3 16.4,
...), which Combustion_Debuff gives to the fire's particle shape. **39 are approved, 5.4 MiB**: smoke, AllIn1 colour
ramps, the light fade circle, and a few one-off sprites. The builder cuts an
approved texture's inline texels out of a copy of its serialized file (`tools/textures/strip_inline.py`: its image
data becomes 0 bytes, objects after it move down, and the copy is read back and checked object by object against the
game's file). Radical takes such an asset as the pack's only in data bound to the pack.

### What the stager stages

The pack: 78.6 MiB stored (LZ4), 454.1 MiB of texels (DXT1A 193.2, DXT5 171.5, DXT1 72.5, A8 12.3, RGBA8 4.6).
The stager leaves out what it stands in for and writes `radical-textures.required` (the manifest's SHA-256), so
Radical runs that data only with that very pack:

| | MiB |
|---|---|
| the game's data (and the events table) | 3960.8 |
| 45 `.resS` files only listed textures read (Radical never opens them) | -3072.5 |
| 2 `.resource` files only VideoClips read (Radical plays no video) | -127.9 |
| the video at the end of `resources.resource`, after its two AudioClips (`staging.json` "trimmed") | -58.9 |
| the approved readable textures' inline texels, cut from 4 serialized files ("stripped") | -5.4 |
| the FMOD banks no clip of the events table names (`Queen&King.bank`, `Master.strings.bank`) | -2.4 |
| the pack and its marker | +78.9 |
| **staged** | **772.7** (747.0 at 1024 cap) |

The builder writes the cut copies (`stripped/`, `trimmed/`) beside the pack, and the stager sends them in place of the
game's files after checking both against the SHA-256s the builder recorded. The video cut works because Radical reads
a stream range only when something loads it, and it plays no video. Leaving out the two banks works because the port's
FMOD shim opens a bank file only to read a clip's subsound (`Radical.Audio.CreateFsb5Clip`), and it answers
`loadBankFile` by name from the events table.

Before it stages, it checks every file right in `Rubinite_Data` against the size and SHA-256 the builder recorded
(`staging.json` "files"): what to leave out was worked out from those files, so a changed, missing or new file stops
it. Names compare without letter case, as Radical opens them.

### What's left (747.0 MiB)

| kind | MiB | how it could shrink | saving |
|---|---|---|---|
| readable sprite sheets the fire's particle shape reads, and textures the audit can't trace | 240.2 | Option one: a small CPU copy of each sheet for the particle shape (an eighth of the size is plenty to place particles), once Radical has a ParticleSystem with shape textures. Option two: a port patch so Combustion_Debuff and ShapeTextureFollowSprite pass no texture, which changes the fire's emission shape. Radical draws no particles today, so neither changes a frame yet. | about 210 (the sheets go into the pack at 1024: about 25 MiB) |
| FMOD banks (FSB5 Vorbis, 48 kHz, 125 kbit/s on average) | 208.9 | drop the subsounds no clip plays (WitchCore 19.7, Memory 14.5, Ghost 2.1, ...), rewriting the FSB5 and the events table's indices. First check that no programmer instrument or audio table plays them | about 51 |
| | | re-encode as lower-rate Vorbis (about 64 kbit/s, 32 kHz for SFX). This needs Radical's FSB5 reader to take setup headers other than FMOD's four, plus listening checks | about 100 more |
| scene objects (level23 16.6, level35 11.5, level45 10.4, ...) | 116.5 | prune inactive objects nothing enables, as rubinite-vita's `scene_rules.py` did (199k objects). That rewrites scenes, so every reference has to be checked | 30-60 (a guess) |
| the texture pack | 53.2 | lower caps for big backgrounds, or more DXT1A | 10-20 |
| `sharedassets43.assets.resS`: two listed 9.5 MiB textures and a 0.5 MiB Cubemap after them | 24.7 | patch the Cubemap's stream offset in a copy of `sharedassets43.assets` and stage a 0.5 MiB stream file | 24.2 |
| MonoBehaviours, other serialized data, sprites, animation | 80.7 | little to gain without rewriting scenes | small |
| TMP atlases kept by the audit (SILVER x2, ARIAL) | 9.0 | parse `m_AtlasPopulationMode` and approve the static ones | up to 9 |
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

## Shaders

Radical's built-in Cg covers `Sprites/Default`, `UI/Default` and the TMP SDF shaders. `recovered/cg/cg-programs.txt`
has the rest of what TitleMenu draws, each written from the game's DXBC (its disassembly and reflection names); a PC
run lists them as `drawn with no Cg program` (Radical logs that on PC as on the Vita):

| Shader | Program |
|---|---|
| `Sprites/SpriteHDR` | Sprites/Default's behaviour (the DXBC is the same) |
| `Shader Graphs/ColorGradient` | the gradient along `_Direction`, `_Tilling`/1000, `_Offset`, `_PixelStep` steps (the light shafts) |
| `Shader Graphs/SecondMaskEmission` | `_Color` (linear to sRGB) times `_EmissionTex`, plus `_ThirdColor` times `_ThirdEmissionTex` when `_SecondTex` is on |
| `AllIn1SpriteShader` `DISTORT_ON` (`ATLAS_ON`) | the distortion texture scrolled by `_Time`, offsetting the sprite's UV, plus `GREYSCALE_ON`, `HITEFFECT_ON`, `OUTBASE_ON`/`ONLYOUTLINE_ON`, `FADE_ON` (with `ATLAS_ON` and distorted UV), and `GLOW_ON` |
| `BlendModes/SpriteDefault/Grab` pass 1 `BMDarken` | black at the sprite's alpha: Radical has no GrabPass, so on PC the DXBC reads `_GrabTexture` as 0 too |
| `Hidden/Amplify Color/Mask` passes 0, 2, 18, 20 | the 1024x32 LUT, blended by 1 - `_MaskTex` (LightingMap), Standard (trilinear blue slice) and Mobile, with `_Exposure` on HDR passes 2/20 |
| `Hidden/Amplify Color/Base`, `Blend`, `MaskBlend`, `BlendCache`, `ProcessOnly` passes 0, 2, 18, 20 | unmasked LUT (`Base`), LUT blend (`BlendCache` + `Blend` / `MaskBlend`, used by FocusAiming), and exposure/copy (`ProcessOnly`), Standard and Mobile |
| `Shader Graphs/WaterShader` pass 0 | SGX543-friendly procedural caustics (periodic pure-ALU value noise with per-vertex fader noise and wrapped `_Time.y`) + `_Specular*` sparkle layer + 4-tap `_MainTex.r` × `_FoamTexture` shoreline foam over `_MainColour` and `_MainTex` tile mask |
| `Shader Graphs/Fire` pass 0 | procedural pixel-art campfire flame (3-octave periodic pure-ALU value noise with screen-position phase, ellipse+circle SDF with analytic `fwidth` AA, 3-band brightness, linear-to-sRGB `_Color`) |
| `2DxFX_Extra_Shaders/ColorOnly` pass 0 | lerps sampled RGB toward `_FillColor_Color_1.rgb` by `_FillColor_Color_1.a`, scales alpha by `_SpriteFade`, and multiplies by vertex colour (character silhouettes for `LightMaskCamera` / `MaskCamera`) |
| `Alpha Masked/Sprites Alpha Masked - World Coords`, `Unlit Alpha Masked - World Coords` pass 0 | world-space (or object-space under `_SCREEN_SPACE_UI`) `_AlphaTex` mask multiply for `ToJ.Mask` FocusAiming cone |
| `Particles/Standard Unlit` pass 1 | vertex-colored unlit particle shader with alpha clip / premultiply / soft-add modes |
| `Shader Graphs/SpriteBlur` pass 0 | 8-tap sprite blur scaled by `100 / _Size * _Float` and tinted by `_Color` |

Stand-ins for the long tail, which the log names per variant: AllIn1's other effects draw the base sprite (with
`GRADIENT_ON` / `GRADIENT2COL_ON` / `RADIALGRADIENT_ON`, `GREYSCALE_ON`, `HITEFFECT_ON`, `OUTBASE_ON` /
`ONLYOUTLINE_ON`, `FADE_ON`, and `GLOW_ON` implemented), BlendModes' other modes a normal blend, and
`Hidden/Amplify Color/Mask`'s unused linear/dither/tonemapping passes (odd passes, 6–17, and 24–35) fall back to
copying the source (`amplify-copy.frag.cg`); `Base`/`Blend`/`MaskBlend`/`ProcessOnly` implement Gamma passes 0, 2, 18,
and 20 only (dither and tonemapping passes 6+ / 24+ are unused by Rubinite and not compiled). Not ported yet (no
program: they draw nothing, one warning each at load): `UI/Fire`, `WaterCaustic`,
`SpriteDissolve`, `SliceScreenFX`, other 2DxFX shaders (`AL/Color`, `Brightness`, `Distortion`, `DoodleDraw`, `LiquidWave`), `TextMeshPro/Bitmap`,
`DepthMask`/`DepthMaskBlend`, `TrailShader`, `Particles/Standard Surface`, and the shader graphs' ShadowCaster passes (which Radical's UI draws on PC).

## Memory

dn2cpp's metadata and the asset database (104 files, 728,172 objects) take 58 MiB of the C heap before the first
scene. In TitleMenu, at frame 999: C heap 180 MiB in use (245.7 MiB taken), GC heap 36.3 MiB, GXM CDRAM 65.6 MiB,
LPDDR 16 MiB, kernel user memory free 42.4 MiB, CDRAM free 36.5 MiB. With Radical's default 192 MiB heap the first
TitleMenu frame ran out of C heap (Radical's host now logs the failing `operator new` with a backtrace), so the
wrapper builds with 256 MiB. Eight BC7 textures and two DXT5 ones whose sides aren't powers of two are decoded to
RGBA8 at upload (GXM has no BC7, and its block formats need power-of-two sides), about 20 MiB of device memory.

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
the `vpk` stage (`--no-livearea` skips it; an explicit `--vita-livearea <dir>` overrides it). For an already-built VPK,
`python -I tools/rubinite_livearea.py --pack-vpk <vpk>` generates and injects the validated LiveArea set atomically.

## Graphics quality, PC settings cleanup, and RenderTexture caps

`recovered/passes/VitaQuality.cs` and `recovered/compat/VitaQuality.cs` apply four Vita-only defaults (PC stays unchanged; every switch is overridable with `RUBINITE_*` or `RADICAL_GAME_*`):

1. **Default `GraphicQuality = Low (2)` on Vita (`GraphicData.SetDefault`):**
   - In Rubinite's `Assembly-CSharp`, `GraphicQuality` controls only `DataSaver.GetRenderScale()` (`High = 0 -> 1.0`, `Medium = 1 -> 0.5`, `Low = 2 -> 0.25`), consumed by `RenderTextureResizeWithScreen.ApplySize()`.
   - Fresh Vita saves now default to `Low` (`240x136` masks instead of `960x544`) and `FrameRateMode.VSync` (`0`, 60 fps target). Existing console saves with `"graphicQuality": 0` can switch to `Low` in Options -> Graphics or clear `SettingData.json` (or override at runtime via `RUBINITE_GRAPHIC_QUALITY=low`).
2. **Hide PC-only Graphics menu rows & force VSync (`RUBINITE_PC_SETTINGS=0` on Vita):**
   - Hides the `fullScreen`, `resolution`, and `frameRate` rows in `GraphSettingPaper` and re-lays out the remaining rows (`graphicQuality`, talisman) and navigation, adapted from `rubinite-vita`'s `Menus.cs` (MIT).
   - Forces `DataSaver.GetFrameRateMode()` to `FrameRateMode.VSync` (`0`, 60 fps).
   - Guards `DataSaver.ApplyResolution` so it does not call `Screen.SetResolution(1920, 1080)` on Vita (previously inflating `Screen.width/height` to `1920x1080` and causing `RenderTextureResizeWithScreen` to allocate `1920x1080` masks).
3. **Cap fixed-size `1920x1080` RenderTexture assets & downgrade HDR/D32 formats (`RUBINITE_RT_CAP=1`, `RUBINITE_RT_HALF=1` on Vita):**
   - Scales oversized fixed-size RT assets (`1920x1080` -> `960x544`, screen-space masks `<= 0.5x` or quality scale, leaving `1024x32` LUT strips untouched) and converts `R16G16B16A16_SFloat` -> `R8G8B8A8_UNorm` and `D32_SFloat_S8_UInt` -> `D24_UNorm_S8_UInt` before GXM allocates GPU memory.

### RenderTexture inventory & Vita3K memory before/after (`TutorialLevel`, 3,500 frames, `RADICAL_MEM_LOG=1`)

Measured on `radical` `036251a` + `rubinite-radical` `0b03763`, `TutorialLevel` (`scripts/input/tutorial-lessons.txt`, `RADICAL_FIXED_DT=1`, 3,500 frames, `--clear-saves`):

| Metric | Before (`main`: High, 1080p) | After (`perf-quality-rt`: Low + RT cap) | Delta |
|---|---:|---:|---:|
| Peak RenderTextures device memory (13 RTs) | **36.1 MiB** | **5.0 MiB** | **-31.1 MiB (-86.1%)** |
| Peak GXM CDRAM | **40.3 MiB** | **24.7 MiB** | **-15.6 MiB (-38.7%)** |
| Peak GXM LPDDR | **24.6 MiB** | **9.0 MiB** | **-15.6 MiB (-63.4%)** |
| Kernel free CDRAM / user RAM | 58.0 / 173.4 MiB | **74.0 / 189.3 MiB** | +16.0 / +15.9 MiB |

Per-RT breakdown at frame 1200 (`TutorialLevel`):

| # | RenderTexture | Before size & format | After size & format | Created |
|---:|---|---|---|---|
| 0 | `FoucsTutorial` | `720x480` `R8G8B8A8_UNorm` / `D32_SFloat_S8_UInt` | `180x120` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 1 | `CharacterMask` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | `240x136` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 2 | `AimingMask_MissionFailed` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | `240x136` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 3 | `SliceScreenTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | `960x544` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 4 | `SliceScreenLightMaskTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | `240x136` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 5 | `CamMask_MemoryTransition` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | `240x136` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 0 |
| 6 | `LightingMap` | **`1920x1080`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 7 | `AimingMask` | **`1920x1080`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 8–11 | `MidBlendLut` ×2, `BlendCacheLut` ×2 | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | 1 |
| 12 | `TempBuffer 1 960x544` (camera temp) | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` (`4.0 MiB`) | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` (`4.0 MiB`) | 1 |

*(Five additional `1920x1080` `D32_SFloat_S8_UInt` assets in Fog/Poison scenes — `FogRenderTexture`, `FogMaskRenderTexture`, `PoisonMaskRenderTexture`, `ShadowInPlatformMaskTexture`, `ShadowInWaterMaskTexture` — are scaled and converted by the same scene-load pass.)*

## Vita 60 fps scoreboard

Real PS Vita console measurements (`444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, pre-compiled `app0:shader-cache.bin`, 240 steady frames per scene after `ApplicationCore.LoadLevel` settle, target `16.67 ms/frame` = `60 fps`).

### Baseline + `perf/vita-quality-menu-and-rt-sizes` (`radical` `036251a` + `rubinite-radical` `0b03763`)

In-session `TutorialLevel` A-B-B-A (10 s × 4 segments, excluding 5-frame transition settle):
- **Pre-PR (`High`, `1920x1088` RTs) vs Post-PR (`Low`, `240x136` RTs):** `work_ms` p50 **`49.74 ms` → `41.62 ms`** (**`-8.12 ms`, `-16.3%`**; wall `16.8–19.5 fps` → `23.7–24.0 fps`), peak CDRAM **`44.9 → 21.4 MiB`** (`-23.5 MiB`), peak LPDDR **`34.6 → 11.2 MiB`** (`-23.4 MiB`).
- **`High` (`960x544`) vs `Low` (`240x136`) alone:** `work_ms` p50 **`42.80 ms` → `41.39 ms`** (`-3.3%`), CDRAM **`25.0 → 21.3 MiB`** (`-3.7 MiB`), LPDDR **`14.7 → 11.0 MiB`** (`-3.7 MiB`).

| Scene | `work_ms` p50 | `work_ms` p95 | Wall avg / FPS | Peak CDRAM | Peak LPDDR | Errors |
|---|---:|---:|---:|---:|---:|---:|
| `TitleMenu` | **16.39 ms** | 16.49 ms | 17.66 ms (**56.6–60.0 fps**) | 19.0 MiB | 8.2 MiB | 0 |
| `Intro` | **23.28 ms** | 25.62 ms | 24.55 ms (**40.7–43.0 fps**) | 27.5 MiB | 6.2 MiB | 0 |
| `TutorialLevel` | **34.54 ms** | 49.79 ms | ~34.5 ms (**29.0 fps**) | 21.3 MiB | 11.0 MiB | 0 |
| `BeastLevel` | **33.19 ms** | 51.38 ms | 37.08 ms (**27.0–30.1 fps**) | 24.2 MiB | 8.3 MiB | 0 |
| `PlagueRootLevel` | **16.43 ms** | 20.65 ms | 18.92 ms (**52.9–60.0 fps**) | 21.0 MiB | 8.4 MiB | 0 |
| `EyesTreeLevel` | **43.89 ms** | 87.11 ms | 55.00 ms (**18.2–22.8 fps**) | 29.2 MiB | 10.3 MiB | 0 |
