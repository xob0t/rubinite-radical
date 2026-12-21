# Rubinite on Radical — Technical Plan

Architecture and milestone plan for bringing **Rubinite** (Steam build `27284952`, game version `8e49ae2`, Unity `6000.3.23f1`, Mono, Built-in Render Pipeline) to PC and PS Vita on [Radical](https://github.com/xob0t/radical), reusing game knowledge and MIT-licensed components from `xob0t/rubinite-vita`.

Synthesized from three independent read-only audits of the Steam install, `rubinite-vita`, and `radical` (`main`).

> **Goal:** Playable Rubinite on real PS Vita hardware with zero Unity runtime/IL2CPP (`dn2cpp` clean-room AOT + open `vitasdk`), hitting a **locked 30 fps (`p95 < 33 ms`) exit gate** across all fights and hub with **60 fps stretch targets per fight** — while landing the generic 2D Unity engine subsystems in `xob0t/radical` needed for modern Unity 2D games (including Hollow Knight afterward).

## Where it stands (2026-12-11)

Sections 1–4 below are the plan as first written. They're kept as history, with notes on what has since landed. The census figures in section 1 come from Steam build `26734516`; the game pack and the routes are pinned to `27284952`.

- **Pipeline:** Radical builds the game's own Mono IL (`"scripting": "mono"` in [recovered/game-pack.json](../recovered/game-pack.json)) into a `dn2cpp` `GameAssembly.dll` for PC and an ARMv7 VPK for the Vita. Rewind isn't involved. The replacements in section 1 are the pack's `assemblies` entries and its `forbid` lists.
- **PC:** the story/tutorial route and the fourteen boss fights play through. Each fight has a `RADICAL_FIXED_DT=50` win route in `tools/reference-capture/routes/`, and all fourteen are in Radical's gate full tier ([fights.md](fights.md), [reference-capture.md](reference-capture.md)).
- **PS Vita:** Rubinite runs on Vita3K and on real consoles, from `TitleMenu` through the tutorial, the map, the church hub and the fourteen fights. Shaders are precompiled, textures substituted and the pad is native, and there's a LiveArea. The latest console measurement is [batched bench #5](vita.md#batched-bench-5-all-18-scenes-with-stutter-radical-2d0f5dc--rubinite-radical-ddbbee0-2026-12-11): every scene runs at 55–60 wall fps, eleven of the fourteen fights at 58.8 fps or better. The [60 fps scoreboard](vita.md#vita-60-fps-scoreboard) tracks what's left.
- **Active work:** Vita stutter and frame time in the slowest scenes (`PlagueRootLevel`, `DarkRubyLevel`, `EyesTreeLevel`), Vita memory ([vita-memory-budget.md](vita-memory-budget.md)), and PC parity with reference captures of the real game.

---

## 1. Verified Game Profile (Steam Build `26734516`; pins below are `27284952`)

### Engine, Scripting & Render Pipeline
- **Unity version:** `6000.3.23f1` (stripped serialized format `v22`, `m_EnableTypeTree = False`, target `StandaloneWindows64`, D3D11/D3D12).
  - **Real `6000.0 → 6000.3` deltas:** introduces `UnityEngine.EntityId`; `Physics2DSettings.m_PhysicsLowLevelSettings`; `SpriteRenderer`/`SpriteMask` `m_ForceMeshLod` & `m_MeshLodSelectionBias`; `Shader.m_AssetLocalIdentifierInFile`; `AnimatorController` `m_EntityIdValues`; `PlayerSettings` hits EOF under UnityPy's `6000.3.20f1` TPK (fallback to `app.info`).
  - **Already handled / non-risks:** `TimeManager` rational timestep (`2,822,399 / 141,120,000` s) is already implemented in Radical (`runtime/serialize/classes.cpp:216-232`; the game also overwrites `fixedDeltaTime = 0.016` per frame). `AnimationClip` TPK layout is identical between `6000.0` and `6000.3` (`curveCount + discreteCurveCount + dense + const` verified exact across all 2,114 clips), and there are **0 `AnimationEvent`s** across all 2,114 clips.
  - **Icall drift:** 264 of Radical's 278 icall names remain in `6000.3`, while 5 Unity icalls were removed (`AudioSource.set_resource_Injected`, `Material.CreateWithString`, `Matrix4x4.TRS_Injected`, `Quaternion.AngleAxis_Injected`, `Application.get_isEditor`). All parameter signatures must be re-checked against `6000.3`.
- **Scripting backend:** **Mono** (`MonoBleedingEdge/EmbedRuntime/mono-2.0-bdwgc.dll`). Real .NET IL ships in `Rubinite_Data/Managed/` — **no Rewind IL decompilation needed**.
- **Render pipeline:** **Built-in Render Pipeline (BiRP)** — *not* URP (`m_CustomRenderPipeline` is null; `Unity.RenderPipelines.Universal.Runtime` is absent; 127 `Unity.RenderPipelines.Core.Runtime` objects are only from an unused Rendering Debugger prefab and can be dropped).
  - Lighting uses BiRP multi-camera composition: `LightMaskCamera` renders light-mask sprites into an `R8` `LightingMap` `RenderTexture`, composited by `AmplifyColorEffect` (`Assembly-CSharp-firstpass`), plus PPv2 (`Unity.Postprocessing.Runtime`, off on Vita), `BlendModes` (`GrabPass`), `2DxFX`, `AllIn1SpriteShader`, and 22 BiRP `Shader Graphs/*`.
- **Steam install note:** The local Steam folder contains a Doorstop mod (`winhttp.dll`, `doorstop_config.ini`, `RubiniteUltrawideHook.dll`). Pinned game hashes still match, but any reference capture via `Rubinite.exe` will run that mod unless disabled.

### Build Identity Pins (Steam Build `27284952`, 2026-12-10)

The census figures in this section were taken on build `26734516`. Build `27284952` changed `Assembly-CSharp.dll` (Spanish (Latin America) `es-US` in the language switches, localized frame-rate labels in `GraphSettingPaper`), `resources.assets`, `globalgamemanagers`, every `level*` and `sharedassets*` file, `lib_burst_generated.dll` and `boot.config`; nothing else in `Managed/` changed.

| File | Size (bytes) | SHA-256 |
|---|---:|---|
| `Rubinite.exe` | 667,136 | `de38d30eed704ee54da12a52d8c59cee2b056bceedade1c1f51d4bcce357fe2f` |
| `UnityPlayer.dll` | 36,730,288 | `6aaaa964ebb34fb3d72f14288729e64002e3b917062e313a3452f73a2a9c4cba` |
| `Rubinite_Data/globalgamemanagers` | 3,808,420 | `e0573fed9a99dbddf158931ed4c24b3ed297ef3ec70039e49698784cc211af4c` |
| `Rubinite_Data/Managed/Assembly-CSharp.dll` | 1,359,872 | `c81154ff35bb3ed11a1a7a52085a5a871f349054597f562edda00e2bea2b19d6` |
| `Rubinite_Data/Managed/Assembly-CSharp-firstpass.dll` | 652,800 | `0d4fb0ec38cd265b259c5b6b950efc78d9cb7b466d3e83c5912e0589dcb86a0a` |

### True Active Assembly Closure (From Scene `MonoScript`s + References)
Of 179 DLLs in `Rubinite_Data/Managed/`, 51+ are unstripped/unused packages. Seed reachability from serialized `MonoScript`s, `RuntimeInitializeOnLoads.json` (**62 entries** across all 5 load types `4→2→3→1→0`), persistent `UnityEvent`s, and reflection targets:
- **Core game & active plugins kept:** `Assembly-CSharp`, `Assembly-CSharp-firstpass` (includes `I2.Loc`, `AmplifyColorEffect`, `BlendModes`, `2DxFX`), `PugTool`, `RubyTextMeshPro`, `AllIn1SpriteShaderAssembly`, **`UnityEngine.UI`** (35,310 serialized instances!), **`Unity.InternalAPIEngineBridge.004`** (referenced by TMP), `Unity.TextMeshPro`, `UniTask` (~71 reachable `async` methods across game + UniTask), `Cinemachine`, `FMODUnity` (thin C# shell only; P/Invokes redirected to MIT shim), `DOTween`, `Unity.Timeline`, `Febucci.TextAnimator.Runtime`, `Unity.2D.Tilemap.Extras`, `Sirenix.OdinInspector.Attributes`.
- **Empty / unreferenced DLLs excluded:** `UniTask.Linq` (287 async state machines, 0 incoming refs), `UniTask.DOTween` (0 methods), `UniTask.TextMeshPro` (0 incoming refs), `AmplifyColor` (0 methods), `Coffee.UIParticle.R` (0 methods), `FMODUnityResonance` (0 refs/instances), `Unity.2D.PixelPerfect` (0 instances), `Unity.RenderPipelines.Core.Runtime` (only unused Rendering Debugger prefab).
- **Replaced / stubbed at the port level (eliminates massive engine & `dn2cpp` complexity!):**
  - **`Newtonsoft.Json.dll` (676 KiB, ~100+ MB generated C++):** **Dropped completely.** Audited across the entire game: only 16 call sites in `DataSaver.cs` and `ChallengeSave.cs` (plus 1 in stubbed `BugReporter.cs`) for **7 concrete DTOs** (`GameData`, `SettingData`, `DataSaver.FlagsBundle`, `GameFlagBase<bool/int/float/string>.Data`). Replaced by `recovered/compat/RubJson.cs`, a clean-room typed reader/writer for those seven DTOs (about 1,400 lines, most of them per-field code) — zero reflection, zero DLR/`DynamicProxy`, zero `MakeGenericType`, 100% PC JSON save compatible.
  - **`SaveCrypto` (`Aes.Create`):** Replaced by `recovered/compat/RubSaveCrypto.cs` (pure-C# T-table AES-256-CBC + PKCS7 with `ENC1:` format parity and plaintext fallback on `Decrypt`) — zero `System.Security.Cryptography` needed. Per-path write coalescing (`DataSaver.WriteEncrypted` / `AtomicWriteAllText`) is enabled on both PC and Vita builds (skipping unchanged writes while the file exists on disk).
  - **`Unity.Postprocessing.Runtime` (PPv2, 156 KiB):** **Replaced at port level** by `recovered/postprocessing/`, which blends the volumes and draws the effects Rubinite uses with the game's own shaders, without command buffers. On the Vita it draws only the vignettes, as one alpha-blended quad. Radical still doesn't implement Unity's `CommandBuffer` subsystem.
  - **`Unity.2D.SpriteShape.Runtime`:** **Replaced** by `recovered/compat/spriteshape`, the shipped classes' serialized fields and a pure-C# generator (fill and edge bands for the 109 static shapes) that writes into Radical's `SpriteShapeRenderer` through the standard SpriteShapeModule API (`GetChannels`/`GetSegments`/`Prepare`); no native `SpriteShapeUtility`.
  - **`Unity.2D.Animation.Runtime`, `Unity.Burst`, `Unity.Collections`, `Unity.Mathematics`, `Unity.2D.Common.Runtime` (~1.6 MiB + `lib_burst_generated.dll`):** **Dropped completely.** The 12 Queen `WhiteLine` sprites (`SpriteSkin`) use a pure-C# stand-in, `recovered/compat/spriteskin/SpriteSkin.cs`, which replaces `Unity.2D.Animation.Runtime`. It deforms on the CPU in `LateUpdate` and draws through a child `MeshRenderer`, so Radical needs no native `SpriteRendererDataAccessExtensions`.
  - **`InControl.dll` (577 KiB + 16 native P/Invokes):** Kept and patched by `Platform` + `VitaInput` (native `InControlNative`/`XInputInterface` P/Invokes stripped/stubbed, MIT `RubVitaInputDevice` injected over `UnityEngine.Input`).
  - **`Coffee.UIParticle` (319 instances):** Replaced by `recovered/compat/uiparticle/UIParticle.cs`, which bakes its particle systems into the canvas with `ParticleSystemRenderer.BakeMesh` (Radical implements that, `runtime/bindings/particles.cpp`). It was a stub during M1–M2.
  - **`VideoPlayer` (8 tutorial clips):** Port-level still-frame/sprite shim — zero native H.264 `VideoPlayer` needed in Radical.
  - **Store / telemetry / Windows hacks:** Stub/drop `com.rlabrecque.steamworks.net`, `Mixpanel`, `DiscordWebhook`, `BugReporter`, and **`ProtonQuitCrashFix.Apply`** (`kernel32.dll` live-code patcher — stub from day 1 on both PC and Vita!).

### Native P/Invokes (`ImplMap` Audit)
| Managed DLL | Native Module | Imports | Port Action |
|---|---|---:|---|
| `Assembly-CSharp.dll` | `kernel32.dll` | 6 | **Stub `ProtonQuitCrashFix.Apply`** (type 3 `RuntimeInitializeOnLoad`). |
| `FMODUnity.dll` | `fmodstudio` | 583 | Redirect 124 active calls to MIT `FmodNative.cs`; stub rest returning `RESULT.OK`. |
| `InControl.dll` | `InControlNative`, `XInputInterface*` | 16 | Replace native backend with MIT `RubVitaInputDevice` over `UnityEngine.Input`. |
| `com.rlabrecque.steamworks.net.dll` | `steam_api64`, `sdkencryptedappticket64` | 955 | Stub in platform pass; route `SteamUserStats.SetAchievement` to `Radical.Trophy.Unlock` on Vita. |

### Data, Audio, Scene & Shader Census
- **`Rubinite_Data/`:** `4,001.49 MiB` total (`51` scenes = `140.5 MiB`, `51` `sharedassets*` = `263.4 MiB`, `46` `.resS` streaming blobs = `3,097.2 MiB`, `17` FMOD `.bank` files = `211.3 MiB`). Of 319 `Resources` entries, **315 live in `resources.assets`** (including `ApplicationCore`, `I2Languages`, `GameSetting`).
- **Audio (FMOD Studio 2.3.8 — verified decodable!):** All **1,638 subsounds** across 16 `.bank` `SND ` chunks (`align_up(SND+8, 32)`) are **FSB5 Codec 15 (FMOD Vorbis) at 48 kHz** using **4 Vorbis setup CRCs**, ALL four of which were verified to reconstruct and decode error-free with `libvorbis 1.3.7`:
  - `Q=0.30` → stereo `0xc4c30a29` (832x) and mono `0x355295ca` (12x)
  - `Q=0.52` → stereo `0x20591e7a` (764x) and mono `0xd6e0bbd4` (30x)
  - Raw decode overshoots declared length by 144–656 frames (keep Radical's sample-count clamp). Only 14 loop chunks exist (FMOD loops via timeline regions); many subsounds have `tbl=0` (no seek table).
- **Textures (`1,892` `Texture2D`, ZERO `SpriteAtlas` objects!):** `RGBA32` (1,284), `BC7` (193), `DXT5` (173), `RGB24` (88), `Alpha8` (84 — incl. 8192² `Cubic_11_1` font atlas), `DXT1` (44), `DXT5Crunched` (25), `DXT1Crunched` (1). Every `Sprite` references its texture directly via `Sprite.m_RD`.
- **Shaders (`290` `Shader`, D3D11 DXBC):** Static materials use **63 shaders across 197 `(shader, keyword)` combinations** (`AllIn1SpriteShader` alone has 130 keyword sets across 216 materials; `2DxFX/GrassFX` 184; `Sprites/SpriteHDR` 76), plus runtime `BlendModes` (1,688 effects) and `2DxFX` materials.
- **Actual component & animation targets across all 51 scenes (`728,028` objects, 75 ClassIDs):**
  - **UGUI:** 23,423 `Image`, 1,697 `Mask`, 1,949 layout groups, 1,372 `ContentSizeFitter`, 1,084 `Button`, 1,064 `EventTrigger`, **153 legacy `UI.Text`** (requires `TextGenerator` + dynamic `Font` rasterization — not just pre-baked TMP!), 3 `TMP_InputField`.
  - **2D Rendering & VFX:** 64,291 `SpriteRenderer`, 14,334 `Sprite`, 1,551 `SpriteMask`, 2,091 `MeshRenderer`, 185 `MeshFilter`, 109 `SpriteShapeRenderer`, 82 `Tilemap`/`Renderer`, 6,789 `ParticleSystem`/`Renderer` (+ 319 `Coffee.UIParticle` needing `ParticleSystemRenderer.BakeMesh`), 739 `TrailRenderer`, 73 `LineRenderer`.
  - **Animation & Timeline:** 9,569 `Animator`, 2,114 `AnimationClip`, 233 `AnimatorController`, 34 `OverrideController`, 274 `PlayableDirector`, 2,154 activation clips, **926 `AnimationTrack`s**, 223 `FMODEventTrack`s, 7 `SignalReceiver`s.
    - **Animation binding targets:** `SpriteRenderer` (7,576), `Transform` (4,716), `GameObject.m_IsActive` (4,523), **`MonoBehaviour` fields by path hash (2,384)**, **`BoxCollider2D` (663) & `CapsuleCollider2D` (172)** (must rebuild collider shapes when animated!), `RectTransform` (400), **material properties (728)**, 1,191 baked sprite swaps (using `pptrCurveMapping`, empty outer `m_PPtrCurves`), 432 root-motion curves.
  - **Physics2D (3D physics unused):** `Physics2DSettings` (simulation mode `0`, 8/3 solver iterations, layer matrix, `autoSyncTransforms=false`), 1,541 `Rigidbody2D` (only the player is dynamic; hits are masked `Overlap`/`Raycast`/`Cast`), 2,315 `BoxCollider2D`, 1,749 `PolygonCollider2D`, 801 `CircleCollider2D`, 257 `CapsuleCollider2D`, 571 `CinemachineConfiner2D` (reads collider paths), 13 `PlatformEffector2D`.
  - **Audio:** 16,278 `StudioEventEmitter`, 223 `FMODEventTrack`, 236 `FMODEventPlayable`.

---

## 2. Reused Knowledge & MIT Components from `rubinite-vita`

> **CRITICAL LICENSE BOUNDARY:** Copy/adapt **only** standalone MIT files authored in `rubinite-vita`. **NEVER** copy:
> - Anything from `vita-port-kit` (`kit:*`, GPL-3.0);
> - `compat/Diag.cs`, `Saves.cs`, `Gc.cs`, `ApiShims.cs`, `ProbeFiles.cs` (they are `partial` halves of GPL `kit:` files — strip `Diag` deps when porting `Autoplay.cs`!);
> - `kit:compat/Video.cs`, `tools/downgrade/patches/uscsandbox-*.patch`, or `assetripper-*.patch` (GPL-3.0).

### MIT Components & Rules to Reuse (with attribution)
1. **FMOD Studio 2.3.8 Replacement:** `fmod_bank.py`, `fmod_rules.py` (exporting `events.json` only — no WAV transcoding), `FmodNative.cs`, `FmodRuntime.cs`, `FmodInstance.cs`. Scope is frozen at the cues the game uses: no general FMOD Studio runtime; tricky cues get pre-unpacked sounds or simple cue rewrites (`AGENTS.md`, "FMOD shim scope").
2. **Input & Menus:** `compat/Input.cs` & `rewriter/Input.cs` (`RubVitaInputDevice`), `compat/Menus.cs` & `rewriter/Menus.cs` (`VitaSettingsMenu`, `PlotWalkArrives`).
3. **Game Bugs & IL/Lock Optimizations:**
   - `TalkNodeListenerFirst` (Witch/cutscene dialogue deadlock), `RouteForceFriction` (knockback friction >62.5 ms), `PlotWalkArrives` (MirrorRoom snag), `ProtonQuitCrashFix` stub.
   - `TrimUniTaskRecursion`, `TrimUniTaskWhenAll` (note: `TrimJsonConverters` / `TrimJsonDynamic` are no longer even needed once `Newtonsoft.Json.dll` is replaced by the 7-DTO typed JSON serializer!).
   - `rewriter/Locks.cs` & `compat/Locks.cs` (`ElideMainThreadLocks` — Rubinite takes 150–220 locks/frame, mostly `SingletonPrefab<T>.Instance`, and `dn2cpp`'s `Monitor` takes a striped mutex + `unordered_map` + monitor mutex!).
4. **Performance & Memory Blueprint:** `compat/BlendModesVita.cs` (Switch no-grab shaders), `Fire_BakedNoise`, `WaterCaustic` off, `Perf3`/`Perf4` (`RestoreSwitchCuts`), `Perf9.cs` (physics pair/layer culling), `compat/Render.cs` (static sprite batching), `scene_rules.py` (prunes 199k inactive objects), `font_rules.py` (`Cubic_11_1` 8192² & Korean atlas trimming), `FrameCosts.cs` (`-rub-bench`), `perf_survey.py` / `render_survey.py` / `memory_budget.py`, `docs/performance.md` measurement protocol.
5. **Managed Stand-ins:** `standins/SpriteShape.cs` & `standins/SpriteSkin.cs` eliminate Burst/Collections/Mathematics. *Done:* `recovered/compat/spriteshape/` generates the shapes' geometry in C#, and `recovered/compat/spriteskin/` deforms the skinned sprites in C#, so Radical needs neither `SpriteShapeUtility.Generate` nor `SpriteRendererDataAccessExtensions`.
6. **Verification Harness:** `Autoplay.cs` (with `Diag` calls stripped), `MultiRun.cs`, `GameSpeed.cs` (`speed=`), `SpeedRef.cs`, `Phases.cs`.
7. **LiveArea & Trophies:** `port.toml` LiveArea recipe (`title_id = RUBI00001`, `short_title = Rubinite`), `AchievementManager` → `Radical.Trophy.Unlock` + `TROPHY.TRP`.

*(Unity 2018.2 downgrade fixes NOT needed in Radical: `GenericFields`, `ParticleDefault`, RT format fix, `SpriteBlockNull` — though Radical's `SpriteRenderer` must natively keep `_MainTex` on `SetPropertyBlock(null)`.)*

---

## 3. Engine Architecture Decisions

1. **PC Development Backend (`dn2cpp --arch x64` primary, optional Mono census driver):** *Done.* Radical's `tools/recovered/build.py` builds direct-Mono packs, and its `dn2cpp` x64 stage builds `GameAssembly.dll`. The PC host takes that build through a backend-aware `radical-manifest.txt` with no `global-metadata.dat`.
   - Promote `tests/dn2cpp/test_dn2cpp_bridge.py`'s MinGW `GameAssembly.dll` build into `tools/recovered/build.py` + `hosts/pc/main.cpp` (backend-aware manifest, no IL2CPP `global-metadata.dat` required) so PC and Vita share **one** scripting ABI (`dn2cpp`).
   - Optionally keep a thin 1-file PC `mono-2.0-bdwgc.dll` loader shim during M0.1–M0.2 *only* for instant first-call icall census and reference WAV capture (via shipped `fmodstudio.dll`), while running `dn2cpp` parity weekly and switching fully to `dn2cpp --arch x64` once TitleMenu boots.
2. **Zero-Transcode Multi-Subsound FSB5 Audio (with Vita CPU gate in A0):** *Done.* Radical's audio opens one subsound of a `.bank` (`audio::create_fsb5_clip`) and exposes `Radical.Audio.CreateFsb5Clip`. The port's FMOD shim plays the game's events through it.
   - Extend `runtime/audio/fsb5.cpp` for bounded RIFF/FSB5 slice reads + cached subsound index (never load 114 MiB `Master.bank` whole!), bake/verify the 4 reconstructed Vorbis setup headers, wire `AudioSource.pitch` and `SetScheduledEndTime` to `mixer.cpp` (already implemented in the mixer!), and expose `Radical.Audio.CreateFsb5Clip(bankPath, subsoundIndex, stream)`.
   - Benchmark concurrent 48 kHz Vorbis decode CPU and `tbl=0` seek latency on the console in A0; add a small decoded-SFX cache or ADPCM fallback if concurrent Vorbis CPU spikes.
3. **Hybrid Vita Shader Pipeline (for 197+ `(shader, keyword)` combinations):** *Today:* Radical's built-in Cg covers the Unity built-ins. The game's other shaders are Cg programs written by hand from their DXBC in `recovered/cg/cg-programs.txt` ([vita.md](vita.md#shaders)), precompiled to GXP at build time. The HLSLcc → Cg emitter below hasn't been written.
   - Hand-written Cg in Radical for Unity built-ins (`Sprites/Default`, `UI/Default`, TMP SDF, Particles, `BlitCopy`, `Internal-Colored`).
   - Clean-room MIT **HLSLcc → Cg** emitter for the long tail (`AllIn1SpriteShader`, `2DxFX`, `Shader Graphs`, `AmplifyColor`), verified by compiling its output on PC with `D3DCompile` and pixel-diffing against shipped DXBC, incorporating `rubinite-vita`'s known `psp2cgc` rules (`INTERP`→`TEXCOORDn`, named-cbuffer uniforms, `asint`/`uint` noise hashes, `SV_POSITION`→`WPOS`, loop counters). Never touch GPL `USCSandbox`.
   - Port-side Vita swaps for GPU killers (`Fire_BakedNoise`, `WaterCaustic` off, Switch no-grab `BlendModes`).
4. **Whole-Texture Serialized `Texture2D` Substitution:** *Done* (Radical's `docs/texture-subst.md`; [vita.md](vita.md#textures)).
   - Intercept `Texture2D::load_source` before `.resS` reads using a versioned source keyed by `(build, asset_file_id, path_id)` — keeping logical dimensions, tight `Sprite.m_RD` UVs, tiled UI, mip/wrap, and TMP `Alpha8`/`R8` swizzling intact. Gate GXM `R8` render targets (`LightingMap`) and stencil (`SpriteMask` / uGUI `Mask`) explicitly.
5. **Radical Engine Scope (trimmed to core reusable 2D Unity pillars, ordered by leverage):**
   `Object/Lifecycle/Serialization` → `uGUI/RectTransform/Text+TMP` → `Sprites/Masks/Materials/RTs` → `Animator (incl. managed fields, colliders, MPB, root motion)` → `Box2D Physics2D` → `PlayableDirector/Timeline` → `Particles/Trail/Line` → `Audio scheduling/FSB5` → `Hybrid DXBC→Cg + Serialized Texture2D Pack`. *(No `CommandBuffer`, no `VideoPlayer`, no `BakeMesh` on the critical path, no `SpriteShape`/`SpriteSkin` native C++, no `Newtonsoft`/DLR/crypto in `dn2cpp`.)*

---

## 4. Milestone Roadmap (Fast Gates + Early Vita Hardware Check)

### Track M0 — Runtime Proof, Direct-Mono Pipeline & Boot to `TitleMenu` (PC)
*Done:* direct-Mono packs and the `dn2cpp` x64 build are in Radical's pipeline, and the game boots through `level0` to `TitleMenu` and on into play.
- **M0.1 (PC icall census + `6000.3` loader):** `"scripting": "mono"` in `tools/recovered/pack.py` & `build.py` (skip Rewind; build `dn2cpp --arch x64` `GameAssembly.dll`); `6000.3` `PlayerSettings` `app.info` fallback + `TagManager` sorting layers; icall signature audit against `6000.3`; stub `ProtonQuitCrashFix.Apply` + Steamworks/Mixpanel/Discord.
- **M0.2 (Core Unity lifecycle + minimal `level0` boot):**
  - `RuntimeInitializeOnLoads.json` filtered dispatch (`4→2→3→1→0`), full `PlayerLoop` tree (`UniTask` + `Combustion_Debuff` pre-particle hook), Coroutines, `Object.Instantiate` (deep clone + internal `PPtr` remap), `ScriptableObject` lifecycle + `ISerializationCallbackReceiver`, real `DontDestroyOnLoad` + multi-scene load/unload + scene-scoped queries, `managed_fields.cpp` additions (`AnimationCurve`, `Gradient`, `RectOffset`, `Matrix4x4`, `PropertyName`, `ExposedReference<T>`, `[SerializeReference]`, write path for `JsonUtility.ToJson`), `SendMessage`/`Invoke(string)`, global `execution_order`.
  - Minimal `PlayableDirector` (time + `ActivationTrack`) + persistent `UnityEvent` listener binding (`CutSceneController` — `level0` runs 3 `PlayableDirector`s before `TitleMenu`!).
  - **Gate:** Genuine boot of `level0` (`GameStartup`) issues `LoadScene(1)` (`TitleMenu`) with 0 exceptions, `ApplicationCore` survives transition, and unloaded objects disappear from queries.

### Parallel De-Risk Tracks (Run Alongside M0!)
*Done:* the typed JSON saves (`RubJson.cs`), `TrimUniTask*` and `ElideMainThreadLocks` (`recovered/passes/RubiniteFixes.cs`) and the multi-subsound FSB5 reader are in, and the ARMv7 VPK runs on the console.
- **Track D0 (`dn2cpp` x64 + ARMv7 Vita Gate):**
  - Update `RadicalBackend.cs` for multi-assembly rooting, `UnityEngine.UI` + all missing MonoBehaviour/Physics2D/UI/Animation/Playable messages, scene/IL name scanner for `UnityEvent`/`SendMessage`/`Invoke`/`DOTween`/`PugTool` reflection roots, plus `TrimUniTask*` and the port's typed 7-DTO JSON save serializer (dropping `Newtonsoft.Json.dll` completely!).
  - **Executable gates:** (1) 0 `dn2cpp` refusals + triaged `reflection-unrecognized.tsv`; (2) `UniTask` PlayerLoop + typed JSON save round-trip (plaintext & optional pure-C# AES-256-CBC `ENC1:` PC save import) + `I2.Loc` culture switch + `UnityEvent` (0-arg & object-arg); (3) ARMv7 `eboot.bin` `.text` size measured + `-rub-bench` microbenchmark VPK run on the console (lock, `GetComponent`, interface/generic calls, GC pause) to verify `ElideMainThreadLocks`.
- **Track A0 (Audio Gate):**
  - Multi-subsound RIFF/FSB5 offset reader in `fsb5.cpp` + `AudioSource.pitch` / `SetScheduledEndTime` + `Radical.Audio.CreateFsb5Clip`.
  - **Gate:** All 1,638 subsounds decode with sample-accurate length clamp; seek & loop-region test passes; concurrent Vorbis CPU benchmark run on the console.

### M1 — `TitleMenu` Logic & Rendering (PC)
*Done.*
- **M1.1 (Headless logic first):** Port MIT `RubVitaInputDevice` (`InControl`), `Menus.cs`, `Fonts.cs`; input script navigates `TitleMenu` → New Game → Intro/Prologue with 0 exceptions.
- **M1.2 (2D & UI rendering):** `Sprite`, `SpriteRenderer` (keeping `_MainTex` on `SetPropertyBlock(null)`), `SpriteMask`, `MeshRenderer`/`MeshFilter`, `Tilemap`/`Renderer`/`Grid`, Crunch texture decode + native `R8`/`A8`, `RectTransform`, `Canvas` (`willRenderCanvases`), `CanvasRenderer`, `CanvasGroup`, TMP SDF + **legacy `UI.Text` (`TextGenerator` + dynamic `Font`)**, multi-camera `R8` `LightingMap` + `AmplifyColorEffect` LUT (PPv2 & particles off initially).
- **Gate:** `TitleMenu` (18,242 objects) renders cleanly on PC (`RADICAL_RENDER_SHOT`), zero magenta shaders, navigates Start/Settings/Quit cleanly.

### M2 — First Playable Boss Fight (`GhostLevel` → `BeastLevel`) + First Vita Hardware Fight Gate
*Done:* both fights have PC win routes, and both run on the console ([vita.md](vita.md#vita-60-fps-scoreboard)).
- **Generic Engine (`xob0t/radical`):**
  - **Box2D v2.4 (`runtime/physics2d/`):** `Physics2DSettings` (`autoSyncTransforms=false`, 8/3 iters, layer matrix), `Rigidbody2D`, `Box`/`Polygon` (validating concave/self-crossing paths)/`Circle`/`CapsuleCollider2D`, `PlatformEffector2D`, queries (`Raycast`/`Overlap*`/`Cast`), `OnTrigger*2D`/`OnCollision*2D`.
  - **`AnimationModule`:** `6000.3` `AnimationClip` (incl. baked `pptrCurveMapping` sprite swaps, **2,384 MonoBehaviour field curves**, **collider shape curves**, **material property curves**, **root-motion `Animator.velocity`/`OnAnimatorMove`**), `AnimatorController`/`OverrideController`, blend trees.
  - **`DirectorModule`:** Full `PlayableGraph` (`AnimationTrack`s, `CinemachineShot`, `FMODEventTrack`, `SignalTrack`, `m_ExposedReferences`).
  - **VFX:** `ParticleSystem` + `Renderer`, `TrailRenderer`, `LineRenderer` (`Coffee.UIParticle` stubbed until optional M4 polish).
- **Port Repo (`xob0t/rubinite-radical`):**
  - Port MIT FMOD shim (`FmodNative`/`FmodRuntime`/`FmodInstance` + `events.json`), MIT bug fixes (`TalkNodeListenerFirst`, `RouteForceFriction`, `PlotWalkArrives`), `VideoPlayer` stills, and **MIT `Autoplay.cs` (stripped of `Diag`)** right here in M2.
- **PC Gate:** **`GhostLevel` first** (only 197 active objects, 2 light masks) via `ApplicationCore.LoadLevel` — bot drops boss HP, `speed=` within 3% of real time, non-silent WAV mix, 0 exceptions; then `BeastLevel` + Timeline `AnimationTrack`s + particles.
- **Early Vita Hardware Gate (end of M2, NOT deferred to M4!):** Run textured `GhostLevel` on a physical PS Vita with early hybrid Cg shaders + whole-texture replacement; log `p50`/`p95`/`p99`, `speed=`, GC pauses, peak main/CDRAM, and audio underruns.

### M3 — Full Game Coverage on PC
*Boss fights done:* the nine below and five more (`PlagueLevel`, `CultLevel`, `GuardianLevel2`, `Witch_FirstRunLevel`, `DarkRubyLevel`) have win routes ([fights.md](fights.md)), and the `SpriteShape` and `SpriteSkin` stand-ins are in.
- Complete `Tilemap` edge cases, `SpriteShape`/`SpriteSkin` stand-in generators (Queen's `WhiteLine`), `SliceScreenCore` RT capture, scene-unload memory hygiene across all 51 scenes.
- Port MIT `MultiRun.cs` + `GameSpeed.cs` + `SpeedRef.cs` into `coverage/`.
- **Gate:** Automated PC coverage passes **all 9 bosses** (`BeastLevel`, `GuardianLevel`, `GhostLevel`, `EyesTreeLevel`, `MasterLevel`, `NestlingLevel`, `PlagueRootLevel`, `QueenLevel`, `WitchLevel`), `TutorialLevel` (lessons 1–5 → hub), `NamelessChurch` hub, `MirrorRoom` memory cutscene, `KingdomDoor`, and typed JSON save/reload roundtrip with 0 managed exceptions.

### M4 — Full PS Vita Hardware Polish, LiveArea & Trophies
*In progress:* the fights and hub run above the 30 fps floor on the console ([bench #5](vita.md#batched-bench-5-all-18-scenes-with-stutter-radical-2d0f5dc--rubinite-radical-ddbbee0-2026-12-11)). LiveArea (`recovered/livearea.json`, [vita.md](vita.md#livearea)) and native PS Vita trophies (`RUBI00001_00`, `trophies.lock`, `tools/rubinite_trophies.py`, `RubTrophies.cs`, [trophies.md](trophies.md)) are wired in both the CLI VPK build and the browser builder. Next: the 60 fps stretch in the slowest scenes, and memory.
- Complete hybrid DXBC→Cg shader pack + serialized `Texture2D` pack + MIT Vita perf presets (`BlendModesVita`, `Fire_BakedNoise`, `WaterCaustic` off, half-res RTs, `LightMaskCamera` throttle, `Perf9` physics culling, static sprite batching, 199k inactive object pruning, `Cubic_11`/`fusion-pixel` font atlas trimming).
- Boehm GC discipline: hold collector during fights, collect at scene loads (plus evaluate worker jobs for particles/animators/culling if needed to beat 30 fps → 60 fps).
- LiveArea (`RUBI00001`, `short_title = Rubinite`) and native `TROPHY.TRP` (`AchievementManager` → `Radical.Trophy.Unlock`).
- **Exit Gate on the console:** All 9 boss fights + hub + tutorial pass the `rubinite-vita` measurement protocol at **locked 30 fps (`p95 < 33 ms`)** minimum (with **60 fps stretch goal per fight**), beating the 2018.2 port's 18.8–39.3 fps baseline, 0 exceptions, 0 audio underruns, clean LiveArea promotion + trophies.
- *(Browser VPK builder shipped under `web/`; see [web-builder.md](web-builder.md).)*
