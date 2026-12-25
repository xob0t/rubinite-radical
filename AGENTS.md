# Working in this repo

This is the Rubinite port on [Radical](https://github.com/xob0t/radical), for PC and the PS Vita. Radical, the generic engine, is `xob0t/radical`, checked out as a sibling `radical` (or wherever `RADICAL_ROOT` points). Read Radical's `AGENTS.md` and `docs/plan.md`, and this repo's [docs/plan.md](docs/plan.md), first. Radical's rules on the user's PC (headless/hidden runs, `--frames N`), content hygiene, shared hardware, and building/running apply here too.

Facts about one PC (which consoles and Vita host it uses, their locks, who else shares them) aren't in this repo. The tools read them from Radical's local config (Radical's `docs/local-config.md`); notes for agents on that PC go in `AGENTS.local.md` (gitignored) in the main checkout: the parent of `git rev-parse --path-format=absolute --git-common-dir`, which a worktree shares. Read it before touching consoles, the Vita host or locks; `CLAUDE.md` includes it only when it is in the checkout you work in.

## Where code goes

- This repo holds everything specific to Rubinite:
  - the Mono game pack (`recovered/game-pack.json`) and Steam/GOG build pins;
  - Cecil IL passes (`Platform` Steam/Mixpanel/Discord/`ProtonQuitCrashFix`/save/PPv2 stubs, `RubiniteFixes` (`TrimUniTask*`, `TalkNodeListenerFirst`, `RouteForceFriction`, `PlotWalkArrives`, `ElideMainThreadLocks`), `FmodRedirect`, `TextAnimatorEffects`, `VideoRedirect`, `VitaInput`, `VitaPerf`, `VitaQuality`, `VitaFontAtlases`, `VitaSwitchCuts`, `VitaScriptCuts`, `VitaRenderCuts`, `VitaLowCuts`, `VitaStaticCosmetics`, `VitaHotScriptCuts`, `VitaBossScriptCuts`, `VitaArenaScriptCuts`, `VitaChainBones`);
  - Rubinite's managed FMOD Studio 2.3.8 shim (`FmodNative`/`FmodRuntime`/`FmodInstance`) and bank metadata exporter (`fmod_bank.py`);
  - `InControl` Vita pad adapter (`RubVitaInputDevice`) and `SpriteShape`/`SpriteSkin` stand-ins;
  - Vita texture/font/shader presets, LiveArea & 39 trophies (1 Platinum + 38 Steam achievements), browser VPK builder (`web/`), and the fight autoplay / coverage harness.
- Anything generic goes in `xob0t/radical` (direct-Mono pack ingestion, `dn2cpp` x64+armv7 multi-assembly rooting, Unity `6000.3` serialization, `PlayerLoop`/Coroutines/Multi-Scene/`Instantiate`, `SpriteRenderer`/`Tilemap`/`SpriteMask`, uGUI/`RectTransform`/TMP, Box2D `Physics2D`, `Animator`/`PlayableDirector`, `ParticleSystem`, multi-subsound FSB5 audio, DXBC->Cg shader pipeline).
- Fix the cause, not the instance: find a bug's root cause and fix the whole class of bug, in Radical when it is generic or through a generic port mechanism (rule tables, passes) rather than a hook for one object, clip or scene, and check how widespread it is. Patch a single instance only when the systemic fix would do more harm than good or be far too complicated for what it buys, and say why in the PR.
- When Rubinite needs a new engine feature or hook, open one PR in `xob0t/radical` for the generic side and one PR here for Rubinite's side, naming each other.
- Take Radical's shared port helpers instead of copying them (Radical's `docs/game-pack.md`, "Port helpers"): `scripts/locate.py` loads Radical's `tools/port_locate.py`, and the pack names no `toolchain.engine`, so the repair stage compiles Radical's built-in `tools/recovered/engine`. Don't bring back a local copy of either.

## FMOD shim scope

The FMOD Studio shim (`recovered/compat/Fmod*.cs`, `FmodRedirect`, `tools/fmod/`) stays frozen at what Rubinite's own code and data use: the events, parameters and calls the game's assemblies and scenes reach (`events.json`, the 124 redirected `fmodstudio` calls). It is not a general FMOD Studio runtime.
- Don't add FMOD Studio features (DSP graphs, mixer snapshots, buses beyond what the game sets, automation, 3D panning models, programmer sounds) for their own sake. A new feature lands only with the game call or cue that needs it.
- Reverbs are in for the mixer's buses: each bus's SFX Reverb (Radical's `AddBusReverb`), the sends between buses (`SetBusSend`), and the snapshot values that set them. The rooms' snapshots (`Space_Sanctuary`, `Space_Basement` and the others) work by turning up `SFX_ExceptUI`'s send to their reverb returns. An event's sends to the mixer's returns play too (the critical strike's five), through the instance's own bus or a per-instance track bus, and Gain effects on an event's tracks are in their levels. An event's sends to its own return tracks, and its other DSP effects (EQs, distortion, tremolo), are still left out (`fmod_rules.py` notes them). A reverb on a 5.1 bus is exported 3.1 dB lower, as FMOD's downmix gives it.
- For a cue that is hard to reproduce (multi-instrument timelines, modulated or scattered sounds, tricky loop regions), prefer pre-unpacking it to plain sounds at build time, or a simple per-cue rewrite in `fmod_rules.py`, over growing the runtime.
- Generic audio (FSB5 decoding, mixing, `AudioSource`) belongs in Radical; FMOD's event model stays here.

## Content & License Boundary

- Output goes under `work/` (gitignored). Game data, DLLs, `.bank`/`.resS` files, screenshots, LiveArea PNGs, and `TROPHY.TRP` stay out of git.
- The game install and the `rubinite-vita` checkout are **read-only**.
- **MIT vs GPL-3.0:** Code in `rubinite-vita` itself is **MIT** and may be copied/adapted with attribution in the file header and `THIRD_PARTY_NOTICES`. **`vita-port-kit` (`vitakit`, `kit:*` files) and `uscsandbox` / `assetripper` patches are GPL-3.0 — NEVER copy any code from them into `rubinite-radical` or `radical`.**

## Running tests

- Install Python tooling dependencies with `python -I -m pip install -r requirements-dev.txt`.
- Run all four unit test suites (`recovered/tests`, `tools/tests`, `tools/fmod/tests`, `tools/reference-capture/tests`) via `python -I tools/run_tests.py` (use `--ci` for offline/pure-Python suites without a Steam install, `-k <substr>` to filter). Set `MONO_CECIL` if `Mono.Cecil.dll` is not provided by `rubinite-vita`.

## How changes land

- Public repo `xob0t/rubinite-radical`, default branch `main`. Like Radical, it holds no local setup: console addresses, host names, user paths and lock paths stay in the local config and the gitignored `AGENTS.local.md`, never in tracked files, commits or PR text.
- Work in your own git worktree on a branch named `<area>/<short-topic>`. Push and open a PR against `main` with `gh pr create` describing what changed, how you verified it, and what's left.
- If a PR changes what is drawn and you already have before/after screenshots from verifying it, attach them to the PR with `gh pr create --attach <file>` or `gh pr edit <n> --attach <file>` (alt text after `#`, e.g. `--attach "after.png#TitleMenu after"`). Never commit screenshots to the branch. Don't take screenshots only for the PR.
