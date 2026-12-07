# Rubinite on the PS Vita (Radical)

The full game (`RUBI00001`, dn2cpp ARMv7) runs on both Vita3K and real PS Vita hardware across `TitleMenu`, tutorial scenes (`TutorialLevel`, `TutorialSpecialAttackLevel`), and boss arenas (`BeastLevel`, `NestlingLevel`, `PlagueRootLevel`, `EyesTreeLevel`) with precompiled Cg shaders (`app0:shader-cache.bin`), whole-texture substitution, native Vita pad input, and LiveArea. (First Vita3K TitleMenu boot: 2026-12-04, `shot-999-backbuffer.png`, `RESULT exit 0`.)

Where the console's memory goes (the eboot, the C and GC heaps, GXM), the budget per scene and the cuts ranked:
[vita-memory-budget.md](vita-memory-budget.md).

## Repeat it

```
# the user's data, the FMOD events table (made from the install's banks) and the 6000.3.23f1 schema to the Vita host
# (build identity check first)
RADICAL_ROOT=<radical> python -I scripts/vita/stage_data.py --schemas <radical main checkout>/work/typetrees
# the pipeline: recover .. vpk (the wrapper adds --vita-heap-mb 128 and generates LiveArea art for armv7)
RADICAL_ROOT=<radical> python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection
# standalone LiveArea generation or injection into an already-built VPK
# (also needed after `colab_build.py vita`, which bypasses `recovered/build.py`):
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
the console and filled CDRAM; from the pack they load as DXT. The builder cuts an
approved texture's inline texels out of a copy of its serialized file (`tools/textures/strip_inline.py`: its image
data becomes 0 bytes, objects after it move down, and the copy is read back and checked object by object against the
game's file). Radical takes such an asset as the pack's only in data bound to the pack.

### What the stager stages

The pack: 1,883 textures, 81.9 MiB stored (LZ4), 471.2 MiB of texels (DXT1A 208.7, DXT5 173.1, DXT1 72.5, A8 12.3,
RGBA8 4.6).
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
| the pack and its marker | +82.2 |
| **staged** | **545.4** (as staged on `ux0:`; 747.0 before the shape-texture sheets joined the pack) |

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
| `Shader Graphs/MaskEmission` pass 0 | `_MainTex` plus `_EmissionTex.r` times linear-to-sRGB `_Color` times `_EmissionValue`, alpha scaled by `_Opacity` |
| `Shader Graphs/WaterShader` pass 0 | SGX543-friendly procedural caustics (periodic pure-ALU value noise with per-vertex fader noise and wrapped `_Time.y`) + highlight + direct shore foam (`tile.a * tile.r`) in half precision (3 texture taps, down from 8; deliberate Vita cut omitting the 5-tap textured foam blur `_FoamBlurAmount` and second specular sparkle noise pass `_SpecularColour`) |
| `Shader Graphs/WaterCaustic`, `UI_WaterCaustic` pass 0 | loop-free 2-layer counter-scrolled cellular caustics over `_Color` (SGX543 simplification: replaces Unity's 9-cell Voronoi loop with `min()` of two rotated cell grids, zero loops/trig/`sqrt`, 4096 s time wrap) |
| `Shader Graphs/WaterReflection` pass 0 | horizontally rippled `_MainTex` reflection over `_MaskTex` / `_WaveTex` (SGX543 simplification: 3-octave periodic pure-ALU value noise instead of Unity's integer-XOR noise) |
| `Shader Graphs/ShadowInWaterShader`, `PoisonGroundShader`, `FogShader 1` pass 0 | `_Tex` masked by `_MaskTex.r` (`* _Tex.a`, `* _Tex.b`, or `1 - _MaskTex.r`) |
| `Shader Graphs/Fire`, `Fire_BakedNoise` pass 0 | procedural pixel-art campfire flame (`Fire`: 2-octave periodic pure-ALU value noise, fixed-width SDF mask AA without `ddx`/`ddy`, branchless `lin_to_srgb` gamma hoisted on uniform `_Color`, half-precision output; `Fire_BakedNoise`: `_NoiseTex` lookup) |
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
| `Particles/Standard Unlit` pass 1, `Legacy Shaders/Particles/Additive (Soft)`, `Focus/Particles/Alpha Blended (Instanced)` pass 0 | vertex-coloured unlit particles (alpha blend, alpha premultiply, soft additive; `EFFECT_BUMP` draws base particle without GrabPass) |
| `Hovl/Particles/Blend_CenterGlow`, `Add_CenterGlow`, `AddTrail`, `Blend_TwoSides` pass 0 | multi-texture flow-distorted particles, ribbon trails, and two-sided Fresnel cutout particles |
| `Custom/TilemapMaskWriter`, `Custom/SpriteMasked` pass 0 | alpha-cutout stencil writer (`ColorMask 0`) and stencil-masked premultiplied sprite with optional 10-slot `CHANGECOLOR_ON` palette swap |
| `AllIn1SpriteShader` (`AllIn1SpriteShader`, `ScaledTime`, `UiMask`) | `DISTORT_ON` (`ATLAS_ON`) plus `CHROMABERR_ON`, `GREYSCALE_ON`, `COLORRAMP_ON`, `HITEFFECT_ON`, `OUTBASE_ON`/`ONLYOUTLINE_ON`, `GRADIENT_ON`/`GRADIENT2COL_ON`/`RADIALGRADIENT_ON`, `FADE_ON`, and `GLOW_ON` in the exact DXBC evaluation order (`GREYSCALE_ON` and `HITEFFECT_ON` before `GRADIENT_ON`), using `half` colour/blend arithmetic (keeping UV, `pow`, `sqrt`, and fade math in `float`) |
| `BlendModes/{SpriteDefault, UIDefault, ParticleDefault}/{Grab, GrabShared0..3, UnifiedGrab}` pass 1 | PC reads the real GrabPass (since radical#162), whereas GXM has no mid-frame GrabPass: `BMOverlay` and `BMDarken` discard cleanly (preventing Overlay lights from washing out dark arenas and Darken from painting black boxes over light sprites), `BMMultiply` draws exact grey-sprite darkening (`rgb=0, alpha=a*(1-luma)`), and lightening/other modes draw a normal straight-alpha blend with `alpha < 0.01` discard for stencil masks |
| `Hidden/Amplify Color/Mask` passes 0, 2, 18, 20 | the 1024x32 LUT, blended by 1 - `_MaskTex` (LightingMap), single-tap Mobile LUT in half precision (passes 0/2 routed to Mobile, matching passes 18/20), with `_Exposure` on HDR passes 2/20 |
| `Hidden/Amplify Color/Base`, `Blend`, `MaskBlend`, `BlendCache`, `ProcessOnly` passes 0, 2, 18, 20 | unmasked LUT (`Base`), LUT blend (`BlendCache` + `Blend` / `MaskBlend`, used by FocusAiming), and exposure/copy (`ProcessOnly`), single-tap Mobile LUT in half precision (passes 0/2 routed to Mobile, matching passes 18/20) |
| `Hidden/X-PostProcessing/RapidVignetteV2` passes 0, 1 | exact translation of X-PostProcessing's ClassicMode and ColorMode vignette (`PlagueRootLevel` opening and corridor/memory scenes), with signed `_RenderViewportScaleFactor` Y-flip for zero-copy direct-to-backbuffer output; PPv2's `Hidden/PostProcessing/Uber` `VIGNETTE` subset comes generically from Radical's built-in Cg registry. On Vita, `RubCompat.PostFx` runs in lightweight vignette-only mode (`Vignette,RapidVignetteV2`, no dithering, `OnRenderImage` disabled on frames/cameras with no active vignette, final pass drawn directly into `dst` with zero temp RT and zero trailing blit), skipping expensive passes (`Bloom`, `ColorGrading`, `Grain`, `LensDistortion`, `EdgeDetectionRoberts`, `ColorReplace`, `Glitch*`); set `RUBINITE_POSTFX=0` to disable |

Thirteen Vita fragment shaders (`water`, `fire`, `sprite-blur`, `second-mask-emission`, `sprite`, `color-only`, `particles-unlit`, `allin1-base`, `allin1-distort`, and the four `amplify-{base,blend,mask,maskblend}-lut` Mobile shaders, with passes 0/2 routed to the Mobile LUTs and the four redundant `amplify-*-lut-std` files removed) use `half` colour/blend arithmetic and SGX543MP4+-friendly tap/ALU counts (`1,105` unique pre-compiled GXP jobs, down from `1,113` on `main`, all verified with `SceShaccCg`, 0 errors).

Real PS Vita A-B-B-A (`RADICAL_CG_PROGRAMS` switching between `main` `3278399` and these shaders on the same VPK binary, `radical` `036251a`, `Low` quality, pre-compiled `app0:shader-cache.bin`, 181 steady frames per run):
- `TutorialSpecialAttackLevel` (full-screen `WaterShader` + campfire `Fire` + `ShadowBlurMaster` + `AllIn1` + `Amplify Color`, A-B-B-A): `work_ms` p50 **`35.42 → 30.48 ms` (`-4.95 ms`, `-14.0%`)**, p95 **`49.76 → 45.06 ms` (`-9.4%`)**, `gpu_wait_ms` p50 **`1.60 → 0.03 ms`**, wall **`47.34 → 42.16 ms` (`21.1 → 23.7 fps`, `+12.3%`)**, 0 errors.
- `NestlingLevel` (six HDR `CandleFire` + burning `OnFire` horizon + `AllIn1` + `Amplify Color`, A-B-B-A; CPU-bound, `gpu_wait_ms` p50 `0.03 ms`): `work_ms` p50 `46.66 → 46.90 ms` (`+0.5%`), 0 errors.
- `TitleMenu` (HDR `TitleLogo_ForGlow` `SecondMaskEmission` + `Amplify Color/Mask` + `ColorGradient`; VSync-capped at 60 Hz): `work_ms` p50 `16.40 → 16.39 ms`, wall `16.75 → 16.65 ms` (`59.7 → 60.1 fps`), 0 errors.
- `BeastLevel` (boss arena + `AllIn1` + `Amplify Color`; CPU-bound, `gpu_wait_ms` p50 `0.03 ms`): `work_ms` p50 `32.34 → 32.28 ms` (`-0.2%`), p95 `64.60 → 59.31 ms` (`-8.2%`), 0 errors.

Stand-ins and deliberately skipped shaders:
- **Stand-ins:** AllIn1's remaining unimplemented keywords draw the base sprite with the implemented effects above; BlendModes' non-`BMDarken` modes draw as normal blend; `Hidden/Amplify Color/Mask`'s unused linear/dither/tonemapping passes (odd passes, 6–17, and 24–35) fall back to copying the source (`amplify-copy.frag.cg`), while `Base`/`Blend`/`MaskBlend`/`ProcessOnly` implement Gamma passes 0, 2, 18, and 20 only.
- **Skipped (never visibly drawn or GrabPass-only):**
  - `Standard` pass 0: only used by 3 placeholder/inactive materials (`defaultMat`, `Default-Material`, `Additive`, e.g. inactive `Dimon_Mesh` in `PrisonCell`), never visibly drawn in 2D gameplay.
  - `Game/Distortion`, `Game/Distortion_NamedGrab`, `Custom/VignetteBlur`, `Particles/Standard Surface` (`EFFECT_BUMP`): screen-space GrabPass effects (`_GrabTexture`/`_GrabTex`). Radical has no GrabPass, and `Game/Distortion` uses `Blend One Zero`, so compiling it with an unbound `_GrabTexture` would draw solid black quads over effects.
  - Shader Graph `ShadowCaster` passes (pass 1) and unused `Hidden/Amplify Color/*` linear/dither/tonemapping passes: never rendered during 2D Gamma gameplay (only logged during warmup if queried).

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
- **Script hot spots:** `LighterFocusItems` (`FocusItem` wall-check every 4th frame), `CachedCanvasGraphic` (caches active `Graphic` in `CanvasIdleDisabler`), `ThrottleBlendChecks` (checks blend state every 4th frame), `CacheMaskees` (`ToJ.Mask` re-collects maskees every 30th frame), `ScalerFreeze` (freezes static `CanvasScaler`s until resolution changes), `RouteBurnParticles`, `QuietHiddenIcons`.
- **Animator idle sleep:** `SleepIdleLavas` (`NestlingLava`), `SleepIdleEyes` (`SmallEye`), `SleepScrubbedHud` (`BossUI` / `PlayerUI` / `BloodDustDisplayWithAnimator`), using Unity 6's `keepAnimatorStateOnDisable` and waking only animators put to sleep by the cut.

### Real PS Vita console A-B-B-A (`radical` `10e21cb` + `rubinite-radical` `b2a1e84`, `444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, `RADICAL_GAME_SCRIPT_AB=all:10`, balanced `(seg0+seg3)/2` vs `(seg1+seg2)/2`, on top of merged `#80` + `#81`)

| Scene | A (`OFF`) wall avg | B (`ON`) wall avg | Wall delta | `work_ms` p50 / p95 (A → B) | Cut errors |
|---|---:|---:|---:|---:|---:|
| `TutorialSpecialAttackLevel` | 28.83 ms (34.7 fps) | **27.20 ms (36.8 fps)** | **-1.63 ms (-5.6%)** | 25.74 → 25.72 / 35.03 → 34.87 ms | 0 |
| `BeastLevel` | 74.93 ms (13.3 fps) | **43.30 ms (23.1 fps)** | **-31.63 ms (-42.2%)** | 32.93 → 36.58 / **74.45 → 49.51 ms (-33.5%)** | 0 |
| `PlagueRootLevel` (60 Hz VSync) | 17.02 ms (58.8 fps) | 17.27 ms (57.9 fps) | +0.25 ms (+1.5%) | 16.30 → 16.29 / 17.28 → 17.29 ms | 0 |
| `NestlingLevel` *(seg 0 walk-in; seg 1–3 active)* | seg 3: 55.23 ms (55.77 p50) | seg 1–2: 59.28 ms (**49.78–52.75 p50**) | seg 1–2 p50 **-3.0 to -6.0 ms** vs seg 3 | seg 0–3 pooled: 42.73 → 52.31 (walk-in alias) | 0 |

## Graphics quality, PC settings cleanup, and RenderTexture caps

`recovered/passes/VitaQuality.cs` and `recovered/compat/VitaQuality.cs` apply three Vita-only defaults (PC stays completely untouched — zero scene-load hooks, zero `FindObjectsOfTypeAll` scans, zero RT resizes; every switch is overridable with `RUBINITE_*` or `RADICAL_GAME_*`):

1. **Default `GraphicQuality = Low (2)` on Vita (`GraphicData.SetDefault`):**
   - In Rubinite's `Assembly-CSharp`, `GraphicQuality` controls only `DataSaver.GetRenderScale()` (`High = 0 -> 1.0`, `Medium = 1 -> 0.5`, `Low = 2 -> 0.25`), consumed by `RenderTextureResizeWithScreen.ApplySize()`.
   - Fresh Vita saves now default to `Low` (`240x136` masks instead of `960x544`) and `FrameRateMode.VSync` (`0`, 60 fps target). Existing console saves with `"graphicQuality": 0` can switch to `Low` in Options -> Graphics or clear `SettingData.json` (or override at runtime via `RUBINITE_GRAPHIC_QUALITY=low`).
2. **Hide PC-only Graphics menu rows & force VSync (`RUBINITE_PC_SETTINGS=0` on Vita):**
   - Hides the `fullScreen`, `resolution`, and `frameRate` rows in `GraphSettingPaper` and re-lays out the remaining rows (`graphicQuality`, talisman) and navigation, adapted from `rubinite-vita`'s `Menus.cs` (MIT).
   - Forces `DataSaver.GetFrameRateMode()` to `FrameRateMode.VSync` (`0`, 60 fps). (`radical#331` pins `Screen.width/height` to `960x544` on Vita, so no `ApplyResolution` guard is needed.)
3. **Cap fixed-size `1920x1080` RenderTexture assets & downgrade HDR/D32 formats (`RUBINITE_RT_CAP=1`, `RUBINITE_RT_HALF=1` on Vita):**
   - Scales oversized fixed-size RT assets (`1920x1080` -> `960x544`, screen-space masks `<= 0.5x` or quality scale, keeping `FoucsTutorial` readable at `0.5x` = `360x240` regardless of quality, skipping RTs owned by `RenderTextureResizeWithScreen` which `MaskScale` already sizes, and leaving `1024x32` LUT strips untouched) and converts `R16G16B16A16_SFloat` -> `R8G8B8A8_UNorm` and `D32_SFloat_S8_UInt` -> `D24_UNorm_S8_UInt` before GXM allocates GPU memory (clearing any already-created RT after recreation).
   - Optional RT inventory dump (`RUBINITE_RT_DUMP=1`) and benchmark harness (`RUBINITE_QUALITY_BENCH=1` + `RUBINITE_QUALITY_AB` / `RUBINITE_WARP_SCENE`) are strictly opt-in behind port environment variables.

### RenderTexture inventory & Vita3K memory before/after (`TutorialLevel`, 3,500 frames)

Measured on `radical` `036251a` + `rubinite-radical` `0b03763`, `TutorialLevel` (`scripts/input/tutorial-lessons.txt`, `RADICAL_FIXED_DT=1`, 3,500 frames, `--clear-saves`):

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
| 1 | `CharacterMask` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | owned by `RenderTextureResizeWithScreen` (`240x136` when created) | 0 |
| 2 | `AimingMask_MissionFailed` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | **`240x136`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | 1 |
| 3 | `SliceScreenTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 4 | `SliceScreenLightMaskTexture` | `1920x1080` `R16G16B16A16_SFloat` / `D32_SFloat_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 5 | `CamMask_MemoryTransition` | `1920x1080` `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` | owned by `RenderTextureResizeWithScreen` (unallocated until active) | 0 |
| 6 | `LightingMap` | **`1920x1080`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 7 | `AimingMask` | **`1920x1080`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`15.8 MiB`) | **`240x136`** `R8G8B8A8_UNorm` / `D24_UNorm_S8_UInt` (`0.27 MiB`) | 1 |
| 8–11 | `MidBlendLut` ×2, `BlendCacheLut` ×2 | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | `1024x32` `R8G8B8A8_UNorm` / `None` (`0.50 MiB` total) | 1 |
| 12–13 | `TempBuffer 1/2 960x544` (camera temp) | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` | `960x544` `B10G11R11_UFloatPack32` / `D24_UNorm_S8_UInt` | 1 |

*(Fixed-size `1920x1080` `D32_SFloat_S8_UInt` assets not owned by `RenderTextureResizeWithScreen` — such as Fog/Poison scene masks — are scaled and converted by the same scene-load pass; any already-created RT recreated on Vita is immediately cleared via `GL.Clear`.)*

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

## Vita Low-preset cosmetic pruning & `ParkCosmeticScripts`

`recovered/passes/VitaLowCuts.cs`, `recovered/compat/VitaLowCuts.cs`, and `recovered/compat/VitaLowRules.cs` port the `Low.cs` cosmetic preset (split into independently switchable parts) and `Perf8.cs`'s `ParkCosmeticScripts` (`EyeMoveController`, `MoveOnWaterFX`) from `xob0t/rubinite-vita` (MIT, attributed in `THIRD_PARTY_NOTICES`; PC unchanged by default):

- **`RUBINITE_LOW_PRESET=on` (Vita) / `off` (PC):** Vita default is `shadows,glow,ambient,particles` — keeps the game's lighting (`LightMaskCamera`), HUD grading (`UICamera`), FocusAiming cue (`AimingEffectCore`), and grass (owned by `ShareGrass`) intact. Every part is independently switchable: `glow`, `ambient`, `particles` (conservative decorative allowlist only; skips `PoisonSmoke`, `DoThingMatchParticle`, `Combustion_Debuff`, `EllipseParticleCountControl`, `ParticleLimiter`, `PooledObject`, `Collider2D`, `EnemyCoreBase`, `PlayerCore`, `HurtFxGrabApplier`, `(Clone)`/`Objectpool*`, `Canvas`/UI, and `stopAction != None`), `shadows`/`masks` (disables `ShadowInWater`/`ShadowInPlatform` and throttles `PoisonGroundMaskCamera` to interval 6 via `VitaSwitchCuts.MaskThrottleEntry` while preserving `hasContent`), plus opt-in `light-flat`/`lighting-flat`/`lighting`, `light-off`, `ui`/`ui-fold`, `aim`, and `grass` (renderer-only). Actors, attacks, hazards/telegraphs, hit FX, HUD, and `TitleMenu` stay untouched; renderers re-enabled by the game are relinquished rather than re-hidden; zero runner or hooks when off.
- **`RUBINITE_COSMETIC_OFF=1` (Vita) / `0` (PC):** parks purely cosmetic `EyeMoveController` (11 instances in `EyesTreeLevel`) and `MoveOnWaterFX` (14 instances) scripts on first `Update()` after verifying zero `Collider2D`s under the moved transforms, tracking only parked instances.
- **`ThrottleParticleReads` rejected:** `PoisonSmoke.Update` disables its hazard collider based on `particleSystem.isPlaying`, and Radical's `get_isPlaying`/`get_particleCount` are O(1) C++ field reads with no job-sync stall.

### Real PS Vita console benchmark (measured last on top of `#91` + `#93`, `radical` `7bb4265` + `rubinite-radical` `4099b20` `port#94`, separate processes, 2 runs/state, `RADICAL_FIXED_DT=50`, `RADICAL_GAME_GRAPHIC_QUALITY=low`, no `RADICAL_LOG_SYNC`, `0` runtime shader compiles)

#### Vita default (`shadows,glow,ambient,particles` + `cosmetic`, faithful lighting) vs opt-in `+light-flat`

| Scene (window) | `OFF` `work_ms` p50 / p90 (draws) | Vita default (`NEW_DEFAULT`) p50 / p90 (draws) | Delta vs `OFF` | Opt-in `+light-flat` (`FULL_LIGHT`, same console) | Peak mem CDRAM / LPDDR / C / GC (MiB, `OFF → ON`) | Load-time scan (`RUB_LOW scan`) |
|---|---:|---:|---:|---|---|---|
| `BeastLevel` (`f134–435`, `n=302`) | `24.36` / `33.79` (`159.0`) | `24.70` / `35.61` (`133.5`) | `+0.33 ms`, `-25.5` dr *(window includes 2× 26-frame rescans; `glow` alone `-0.47 ms`, `-28.5` dr)* | `23.38` / `34.50` (`-0.98 ms`, `-4.0%`, `-58.5` dr) | `26.6 / 12.5 / 55.8 / 39.3 → 27.1 / 12.5 / 54.3 / 39.3` (`0` stalls) | `229–232 ms` over `26` frames (`+103 ms` on `frame=44`; `offR=35, cutPs=23`) |
| `EyesTreeLevel` (`f200–600`, `n=400`) | `35.98` / `43.06` (`222.5`) | **`28.25`** / **`37.83`** (`184.0`) | **`-7.73 ms` (`-21.5%`), `-38.5` dr** | `25.48` / `34.86` (**`-10.50 ms`, `-29.2%`**, `-92.5` dr) | `28.4 / 12.5 / 58.1 / 39.3 → 28.9 / 12.5 / 58.6 / 39.3` | `220 ms` over `16` frames (`+112 ms` on `frame=44`; `offR=40, cutPs=15, stopPs=12`) |
| `NestlingLevel` (`f220–600`, `n=381`) | `35.88` / `39.58` (`559.0`) | **`27.50`** / **`32.19`** (`334.5`) | **`-8.38 ms` (`-23.4%`), `-224.5` dr** | `23.02` / `28.10` (**`-12.85 ms`, `-35.8%`**, `-363.0` dr) | `21.4 / 12.5 / 48.3 / 39.3 → 21.7 / 12.5 / 48.4 / 39.8` | `228–251 ms` over `26` frames (`+92 ms` on `frame=44`; `offR=243`) |

*(All scenes stay CPU-bound with `gpu_wait` p50 `0.03–0.04 ms`.)*

#### Per-part isolated breakdown (each part measured alone vs same-console `OFF`, 2 runs/state)

| Part | Default on Vita? | `BeastLevel` delta p50 (draws) | `EyesTreeLevel` delta p50 (draws) | `NestlingLevel` delta p50 (draws) | Visible change |
|---|---|---:|---:|---:|---|
| `glow` *(rebased `7bb4265`)* | **Yes** | `-0.47 ms` (`-1.9%`), `-28.5` | `-1.03 ms` (`-2.9%`), `-28.0` | **`-8.12 ms` (`-22.6%`), `-220.0`** | Hides static decorative `BlendModes/*` / glow sprites (`35`/`40`/`243`); actors/attacks/pools/HurtFx untouched |
| `ambient` | **Yes** | `+0.27 ms` (`+1.5`, `0` stopped) | **`-4.46 ms` (`-12.6%`), `-14.0`** (`12` stopped) | `-0.06 ms` (`-18.5`, `0` stopped) | Stops decorative ambient dust/cloud/light particles (`stopAction == None`, non-fire) |
| `particles` | **Yes** | `+1.39 ms` (`+6.5`, `23` halved) | `-0.16 ms` (`-4.5`, `15` halved) | `+0.23 ms` (`-1.0`, `0` halved) | Halves decorative allowlist particle systems only (hazards untouched) |
| `shadows` (`masks`, `7bb4265`) | **Yes** | `+0.45 ms` (`+3.0`) | `-0.02 ms` (`-2.5`) | `+0.22 ms` (`+26.5`) | Disables water/platform shadow mask cameras & throttles PoisonGroundMask to 1/6 frames |
| `cosmetic` | **Yes** | `+0.12 ms` (`+1.0`) | `+0.95 ms` (`-1.5`; `11` parked) | `+0.07 ms` (`+1.5`) | Parks `EyeMoveController` / `MoveOnWaterFX` (static after first `Update()`) |
| `light-flat` *(rebased `7bb4265`)* | **Opt-in** | `-0.61 ms` (`-2.5%`), `-29.0` | `-1.39 ms` (`-3.9%`), `-45.5` | **`-3.75 ms` (`-10.5%`), `-114.0`** | Flattens darkness LUT (`0.5`) & disables `LightMaskCamera`; breaks `DarkRuby`/`Witch` lighting |
| `ui-fold` (`ui`) | **Opt-in** | `+0.15 ms` (`0.0`) | `+0.56 ms` (`-1.0`) | `+0.45 ms` (`+20.0`) | Runs HUD through `AmplifyColor` (dimmer boss title / Focus diamonds); zero win |
| `aim` | **Opt-in** | `-0.05 ms` (`0.0`) | `+1.15 ms` (`-3.0`) | `+0.20 ms` (`-1.5`) | Removes FocusAiming tunnel spotlight; zero steady-state win |

## Vita `Camera.main` cache

`recovered/passes/VitaHubCuts.cs` and `recovered/compat/VitaHubCuts.cs` port per-frame `CacheCameraMain` from `xob0t/rubinite-vita`'s `Perf.cs` / `FrameCosts.cs` (MIT, attributed in `THIRD_PARTY_NOTICES`; `RUBINITE_CACHE_CAMERA_MAIN=1` on Vita, `0` on PC):

- **Per-frame `Camera.main` cache (`RUBINITE_CACHE_CAMERA_MAIN=1` on Vita, `0` on PC):** routes all 52 `Camera.get_main()` call sites (51 in `Assembly-CSharp.dll`, 1 in `Assembly-CSharp-firstpass.dll`) through a per-frame cache invalidated on `sceneLoaded`/`sceneUnloaded` and bumped once per frame from a `PlayerLoop.EarlyUpdate` hook. Automatically bypasses caching in `TitleMenu` or whenever >1 `MainCamera`-tagged cameras exist, and re-queries `Camera.main` if the cached camera is destroyed or `!isActiveAndEnabled` (matching Radical's `Camera.main` semantics). When off (PC default), runs `Camera.main` directly with zero runner, zero `PlayerLoop` hook, and zero scene-event subscriptions.
- **`UpdateHub` deferred:** eliminating native->managed `Update`/`LateUpdate` dispatch requires build-time method renaming, which cannot be runtime-gated off on PC without per-target pass filtering in Radical's `game-pack.json` pipeline.
- **`StoredSpriteRects` skipped:** UV fixup for `rubinite-vita`'s `repack.py`; Radical's texture substitution pack preserves logical sprite rects natively.

### Real PS Vita console benchmark (measured on top of `#91`, `#90` OFF, `radical` `7bb4265` + `rubinite-radical` `4099b20` `port#94`, separate processes, interleaved OFF-ON-ON-OFF, 2 runs/state, `RADICAL_FIXED_DT=50`, `RADICAL_GAME_GRAPHIC_QUALITY=low`, no `RADICAL_LOG_SYNC`, `0` runtime shader compiles)

| Scene (window) | `OFF` `work_ms` p50 / p90 | `ON` `work_ms` p50 / p90 | Delta p50 / p90 | `gpu_wait` p50 | `draws` p50 (`OFF → ON`) | Peak mem CDRAM / LPDDR / C / GC (MiB, `OFF → ON`) |
|---|---:|---:|---:|---:|---:|---|
| `BeastLevel` (`f134–435`, `n=302`) | `24.95` (`24.87, 25.03`) / `33.14` | `25.62` (`25.65, 25.59`) / `33.73` | `+0.67 ms` / `+0.59 ms` | `0.03 ms` | `161.0 → 159.5` | `26.6 / 12.5 / 55.1 / 39.3 → 27.1 / 12.5 / 55.3 / 39.3` |
| `GuardianLevel` (`f200–620`, `n=421`) | `18.87` (`18.88, 18.86`) / `28.23` | `19.09` (`18.83, 19.36`) / `29.29` | `+0.22 ms` / `+1.06 ms` | `0.03 ms` | `112.5 → 114.5` | `25.3 / 12.5 / 61.8 / 39.3 → 24.9 / 12.5 / 62.4 / 39.3` |
| `EyesTreeLevel` (`f200–600`, `n=400`) | `35.06` (`35.14, 34.98`) / `42.58` | `35.69` (`35.80, 35.58`) / `42.68` | `+0.63 ms` / `+0.10 ms` | `0.03 ms` | `221.5 → 223.0` | `28.4 / 12.5 / 63.0 / 39.1 → 28.3 / 12.5 / 66.2 / 39.8` |
| `NestlingLevel` (`f220–600`, `n=381`) | `35.80` (`35.76, 35.85`) / `38.79` | `35.59` (`35.55, 35.63`) / `38.50` | `-0.21 ms` / `-0.29 ms` | `0.03 ms` | `558.5 → 567.0` | `21.4 / 12.5 / 48.3 / 39.3 → 21.4 / 12.5 / 47.5 / 39.8` |

*(Note: on `radical` `7bb4265` — with `#336` fast zero-arg invoke, `#346` LTO, and Radical's native `Camera::get_main` scanning a tiny C++ `cached_cameras_view()` vector in 1 icall — a correctness-preserving managed cache that checks `s_MainCamera == null || !s_MainCamera.isActiveAndEnabled` performs 2 icalls per hit and yields no speedup; prior `radical` `94bf73e` runs showed `-0.91 ms` on `BeastLevel` and `-0.61 ms` on `GuardianLevel`, `+1.12 ms` on `EyesTreeLevel`, `+0.07 ms` on `NestlingLevel`.)*

## Vita 60 fps scoreboard

Real PS Vita console measurements (`444/222/166 MHz`, pre-compiled `app0:shader-cache.bin`, target `16.67 ms/frame` = `60 fps`).

### Full baseline: all 9 boss fights + 4 key scenes (`radical` `1817803` + `rubinite-radical` `f062c45`, 2026-12-07)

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
