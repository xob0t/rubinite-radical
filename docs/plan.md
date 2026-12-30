# Rubinite on Radical — Technical Architecture

Architecture and verified game profile for running **Rubinite** (Steam build `27284952`, game version `8e49ae2`, Unity `6000.3.23f1`, Mono, Built-in Render Pipeline, FMOD Studio `2.3.8`) on PC and PS Vita via [Radical](https://github.com/xob0t/radical), reusing game knowledge and MIT-licensed components from `xob0t/rubinite-vita`.

## Status

- **Pipeline:** Direct-Mono pack (`"scripting": "mono"` in [recovered/game-pack.json](../recovered/game-pack.json)) compiled by Radical's `dn2cpp` backend into `GameAssembly.dll` (PC x64) and an ARMv7 PS Vita VPK (`RUBI00001`). No Unity runtime, no IL2CPP, no Rewind IL decompilation.
- **PC:** Full story/tutorial, hub, memory sequences, and all 14 boss fights play through; every fight has a `RADICAL_FIXED_DT=50` win route in `tools/reference-capture/routes/` ([fights.md](fights.md), [reference-capture.md](reference-capture.md)).
- **PS Vita:** Fully playable on real hardware and Vita3K with precompiled Cg shaders, whole-texture substitution, verified scene cuts, native pad input & button glyphs, LiveArea, 39 native trophies ([trophies.md](trophies.md)), and the local browser VPK builder ([web-builder.md](web-builder.md)). Console telemetry and Vita passes are tracked in [vita.md](vita.md).

## Verified Game Profile (Steam Build `27284952`)

- **Unity `6000.3.23f1` (Mono, BiRP, format `v22`, `m_EnableTypeTree = False`):** Uses Built-in Render Pipeline multi-camera composition (`LightMaskCamera` -> `R8` `LightingMap` -> `AmplifyColorEffect`, plus PPv2, `BlendModes`, `2DxFX`, `AllIn1SpriteShader`, 22 BiRP `Shader Graphs/*`).
- **Build pins (`recovered/game-pack.json`):** `Rubinite.exe` (`de38d30e...`), `UnityPlayer.dll` (`6aaaa964...`), `globalgamemanagers` (`e0573fed...`), `Assembly-CSharp.dll` (`c81154ff...`), `Assembly-CSharp-firstpass.dll` (`0d4fb0ec...`), plus every active managed DLL.
- **Data:** `~4.0 GiB` shipped (`51` scenes, `728,028` objects, `1,892` `Texture2D`s with zero `SpriteAtlas`, `290` shaders, `17` FMOD `.bank` files with `1,638` 48 kHz FSB5 Vorbis subsounds across 4 Vorbis setup CRCs). Slimmed to ~530 MiB for Vita via texture substitution, inline texel stripping, video trim, and verified scene cuts ([vita.md](vita.md)).

## Assembly Closure & Port-Level Replacements

Of 179 shipped DLLs, only the active closure is compiled; heavy third-party middleware and store SDKs are replaced or stubbed at the port level:

| Shipped DLL / API | Port Action |
|---|---|
| `Newtonsoft.Json` | Dropped; replaced by zero-reflection typed 7-DTO serializer (`recovered/compat/RubJson.cs`) + pure-C# AES-256-CBC `ENC1:` (`RubSaveCrypto.cs`) with write coalescing (`RubSaveHooks.cs`). |
| `FMODUnity` (583 `fmodstudio` P/Invokes) | Thin C# shell kept; 124 active P/Invokes redirected (`FmodRedirect.cs`) to MIT shim (`FmodNative`/`FmodRuntime`/`FmodInstance`/`FmodJson`) over Radical's multi-subsound FSB5 reader (`events.json`). |
| `Unity.Postprocessing.Runtime` | Replaced by `recovered/postprocessing/` + `PostFx.cs`/`PostFxX.cs` (no `CommandBuffer`; Vita runs a lightweight whitelist with single-quad vignette). |
| `Unity.2D.SpriteShape.Runtime` | Replaced by pure-C# generator (`recovered/compat/spriteshape/SpriteShape.cs`) feeding Radical's `SpriteShapeRenderer`. |
| `Unity.2D.Animation.Runtime` + `Burst`/`Collections`/`Mathematics` | Dropped; 12 Queen `WhiteLine` sprites use pure-C# CPU skinning (`recovered/compat/spriteskin/SpriteSkin.cs`) with 2D affine pose handoff from `VitaChainBones`. |
| `Coffee.UIParticle` | Replaced by `recovered/compat/uiparticle/UIParticle.cs` using `ParticleSystemRenderer.BakeMesh`. |
| `VideoPlayer` (13 tutorial/skill-book clips) | Redirected (`VideoRedirect.cs`) to packed `.rvid` slideshow stand-in (`RubVideo.cs` + `tools/video/video_rules.py`, 12 fps). |
| `InControl` (16 native P/Invokes) | Native backends stripped (`Platform.cs`); `VitaInput.cs` + `Pad.cs` attach `RubVitaInputDevice` over `UnityEngine.Input`. |
| `Steamworks.NET`, `Mixpanel`, `DiscordWebhook`, `BugReporter`, `ProtonQuitCrashFix` (`kernel32.dll`) | Stubbed in `Platform.cs`; `AchievementManager` routes to `RubTrophies` -> `Radical.Trophy.Unlock` on Vita. |
| Unused packages (`UniTask.Linq`, `Unity.2D.PixelPerfect`, `RenderPipelines.Core`, etc.) | Excluded from `game-pack.json`. |

## Engine vs. Port Boundary & Licensing

- **Generic engine (`xob0t/radical`):** Direct-Mono pack pipeline, `dn2cpp` x64+ARMv7 AOT, Unity `6000.3` serialization, `PlayerLoop`/Coroutines/Multi-Scene/`Instantiate`, 2D rendering (`SpriteRenderer`/`Tilemap`/`SpriteMask`/`uGUI`/TMP/`TextGenerator`), Box2D `Physics2D`, `Animator`/`PlayableDirector`, `ParticleSystem`/`TrailRenderer`/`LineRenderer`, multi-subsound FSB5 audio, built-in Cg shaders, texture substitution, scene cuts, and dynamic TLSF Vita heap.
- **Port (`xob0t/rubinite-radical`):** Game pack & pins, Cecil passes (`recovered/passes/`), runtime compat shims & Vita cuts (`recovered/compat/`), hand-translated Cg shaders (`recovered/cg/`), FMOD/texture/sprite-skin/video/LiveArea/trophy/scene-cut tools (`tools/`), browser VPK builder (`web/`), and verification harness (`RubFightBench`, `tools/reference-capture/`, `tools/audit_game.py`, `tools/preflight_sweep.py`, `tools/vita_whole_game_sweep.py`).
- **License boundary (MIT only):** Only standalone MIT code from `rubinite-vita` is reused (attributed in file headers and `THIRD_PARTY_NOTICES`). Never copy GPL-3.0 code from `vita-port-kit` (`kit:*`), `uscsandbox`, or `assetripper`.
