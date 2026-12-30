# Rubinite on the PS Vita (Radical)

Rubinite (`RUBI00001`, ARMv7 `dn2cpp`) runs on real PS Vita hardware and Vita3K across the title menu, tutorial, church hub, memory sequences, and all 14 boss arenas with Vita Cg shaders (locally precompiled into `app0:shader-cache.bin` for dev builds; compiled once on first launch from `app0:cg-jobs.bin` in browser VPKs), whole-texture substitution, verified scene cuts, native Vita pad input & glyphs, LiveArea, and 39 native trophies ([trophies.md](trophies.md)). End users build a self-contained VPK in the browser: [web-builder.md](web-builder.md).

## Build, Stage & Run

```powershell
# 1. Build texture substitution pack (work/textures/pack)
$env:RADICAL_ROOT = "<radical>"
python -I tools/textures/build_pack.py

# 2. Build ARMv7 VPK (wrapper defaults to --precompile-shaders for local dev, and adds LiveArea, TROPHY.TRP, FMOD/SpriteSkin/video tables & scene cuts; pass --first-launch-shaders for cg-jobs.bin or --no-shaders for on-demand)
python -I recovered/build.py --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection

# 3. Stage slim data + schemas to Vita host (or pass --console <host> for direct console FTP staging)
python -I scripts/vita/stage_data.py --schemas <radical>/work/typetrees

# 4. Run on Vita3K (or inject LiveArea standalone via tools/rubinite_livearea.py --pack-vpk <vpk>)
python -I scripts/vita/run.py --frames 1000 --seconds 420 `
    --env RADICAL_RENDER_SHOT=700,850,999 --env RADICAL_FIXED_DT=1 --clear-saves
