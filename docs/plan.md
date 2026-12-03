# Rubinite on Radical — Technical Plan

Architecture and milestone plan for bringing **Rubinite** (Steam build `26734516`, Unity `6000.3.23f1`, Mono, Built-in Render Pipeline) to PC and PS Vita on [Radical](https://github.com/xob0t/radical), reusing game knowledge and MIT-licensed components from `xob0t/rubinite-vita`.

> **Goal:** 60 fps playable Rubinite on real PS Vita hardware (`192.168.1.139`) with zero Unity runtime/IL2CPP (`dn2cpp` clean-room AOT + open `vitasdk`), plus a self-contained browser VPK builder — while landing the generic 2D Unity engine subsystems in `xob0t/radical` needed for modern Unity 2D games (including Hollow Knight afterward).

---

## 1. Game Profile (Measured from Steam Build `26734516`)

### Engine, Scripting & Render Pipeline
- **Unity version:** `6000.3.23f1` (serialized file format `v22`, `m_EnableTypeTree = False`, target `StandaloneWindows64`, D3D11/D3D12).
- **Scripting backend:** **Mono** (`MonoBleedingEdge/EmbedRuntime/mono-2.0-bdwgc.dll`). Real .NET IL ships in `Rubinite_Data/Managed/` — **no Rewind IL decompilation is needed**.
- **Render pipeline:** **Built-in Render Pipeline (BiRP)** — *not* URP (`GraphicsSettings.m_CustomRenderPipeline` is null; `Unity.RenderPipelines.Universal.Runtime.dll` is absent).
  - Lighting uses BiRP multi-camera composition: `LightMaskCamera` renders light-mask sprites into an `R8` `LightingMap` `RenderTexture`, composited by `AmplifyColorEffect` LUT post-pass, plus PPv2 (`Unity.Postprocessing.Runtime`), `BlendModes` (`GrabPass`), `2DxFX`, and 22 BiRP-targeted `Shader Graphs/*`.
- **App metadata:** `Cup Dog Games` / `Rubinite`, `gc-max-time-slice=3`, `build-guid=da028e0a7f9c4c06bbfea077a93a8eb3`.

### Build Identity Pins (Steam Build `26734516`)
| File | Size (bytes) | SHA-256 |
|---|---:|---|
| `Rubinite.exe` | 667,136 | `de38d30eed704ee54da12a52d8c59cee2b056bceedade1c1f51d4bcce357fe2f` |
| `UnityPlayer.dll` | 36,730,288 | `6aaaa964ebb34fb3d72f14288729e64002e3b917062e313a3452f73a2a9c4cba` |
| `Rubinite_Data/globalgamemanagers` | 3,808,004 | `1179ba1a49c69141fe07011e89cc8656001de7e020443e77aaf2f98143ce2596` |
| `Rubinite_Data/Managed/Assembly-CSharp.dll` | 1,359,360 | `5eae3b4bd0ea703c8978a1e63d9f65fdefb7fd4c1036b92e847f526813893f23` |
| `Rubinite_Data/Managed/Assembly-CSharp-firstpass.dll` | 652,800 | `0d4fb0ec38cd265b259c5b6b950efc78d9cb7b466d3e83c5912e0589dcb86a0a` |

### Managed Assemblies (`Rubinite_Data/Managed/`: 179 DLLs)
- **83** `UnityEngine.*` modules, **22** BCL (`mscorlib`, `netstandard`, `System.*`, `Mono.*`), **74** game/package DLLs.
- **51** of the 74 non-engine DLLs are unstripped editor/unused Mono packages (`Unity.VisualScripting.*`, `Unity.Services.*`, `Unity.RenderPipelines.*`, `MCPForUnity.Runtime`, `Sirenix.Serialization.*`, etc.) and are excluded from the build closure.
- **~23 active game & middleware DLLs:**
  - Game: `Assembly-CSharp`, `Assembly-CSharp-firstpass` (I2.Loc, BlendModes, 2DxFX), `PugTool`, `RubyTextMeshPro`, `AllIn1SpriteShaderAssembly`, `AmplifyColor`.
  - Middleware: `InControl`, `Newtonsoft.Json`, `UniTask` (+ `.DOTween`, `.Linq`, `.TextMeshPro`), `Unity.TextMeshPro`, `Cinemachine`, `FMODUnity` (+ `FMODUnityResonance`), `DOTween`, `Unity.Postprocessing.Runtime`, `Unity.Timeline`, `Febucci.TextAnimator.Runtime`, `Coffee.UIParticle` (+ `.R`), `Unity.2D.Tilemap.Extras`, `Unity.2D.PixelPerfect`, `Sirenix.OdinInspector.Attributes`.
  - Eliminated via MIT stand-ins: `Unity.2D.SpriteShape.Runtime`, `Unity.2D.Animation.Runtime`, `Unity.Burst`, `Unity.Collections`, `Unity.Mathematics`, `Unity.2D.Common.Runtime` (`lib_burst_generated.dll` not needed).
  - Stubbed store/telemetry: `com.rlabrecque.steamworks.net` (40 MemberRefs in `Assembly-CSharp`), `Mixpanel`, `DiscordWebhook`.

### Native P/Invokes (`ImplMap` Audit Across All 74 Non-Engine DLLs)
| Managed DLL | Native Module | Imports | Port Action |
|---|---|---:|---|
| `Assembly-CSharp.dll` | `kernel32.dll` | 6 | **Stub/no-op `ProtonQuitCrashFix.Apply`** (patches `UnityPlayer.dll` in memory on Proton/Windows!). |
| `FMODUnity.dll` | `fmodstudio` | 583 | Redirect 124 active calls to MIT `FmodNative.cs`; stub rest returning `RESULT.OK`. |
| `InControl.dll` | `InControlNative`, `XInputInterface*` | 16 | Replace native backend with MIT `RubVitaInputDevice` over `UnityEngine.Input`. |
| `com.rlabrecque.steamworks.net.dll` | `steam_api64`, `sdkencryptedappticket64` | 955 | Stub in platform pass; route `SteamUserStats.SetAchievement` to `Radical.Trophy.Unlock` on Vita. |

### Data, Audio, Texture & Shader Footprint
- **`Rubinite_Data/`:** `4,001.49 MiB` total (`51` scenes `level0..level50` = `140.5 MiB`, `51` `sharedassets*` = `263.4 MiB`, `46` `.resS` streaming blobs = `3,097.2 MiB`, `17` FMOD `.bank` files in `StreamingAssets/` = `211.3 MiB`).
- **Audio (FMOD Studio 2.3.8):** All **1,638 subsounds** across the 16 sample banks are **FSB5 Codec 15 (FMOD Vorbis) at 48 kHz** (1,596 stereo, 42 mono) using **only 4 distinct Vorbis setup CRCs**: `0xc4c30a29` (2ch, 832x), `0x20591e7a` (2ch, 764x), `0xd6e0bbd4` (1ch, 30x), `0x355295ca` (1ch, 12x). Only 7 serialized Unity `AudioClip`s exist.
- **Textures (`1,892` `Texture2D`):** `RGBA32` (1,284), `BC7` (193), `DXT5` (173), `RGB24` (88), `Alpha8` (84 — incl. 8192×8192 `Cubic_11_1` CJK font atlas), `DXT1` (44), `DXT5Crunched` (25), `DXT1Crunched` (1).
- **Shaders (`290` `Shader`, D3D11 DXBC):** `2DxFX*` (156), `BlendModes/*` (29), `Hidden/PostProcessing/*` (24), `Shader Graphs/*` (22), `Hidden/*` (21), `Game/*` (6), `TextMeshPro/*` (4), `AllIn1SpriteShader/*` (3), etc. Only ~40–60 are active in gameplay once PPv2 is off and `BlendModes` use no-grab variants.
- **Objects (`728,028` across 105 files, 75 ClassIDs):**
  - Core: `GameObject` (201,979), `MonoBehaviour` (162,803), `Transform` (152,208), `Camera` (604), `Material` (726), `Shader` (290).
  - 2D rendering: `SpriteRenderer` (64,291), `Sprite` (14,334), `SpriteMask` (1,551), `MeshRenderer` (2,091), `MeshFilter` (185), `SpriteShapeRenderer` (109), `Tilemap`/`TilemapRenderer` (82/82), `Grid` (31).
  - UI: `RectTransform` (49,771), `CanvasRenderer` (34,470), `Canvas` (2,456), `CanvasGroup` (70), `Font` (5).
  - Animation & Timeline: `Animator` (9,569), `AnimationClip` (2,114), `PlayableDirector` (274), `AnimatorController` (233), `AnimatorOverrideController` (34).
  - 2D Physics: `BoxCollider2D` (2,315), `PolygonCollider2D` (1,749), `Rigidbody2D` (1,541), `CircleCollider2D` (801), `CapsuleCollider2D` (257), `PlatformEffector2D` (13), `PhysicsMaterial2D` (1). (3D physics unused.)
  - VFX: `ParticleSystem` / `Renderer` (6,789 each), `TrailRenderer` (739), `LineRenderer` (73).
- **Unity API surface:** `2,516` distinct `UnityEngine.*` MemberRefs across 410 types / 27 modules (Radical currently implements ~278 icalls) and `34` `[RuntimeInitializeOnLoadMethod]` hooks (`CultureBootstrap`, `Combustion_Debuff`, `GrabPassSharer`, `RandomOffsetScheduler`, 14 `I2.Loc` targets, `UniTask.PlayerLoopHelper`, 5 `Cinemachine` modules, 2 `Coffee.UIParticle`).

---

## 2. Reused Knowledge & MIT Components from `rubinite-vita`

> **License rule:** Copy/adapt **only** MIT-licensed files authored in `rubinite-vita`. **Never** copy GPL-3.0 `vita-port-kit` (`kit:*`) files, `uscsandbox` patches, or `assetripper` patches.

1. **Managed FMOD Studio 2.3.8 Replacement (MIT):**
   - `fmod_bank.py` & `fmod_rules.py` — full RIFF `FEV` format `0x92` parser for all 16 banks + `Master.strings.bank` (966 events, 11 snapshots, 57 buses, 3 VCAs, 37 parameters, 1,931 instruments, 1,331 active clips, corner-split automation curves, opcode `0x03` stopping transitions, silent-track pruning).
   - `FmodNative.cs` (124 redirected `fmodstudio` P/Invokes), `FmodRuntime.cs`, `FmodInstance.cs` — sample-accurate 48 kHz timeline runner over Unity `AudioSource` (`PlayScheduled` / `SetScheduledEndTime`).
   - **Radical improvement:** Instead of decoding 1,331 clips to WAV/HEVAG, feed the `.bank` FSB5 Vorbis subsounds straight into Radical's native FSB5 mixer (`Radical.Audio.CreateFsb5Clip`) once the 4 Vorbis setup CRCs are verified!
2. **Managed Stand-ins Eliminating Burst/Jobs (MIT):**
   - `standins/SpriteShape.cs` (109 static shapes) and `standins/SpriteSkin.cs` (12 QueenLevel `WhiteLine` CPU-deformed sprites) drop `Unity.Burst`, `Unity.Collections`, `Unity.Mathematics`, and `lib_burst_generated.dll`.
3. **InControl Vita Pad & Input (MIT):**
   - `RubVitaInputDevice` over `UnityEngine.Input` (14 Vita buttons, L/R dual bumper+trigger bindings for Aiming/CriticalStrike, PS prompts, both sticks `0.2..0.9`, front-touch keyboard-switch suppression).
4. **Proven Game-Bug & Code-Size Passes (MIT):**
   - `TalkNodeListenerFirst` (fixes Witch/cutscene dialogue soft-lock when `ShowText` completes in 1 frame before `onTextShowed.AddListener`).
   - `RouteForceFriction` (framerate-invariant knockback decay in `RigidbodyTopdown.Process` preventing friction explosion >62.5 ms).
   - `PlotWalkArrives` (fixes MirrorRoom `DummyPlayer` snag 0.37 units short of target).
   - `ProtonQuitCrashFix` stub (prevents `kernel32` live-code patching).
   - `TrimUniTaskRecursion`, `TrimUniTaskWhenAll`, `TrimJsonConverters` (cuts generic depth-7 recursion and unused XML/DataSet/F# JSON converters — critical for `dn2cpp` compile time & `eboot.bin` size).
   - `VitaSettingsMenu` (hides Fullscreen/Resolution/FPS Limit/KB+Mouse rows on Vita; locks VSync).
   - Note: Unity 2018.2 downgrade workarounds (`RootMotion` without Avatar, `ParticleSortMode.Depth`, `SetPropertyBlock(null)` dropping `_MainTex`, Timeline `m_ExposedReferences`, generic field serialization) disappear automatically because Radical implements Unity 6 semantics natively.
5. **Vita Performance & Memory Blueprint (MIT):**
   - Switch no-grab `BlendModes` (`Overlay2xMultiply`, `LinearDodgeAdditive`, `HardLightNoGrab` — eliminates 1,554 `GrabPass` flushes).
   - GPU killers: `Shader Graphs/Fire` (`CombustionScreenFX`) -> `Fire_BakedNoise`; disable `Shader Graphs/WaterCaustic` on Vita; PPv2 & HDR off.
   - Half-res RTs (`960×544` main, `480×272` masks), `LightMaskCamera` throttling, `Cubic_11_1` (8192²) & `fusion-pixel` font atlas trimming (~90 MB VRAM saved), 35 non-zero `MonoScript.m_ExecutionOrder` values respected globally, inactive subtree pruning (199k dead objects).
6. **Verification Harness, LiveArea & Trophies (MIT):**
   - `Autoplay.cs`, `MultiRun.cs`, `GameSpeed.cs`, `SpeedRef.cs` — automated boss-fight bot across all 7+ bosses + hub with `in reach`, boss HP drop, `speed=`, and frame-time histograms.
   - LiveArea recipe (`title_id = RUBI00001`, `short_title = Rubinite`) and Steam `AchievementManager` -> `Radical.Trophy.Unlock` + `TROPHY.TRP`.

---

## 3. Milestone Roadmap (`xob0t/radical` vs `xob0t/rubinite-radical`)

### M0 — Repo Bootstrap, Direct-Mono `dn2cpp`, Unity `6000.3` Schema & Boot to `GameStartup` (PC)
- **De-risk gates (test FIRST before building larger subsystems!):**
  1. Verify `dn2cpp` transpiles & compiles Rubinite's 23 active Mono DLLs (including 159 `async` methods in `UniTask`/`Newtonsoft.Json`/`Assembly-CSharp` and `Newtonsoft.Json` AOT reflection for `GameData`/`Flags`) for both `x64` PC and `armv7` Vita, and measure `eboot.bin` size.
  2. Verify Radical's `libvorbis` VBR header search matches all 4 FMOD Vorbis setup CRCs (`0xc4c30a29`, `0x20591e7a`, `0xd6e0bbd4`, `0x355295ca`) at 48 kHz.
  3. Verify `6000.3.23f1` serialized files load cleanly (`PlayerSettings` fallback to `app.info`, `TimeManager` rational timestep, `AnimationClip` `6000.3` PPtr-curve count).
- **Generic Engine (`xob0t/radical`):**
  - Add `"scripting": "mono"` mode to `tools/recovered/pack.py` & `build.py` (verifies SHA-256 of Mono game files, copies Managed DLLs straight to `repair` skipping Rewind, enables `--backend dn2cpp --arch x64` for PC `GameAssembly.dll`).
  - `RadicalBackend.cs`: multi-assembly rooting, preserve `[RuntimeInitializeOnLoadMethod]` + save DTO reflection roots.
  - `settings.cpp`: `6000.3.23f1` `PlayerSettings` safe read / `app.info` fallback.
  - Core Unity lifecycle: `[RuntimeInitializeOnLoadMethod]` dispatch, `UnityEngine.LowLevel.PlayerLoop` (for `UniTask`), Coroutines (`StartCoroutine`/`WaitForSeconds*`/`WaitForEndOfFrame`/`AsyncOperation`), `SceneManager` multi-scene load/unload + `DontDestroyOnLoad`, `Object.Instantiate` deep clone with internal `PPtr` remap, `ISerializationCallbackReceiver`, `AnimationCurve`/`Gradient`/`RectOffset`/`ExposedReference<T>`, `JsonUtility`, global `execution_order` across all message loops.
- **Port Repo (`xob0t/rubinite-radical`):**
  - `scripts/locate.py`, `recovered/game-pack.json` (Mono mode, Steam build `26734516`), Cecil passes (`Platform` Steam/Mixpanel/Discord/`ProtonQuitCrashFix` stubs, `TrimUniTask*`, `TrimJsonConverters`, MIT `SpriteShape`/`SpriteSkin` stand-ins).
- **Exit gate:** Headless PC run boots `level0` (`GameStartup`, 115 objects), initializes `ApplicationCore` + `UniTask` + `I2.Loc` + `FMODUnity` stub, transitions to `level1` (`TitleMenu`) with 0 fatal exceptions.

### M1 — 2D Scene Graph, `SpriteRenderer`, uGUI/TMP & `InControl` → Navigable Title Menu (PC)
- **Generic Engine (`xob0t/radical`):**
  - `Sprite` (213), `SpriteRenderer` (212 — sliced/tiled/flip/sortingLayer/sortingOrder/maskInteraction/`_MainTex` MPB), `SpriteMask` (331 — stencil), `MeshRenderer` (23) & `MeshFilter` (33), `Tilemap`/`TilemapRenderer`/`Grid`.
  - Sorting layer order from `TagManager` integrated into `render_frame`; Crunch (`DXT1Crunched`/`DXT5Crunched`) decode and native `R8`/`A8` GPU textures; PC D3D11 `GrabPass` support; `Shader.Find` across all loaded/built-in shaders.
  - `RectTransform` (224), `Canvas` (223 — Overlay/Camera/World + `willRenderCanvases`), `CanvasRenderer` (222), `CanvasGroup` (225), `Font` (128) & pre-baked TMP (`TextCoreFontEngineModule`/`TextRenderingModule`), safe `UIElementsModule` stubs.
- **Port Repo (`xob0t/rubinite-radical`):**
  - Port MIT `RubVitaInputDevice` (`InControl` pass), `Menus.cs`, `Fonts.cs`, and TitleMenu navigation input script.
- **Exit gate:** `level1` (`TitleMenu`, 18,242 objects) renders cleanly on PC (`RADICAL_RENDER_SHOT`), navigates Start/Settings/Quit via input script with zero magenta shaders and zero fatal exceptions.

### M2 — Box2D `Physics2D`, `Animator`, `PlayableDirector`, Particles & MIT FMOD → First Playable Boss Fight (PC)
- **Generic Engine (`xob0t/radical`):**
  - **`runtime/physics2d/` (upstream MIT Box2D v2.4.x):** `Physics2DSettings`, `Rigidbody2D`, `Box`/`Polygon` (concave ear-clipping)/`Circle`/`CapsuleCollider2D`, `PhysicsMaterial2D`, `PlatformEffector2D`, queries (`Raycast`/`Overlap*`/`Cast`), `OnTrigger*2D`/`OnCollision*2D`.
  - **`AnimationModule`:** `6000.3` `AnimationClip` (dense/streamed/constant + `PPtrCurve` sprite swaps + `AnimationEvent`s + generic root motion `Animator.velocity` / `OnAnimatorMove`), `AnimatorController`/`OverrideController` state machines, blend trees, `updateMode`.
  - **`DirectorModule`:** `PlayableDirector` (`m_SceneBindings` + `m_ExposedReferences` native!), `PlayableGraph` (`Animation*Playable`, `ScriptPlayable<T>` for `Unity.Timeline`, `CinemachineShot`, `FMODEventTrack`).
  - **VFX:** `ParticleSystem` + `ParticleSystemRenderer` + `Coffee.UIParticle` mesh hook, `TrailRenderer`, `LineRenderer`.
  - **Audio:** Multi-subsound FSB5 parsing in `fsb5.cpp`, `AudioSource.SetScheduledEndTime` + `pitch` resampling, `Radical.Audio.CreateFsb5Clip(bankPath, subsoundIndex, stream)`.
- **Port Repo (`xob0t/rubinite-radical`):**
  - Port MIT `fmod_bank.py` / `fmod_rules.py` (generating `events.json` only — no WAV transcoding!) + `FmodNative.cs`/`FmodRuntime.cs`/`FmodInstance.cs` + Cecil `FMODUnity` redirect pass.
  - Port MIT bug fixes (`TalkNodeListenerFirst`, `RouteForceFriction`, `PlotWalkArrives`) and `VideoPlayer` still-frame shim.
- **Exit gate:** `GhostLevel` and `BeastLevel` boot from `TitleMenu`, play combat end-to-end on PC with synchronized FMOD music/SFX (`RADICAL_AUDIO=wav:...`), working hitboxes, root motion, and cutscenes.

### M3 — Full Game Coverage & Autoplay Suite (PC)
- **Generic Engine (`xob0t/radical`):**
  - Finish `Tilemap` edge cases, `SpriteRendererDataAccessExtensions` (Queen's `WhiteLine`), `SliceScreenCore` `RenderTexture` capture, scene-unload memory hygiene across 51 scenes.
- **Port Repo (`xob0t/rubinite-radical`):**
  - Port MIT `Autoplay.cs`, `MultiRun.cs`, `GameSpeed.cs`, `SpeedRef.cs` into `coverage/`.
  - Verify all 8 boss fights (`Beast`, `Guardian`, `Ghost`, `EyesTree`, `Master`, `Nestling`, `PlagueRoot`, `Queen`, `Witch`), `TutorialLevel`, `NamelessChurch` hub, `MirrorRoom` cutscene, and `Newtonsoft.Json` save/reload roundtrip on PC.
- **Exit gate:** 100% of boss fights + hub + tutorial + save roundtrip pass headless PC coverage with 0 managed exceptions and 0 missing icalls.

### M4 — PS Vita `dn2cpp` VPK, TexturePack, 60 fps Hardware Tuning & Browser Builder
- **Generic Engine (`xob0t/radical`):**
  - Extensible Vita Cg shader registry / clean-room DXBC→Cg translator feeding `SceShaccCg` + disk cache for the ~40–60 active Rubinite shaders (incorporating `rubinite-vita`'s known `psp2cgc` fixes).
  - Serialized `Texture2D` substitution in Format 8 TexturePack (downscaled/DXT1/DXT5/R8 pages keeping `Sprite` UVs intact, eliminating the 3.1 GiB `.resS` footprint).
  - Vita `dn2cpp` code-size (`-mthumb`/`-Os`) and Boehm GC pause tuning.
- **Port Repo (`xob0t/rubinite-radical`):**
  - Port MIT Vita perf presets (`BlendModesVita` no-grab, `Fire_BakedNoise`, `WaterCaustic` off, half-res RTs, `LightMaskCamera` throttle, `Cubic_11`/`fusion-pixel` font atlas trimming, inactive object culling).
  - TexturePack builder, LiveArea art (`RUBI00001`), native `TROPHY.TRP` (mapping `AchievementManager` -> `Radical.Trophy.Unlock`), and Pyodide Browser VPK Builder (`web/`).
- **Exit gate:** All boss fights and hub verified on physical PS Vita (`192.168.1.139`) targeting **60 fps** (beating Unity 2018.2's 18.8–39.3 fps), clean LiveArea + Trophies, zero-Unity `web-base` bundle published.

---

## 4. Key Technical Risks (De-risked First in M0)

1. **`dn2cpp` on ARMv7 with `UniTask` (159 `async` methods) + `Newtonsoft.Json` AOT reflection:** Preserve save DTOs as reflection roots, force non-IL-emit AOT path in `Newtonsoft.Json`, apply MIT `TrimUniTask*`/`TrimJsonConverters`, and measure `eboot.bin` `.text` size early.
2. **Unity `6000.3.23f1` serialization deltas:** `PlayerSettings` EOF under `6000.3.20f1` TPK, `AnimationClip` extra streamed PPtr-curve count field, `Physics2DSettings.m_SimulationMode`, and `TimeManager` rational fixed timestep.
3. **290 DXBC shaders on Vita:** Prune to the ~40–60 active gameplay shaders (PPv2 off, BlendModes swapped to 4 no-grab shaders) and route through a generic DXBC→Cg / external Cg shader pack for `SceShaccCg`.
4. **Box2D parity:** Concave/self-crossing `PolygonCollider2D` ear-clipping (1,749 instances), `CapsuleCollider2D` player movement, kinematic trigger callbacks, and `Time.timeScale = 0.02` hitstop.
5. **Zero-transcode FSB5 audio:** Verify Radical's `libvorbis` header reconstruction reproduces all 4 Rubinite FMOD Vorbis setup CRCs (`0xc4c30a29`, `0x20591e7a`, `0xd6e0bbd4`, `0x355295ca`) before locking in Option A.
