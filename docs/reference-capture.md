# Reference captures from Unity

## Compare a gate fight with Unity

Use a Windows checkout with the pinned game data, the matching Unity Editor (6000.3.23f1 for the Steam build),
Windows Mono build support and a .NET SDK. Give the tool the full gate output directory with the original
input snapshots and candidate logs still available. For example, with the paths in PowerShell variables,

```powershell
python -I tools/reference-capture/unity_gate.py $gate plague-win cult-win guardian2-win witch-first-run-win dark-ruby-win --editor $editor
```

This runs each fight twice in a private copy of the editor's Windows Mono player. The player DLL, game
assembly and settings must match a build in the game pack. The tool stages local data without the Steam
native library, registers RefCapture before the first scene and runs on a hidden desktop with audio off.
Each run gets a fresh settings identity and save sandbox. Keep the output under `work/` private.

The tool verifies the input and test-call files against the gate snapshots. It replays the warp and the same
test assists. After the fight starts, inputs stay relative to its load even if Radical already reached an ending.
The regular pace is 50 fps. Use `--pace 0` for faster diagnostics. Both modes keep 50 Hz game time, but native
unscaled timers still follow wall time.

Each fight's `comparison.json` under the printed directory gives the first observed boss death as a frame
offset from scene load. A null death means the boss survived through the observation window. Both hosts
sample in LateUpdate. Unity samples every frame, while Radical samples at the route interval and on player
state changes. For each pair the tool reports the number of shared samples through the earlier death,
the first boss HP difference and the first player position difference above 0.1 units. A null difference
means none was observed on the shared frames. Compare the Unity repeats before interpreting a difference.
The report is diagnostic. It does not change the PC regression gate.

### First paired observations

The first comparison used Radical `fdd4959829`, the gate inputs from port `de66954510` and Unity
6000.3.23f1 with `--pace 0`. These are observed death offsets in frames from the fight scene load.
The routes use test assists including player health restoration. They measure scripted outcomes.

| Route | Radical | Unity A | Unity B |
| --- | ---: | ---: | ---: |
| Plague | 4612 | 4094 | 4642 |
| Cult | 4906 | 5452 | 4888 |
| Guardian 2 | 5644 | 5644 | 6039 |
| Witch first run | 5875 | 6275 | 5941 |
| Dark Ruby | 4324 | 4302 | Survived |

One Witch run logged a cutscene shutdown exception after the kill and transition to the ending.
Both Dark Ruby runs received the full input window. The different outcomes in Unity itself make
a single death frame unreliable as an engine target. Use the run logs to investigate the first
difference and control random seeds and clock pacing before attributing a discrepancy to Radical.

## Historical screenshot workflow

`tools/reference-capture/` runs the shipped Steam Mono `Rubinite.exe` headlessly on a hidden Windows desktop (`CreateDesktop` via `hidden_launch.py`), replays a Radical input route, and saves matching screenshots/traces for side-by-side comparison (`compare.py`). The Steam install folder is read-only.

## Safety & Isolation

- **UnityDoorstop 4 (`winhttp.dll`):** `capture.py` passes `--doorstop-enabled true --doorstop-target-assembly <work>/bin/RefCapture.dll`, overriding any `doorstop_config.ini` mod so the game runs vanilla. `RefCapture.dll` is built with the .NET SDK against `Rubinite_Data/Managed` + `Lib.Harmony`. Because Doorstop runs before Unity registers icalls, `Capture.cs` keeps all Unity calls out of boot and patches after the first scene loads.
- **Hidden & silent:** Runs windowed at `1920x1080` on a private desktop (`BelowNormal` priority, `--idle` for Idle, killed via Job Object on exit/timeout), with FMOD forced to `NOSOUND` (or `WAVWRITER` with `--wav`) and Unity `AudioListener` muted.
- **No Steam / telemetry / save pollution:** `SteamManager.Awake` runs with `appID = NONE` (`SteamAppId` set from `appmanifest_*.acf` to prevent relaunch), Mixpanel/Analytics are disabled, `DataSaver.path_versionFolder` points at a fresh sandbox under `work/reference-capture/sandbox/`, and `PlayerPrefs` (`HKCU\Software\Cup Dog Games\Rubinite`) + `LocalLow` analytics cache are snapshotted and restored (unless a user-owned `Rubinite.exe` appears).

## Timing, Input & Scene-Anchor Alignment

