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

## Vita boss-specific cuts (`WarmGhostPuppets`)

`recovered/passes/VitaBossCuts.cs` and `recovered/compat/VitaBossCuts.cs` port `WarmGhostPuppets` from `xob0t/rubinite-vita`'s `Perf9.cs` (MIT, attributed in `THIRD_PARTY_NOTICES`; PC stays unchanged by default and every switch is overridable via `RUBINITE_*` / `RADICAL_GAME_*`):

- **Warm Ghost puppets (`RUBINITE_PUPPET_WARM=3` on Vita, `0` on PC):** pre-instantiates 3 inactive copies of `GhostCore.bullet2Prefab.puppetPrefab` during `GhostCore.Init()` and hands them out in `GhostBullet2.LateUpdate()`, falling back to `UnityEngine.Object.Instantiate` once the warm queue empties.
- **Rejected/skipped `Perf4.cs` / `Perf9.cs` cuts:** `BezierLock` (breaks `plague-root-win`, `death=5138 -> None`, because `PlagueRootBodyManager.Start()` and attack states move/flip curve transforms after `Awake()` while `BezierPoint.Update()` already guards with `lastPosition`), `SegAwake` (harmful on Radical: `keepAnimatorStateOnDisable` keeps `AnimatorRuntime` with zero rebind cost and drops disabled animators from `g_active_animators`), `SegInterpOff` (gameplay transform-read risk + microseconds in Radical's C++ loop), `Particles` collision/triggers/trails/lights (no-op in Radical), and `SpreadPoolInit` / `Pairs` / `StepMax` / `Interp` / `UiSplit` (off by default in the old port or gameplay regressions).

### Real PS Vita console A-B-B-A (`GhostLevel`, `RubFightBench` 35 s live fight, `444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, balanced `(A1+A2)/2` vs `(B1+B2)/2`)

| Condition | Wall avg (fps) | `work_ms` p50 / p95 / max | Frames `>=200 ms` | CDRAM | Errors / misses |
|---|---:|---:|---:|---:|---:|
| A (`PUPPET_WARM=0`, off) | 23.99 ms (41.67 fps) | 19.16 / 37.21 / 282.6 ms | 2 / run | 35.0 MiB | 0 / 0 |
| B (`PUPPET_WARM=3`, on) | 24.67 ms (40.53 fps, +0.68 ms) | 19.81 / **35.61 (-1.60 ms)** / **273.1 (-9.5 ms)** | **1 / run (-50%)** | 35.0 MiB | 0 / 0 |

*(Pre-warming cuts the puppet-spawn `>200 ms` hitch from 216–217 ms to 174–188 ms and lowers `work_ms` p95 by `-1.60 ms`, while steady-state wall mean is `+0.68 ms` because `GhostLevel`'s remaining 130–188 ms spikes are dominated by `radical_audio_mem` audio decode and first-enable `SetActive(true)` setup rather than `Instantiate` alone.)*

## Vita 60 fps scoreboard

Real PS Vita console measurements (`444/222/166 MHz`, `RADICAL_LOG_SYNC=1`, pre-compiled `app0:shader-cache.bin`, target `16.67 ms/frame` = `60 fps`).

### `perf/vita-quality-menu-and-rt-sizes` A-B-B-A (`High` vs `Low` and emulated pre-PR `1920x1088`)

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
