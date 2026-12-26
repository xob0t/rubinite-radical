# rubinite-radical

[Rubinite](https://store.steampowered.com/app/1845250/) on [Radical](https://github.com/xob0t/radical), for PC and the PS Vita.

> **Play on PS Vita — [Open the Browser VPK Builder](https://xob0t.github.io/rubinite-radical/)**
>
> Build a self-contained `Rubinite.vpk` directly in your browser from your own Steam PC copy — no compiler, no Unity editor, and no uploads.

Rubinite ships on **Unity 6000.3.23f1 (Mono, Built-in Render Pipeline)** with **FMOD Studio 2.3.8**. Radical ingests Rubinite's shipped Mono assemblies directly and compiles them to C++17 with its clean-room zero-Unity `dn2cpp` AOT backend and open `vitasdk`, pairing them with this port's FMOD Studio shim, Vita Cg shaders, texture substitution pack, and performance cuts — **no Unity `libil2cpp`, no Unity 2018.2 downgrade, no Sony SDK, and no game files** are in this repository.

## Browser VPK Builder (PS Vita)

**[https://xob0t.github.io/rubinite-radical/](https://xob0t.github.io/rubinite-radical/)**

Build a self-contained `Rubinite.vpk` directly in desktop Chrome, Edge, or another Chromium browser from your own Steam PC copy (Steam build `27284952`, app `1845250`) — no compiler, no Unity editor, and no uploads:

- Everything runs locally in your browser via Pyodide Web Workers, `WORKERFS`, and the File System Access API. **Nothing leaves your computer.**
- Game-derived base files (`eboot.bin`, `shader-cache.bin`, `plan.json`, and `first-use.txt`) are served encrypted and decrypted locally with a key derived from your shipped Steam `Managed/*.dll` files (`recovered/game-pack.json`).
- Rebuilds the PS Vita texture substitution pack, strips inline texels, generates FMOD/SpriteSkin/video tables, composes LiveArea art and `TROPHY.TRP`, and writes `Rubinite.vpk`.
- Copy `Rubinite.vpk` to `ux0:VPK/` over USB or FTP and install it in VitaShell (~1.2 GB free while installing, ~600 MB installed).

GitHub Pages fetches and SHA-256/manifest-verifies `rubinite-web-base.tar.gz` from [GitHub Releases](https://github.com/xob0t/rubinite-radical/releases) at deploy time (pinned by `web/base-release.txt`). See [docs/web-builder.md](docs/web-builder.md) to stage a local site (`python -I scripts/vita/stage_web.py --serve`) or produce a release base bundle (`--bundle`).

## Status

- **Playable end to end** on PC and PS Vita (`RUBI00001`: title menu, story/tutorial, church hub, memory sequences, and all 14 boss fights; see [docs/fights.md](docs/fights.md)).
- **PS Vita features:**
  - Persistent saves under `ux0:data/radical/`.
  - Native PS Vita pad adapter (`InControl.RubVitaInputDevice`) with dynamic Vita button prompt glyphs (Start, Select, L, R).
  - Precompiled Vita Cg shaders (`shader-cache.bin`), hardware-paletted `P4`/`P8` + DXT texture substitution pack, verified scene cuts, and zero-transcode FMOD Studio 2.3.8 playback.
  - Auto-generated LiveArea artwork (`tools/rubinite_livearea.py`) and 39 native PS Vita trophies (`RUBI00001_00`: 1 Platinum + 38 Steam achievements; see [docs/trophies.md](docs/trophies.md)).
- **PS Vita requirements:** HENkaku or Ensō and VitaShell. Precompiled Cg shaders ship inside the VPK (`shader-cache.bin`), so **`libshacccg.suprx`, `kubridge`, and `FdFix` are not required**. On retail firmware, install **NoTrpDrm** under `*main` in `ur0:tai/config.txt` if you want native PS Vita trophy popups (without it, gameplay continues unaffected).
- **PS Vita performance:** Runs at or near **60 fps** on real PS Vita hardware (444/222/166 MHz, real time) through menus, the church hub, exploration, and most boss fights, with brief dips only in a few heavy moments. Head-to-head on the same PS Vita against the earlier Unity 2018.2 downgrade port ([docs/vs-unity.md](docs/vs-unity.md)):
  - **Boss fights (9 arenas):** **52.6–59.9 fps** (median **59.8 fps**, `p99` 17–35 ms) vs **15.9–37.9 fps** (`p99` 53–160 ms) on Unity 2018.2 (**~2.2× faster**).
  - **Church hub (`NamelessChurch`):** **59.9 fps** vs **33.7 fps**.
  - **Boot & memory:** **44.5 s** to title vs **77.4 s** (58% of the time), with **94–125 MiB** free kernel user memory (vs 46–99 MiB) and verified scene cuts bringing `PlagueRootLevel` load time down from `44.4 s` to `13.8 s`. See [docs/vita.md](docs/vita.md#vita-60-fps-scoreboard) for full hardware measurements and tooling.

## Building from source

For the experimental Switch homebrew target, see [Preparing and staging Rubinite for Switch](docs/switch.md).

If you only want to play on PS Vita, use the **[Browser VPK Builder](https://xob0t.github.io/rubinite-radical/)** above — you do not need to build anything from source.

There are no game files in this repository. You bring your own copy of Rubinite, and the pipeline only reads it. You need a built checkout of [xob0t/radical](https://github.com/xob0t/radical) next to this repo (`../radical`) or pointed to by `RADICAL_ROOT`, plus Python dependencies from `requirements-dev.txt`.

```sh
python -I -m pip install -r requirements-dev.txt                                      # install Python tooling dependencies
python -I tools/textures/build_pack.py                                                # build the PS Vita texture substitution pack
python -I recovered/build.py                                                          # build PC GameAssembly.dll (add --arch armv7 --backend dn2cpp --dn2cpp-trim-reflection --precompile-shaders --schemas <radical>/work/typetrees --radical-exe <radical>/build/radical.exe for PS Vita VPK)
python -I scripts/vita/stage_data.py --schemas <radical>/work/typetrees               # stage slim data and schema to Vita3K or --console <host>
python -I tools/run_tests.py                                                          # run all unit test suites (pass --ci for pure-Python offline suites)
```

## What's in this repo

- `recovered/`: Mono game pack (`game-pack.json`), Steam build pins, Cecil IL passes (`passes/`), managed runtime compat & FMOD/SpriteSkin/SpriteShape/PostProcessing replacements (`compat/`, `postprocessing/`), Vita Cg shaders (`cg/`), first-use preload list (`first-use.txt`), build wrapper (`build.py`), and unit tests (`tests/`).
- `tools/`: PS Vita texture substitution pack builder (`textures/`), FMOD bank exporter & tests (`fmod/`), verified scene cuts (`scene_cuts/`), SpriteSkin/video exporters (`spriteskin/`, `video/`), LiveArea & `TROPHY.TRP` packagers (`rubinite_livearea.py`, `rubinite_trophies.py`), static/preflight/whole-game sweepers (`audit_game.py`, `preflight_sweep.py`, `bench_phases.py`, `vita_whole_game_sweep.py`), unified test runner (`run_tests.py`), and reference capture routes (`reference-capture/`).
- `scripts/vita/`: Vita3K / console data stager (`stage_data.py`), runner (`run.py`), and browser builder stager/bundler (`stage_web.py`).
- `web/`: static [browser VPK builder](https://xob0t.github.io/rubinite-radical/) ([docs/web-builder.md](docs/web-builder.md)).
- `docs/`: architecture, Vita packaging/performance, boss fight coverage, trophies, Unity 2018.2 comparison, reference capture, and web-builder documentation ([docs/plan.md](docs/plan.md), [docs/vita.md](docs/vita.md), [docs/fights.md](docs/fights.md), [docs/trophies.md](docs/trophies.md), [docs/vs-unity.md](docs/vs-unity.md), [docs/web-builder.md](docs/web-builder.md)).

## Licence

MIT ([LICENSE](LICENSE)). See [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES) for MIT attributions to [rubinite-vita](https://github.com/xob0t/rubinite-vita).