```

Automated runs via `tools/determinism.py` / `vita_emu.sh` pin `RADICAL_SYSTEM_LANGUAGE=English` by default (`--system-language <name|none>` overrides); manual LiveArea launches keep the console's language (and any saved `PlayerPrefs["I2 Language"]` wins).

## Data Staging & First-Use List

- **Atomic staging (`scripts/vita/stage_data.py`):** Publishes slim `Rubinite_Data` (~530 MiB vs 3.96 GiB shipped) to `ux0:radical-data/rubinite/Data` (leaving out 45 `.resS` files covered by the texture pack, 2 video `.resource` files, trimmed video tail in `resources.resource`, stripped inline readable texels, and 2 unused FMOD banks `Queen&King.bank`/`Master.strings.bank`), plus `StreamingAssets/FmodData/events.json`, `radical-textures.required`, `radical-first-use.txt`, and `typetrees/6000.3.23f1.bin`. On the Vita host, publishes atomically under `flock` via `stage.request` with per-run `.hold` locks (`scripts/vita/publish_check.py`). On a console (`--console <host>`), uploads under that console's lock, verifies hashes via the console agent, and publishes atomically.
- **First-use list (`recovered/first-use.txt`, `tools/first_use_list.py`):** Generated from PC + console first-use traces (assets, textures, shader variants, and FMOD banks) so Radical preloads first-draw assets, shader variants, and FMOD bank headers during scene load instead of stalling visible frames.

### Scene cuts

`recovered/build.py` runs `tools/scene_cuts/cuts.py` (`rules.json`) to prove and strip unreachable inactive subtrees across 48 level files (**166,943 of 617,863 objects** in Steam build `27284952`; `PlagueRootLevel` `115,945 -> 42,033` objects, `level23` `22.8 -> 9.5 MiB`, console load `44.4 s -> 13.8 s`). Staging requires verified cuts unless `--no-scene-cuts` is passed for development.

## Textures

`tools/textures/build_pack.py` + `tools/textures/rules.py` recompresses 1,883 `Texture2D`s into a versioned `texture_subst` API 3 pack (LZ4-HC9), keeping logical dimensions and tight `Sprite.m_RD` UVs intact:

- **Hardware paletted pixel art (`P4_ABGR`, `P8_ABGR`, `mips == 1`, up to `4096` per side):** Unmipped point-filtered sprite sheets stay at exact native NPOT dimensions with zero resampling and zero DXT block artifacts:
  - `P4_ABGR` (0.5 B/px, `<= 16` colors, lossless, `P4_MAX_PIXELS = 8 Mi` = `4.0 MiB`), plus tiny 2-color mipped Point sprites (`<= 256×256`, non-Repeat) emitted as 1-mip `P4_ABGR`.
  - Lossless `P8_ABGR` (1.0 B/px, `17..256` colors, `P8_LOSSLESS_MAX_PIXELS = 8_100_000` = `~7.75 MiB`, strictly below `GxmHeap`'s `8.00 MiB` dedicated-block threshold), keeping large boss/character sheets pixel-identical at 1× native resolution.
  - Quantized `p8-quant` (`> 256` colors, deterministic median-cut `P8_ABGR`, `P8_QUANT_MAX_PIXELS = 4_600_000`, gated on full-RGBA8 `PSNR >= 42.0 dB` and `>= POT DXT PSNR + 3.0 dB`).
  - **GXM wrap rule:** `P4_ABGR` and NPOT/`< 8×8` `P8_ABGR` use `InitLinearStrided` (`Clamp`); POT `>= 8×8` `P8_ABGR` uses `InitSwizzled` (`Repeat`). Non-Sprite `Repeat` textures (`wrap_repeat=True`) and `Magma2_Texture` stay on swizzled POT `P8_ABGR` or POT DXT.
- **Explicit CDRAM caps & fallbacks:**
  - `T_Water_Splash_*` capped at **512 px** (`NEAREST`), painted arena backdrops & `MemoryScreenshot_*` capped at **1024 px** (`NEAREST`), `*light_fade*` glow textures capped at **256×256** with full mips.
  - Remaining resized Point textures use `NEAREST` (cap `2048`, promoted to `4096` when longer side `>= 2560`, never `4096×4096`); bilinear textures cap at `1024` (Lanczos); Alpha8 font atlases cap at `2048` (`NotJamOldStyle11`, `Butler_Black`, `SILVER` >= `1024`); `1024×32` Amplify LUTs and `< 4 px` textures stay exact `RGBA8`; DXT textures resample to POT (`DXT1` / `DXT1A` / `DXT5`).
- **Readable textures (`tools/textures/readable_audit.py`, `readable_allowlist.json`, `strip_inline.py`):** 152 of 156 readable textures (`236.6 MiB`) are approved and stripped inline from 13 serialized files (only the 4 dynamic TMP font atlases, `9.0 MiB`, stay readable).
- **Atlas compaction (`--atlas-compact`, default on for full local builds when Radical provides `tools/atlas-compact/atlas_compact.py`):** packs eligible sprite atlases into compacted sheets recorded in `staging.json` (`compacted/`); browser builds stay uncompacted.

## Shaders

Radical's built-in Cg covers Unity built-ins and PPv2 `Uber` (`VIGNETTE`). `recovered/cg/cg-programs.txt` provides hand-translated Cg programs for Rubinite's shaders (`AllIn1SpriteShader`, `Shader Graphs/*`, `2DxFX/*`, `Hovl/*`, `Alpha Masked/*`, `Custom/*` incl. `Custom/VignetteBlur`, `UI/Fire`, `TextMeshPro/Bitmap`, `Particles/*`, `Hidden/Amplify Color/*`, `Hidden/X-PostProcessing/*`, and GrabPass-free `BlendModes/*` via hardware blend ops):

- **Half-precision & SGX543 optimizations:** Fragment color math runs in `half` while UV/time/noise/LUT coordinates stay `float`. Heavy shaders (`AllIn1` FADE/Glitch/ChromaAberr, `WaterShader`, `WaterCaustic`, `Fire_BakedNoise`, `Hovl CenterGlow`, `Amplify Color` Mobile single-tap LUTs) are simplified for SGX543 ALU/tap budgets.
- **PostFX (`PostFx.cs`/`PostFxX.cs`):** Vita runs a lightweight whitelist (`Vignette` as single alpha-blended quad, `RapidVignetteV2`, `EdgeDetectionRoberts`, and `Glitch*`), disabling `OnRenderImage` on idle frames and drawing the final pass directly to `dst` (`RUBINITE_POSTFX=0` disables).
- **Skipped GrabPass-only shaders:** `Standard` (unused placeholders), `Game/Distortion*`, `Particles/Standard Surface` (`EFFECT_BUMP`). `Particles/Standard Unlit` `EFFECT_BUMP` discards pure-refraction fragments (`saturate(c.a - _DistortionBlend) <= 0.001`) so no black quads render.
- **Shader delivery (matching MRB):** Local dev builds (`recovered/build.py --arch armv7 ...`) default to `--precompile-shaders`, packing GXP blobs into `app0:shader-cache.bin` for fast iteration. Regular-user browser VPKs (and local `--first-launch-shaders` builds) ship `app0:cg-jobs.bin` so the PS Vita compiles shaders once on first launch via `libshacccg.suprx` with a resumable progress bar and caches them under `ux0:data/radical-game/RUBI00001/`.

## Memory

Radical's Vita game host uses a **dynamic TLSF C heap** (`hosts/vita/heap.cpp`) backed by 4 MiB kernel blocks that grows on demand, keeps a 48 MiB soft / 12 MiB hard kernel user-RAM reserve for Boehm GC / GXM / stacks, and returns empty blocks immediately:

- `recovered/build.py` does not inject `--vita-heap-mb`; it inherits Radical's automatic reserve-driven Vita C-heap headroom (`RADICAL_VITA_HEAP_MB=0`, 48 MiB soft / 12 MiB hard kernel reserves), reserving nothing at startup and bounding optional speculative caches (`radical_vita_heap_headroom()`) directly from free kernel user RAM while keeping `--vita-heap-mb <N>` available as a passthrough override for testing.
- `recovered/game-pack.json` sets `vita.env.RADICAL_VITA_GXM_PREWARM_LPDDR_MIB = "16"` (eliminating mid-fight shared-LPDDR allocation hitches) and `gc_time_slice_ms = 3`.
- Real-console headroom across all arenas: ~94–125 MiB free kernel user memory, ~10–42 MiB free CDRAM, C heap peak ~52–80 MiB, Boehm GC peak ~40–56 MiB.

## Input, Button Prompts & LiveArea

- **Native Vita pad (`VitaInput.cs` + `Pad.cs`):** Attaches `InControl.RubVitaInputDevice` (`PlayStationVita` style, L/R mapped to bumpers+triggers, Select as Share, sticks) on Vita or PC when joystick 1 is `"PS Vita"` (`RUBINITE_VITA_PAD=1|0` overrides) and disables touch-to-keyboard switching.
- **Button glyphs (`VitaPadGlyphs.cs`):** Replaces Start, Select, L, and R prompt sprites dynamically with Vita glyphs (4 press frames each) without modifying staged data.
- **LiveArea (`recovered/livearea.json`, `tools/rubinite_livearea.py`):** Generates validated 8-bit indexed PNGs (`icon0.png`, `bg0.png`, `startup.png`, `pic0.png`, `template.xml`) from SHA-256-pinned Steam store art, auto-injected by `recovered/build.py` (`--no-livearea` skips).

## Runtime Fixes, FMOD Limits & Vita Optimization Passes

All Vita passes are reflection-free, C# 5, idempotent, off by default on PC, and overridable via `RUBINITE_*` / `RADICAL_GAME_*`:

- **Core fixes (`RubiniteFixes.cs`, `RubFixes.cs`, `GameOverCameraSync.cs`, `USpriteAtlasFix.cs`):** `ElideMainThreadLocks`, `RouteForceFriction`, `TalkNodeListenerFirst`, `PlotWalkArrives`, `TrimUniTask*`, `BindDummyShadow`, `StartWarmSaveMenu`, `USprite` atlas-compaction UVs, and unconditional post-confiner `GameOverCameraSync` (syncs `EffectCamera`, `MaskCamera`, and `PlayerCamera` to `Camera.main` at `eo=10900`).
- **Timeline (`TimelineCameras.cs`, `TimelineFmod.cs`):** Quantizes clip intervals to Unity `DiscreteTime` `1e-12 s` ticks for exact clip boundary parity.
- **FMOD Vita audio limits (`FmodRuntime.cs`, `FmodInstance.cs`):** `MaxVoices = 24` (PC 32), `MaxStreams = 6` (PC 12), `VitaMaxEnvStreams = 2`, `VitaMaxVoicesPerSfxInstance = 4`, short-window open-rate budget (soft 6 / hard 10 per 100 ms), burst coalescing (`BurstCoalesceEnabled`), +10 dB Vita makeup gain (`RUBINITE_FMOD_GAIN`), and priority protection for Music / `PlayerFeedback` / UI buses.
- **Vita cuts (PC unchanged by default):**
  - `VitaPerf`: fixed-step auto mode, idle `UniTask` skip, real-time perfect-dodge clock.
  - `VitaQuality`: forces `GraphicQuality = Low (2)` (`240×136` bilinear masks), hides PC-only Graphics/KB rows, forces VSync, caps fixed `1920×1080` RTs to `960×544` (or mask scale; `SliceScreenLightMaskTexture` handled at half-mask), downgrades `RGBA16F`/`D32S8` -> `RGBA8`/`D24S8`, releases `CharacterMask` on `GameWinEffect.Reset`/`DisableMask`.
  - `VitaSwitchCuts`: restores the 6 `#if UNITY_SWITCH` cuts (`LightMask` 1/2 rate, `FocusBar` throttle, cosmetic animator idle sleep & half-rate, PlagueRoot mask throttle & caustic disable), plus cropped/batched `Fire_BakedNoise` flames (`VitaSwitchFireBatch`), ring collider tolerance, and GameOver single render.
  - `VitaScriptCuts`: 12 script/animator cuts (`NoKeyboardReads`, `RouteSpriteCulling`, `FocusItem` wall throttle, `ToJ.Mask` cache, `CanvasScaler` freeze, burn/icon cuts, `NestlingLava`/`SmallEye`/HUD animator sleep using `keepAnimatorStateOnDisable` with `HudShakeWake` reset and `KeepBossUiAnimatorState` preserving WriteDefaults across Ghost Phase 2, and `FrameClock.Count` per-frame cache).
  - `VitaRenderCuts` & `VitaStaticCosmetics`: `ShareGrass` static grass, `VitaStaticSprites` static sprite batching, static cosmetic & BlendMode cuts.
  - `VitaLowCuts`: low-preset cosmetic cuts (`glow`, `ambient`, `light-nestling`, `distort`, `mask-wave`, `mesh-particles`, `overlay-cull`, `slice-water`, `aim-ui` with GameOver `AimingEffectCore` exempt and volume weight restored, plus universal `Instantiate` cuts).
  - `VitaFontAtlases`: hides and unloads unused foreign-script fallback TMP font atlases at runtime based on the active `I2.Loc` language (atlas resolution caps are applied at texture-pack build time in `tools/textures/rules.py`).
  - `VitaHotScriptCuts`, `VitaBossScriptCuts`, `VitaArenaScriptCuts`: zero-alloc per-instance caches, write-on-change guards, and throttle cuts across hot arena/boss scripts (`ColliderTrigger`, `AroundPoint`, `AnimatorController`, `CameraSync`, `PlayerHud`, `CanvasIdleDisabler`, `BezierCurve`, `_2dxFX_Liquid`, `CinemachineBrain`, `LightFlash`, `FocusItem`, `TreeRootLine`, `Combustion_Debuff`, `SpriteSync`, `SortOrder`, `PlagueRoot`, `Fmod_DistancePanObjects`, `Mirror`, `MaterialPropertyAnimator`, `USprite`).
  - `VitaChainBones` + `SpriteSkin`: 2D affine fast path and shared pose handoff for Queen's `WhiteLine` bone chains.

## Vita 60 fps scoreboard

- **Static & pre-playtest audit (`tools/audit_game.py`, `tools/preflight_sweep.py`):**
  - `python -I tools/preflight_sweep.py --suite static,icalls --out-dir work/preflight` runs static asset/shader/RT/prefab/timeline/SpriteShape audits + macro-aware Vita icall gap checks against `tools/icall_allowlist.json`.
  - `--suite perf` / `--suite visual` score rolling 1-second frame/audio telemetry and 960×544 visual diffs (SSIM, worst-region crops, edge sharpness, black-box detector).
- **Phase-complete fight bench (`tools/bench_phases.py`):** Runs all 14 boss fights through every boss phase, attack-cover cycle, full kit, and death segment (`RADICAL_GAME_BENCH_PHASES=30:5`; [fights.md](fights.md)), scoring each fight by its worst phase (`dropped/min`, 1% low, `frame_ms` p99, `gpu_wait`, own work, and `draw-log.tsv` effect coverage).
- **Whole-game stress sweeper (`tools/vita_whole_game_sweep.py`):** Runs all boss arenas and heavy rooms unattended on PC Vita-emulated mode (`--mode pc`) or real Vita (`--mode vita --host <host>`, screen-off under per-console lock) into one ranked bottleneck scoreboard.
- **Console headline (real PS Vita, `444/222/166 MHz`, precompiled GXPs, real time — see [vs-unity.md](vs-unity.md) for head-to-head Unity 2018.2 data):**
  - **Standard real-time fights (9 arenas):** **52.6–59.9 fps** (median **59.8 fps**, `p99` 17–35 ms in 7 of 9 arenas), **59.9 fps** in `NamelessChurch`, **59.8 fps** on `TitleMenu`, **44.5 s** boot to title.
  - **Subsequent optimizations landed after the Dec 12 baseline:** verified scene cuts (`PlagueRootLevel` load `44.4 s -> 13.8 s`), cropped/batched fire + shader opts (`AllIn1`, `WaterCaustic`, `Hovl`, `Fire_BakedNoise`), 2D affine `VitaChainBones`/`SpriteSkin` handoff, FMOD env-stream/per-instance/open-rate budgets, universal `Instantiate` cuts, and multi-boss/arena CPU cuts.