- **Fixed rate (`--fps 50 --pace 50`):** Sets `Time.captureFramerate = 50` to match Radical's `RADICAL_FIXED_DT=50`. `RefCapture/UnscaledLock.cs` rewrites managed reads of `unscaledTime`/`unscaledDeltaTime`/`realtimeSinceStartup` across loaded assemblies to `frame / fps`; native wall-clock drift is recorded as `unscaled_drift_s` (`compare.py` warns over 0.5 frames).
- **Scene-anchored frames:** Because Unity and Radical load scenes on different frames, every Radical frame `F` is rewritten as `<last loaded scene> + (F - loadFrame)` (`SceneTransition` skipped) from `--radical-log` or `--scene-frames`.
- **Input & warps:** Keyboard/mouse scripts (`down`/`up`/`tap`/`mousedown`/`mouseup`/`mouse x y`) feed InControl and uGUI `BaseInput` (pad scripts are refused). `--calls <file>` replays `RubCompat.RubTrace` `LoadLevel`, `God`, `BossHp`, `NearBoss`, and `ToExit` hooks in the real game.

## Usage

```powershell
# Capture real-game reference shots (default output: %LOCALAPPDATA%\radical\reference\rubinite):
python -I tools/reference-capture/capture.py --route <route.txt> --radical-log <run>/radical.log `
    --shots 1250,1400,11000 [--calls <calls.txt>] [--landmarks 1,60,250] [--extra Scene#1+500:tag]

# Compare side by side against Radical's RADICAL_RENDER_PROBE_DIR:
python -I tools/reference-capture/compare.py --radical-shots <probe dir> --label <tag> --route <route.txt>
```

### Diagnostic Flags & Helper Tools

- **Render / stage isolation:** `--disable PostProcessLayer,AmplifyColorEffect`, `--dump-rt LightingMap`, `--hide "<path suffix>"`, `--probe "<path suffix>|camera:<name>"`, `--perf <frames>` (OS memory via `tools/perf-vs-unity/sample.py`).
- **Audio:** `--wav` writes `<run>/fmod.wav`; `--fmod-trace` logs `fmod-events.log` (matches Radical's `RUBINITE_FMOD_TRACE=1`); `--fmod-dry` bypasses mixer reverbs.
- **Animator pulses:** `--pulses <tsv>` logs `m_IsActive`/`m_Enabled` pulse windows to `pulses.log`; summarize with `tools/reference-capture/pulse_report.py`.
- **Boss & exact trace diffs:**
  - `--boss-trace N` + `compare_traces.py` aligns Ruby/boss HP, positions, and behaviour-tree nodes against `RUB_TRACE`.
  - `--exact` (with `--seed-on-load <scene>:<n>`, `--fixed-dt-at-start 0.016`, optional `--overlap-log FROM-TO`) writes full-precision `RUB_DET` lines to `det.log` (matches Radical's `RUBINITE_TRACE_EXACT=1` / `RUBINITE_SEED_ON_LOAD` / `RUBINITE_FIXED_DT_AT_START=0.016`). Compare with `det_compare.py` and `random_draws.py`. For Mono JIT `float`-on-double-stack parity on PC, build with `--dn2cpp-float-semantics mono`.
  - `--keep-saves` copies sandbox `ENC1:` saves to `runs/<ts>/saves/` for comparison with Radical's `<work>/sandbox/`.
- **Determinism check:** Always give each Radical run an empty `--work` folder (otherwise existing saves in `<work>/sandbox/` change title/menu flow). Verify two Radical runs match frame-for-frame with:
  ```powershell
  python -I tools/determinism.py --radical <radical.exe> --schemas <typetrees> `
      --route tools/reference-capture/routes/beast-win.txt `
      --calls tools/reference-capture/routes/beast-win-calls.txt --frames 6000
  ```
- **Pad conversion for Vita:** `python -I tools/reference-capture/pad_route.py <route.txt> -o <out.txt>` converts keyboard/mouse routes to joystick 1 (`"PS Vita"`) bindings for Vita load/perf runs.

## Boss-Route Death-Frame Baselines (`RADICAL_FIXED_DT=50`, Steam Build `27284952`)

All 14 win routes live in `tools/reference-capture/routes/` (see [fights.md](fights.md) for story/bench mapping):

| Route | Frames | Death frame | Route | Frames | Death frame |
|---|---:|---:|---|---:|---:|
| `beast-win` | 16025 | 2766 | `ghost-win` | 13100 | 7527 |
| `guardian-win` | 13100 | 7569 | `guardian2-win` | 8500 | 6573 |
| `plague-win` | 7000 | 5061 | `plague-root-win` | 8000 | 5610 |
| `eyes-tree-win` | 5600 | 3207 | `master-win` | 8600 | 6513 |
| `nestling-win` | 9200 | 6540 | `cult-win` | 8000 | 6204 |
| `queen-win` | 10200 | 6192 | `witch-win` | 10000 | 6507 |
| `witch-first-run-win` | 10300 | 6819 | `dark-ruby-win` | 7600 | 5253 |
