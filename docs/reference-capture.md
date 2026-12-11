# Reference captures from the real Rubinite

To judge Radical's rendering you need the real game at the same spot. `tools/reference-capture/` runs the shipped
Rubinite (Steam's Mono build) in the background, drives it along the input route of a Radical run, and saves
screenshots at the matching spots. `compare.py` then puts Radical's shots and the real game's side by side.

The game folder is only read. Nothing is added to it or changed in it.

## What it does

- **Loads through the game's own UnityDoorstop 4** (`winhttp.dll`). `capture.py` passes
  `--doorstop-enabled true --doorstop-target-assembly <work>/bin/RefCapture.dll` on the command line. Command-line
  options override `doorstop_config.ini`, so whatever hook the ini names is **not** loaded in capture runs and the
  game is vanilla. `RefCapture.dll` is built with the .NET SDK against the game's `Rubinite_Data/Managed` DLLs, which
  are referenced, not copied, plus Lib.Harmony from NuGet.
- **Never shows a window.** The game runs on a desktop of its own (`CreateDesktop`, then `STARTUPINFO.lpDesktop`,
  see `hidden_launch.py`). Its window never appears on the user's screen, can't take focus, and gets no input from
  the user's keyboard or mouse. Rendering continues there, and the shots read the back buffer
  (`ScreenCapture.CaptureScreenshotAsTexture` at the end of the frame). The game runs windowed at 1920x1080
  (`-screen-fullscreen 0 -popupwindow -screen-width/-height`, and `DataSaver.ApplyResolution` forced windowed).
  It runs at BelowNormal priority (`--idle` for Idle), inside a job object that kills the whole process tree on
  timeout, error or Ctrl+C.
- **No sound.** `FMOD.System.setOutput` is forced to `NOSOUND`, so FMOD never opens an audio device. The FMOD master
  is also muted, and Unity's `AudioListener` is set to volume 0 and paused.
- **No Steam.** `SteamManager.Awake` runs with `appID = NONE`, the game's own "no Steam" path, so `SteamAPI` is never
  initialised. The process also gets `SteamAppId`/`SteamGameId`, read from the library's `appmanifest_*.acf`, the way
  Steam starts its games: even if something did call `SteamAPI_RestartAppIfNecessary`, it would not relaunch the game
  through the Steam client. Mixpanel (`MixpanelManager`, `mixpanel.Controller.Initialize`, `Mixpanel.Init`) and
  Unity's own Analytics and PerformanceReporting are off.
- **The player's data is left as it was.** `DataSaver.path_versionFolder` points at a fresh sandbox under
  `work/reference-capture/sandbox/`, so every run starts as a new player (no save, default settings), like Radical's
  sandboxed runs. Unity still writes its PlayerPrefs (the `HKCU\Software\Cup Dog Games\Rubinite` key: window size,
  session counters) and its analytics cache under `LocalLow`. `capture.py` snapshots both before the run and puts them
  back afterwards. If the saves themselves changed (they never have), it keeps the changed copy under
  `work/reference-capture/changed/` and restores the original.
- **Other Rubinite processes are never touched.** If one is running (the player's own session), the capture waits
  for it to exit. If one appears during a run, it is left alone and only reported, and the registry and saves are not
  restored afterwards, because the player's session may have changed them on purpose.

Doorstop calls the entry point before Unity has registered its internal calls. Mono binds an internal call when it
first compiles a method that calls it, so anything compiled at that point that calls, say, `Time.frameCount` breaks
`Time.frameCount` for the whole game (`MissingMethodException`). `Capture.cs` keeps every Unity call out of the boot
path and patches `UnityKeyboardProvider` only after the first scene has loaded. Keep it that way when you change it.

## Time, input and frame numbers

- `Time.captureFramerate = 50`: each frame advances game time by 0.02 s. Run Radical with `RADICAL_FIXED_DT=50`
  (1/50 s per frame) to match. `RADICAL_FIXED_DT=1` steps by `fixedDeltaTime` instead, which is 0.02 only until the game
  changes it: the Intro sets it to 0.016, so a `=1` run plays the Intro 25% slower than the capture.
- `Time.captureFramerate` fixes `deltaTime` only. `unscaledDeltaTime`, `unscaledTime(AsDouble)` and
  `realtimeSinceStartup(AsDouble)` follow the wall clock, where Radical's `RADICAL_FIXED_DT` gives them its virtual
  clock (frame N is N / fps seconds). Shots taken at the old default pace 100 ran unscaled time at half speed:
  TitleMenu's "Select Mode" fade was ~20 frames late.
  - **Managed reads are frame-locked.** Those properties are engine internal calls, which Harmony can't patch, but every
    managed read of them is an IL call. Once the first scene has loaded, `RefCapture/UnscaledLock.cs` rewrites those
    calls, in every loaded assembly but the runtime's, Harmony's, RefCapture's and `UnityEngine.CoreModule`, to frame
    N / fps (116 methods on 2026-12-05: Assembly-CSharp 53 (its AnimatorController timers, menus), InControl 11,
    UnityEngine.UI 11, Cinemachine, TextMeshPro, DOTween, Febucci TextAnimator, UIElements, IMGUI and others;
    `unscaled lock:` in `refcap.log`). Generic methods are left on the wall clock (counted in that line).
  - **Native reads aren't.** An Animator or ParticleSystem on unscaled time is updated by the engine with the wall
    clock. `--pace` (the wall-clock frame cap) equals `--fps` by default, which keeps steady frames at 1 / fps, but slow
    frames (scene loads and their streaming, shots) push the wall clock ahead: ~0.2 s in the first ~250 frames after
    TitleMenu loads, for instance. Each shot records `unscaled_drift_s`, the native wall clock minus game time since
    two frames after its anchor's load (`unscaled_drift_total_s` since the start), and `compare.py` warns at a shot
    (stderr and caption) when it is over half a frame. Shots are PNG-encoded off the main thread to slow frames less.
  - `index.json` records each shot's and run's `fps` and `pace` (missing: fps 50, pace 100) and the lock's method count.
    `compare.py` uses shots with `--fps` (default 50) and `--pace` (default: `--fps`) only, so a capture at another
    simulation rate never passes for `RADICAL_FIXED_DT=50`. The capture logs both deltas every 250 frames (`time:`).
- Frame 0 is the first frame of `GameStartup`, as in Radical.
- Input: the keys of Radical's input script (`down`/`up`/`tap`, `end` releases everything) are added to InControl
  (`UnityKeyboardProvider.GetKeyIsPressed`/`AnyKeyIsPressed`) and to uGUI through a `BaseInput` override on every
  input module: Return/Space is Submit, Escape is Cancel, WASD and the arrows are the axes. The script's mouse buttons
  (`mousedown`/`mouseup`) and position (`mouse x y`, window pixels from the bottom left) reach InControl's
  `UnityMouseProvider` and `Input.mousePosition` (the game's keyboard controls attack with the left button and aim at
  the mouse); uGUI still sees no mouse. Touch reads as absent.
- Level warps: with `--calls <the run's RADICAL_TEST_CALLS file>`, each `RubCompat.RubTrace LoadLevel <build index>`
  call loads the same level in the real game through `ApplicationCore.LoadLevel`, at the same anchored frame. Other
  calls (the trace) are skipped.
- **Frames are aligned on scene loads, not on absolute numbers.** The real game loads scenes at different frames
  than Radical (on route `r6` with `RADICAL_FIXED_DT=50`: TitleMenu at 732 vs 670, Prologue at 5522 vs 5402,
  TutorialLevel at 11562 vs 11404). So every Radical frame F, keys and shots alike, is rewritten as "the scene S that
  Radical last loaded at or before F (load frame L), plus F - L". `SceneTransition` is skipped as an anchor.
  Scene-load frames come from the Radical run's `radical.log` (`--radical-log`), or from
  `--scene-frames TitleMenu=670,...`.
- Radical's `LoadScene` log line names the frame it loads in (`[frame N]`). A log from a Radical before that names
  none, and the parser falls back to the last frame any line named, which can be far too early: through the
  Prologue's last cutscene nothing names a frame, and TutorialLevel was dated ~1000 frames early, so Radical's
  "TutorialLevel +1..+300" shots were the Prologue's big-eye cutscene. `capture.py` and `compare.py` warn about such
  logs. The index's `radical_frame` values from those runs are off the same way; `compare.py --radical-log <a newer
  run>` pairs by scene and offset instead.
- If the real game leaves a scene earlier than Radical did, a shot anchored on that scene lands in the next one. The
  index records the scene that was actually active (`unity_active_scene`), and `compare.py` says so in the caption.

## Usage

```sh
# Real-game shots at the spots of a Radical run (route + its radical.log):
python -I tools/reference-capture/capture.py --route <route.txt> --radical-log <run>/radical.log \
    --shots 1250,1400,11000,13499,14999 [--landmarks 1,60,250] [--extra TutorialLevel#1+5000:late-load+5000] \
    [--prefix shot] [--game <install>] [--out <reference folder>]

# Side by side with that Radical run's RADICAL_RENDER_PROBE_DIR:
python -I tools/reference-capture/compare.py --radical-shots <probe dir> --label radical-<sha>-<route> \
    --route <route.txt> [--pair <radical png>=<reference file>:<name>]
```

- `tools/reference-capture/routes/` holds the reference routes for Radical at `RADICAL_FIXED_DT=50` (`r6.txt`,
  `explore2.txt`, `tutorial-start.txt`; `beast-fight.txt` with `beast-fight-calls.txt`, a warp to BeastLevel and the
  first boss fight, captured with `--calls`): each key at the real game's offset after a scene load, placed after Radical's own loads. Older route
  files timed for `RADICAL_FIXED_DT=1` put the Prologue walk ~970 frames late at `=50` (the Prologue then lasts ~6970
  frames instead of ~6000), which looks like an engine regression and isn't.
- Audio: `--wav` makes FMOD mix into `<run>/fmod.wav` (FMOD's `WAVWRITER` output, in real time, still no device and
  nothing heard) instead of `NOSOUND`. Compare it with a Radical run's `RADICAL_AUDIO=wav:<path>`. `--fmod-trace` logs
  every event the game starts to `<run>/fmod-events.log`: frame, path, volume, parameters, instances, and FMOD's
  channel counts. A Radical run with `RUBINITE_FMOD_TRACE=1` logs the same fields (`RUB_FMOD_EV` lines in its log),
  plus cooldown skips, instance steals and voices stolen or dropped. `--fmod-dry` turns the game's reverbs off (reverb
  return buses muted, SFX reverb DSPs bypassed), to hear what they add. Bypassing `SFX_ExceptUI`'s reverb also drops
  its -4.5 dB dry level. `routes/church-slash.txt` (with `church-slash-calls.txt`) slashes at the church's pews, its bed
  and its fire pit.
- The game comes from `--game`, else `RUBINITE_GAME`, else the game pack's `game.install`. The .NET SDK comes from
  `--dotnet`, else `RADICAL_DOTNET`, else vita-port-kit's `dotnet-*`, else `PATH`.
- The reference folder defaults to `%LOCALAPPDATA%\radical\reference\rubinite`, outside every checkout, so all
  worktrees share it. Shots go to `<scene>/<prefix>-<radical frame>.png`, `<scene>/landmark-load+<n>.png` (n frames
  after the scene loaded) and `<scene>/<name>.png` for `--extra`. `index.json` describes each shot: scene, Radical
  frame, real frame, anchor and offset, the scene actually active, route, how it was reached, a timestamp, and the
  hash of the game's `Assembly-CSharp.dll`. Each run's plan, `refcap.log`, `scenes.tsv` and Unity `player.log` stay in
  `runs/<timestamp>/`.
- A whole route to TutorialLevel and on takes about 3.5 minutes. Pillow is needed for `compare.py` only.
- Every run writes `runs/<timestamp>/frametimes.tsv`, one row a frame: the wall clock since the process started, the
  time since the last frame's end, and Unity's FrameTimingManager figures (0 in this player). With `--pace 0` the frame
  rate is uncapped, for frame-time comparisons with Radical (`docs/perf-memory-vs-unity.md`).

### Diagnostics: the real game without a stage, and its render textures

To find which stage of the pipeline makes a difference, capture the real game with that stage off and compare it with
Radical with the same stage off. Write these captures to their own `--out`, never the shared reference folder.

- `--disable PostProcessLayer,AmplifyColorEffect`: every enabled Behaviour of those class names is switched off each
  frame, before it renders. `refcap.log` logs how many every 250 frames (`disable:`).
- `--dump-rt LightingMap`: that RenderTexture is read back beside every shot as `<shot>-rt-<name>.png`. That's the
  mask the game's light sprites draw, which `AmplifyColor_Dark` reads (Radical writes the same thing for its own camera
  targets: `shot-<frame>-rt-<camera>.png`).
- `--hide "<path suffix>"` (repeatable): every Renderer whose hierarchy path ends with that (whole names:
  `"Floor/light (3)/light_mask"`, or just `CharacterLightMask`) is switched off each frame, before it renders. With
  `--dump-rt`, that shows what single sprites add to a render texture. `refcap.log` logs how many every 250 frames
  (`hide:`).
- `--probe "<path suffix>"` (repeatable): at every shot, `refcap.log` gets a `probe` line for each matching Renderer: its
  path, whether it's on and visible, layer, sorting layer and order, SpriteRenderer colour (round-trip floats) and
  sprite, material, shader, queue, `_Color`, keywords and world bounds. `--probe camera:<name>` logs every enabled
  Renderer on a layer that camera draws (`camera:LightMaskCamera`: what the light mask is made of).
- `--perf <frames>`: at every shot, `refcap.log` gets a `perf` line with Unity's own memory totals (the Profiler's
  allocated and reserved, the Mono heap) and the last N frames' wall times (mean, p50, p99, max). The OS's figures
  for the game's process (private bytes, working set, GPU memory) come from `tools/perf-vs-unity/sample.py`, run
  beside the capture: inside the player, `Process` reads 0 under Unity's Mono. See `docs/perf-memory-vs-unity.md`.

### Diagnostics: what the Animator does with short activation pulses

`--pulses <tsv>` watches AnimationClip `m_IsActive` / `m_Enabled` runs ("pulses") in the real game, to compare
Radical's Animator sampling with Unity's at a given `--fps`. The TSV has one pulse a
line: clip name, binding path (relative to the Animator), `m_IsActive` or `m_Enabled`, start and end in seconds, the
value (1 or 0), and optionally the clip's length (Timeline clips share names like `Recorded`; the length tells them
apart). `RefCapture/PulseWatch.cs` writes `runs/<timestamp>/pulses.log`, one `<frame>\t<event>` line each:

- `watch`: an Animator whose controller plays one of the clips, with its targets and their state (every 10 frames and
  at each scene load, so pooled and spawned Animators are found too).
- `anim`: after the Animators ran (`LateUpdate`), a layer playing a pulse clip, on the frame it enters a state
  (`ENTER`; a transition's target is `NEW`), on the frame after, and whenever the step since the last frame touches a
  pulse window: clip, normalized time, clip time, length and speed.
- `state`: a target's `activeSelf`, `activeInHierarchy` and the `enabled` flags of its components, when they change.
- `probe OnEnable|OnDisable`: from a probe component added to each `m_IsActive` target, with the managed caller
  (`native` when the Animator or the engine switched it).
- `fmod Play` (a target's `StudioEventEmitter.Play`, with the event path), `fmod OneShot` (`OneShotEmitter`), `hit`
  (`AttackTrigger.Hit`, a hitbox that landed).
- `timeline`: every Timeline AnimationTrack clip (and infinite clip) holding a listed pulse, with its start, duration,
  clip-in, time scale, extrapolation and the director's wrap mode; `BEYOND-TRIMMED-END` marks a pulse the clip never
  plays.

`tools/reference-capture/pulse_report.py <run>/pulses.log <fps> --tsv <tsv>` sums it up per pulse: for entry pulses
(start 0), each state entry with the target's state before it and what happened on the entry frame and the two after;
for mid-clip pulses, each step that jumped the window or sampled inside it. `--quit-after <scene>#<n>+<frames>` ends a
run without shots (use `--landmarks ""`). At `--fps` other than 50, rescale a route's frames after the level load by
fps / 50 so its inputs land at the same game time.

To log every state entry and transition rather than pulses, list every clip with an empty path and a window no
sample reaches (`<clip>\t\tm_Enabled\t1000\t1000.001\t1`): each Animator playing those clips is then watched, and
its `ENTER` / `NEW` lines show the time Unity samples on a state's first frame (radical's
`anim/entry-time-sampling` measured `Play()`, `CrossFadeInFixedTime` and controller transitions this way).

### Diagnostics: the boss fight against Radical's

`--boss-trace N` logs a `bosstrace` line to refcap.log every N frames: Ruby's position, HP and state, and the level
boss's name, position, HP, dead flag and behaviour tree's current node (plus the worms' HP in PlagueRootLevel), the
fields of RubTrace's `RUB_TRACE`. Run a win route with it in the real game, and the same route in Radical with the
calls file's `RubTrace Install` at the same interval, then line them up:

```
python -I tools/reference-capture/compare_traces.py <run>/refcap.log <level scene> --radical-load <frame> \
    <main radical.log or traces.txt> <PR's> --label main --label pr
```

`--radical-load` is the level's load frame in the Radical runs (what `--scene-frames` gave capture.py). It reports
the boss's death frame (or its HP at the end), the first frame the boss's HP and current node differ from the real
game's, how many of the real game's node changes each run makes within 3 frames, how far Ruby is from her real-game
position, and the frame each of her attacks enters `Attack` and the first frame she moves. With `--boss-trace 1` and
`RubTrace Install 1` both sides are per frame; that shows a one-frame shift (radical#423's entry-time sampling was
checked this way: Ruby's lunge starts 5 frames after she enters an attack in the real game and on #423, 4 on the
build before it).

The real game is deterministic at a fixed `--fps` until a fight's first boundary case: two runs of the same plan
differ by 0.01 on average (Hall at load+700), but fights part between runs ("Exact traces" below says why), so a
fight difference after that point is not necessarily Radical's.

- Determinism: `tools/determinism.py` runs a route twice under `RADICAL_FIXED_DT=50` with `RUBINITE_TRACE_EXACT=1`
  (RubTrace logs full-precision positions, velocities, times and a probe of `UnityEngine.Random` every FixedUpdate and
  frame) and prints the first line where the runs part (below, with the run-folder pitfall).
- `--keep-saves`: the run's sandbox saves are copied to `runs/<timestamp>/saves/` before the sandbox is removed, to
  compare what the real game wrote with Radical's `<run>/sandbox/Cup Dog Games/Rubinite/Release/`. Both are `ENC1:`
  (AES-256-CBC, `recovered/compat/RubSaveCrypto.cs`); compare `currentValue`s, as `lastUseTime` is a timestamp.
  Note that `RubSaveCrypto`'s per-path write coalescing runs on PC builds too (skipping redundant re-encryption and disk
  writes when the plaintext for a path is unchanged and the file still exists on disk).
- With `--calls`, the calls file's TEST-ONLY fight hooks `RubTrace.BossHp(<hp>)` (for `PlagueRootLevel`, where
  `level.boss` is the 5-worm `PlagueRootCore` counter, it sets the HP of every active `PlagueRootBodyManager` worm),
  `RubTrace.God(<1|2|0>)` (2: back to full below full HP, not under half; also clears `Poison_Debuff` so poison doesn't
  instant-kill at full HP), `RubTrace.NearBoss(1)` and `RubTrace.ToExit(1)` (`recovered/compat/RubTrace.cs`) are
  applied in the real game too, through the same fields, so all fourteen boss win routes (`routes/beast-win.txt`,
  `ghost-win.txt`, `guardian-win.txt`, `queen-win.txt`, `witch-win.txt`, `master-win.txt`, `nestling-win.txt`,
  `eyes-tree-win.txt`, `plague-root-win.txt`, `plague-win.txt`, `cult-win.txt`, `guardian2-win.txt`,
  `witch-first-run-win.txt`, `dark-ruby-win.txt` with their `-calls.txt`; [fights.md](fights.md) maps every fight)
  can be compared. `refcap.log` logs them (`hook`).
  A long fight doesn't replay to the frame (float noise grows), so the Ghost, Guardian, Witch, Master and Nestling
  routes don't count on where or when the boss dies: NearBoss keeps the player at the body's ExecutionInteractItem
  until the execution plays, and each round of attacks pauses for Execute. `refcap.log` logs the level's exit after a
  boss fight every 250 frames (`exit BackPoint on|off`), as Radical's trace does (`exit=`).

### Diagnostics: exact traces, the real game's run against one Radical run

`--boss-trace` lines up fights at 2-decimal precision. To find the first frame two runs really part, trace both
sides in full precision, every FixedUpdate and frame, and set them up so they can match:

- `--exact` writes `<run>/det.log`: a `RUB_DET` line every FixedUpdate and frame (after the Driver's LateUpdate),
  with RubTrace's `RUBINITE_TRACE_EXACT=1` fields and format: the float and double times (`t`, `td`, `ftd`, `dt`,
  `fdt`, `ts`), a probe of `UnityEngine.Random` (the next value, drawn and put back), Ruby's position, velocity, HP and
  state, the boss's position, velocity, HP and behaviour-tree node, and on frame lines each playing
  PlayableDirector's time (`dir:<name>=<time>`). A `RUB_DET load` line marks each scene load.
- `--seed-on-load <scene>:<n>` calls `UnityEngine.Random.InitState(n)` when the scene first loads (Unity seeds Random
  from the clock at start-up). Radical's side: `RUBINITE_SEED_ON_LOAD=<scene>:<n>`.
- `--fixed-dt-at-start 0.016` sets `Time.fixedDeltaTime` in frame 2's Update. The game sets it to 0.016 itself
  (TimeScaleManager, the frame after the level warp), and the fixed steps keep the phase against the frames that
  switch gives them, so it moves with the warp. Pinned at frame 2, it is the same on both sides whatever the warp
  frame. Radical's side: `RUBINITE_FIXED_DT_AT_START=0.016`. RubTrace pins it in its first Update at
  `Time.frameCount` 2 or later. Since `xob0t/radical#486`, Radical's first frame has frameCount 1, as Unity's, so a
  calls file's `frame 2 call RubCompat.RubTrace Install` runs at frameCount 3. For a lined-up run, install it at
  `frame 1`.
- `--overlap-log FROM-TO` adds a `RUB_OVL` line to det.log for every `Collider2D.Overlap(ContactFilter2D, List)` call
  in those frames, with the collider, its bounds and Rigidbody2D, and the results in order (the game's
  `ColliderTrigger` hits each result).

The real game's level loads 30–70 frames after its warp, depending on the wall clock. Radical's loads 28 frames after
its own. To make a Radical run match one real run, shift the Radical route's warp and every later frame by
`<real load frame> - 929` (`- 928` before `xob0t/radical#486`, whose first frame is Unity's): the level then loads on
the same frame, at the same `Time.time`. Then compare:

```
python -I tools/reference-capture/det_compare.py <run>/det.log <radical run>/run/radical.log --level <scene>
python -I tools/reference-capture/random_draws.py <det.log or radical.log> <scene> <seed> [from] [to]
```

`det_compare.py` prints the first frame each field differs. Floats compare as float32 (Mono prints 9 digits, .NET the
shortest round trip) and double times to 1e-12. `random_draws.py` replays Unity's Xorshift128 from the seed and
prints how many values were drawn on each frame. Two runs that draw a different number of values on a frame part
there, and the frame's draws show whose script drew them.

**The real game doesn't replay its own fights.** Two runs of the same plan agree to the frame until a fight's first
boundary case, then part (EyesTree: load+899 to 902; Guardian: +2316; Queen: +3792). Three things move between runs:

- Random's seed: the clock.
- The level's load frame: wall-clock load time. Inputs are anchored on the load, so `Time.time` at a given input
  differs between runs, and a deadline that lands on a frame boundary (`Time.time > start + duration`) can fall
  either side of it.
- The fixed steps' phase against the load: it is set where `fixedDeltaTime` switches to 0.016, at the warp.

Fixed seed and phase leave the load frame. Two such runs (loads at 953 and 956) still part, at load+912 and load+899.
A Radical run lined up on one of them follows it to the frame, up to the next boundary case.

**Mono's float precision.** The shipped game runs on Mono, whose JIT Unity starts with `-O=-float32`: a `float` on the
evaluation stack is a double, rounded to float32 only when it is stored, passed, returned or converted. `WaitNode`'s
`Time.time > startTime + duration` with `duration` 0.4 is then true one frame earlier than in float32 arithmetic
(dn2cpp's default, and IL2CPP's). For lined-up comparisons, build the PC GameAssembly with Mono's float semantics
(Radical's `build.py --dn2cpp-float-semantics mono`, [radical's aot-runtime.md](https://github.com/xob0t/radical/blob/main/docs/aot-runtime.md)):

```
python -I recovered/build.py --arch x64 --backend dn2cpp --dn2cpp-float-semantics mono
```

It is for parity runs on PC only: Radical refuses it for `--arch armv7`, and normal builds leave it off. On EyesTree,
lined up with seeded real runs (Steam builds 26734516 and 27284952 alike), the default build parts at load+899
(`WaitNode`); with Mono's floats the first difference moves to load+908/909, Ruby's contact push-out against the tree.

### Boss-route death-frame baselines (`RADICAL_FIXED_DT=50`, PC defaults, Steam build `27284952`)

Requires `xob0t/radical#351` (current-`fixedDeltaTime` fixed-step evaluation, so hit-stop slow-motion steps run instead of being skipped) and `xob0t/radical#360` (polygon pieces Box2D rejects are dropped instead of attached with unset vertices; before it, Queen, Nestling and Ghost could vary from run to run). Measured headless on Linux `--no-dxvk` under `setarch x86_64 -R`, and reproduced on Windows with the null renderer.

Since `xob0t/radical#486` (Unity's first frame: `Time.frameCount` 1 and one step of time on the first frame, 2026-12-11) every death frame moved: by the frame number alone (+1) on seven routes, and on six the fight plays out differently (queen 6017 → 6192, ghost 7520 → 9339, guardian 7529 → 7643, plague 5015 → 5277, guardian2 6335 → 7146, witch-first-run 7337 → 6816). Main with its level warp one frame later reproduces those fights, so this is the clock alone: the real game's own runs part their fights over such one-frame load differences. `plague-root-win` moved with `xob0t/radical#485` (animated bools as Unity's: a worm's `Pusher_FB` comes on during a blend, as in Unity), 5591 → 6374, and with #486 to 6375.

Before it: current as of radical `cab4f2a` + this repo `8faba7d` (2026-12-10), and re-measured on Steam build `27284952` (game version `8e49ae2`, installed 2026-12-10) with the same radical: all nine death frames are unchanged, and every `RUB_TRACE` line of every route is identical to the same radical's run on build `26734516`. The update (es-US, localized frame-rate labels, text fixes) changes nothing these routes reach. Runs on build `26734516` are no longer supported (the game pack pins `27284952`). Since the earlier table these moved every death frame: the Animator samples a script-entered state at its entry time (`xob0t/radical#423`), Unity's tick clock (`#430`), a Timeline holds its start time on the frame it is played (`#432`), no TOI between two Discrete bodies (`#433`), PPv2 dithering no longer draws from `UnityEngine.Random` (#129 here), and the re-timed `beast-win`, `nestling-win` and `plague-root-win` routes (#123, #130 here). Each change moved the run closer to the real game's own traces. The `~` exit and transition frames in the last column predate those changes; treat them as rough positions.

| Route | Frames | Boss death frame | Exit / Ending Transition |
|---|---:|---:|---|
| `beast-win` | 16025 | 2766 | `ExecutionCutScene` (~2801) |
| `witch-win` | 10000 | 6249 | `ExecutionCutScene_SecondRun` (~6662) → `EndingSeaCutscene` (~9938) |
| `plague-root-win` | 8000 | 6375 | `IsPlagueRootDefeated` achievement unlock |
| `queen-win` | 10200 | 6192 | `QueenDisapper` → `BloodSea` (~8569) |
| `nestling-win` | 9200 | 6540 | `ExecutionCutScene` (~7439) |
| `eyes-tree-win` | 5600 | 2970 | `exit=on` (~4406) → `BackFromEyesTreeLevel` (~4844) |
| `master-win` | 8600 | 6513 | `ExecutionCutScene_First` (~6719) → `MasterMemoryAndExecution` (~7895) |
| `ghost-win` | 13100 | 9339 | `ExecutionCutScene` (~9002) → `Corridor3` (~11365) |
| `guardian-win` | 13100 | 7643 | `ExecutionCutScene1` (~7718) |
| `plague-win` | 7000 | 5277 | `ExecutionCutScene` (~5219) |
| `cult-win` | 8000 | 5955 | `ExecutionCutScene` (~6149) |
| `guardian2-win` | 8500 | 7146 | `ExecutionCutScene2` (~6518) |
| `witch-first-run-win` | 10300 | 6816 | `ExecutionCutScene` (~7547) → `FirstRunEnding` (~9034) |
| `dark-ruby-win` | 7600 | 5253 | `DarkRubyFinishCutscene` → `MasterSceneCamp` |

The last five (added 2026-12-10, radical `fbdbcf3` + this repo's routes) cover the fights the first nine didn't:
[fights.md](fights.md) lists every fight scene and how the story, the bench and these routes reach it. Each reached
its death frame twice in a row (the gate's base and candidate sides, identical runs). They have no real-game
reference captures yet.

`dark-ruby-win`'s 5253 is radical#493's (Unity's script start order, on #486's first frame). Dark Ruby PerfectDodges
a hit outside its hurt window, and on that build the route's old attacks from frame 5000 never met one, so its
eight-direction attacks now start at 5090 (any start from 5030 to 5150 lands the hit, 162 frames in).

### The Radical side: one fresh folder per run, and checking that a route replays

- **Give every Radical run its own empty `--work` folder.** Radical saves into `<work>/sandbox/` (`persistentDataPath`
  and the file-backed `PlayerPrefs`), and nothing empties it between runs. A second run in the same folder starts as a
  returning player: the first run's saves and `SettingData.json` are there, so the title menu offers Continue, the save
  menu opens on the last slot used, the usual "missing first save" exception is gone, and a New Game route can end up
  somewhere else (one rerun went to TutorialLevel instead of the Prologue). It looks like nondeterminism or a
  regression, and it is neither. A wrapper that reuses its output folder name has the same problem: delete the folder or
  pick a new name each time. The capture tool already starts the real game from a fresh sandbox every run.
- **Check that the route replays before you trust a comparison that hangs on it.** The win and exit routes need two
  runs of the same inputs to be identical frame for frame (radical#193 fixed the last known cause, the order bodies
  entered Box2D). `tools/determinism.py` runs a route twice, each in an emptied folder, and prints the first `RUB_DET`
  line where the runs part, with the three before it:

  ```sh
  python -I tools/determinism.py --radical <radical.exe> --schemas <typetrees> \
      --route tools/reference-capture/routes/beast-win.txt \
      --calls tools/reference-capture/routes/beast-win-calls.txt --frames 6000 [--runs 3]
  ```

  The calls file must install RubTrace (`RubTrace.Install`), which writes the `RUB_DET` lines when
  `RUBINITE_TRACE_EXACT=1`, and its `RADICAL_TEST_CALLS_ALLOW` comment gives the allowlist. Exit 0 means identical
  runs. When the runs part, the first differing line tells you the frame and whether a time, a position or the
  `Random` probe moved first. Run it after an engine change to physics, timing or update order, and before writing a
  new hook route.

### Routes on the PS Vita: the pad versions

On the PS Vita the game is in `ControllerType.JoyStick` (`RubCompat.Pad`) and reads only InControl's pad actions, so a
keyboard/mouse route moves nothing there. `pad_route.py` writes the same route for the pad, with the game's default
joystick bindings on joystick 1 (Space and Return Cross, mouse 0 Square, F Circle, E Triangle, mouse 1 R, LeftShift L,
R D-pad up, Escape Start, WASD the left stick):

```sh
python -I tools/reference-capture/pad_route.py tools/reference-capture/routes/nestling-win.txt -o work/nestling-win-pad.txt
```

A pad aims with the left stick (Rubinite's `IController.AimingStick` is the `Move` action), so while an attack or
Focus button is held the stick points where the mouse pointed, from the screen centre. The route adds
`frame -1 connect joystick1 "PS Vita"`, so a PC run takes the console's code path too. It plays the same fight
(`nestling-win-pad` launches the egg into the lava ring and fights Phase 1 as the keyboard route does) but doesn't
replay it to the frame; use it for load and perf runs on the console (`run.py game --input`, with the route's calls
file), not for traces against references.

## Limits

- Only keys and the mouse are replayed: an input script that uses pads, text, focus or close is refused.
- The real game's physics, loading and timing are its own, so a route tuned for Radical can drift: on `r6` the real
  game is still in TutorialLevel's opening dialogue at Radical's frame 14999, which needs Return to advance.
  Content-matched pairs (`--pair`) cover spots that both reach at different times.
- Shots are what the game presented, at the window's size. They aren't pixel-exact across GPUs or driver versions.
