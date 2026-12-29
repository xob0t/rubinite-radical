// The reference capture inside the real Rubinite (docs/reference-capture.md).
//
// Boot() runs from Doorstop before the first scene. It reads the plan (Config.cs) and installs Harmony patches:
//   - FMOD.System.setOutput -> OUTPUTTYPE.NOSOUND: FMOD never opens an audio device;
//   - SteamManager.Awake with appID NONE (the game's own "no Steam" path): SteamAPI is never initialised, so nothing
//     relaunches the game through Steam and no stats, achievements or cloud calls happen;
//   - Mixpanel: MixpanelManager's constructor and Mixpanel's controller start-up are skipped (no analytics);
//   - DataSaver.path_versionFolder -> the plan's sandbox: saves and settings never touch the player's real ones;
//   - DataSaver.ApplyResolution -> windowed at the plan's size;
//   - InControl's UnityKeyboardProvider.GetKeyIsPressed / AnyKeyIsPressed -> OR the scripted keys in;
//   - InControl's UnityMouseProvider.Update and Input.mousePosition -> the scripted mouse buttons (keys
//     Mouse0..Mouse6) and position (the game's keyboard controls attack with the left button and aim at the mouse).
//     Input.GetMouseButton is an internal call, which Harmony can't patch, so code that asks Unity directly sees no
//     button.
// The first sceneLoaded frame-locks the managed reads of unscaled time (UnscaledLock.cs) and creates the Driver, which
// fixes time (Time.captureFramerate), keeps everything muted, feeds uGUI through a BaseInput override, counts frames,
// replays the route's level warps, takes the shots at the end of their frames (with how far the native wall clock
// drifted from game time since the shot's anchor), and quits once the shots are written.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Threading;
using HarmonyLib;
using InControl;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.SceneManagement;

namespace RefCapture
{
    public static class Capture
    {
        internal static Config Plan;
        internal static StreamWriter LogFile;
        internal static int BaseFrame = -1;           // Time.frameCount of frame 0
        static readonly Dictionary<string, int> loads = new Dictionary<string, int>();
        static readonly Dictionary<string, bool> scriptedDown = new Dictionary<string, bool>();
        static bool driverMade;
        // Wall clock minus game time (Time.unscaledTimeAsDouble - Time.timeAsDouble, the native values) two frames after
        // each anchor's load, once that load's slow frame is behind: a shot's drift is its own value minus its anchor's.
        internal static readonly Dictionary<string, double> AnchorBase = new Dictionary<string, double>();
        internal static readonly List<KeyValuePair<string, int>> PendingBases = new List<KeyValuePair<string, int>>();

        public static void Boot()
        {
            string planPath = Environment.GetEnvironmentVariable("RUBINITE_REFCAP");
            if (string.IsNullOrEmpty(planPath))
                return; // started without a plan: behave as if not installed
            try
            {
                Plan = Config.Load(planPath);
                Directory.CreateDirectory(Plan.Out);
                Directory.CreateDirectory(Plan.Sandbox);
                LogFile = new StreamWriter(System.IO.Path.Combine(Plan.Out, "refcap.log"), false) { AutoFlush = true };
                Log("plan " + planPath + ": " + Plan.Keys.Count + " key events, " + Plan.Shots.Count + " shots, fps " +
                    Plan.Fps + ", pace " + Plan.Pace + ", size " + Plan.Width + "x" + Plan.Height);
                Patch();
                SceneManager.sceneLoaded += OnSceneLoaded;
            }
            catch (Exception e)
            {
                Log("boot failed: " + e);
                // Without the patches the game would make sound and use Steam and the real saves: stop it.
                Environment.Exit(3);
            }
        }

        internal static void Log(string msg)
        {
            string line = DateTime.Now.ToString("HH:mm:ss.fff", CultureInfo.InvariantCulture) + " [" + CurrentFrame() + "] " + msg;
            try { LogFile?.WriteLine(line); } catch { }
        }

        internal static int CurrentFrame() => BaseFrame < 0 ? -1 : Now();

        // Doorstop calls Boot() before Unity has registered its internal calls, and Mono binds an internal call when it
        // compiles the first method that calls it: a method compiled during Boot that calls e.g. Time.frameCount
        // directly leaves Time.frameCount throwing MissingMethodException for the whole game. So code that Boot runs
        // never calls an extern Unity property itself; this one, compiled only once a scene has loaded, does.
        [MethodImpl(MethodImplOptions.NoInlining)]
        static int Now() => Time.frameCount - BaseFrame;

        // ------------------------------------------------------------------------------------------- patches

        static void Patch()
        {
            var h = new Harmony("rubinite.refcap");
            int n = 0;
            n += Prefix(h, AccessTools.Method(typeof(FMOD.System), "setOutput"), nameof(SetOutputPrefix));
            n += Prefix(h, AccessTools.Method(typeof(SteamManager), "Awake"), nameof(SteamAwakePrefix));
            n += Prefix(h, AccessTools.Constructor(typeof(MixpanelManager)), nameof(SkipPrefix));
            Type mpController = AccessTools.TypeByName("mixpanel.Controller");
            Type mp = AccessTools.TypeByName("mixpanel.Mixpanel");
            n += Prefix(h, mpController == null ? null : AccessTools.Method(mpController, "Initialize"), nameof(SkipPrefix));
            n += Prefix(h, mp == null ? null : AccessTools.Method(mp, "Init"), nameof(SkipPrefix));
            n += Prefix(h, AccessTools.PropertyGetter(typeof(DataSaver), "path_versionFolder"), nameof(VersionFolderPrefix));
            n += Prefix(h, AccessTools.Method(typeof(DataSaver), "ApplyResolution"), nameof(ApplyResolutionPrefix));
            Log("patched " + n + " of 7 methods at boot");
            if (n != 7) throw new Exception("not every patch applied");
            if (Plan.Wav != null && Prefix(h, AccessTools.Method(typeof(FMOD.Studio.System), "initialize"), nameof(StudioInitializePrefix)) != 1)
                throw new Exception("wav: FMOD.Studio.System.initialize not patched");
        }

        // Input patches wait for the first scene: UnityKeyboardProvider.AnyKeyIsPressed calls Input.anyKey, and Harmony
        // compiles the patched method (original body included) when it patches.
        static void PatchInput()
        {
            var h = new Harmony("rubinite.refcap.input");
            int n = 0;
            n += Postfix(h, AccessTools.Method(typeof(UnityKeyboardProvider), "GetKeyIsPressed"), nameof(GetKeyIsPressedPostfix));
            n += Postfix(h, AccessTools.Method(typeof(UnityKeyboardProvider), "AnyKeyIsPressed"), nameof(AnyKeyIsPressedPostfix));
            n += Postfix(h, AccessTools.Method(typeof(UnityMouseProvider), "Update"), nameof(MouseUpdatePostfix));
            n += Postfix(h, AccessTools.PropertyGetter(typeof(Input), "mousePosition"), nameof(MousePositionPostfix));
            Log("patched " + n + " of 4 input methods");
        }

        static int Prefix(Harmony h, MethodBase target, string name)
        {
            if (target == null) { Log("patch target missing for " + name); return 0; }
            h.Patch(target, prefix: new HarmonyMethod(typeof(Capture).GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic)));
            Log("prefix " + target.DeclaringType.FullName + "." + target.Name);
            return 1;
        }

        static int Postfix(Harmony h, MethodBase target, string name)
        {
            if (target == null) { Log("patch target missing for " + name); return 0; }
            h.Patch(target, postfix: new HarmonyMethod(typeof(Capture).GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic)));
            Log("postfix " + target.DeclaringType.FullName + "." + target.Name);
            return 1;
        }

        static void SetOutputPrefix(ref FMOD.OUTPUTTYPE output)
        {
            // wav: FMOD's WAVWRITER mixes in real time (its own thread, like a device) into Plan.Wav, which
            // StudioInitializePrefix hands to System::init. No device is opened either way.
            FMOD.OUTPUTTYPE to = Plan.Wav != null ? FMOD.OUTPUTTYPE.WAVWRITER : FMOD.OUTPUTTYPE.NOSOUND;
            Log("FMOD setOutput " + output + " -> " + to);
            output = to;
        }

        static IntPtr wavPath;

        // WAVWRITER takes its file name as System::init's extradriverdata (a char*); without one it writes
        // fmodoutput.wav into the working directory, which is the game's folder.
        static void StudioInitializePrefix(ref IntPtr extradriverdata)
        {
            if (wavPath == IntPtr.Zero) wavPath = System.Runtime.InteropServices.Marshal.StringToHGlobalAnsi(Plan.Wav);
            extradriverdata = wavPath;
            Log("FMOD init: WAVWRITER to " + Plan.Wav);
        }

        static void SteamAwakePrefix(SteamManager __instance)
        {
            __instance.appID = SteamIDEnum.NONE;
            Log("SteamManager.Awake: appID NONE (Steam API not started)");
        }

        static bool SkipPrefix() => false;

        static bool VersionFolderPrefix(ref string __result)
        {
            __result = Plan.Sandbox;
            return false;
        }

        static void ApplyResolutionPrefix(ref int width, ref int height, ref bool isFullScreen)
        {
            Log("DataSaver.ApplyResolution " + width + "x" + height + (isFullScreen ? " fullscreen" : " windowed") +
                " -> " + Plan.Width + "x" + Plan.Height + " windowed");
            width = Plan.Width;
            height = Plan.Height;
            isFullScreen = false;
        }

        static void GetKeyIsPressedPostfix(Key control, ref bool __result)
        {
            if (!__result && Plan.Keys.Count > 0 && KeyDown(control.ToString())) __result = true;
        }

        // In a class of their own so that nothing builds them before the first scene (Boot touches no Unity type).
        static class MouseFields
        {
            // UnityMouseProvider.buttonPressed: 1, 2, 3 are the left, right and middle buttons, 10..13 the rest.
            internal static readonly AccessTools.FieldRef<UnityMouseProvider, bool[]> Buttons =
                AccessTools.FieldRefAccess<UnityMouseProvider, bool[]>("buttonPressed");
            internal static readonly AccessTools.FieldRef<UnityMouseProvider, Vector2> Position =
                AccessTools.FieldRefAccess<UnityMouseProvider, Vector2>("position");
            internal static readonly int[] Slot = { 1, 2, 3, 10, 11, 12, 13 };
        }

        static void MouseUpdatePostfix(UnityMouseProvider __instance)
        {
            if (Plan.Keys.Count == 0) return;
            bool[] pressed = MouseFields.Buttons(__instance);
            for (int b = 0; b < MouseFields.Slot.Length; b++)
                if (KeyDown("Mouse" + b)) pressed[MouseFields.Slot[b]] = true;
            if (MousePosition(out Vector2 at)) MouseFields.Position(__instance) = at;
        }

        static void MousePositionPostfix(ref Vector3 __result)
        {
            if (Plan.Keys.Count > 0 && MousePosition(out Vector2 at)) __result = new Vector3(at.x, at.y, 0f);
        }

        static void AnyKeyIsPressedPostfix(ref bool __result)
        {
            if (__result) return;
            UpdateKeys(CurrentFrame());
            foreach (var kv in scriptedDown) if (kv.Value) { __result = true; return; }
        }

        // ------------------------------------------------------------------------------------------- the route

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (!driverMade)
            {
                driverMade = true;
                BaseFrame = FrameCountNow();
                PatchInput();
                try { UnscaledLock.Patch(new Harmony("rubinite.refcap.time"), Plan.Fps); }
                catch (Exception e) { Log("unscaled lock failed: " + e); }
                var go = new GameObject("RefCapture");
                UnityEngine.Object.DontDestroyOnLoad(go);
                go.hideFlags = HideFlags.HideAndDontSave;
                go.AddComponent<Driver>();
                if (Plan.OverlapFrom >= 0)
                {
                    try { ExactTrace.PatchOverlap(new Harmony("rubinite.refcap.overlap")); }
                    catch (Exception e) { Log("overlaplog failed: " + e); }
                }
                if (Plan.FmodTrace)
                {
                    try { FmodTrace.Patch(new Harmony("rubinite.refcap.fmodtrace"), Plan.Out); }
                    catch (Exception e) { Log("fmodtrace failed: " + e); }
                }
                if (Plan.Pulses != null)
                {
                    try { PulseWatch.Load(Plan.Pulses, Plan.Out); PulseWatch.Patch(new Harmony("rubinite.refcap.pulses")); }
                    catch (Exception e) { Log("pulses failed: " + e); }
                }
                Resolve("start", 0);
                PendingBases.Add(new KeyValuePair<string, int>("start", 0));
            }
            int frame = CurrentFrame();
            loads.TryGetValue(scene.name, out int count);
            loads[scene.name] = ++count;
            Log("scene loaded '" + scene.name + "' #" + count + " (" + mode + ")");
            if (Plan.Exact || Plan.SeedScene != null) ExactTrace.SceneLoaded(scene.name, count);
            try { File.AppendAllText(System.IO.Path.Combine(Plan.Out, "scenes.tsv"), frame + "\t" + scene.name + "\t" + count + "\t" + mode + "\n"); }
            catch { }
            Resolve(scene.name + "#" + count, frame);
            if (PulseWatch.On) PulseWatch.Scan();
            PendingBases.Add(new KeyValuePair<string, int>(scene.name + "#" + count, frame));
        }

        // Native wall clock minus game time; this assembly isn't rewritten by UnscaledLock, so these are the real values.
        [MethodImpl(MethodImplOptions.NoInlining)]
        internal static double WallMinusGame() => Time.unscaledTimeAsDouble - Time.timeAsDouble;

        internal static void TakeBases(int frame)
        {
            for (int i = PendingBases.Count - 1; i >= 0; i--)
            {
                if (frame < PendingBases[i].Value + 2) continue;
                AnchorBase[PendingBases[i].Key] = WallMinusGame();
                PendingBases.RemoveAt(i);
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static int FrameCountNow() => Time.frameCount;

        static void Resolve(string anchor, int frame)
        {
            foreach (var list in new[] { Plan.Keys, Plan.Shots, Plan.Quits, Plan.Loads, Plan.Hooks })
                foreach (Anchored a in list)
                    if (a.Frame < 0 && a.Anchor == anchor)
                        a.Frame = frame + a.Offset;
        }

        // Key state is a function of the frame number (whoever reads input first in a frame sees the same state): the
        // last resolved event of a key at or before the frame wins.
        static int keysFrame = int.MinValue;
        static bool scriptedPosSet;
        static Vector2 scriptedPos;

        internal static void UpdateKeys(int frame)
        {
            if (frame == keysFrame) return;
            keysFrame = frame;
            scriptedDown.Clear();
            var best = new Dictionary<string, int>();
            int posFrame = int.MinValue;
            foreach (Anchored a in Plan.Keys)
            {
                if (a.Frame < 0 || a.Frame > frame) continue;
                if (a.Verb == "pos")
                {
                    if (a.Frame < posFrame) continue;
                    posFrame = a.Frame;
                    string[] xy = a.Key.Split(',');
                    scriptedPos = new Vector2(float.Parse(xy[0], CultureInfo.InvariantCulture), float.Parse(xy[1], CultureInfo.InvariantCulture));
                    continue;
                }
                if (best.TryGetValue(a.Key, out int at) && at > a.Frame) continue;
                best[a.Key] = a.Frame;
                scriptedDown[a.Key] = a.Verb == "down";
            }
        }

        internal static bool KeyDown(string name)
        {
            UpdateKeys(CurrentFrame());
            return scriptedDown.TryGetValue(name, out bool d) && d;
        }

        // The scripted mouse position (window pixels from the bottom left, as Radical's script), once one is set.
        internal static bool MousePosition(out Vector2 at)
        {
            UpdateKeys(CurrentFrame());
            scriptedPosSet = false;
            foreach (Anchored a in Plan.Keys)
                if (a.Verb == "pos" && a.Frame >= 0 && a.Frame <= CurrentFrame()) { scriptedPosSet = true; break; }
            at = scriptedPos;
            return scriptedPosSet;
        }

        internal static bool KeyPressedThisFrame(string name, int frame)
        {
            foreach (Anchored a in Plan.Keys)
                if (a.Frame == frame && a.Key == name && a.Verb == "down") return true;
            return false;
        }

        internal static bool KeyReleasedThisFrame(string name, int frame)
        {
            foreach (Anchored a in Plan.Keys)
                if (a.Frame == frame && a.Key == name && a.Verb == "up") return true;
            return false;
        }
    }

    // uGUI reads input through BaseInputModule.input; this override answers from the script only, so the real mouse
    // (which never reaches the hidden desktop anyway) can't move the selection.
    internal sealed class ScriptedInput : BaseInput
    {
        static int F => Capture.CurrentFrame();

        public override bool GetButtonDown(string buttonName)
        {
            if (buttonName == "Submit") return Capture.KeyPressedThisFrame("Return", F) || Capture.KeyPressedThisFrame("Space", F);
            if (buttonName == "Cancel") return Capture.KeyPressedThisFrame("Escape", F);
            return false;
        }

        public override float GetAxisRaw(string axisName)
        {
            float v = 0;
            if (axisName == "Horizontal")
            {
                if (Capture.KeyDown("D") || Capture.KeyDown("RightArrow")) v += 1;
                if (Capture.KeyDown("A") || Capture.KeyDown("LeftArrow")) v -= 1;
            }
            else if (axisName == "Vertical")
            {
                if (Capture.KeyDown("W") || Capture.KeyDown("UpArrow")) v += 1;
                if (Capture.KeyDown("S") || Capture.KeyDown("DownArrow")) v -= 1;
            }
            return v;
        }

        public override bool GetMouseButtonDown(int button) => false;
        public override bool GetMouseButtonUp(int button) => false;
        public override bool GetMouseButton(int button) => false;
        public override Vector2 mousePosition => new Vector2(-10000, -10000);
        public override Vector2 mouseScrollDelta => Vector2.zero;
        public override bool mousePresent => false;
        public override int touchCount => 0;
    }

    internal sealed class Driver : MonoBehaviour
    {
        ScriptedInput input;
        int lastFrame = -1;
        int taken;
        bool quitting;

        void Awake()
        {
            input = gameObject.AddComponent<ScriptedInput>();
            Hold();
            Capture.Log("driver up: screen " + Screen.width + "x" + Screen.height + ", fullScreenMode " + Screen.fullScreenMode);
            Screen.SetResolution(Capture.Plan.Width, Capture.Plan.Height, FullScreenMode.Windowed);
            // Unity's own analytics: capture runs aren't play sessions.
            foreach (string t in new[] { "UnityEngine.Analytics.Analytics, UnityEngine.UnityAnalyticsModule",
                                         "UnityEngine.Analytics.PerformanceReporting, UnityEngine.PerformanceReportingModule" })
            {
                try { Type.GetType(t)?.GetProperty("enabled")?.SetValue(null, false, null); }
                catch (Exception e) { Capture.Log("analytics off: " + t + ": " + e.Message); }
            }
            StartCoroutine(EndOfFrame());
        }

        // Things the game may change back: reassert them every frame.
        void Hold()
        {
            Application.runInBackground = true;
            Time.captureFramerate = Capture.Plan.Fps;
            QualitySettings.vSyncCount = 0;
            Application.targetFrameRate = Capture.Plan.Pace > 0 ? Capture.Plan.Pace : -1;  // pace 0: uncapped
            AudioListener.volume = 0f;
            AudioListener.pause = true;
            InputManager.SuspendInBackground = false;
        }

        void Update()
        {
            int f = Capture.CurrentFrame();
            PulseWatch.Phase = "update";
            Hold();
            if (PulseWatch.On && f != lastFrame && f % 10 == 0) PulseWatch.Scan();
            Capture.UpdateKeys(f);
            Capture.TakeBases(f);
            DrainWriteErrors();
            if (f != lastFrame && f % 60 == 0 && Capture.Plan.Wav == null) MuteFmod(f % 1200 == 0);
            if (f != lastFrame && f % 60 == 0 && Capture.Plan.FmodDry) FmodTrace.Dry(f % 600 == 0);
            // Time.captureFramerate fixes deltaTime only: unscaledDeltaTime and realtimeSinceStartup follow the wall
            // clock, which --pace holds near the capture rate. The log shows how near.
            if (f != lastFrame && f % 250 == 0)
                Capture.Log("time: deltaTime " + Time.deltaTime.ToString("F4") + ", unscaledDeltaTime " +
                            Time.unscaledDeltaTime.ToString("F4") + ", unscaledTime " + Time.unscaledTime.ToString("F2") +
                            ", time " + Time.time.ToString("F2"));
            if (Capture.Plan.Disable.Count > 0) DisableStages(f != lastFrame && f % 250 == 0);
            if (Capture.Plan.Hide.Count > 0) HideRenderers(f != lastFrame && f % 250 == 0);
            if (Capture.Plan.Perf > 0 && f != lastFrame) RecordFrame();
            if (f % 10 == 0)
                foreach (BaseInputModule m in FindObjectsByType<BaseInputModule>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                    if (m.inputOverride != input) { m.inputOverride = input; Capture.Log("input override on " + m.GetType().Name + " '" + m.name + "'"); }
            foreach (Anchored l in Capture.Plan.Loads)
                if (l.Frame >= 0 && f >= l.Frame && l.Key == null) LoadLevel(l);
            foreach (Anchored h in Capture.Plan.Hooks)
                if (h.Frame >= 0 && f >= h.Frame && h.Line > 0) { Hook(h); h.Line = 0; }
            if (Capture.Plan.FixedDtAtStart > 0 && !fixedDtSet && Time.frameCount >= 2)
            {
                fixedDtSet = true;
                Time.fixedDeltaTime = Capture.Plan.FixedDtAtStart;
                Capture.Log("fixeddt: Time.fixedDeltaTime = " + Capture.Plan.FixedDtAtStart.ToString("R", CultureInfo.InvariantCulture) + " at frame " + Time.frameCount);
            }
            if (god || nearBoss) KeepAlive();
            if (toExit) ToExit();
            if (f != lastFrame && f % 250 == 0) LogExit();
            if (!Capture.Plan.BossTraceLate && f != lastFrame && Capture.Plan.BossTrace > 0 && f % Capture.Plan.BossTrace == 0) BossTrace();
            lastFrame = f;
            if (!quitting && f >= Capture.Plan.MaxFrames) Quit("max_frames " + Capture.Plan.MaxFrames);
            foreach (Anchored q in Capture.Plan.Quits)
                if (!quitting && q.Frame >= 0 && f >= q.Frame) Quit("quit at " + q.Anchor + "+" + q.Offset);
        }

        void FixedUpdate()
        {
            PulseWatch.Phase = "fixed";
            if (Capture.Plan.Exact) ExactTrace.Line("fixed");
        }

        // After the Animators (Normal and AnimatePhysics update modes alike) have written this frame's values.
        void LateUpdate()
        {
            // The gate samples RubTrace in LateUpdate. Keep historical captures on Update by default.
            if (Capture.Plan.BossTraceLate && Capture.Plan.BossTrace > 0 &&
                Capture.CurrentFrame() % Capture.Plan.BossTrace == 0) BossTrace();
            if (Capture.Plan.Exact) ExactTrace.Line("late");
            if (!PulseWatch.On) return;
            PulseWatch.Phase = "late";
            PulseWatch.LateTick();
            PulseWatch.Flush();
        }

        // Diagnostics (`disable` in the plan): every enabled Behaviour of those types is switched off before the frame
        // renders, so a shot shows the real game without that stage (PostProcessLayer, AmplifyColorEffect, ...).
        static void DisableStages(bool log)
        {
            int n = 0;
            foreach (Behaviour b in FindObjectsByType<Behaviour>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
                if (b.enabled && Capture.Plan.Disable.Contains(b.GetType().Name)) { b.enabled = false; n++; }
            if (log || n > 0) Capture.Log("disable: " + n + " switched off (" + string.Join(",", Capture.Plan.Disable) + ")");
        }

        // A Renderer's hierarchy path ("Hall/.../light (3)/light_mask") ends with one of the plan's names (whole names).
        static bool PathMatches(Transform t, List<string> names)
        {
            string path = PathOf(t);
            foreach (string n in names)
                if (path == n || path.EndsWith("/" + n, StringComparison.Ordinal)) return true;
            return false;
        }

        static string PathOf(Transform t)
        {
            string path = t.name;
            for (Transform p = t.parent; p != null; p = p.parent) path = p.name + "/" + path;
            return path;
        }

        // Diagnostics (`hide`): the matching Renderers are switched off before the frame renders, so a shot (and a
        // dumped render texture) shows the real game without those sprites.
        static void HideRenderers(bool log)
        {
            int n = 0;
            foreach (Renderer r in FindObjectsByType<Renderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
                if (r.enabled && PathMatches(r.transform, Capture.Plan.Hide)) { r.enabled = false; n++; }
            if (log || n > 0) Capture.Log("hide: " + n + " switched off");
        }

        // Diagnostics (`probe`): what the matching Renderers draw with at the shot.
        static void ProbeRenderers(string shot)
        {
            var inv = CultureInfo.InvariantCulture;
            // "camera:<name>": every enabled Renderer on a layer that camera draws.
            int mask = 0;
            foreach (string n in Capture.Plan.Probe)
                if (n.StartsWith("camera:", StringComparison.Ordinal))
                    foreach (Camera cam in Camera.allCameras)
                        if (cam.name == n.Substring(7)) mask |= cam.cullingMask;
            foreach (Renderer r in FindObjectsByType<Renderer>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                bool seen = (mask & (1 << r.gameObject.layer)) != 0 && r.enabled && r.gameObject.activeInHierarchy;
                if (!seen && !PathMatches(r.transform, Capture.Plan.Probe)) continue;
                string line = "probe " + shot + " '" + PathOf(r.transform) + "' " + r.GetType().Name +
                              (r.enabled && r.gameObject.activeInHierarchy ? "" : " (off)") + (r.isVisible ? " visible" : "") + " layer " + r.gameObject.layer +
                              " sort " + r.sortingLayerName + "/" + r.sortingOrder;
                if (r is SpriteRenderer sr)
                {
                    Color c = sr.color;
                    line += " color (" + c.r.ToString("R", inv) + "," + c.g.ToString("R", inv) + "," + c.b.ToString("R", inv) + "," +
                            c.a.ToString("R", inv) + ") sprite " + (sr.sprite != null ? sr.sprite.name : "null");
                }
                Material m = r.sharedMaterial;
                if (m != null)
                {
                    line += " material '" + m.name + "' [" + (m.shader != null ? m.shader.name : "null") + "] queue " + m.renderQueue;
                    if (m.HasProperty("_Color")) line += " _Color " + m.GetColor("_Color").ToString("R");
                    if (m.shaderKeywords.Length > 0) line += " keywords " + string.Join(" ", m.shaderKeywords);
                }
                Bounds b = r.bounds;
                line += " bounds c(" + b.center.x.ToString("F3", inv) + "," + b.center.y.ToString("F3", inv) + ") e(" +
                        b.extents.x.ToString("F3", inv) + "," + b.extents.y.ToString("F3", inv) + ")";
                Capture.Log(line);
            }
        }

        // Diagnostics (`perf`): every frame's wall time (Time.unscaledDeltaTime, which Time.captureFramerate leaves on the
        // wall clock) in a ring, and at a shot the process's memory: the OS's private bytes and working set, Mono's heap,
        // and Unity's own totals (the Profiler's, which a release player may report as 0).
        static float[] frameTimes;
        static int frameCount;

        static void RecordFrame()
        {
            if (frameTimes == null) frameTimes = new float[Math.Max(1, Capture.Plan.Perf)];
            frameTimes[frameCount++ % frameTimes.Length] = Time.unscaledDeltaTime;
        }

        static void LogPerf(string shot)
        {
            var inv = CultureInfo.InvariantCulture;
            Func<long, string> mib = b => (b / 1048576.0).ToString("F1", inv);
            string frames = "no frames";
            int n = frameTimes == null ? 0 : Math.Min(frameCount, frameTimes.Length);
            if (n > 0)
            {
                var ms = new float[n];
                for (int i = 0; i < n; i++) ms[i] = frameTimes[i] * 1000f;
                Array.Sort(ms);
                double sum = 0;
                foreach (float m in ms) sum += m;
                frames = "frames " + n + ": mean " + (sum / n).ToString("F2", inv) + " ms, p50 " + ms[n / 2].ToString("F2", inv) +
                         ", p99 " + ms[Math.Min(n - 1, (int)(n * 0.99))].ToString("F2", inv) + ", max " + ms[n - 1].ToString("F2", inv);
            }
            using (var p = System.Diagnostics.Process.GetCurrentProcess())
            {
                p.Refresh();
                Capture.Log("perf " + shot + ": pid " + p.Id + ", private " + mib(p.PrivateMemorySize64) + " MiB, working set " +
                            mib(p.WorkingSet64) + " MiB, mono heap " + mib(GC.GetTotalMemory(false)) + " MiB, unity allocated " +
                            mib(UnityEngine.Profiling.Profiler.GetTotalAllocatedMemoryLong()) + " MiB, reserved " +
                            mib(UnityEngine.Profiling.Profiler.GetTotalReservedMemoryLong()) + " MiB, mono used " +
                            mib(UnityEngine.Profiling.Profiler.GetMonoUsedSizeLong()) + " of " +
                            mib(UnityEngine.Profiling.Profiler.GetMonoHeapSizeLong()) + " MiB, graphics driver " +
                            mib(UnityEngine.Profiling.Profiler.GetAllocatedMemoryForGraphicsDriver()) + " MiB; " + frames);
            }
        }

        // TEST-ONLY fight hooks, the same as RubTrace.BossHp/God in Radical's runs: the level boss's HP set once, and the
        // player's HP back to full under half (god 1) or below full (god 2) while god is on.
        static bool god, nearBoss, toExit, toExitPlaced, fixedDtSet;
        static float godBelow = 0.5f;

        static void Hook(Anchored h)
        {
            try
            {
                int v = int.Parse(h.Key, CultureInfo.InvariantCulture);
                if (h.Verb == "god") { god = v != 0; godBelow = v == 2 ? 1f : 0.5f; Capture.Log("hook god " + (god ? (v == 2 ? "on, below full" : "on") : "off")); return; }
                if (h.Verb == "toexit") { toExit = v != 0; Capture.Log("hook toexit " + (toExit ? "on" : "off")); return; }
                if (h.Verb == "nearboss") { nearBoss = v != 0; Capture.Log("hook nearboss " + (nearBoss ? "on" : "off")); return; }
                LevelManager level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null;
                if (level == null || level.boss == null) { Capture.Log("hook bosshp: no level boss"); return; }
                if (level.boss is PlagueRootCore)
                {
                    int n = 0;
                    foreach (var w in FindObjectsByType<PlagueRootBodyManager>(FindObjectsSortMode.None))
                    {
                        if (w.isDead) continue;
                        Capture.Log("hook bosshp: " + w.name + " " + w.HP + " -> " + v);
                        w.HP = v;
                        n++;
                    }
                    if (n == 0) Capture.Log("hook bosshp: no active PlagueRootBodyManager");
                    return;
                }
                Capture.Log("hook bosshp: " + level.boss.name + " " + level.boss.HP + " -> " + v);
                level.boss.HP = v;
            }
            catch (Exception e) { Capture.Log("hook " + h.Verb + " failed: " + e); }
        }

        // Where Execute is reached: the centre of the boss's ExecutionInteractItem collider (it can sit off the boss's
        // own position), else just beside the boss.
        static Vector3 ExecutePoint(EnemyCoreBase boss)
        {
            foreach (var item in boss.GetComponentsInChildren<InteractItem>(true))
                if (item.name == "ExecutionInteractItem")
                {
                    var box = item.GetComponent<Collider2D>();
                    if (box != null && box.enabled && item.gameObject.activeInHierarchy) return box.bounds.center;
                }
            return boss.transform.position + new Vector3(0.3f, -0.3f, 0f);
        }

        static InteractItem Exit()
        {
            foreach (InteractItem item in FindObjectsByType<InteractItem>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                if (item.name == "BackPoint" && item.gameObject.scene.IsValid()) return item;
            return null;
        }

        static void LogExit()
        {
            InteractItem exit = Exit();
            if (exit != null) Capture.Log("exit " + exit.name + " " + (exit.gameObject.activeInHierarchy ? "on" : "off"));
        }

        static void ToExit()
        {
            PlayerCore player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null;
            InteractItem exit = Exit();
            if (player == null || exit == null) return;
            bool playing = false;
            foreach (CutSceneController c in FindObjectsByType<CutSceneController>(FindObjectsSortMode.None))
                if (c.isPlaying) { playing = true; break; }
            if (!exit.gameObject.activeInHierarchy)
            {
                var drops = GamePlayCore.Instance.dropItemManager != null ? GamePlayCore.Instance.dropItemManager.getableItems : null;
                if (!playing && drops != null && drops.Count > 0 && drops[0] != null)
                {
                    Vector3 c = player.center != null ? player.center.position : player.transform.position;
                    Vector2 gap = (Vector2)(drops[0].transform.position - c);
                    if (gap.magnitude > 0.1f)
                    {
                        Capture.Log("hook toexit: the player put on drop " + drops[0].name + " (" + drops.Count + " left)");
                        player.transform.position += new Vector3(gap.x, gap.y, 0f);
                    }
                }
                return;
            }
            if (playing) { if (toExitPlaced) { toExit = false; Capture.Log("hook toexit off: a cutscene plays"); } return; }
            Collider2D box = exit.GetComponent<Collider2D>();
            Vector3 p = box != null ? box.bounds.center : exit.transform.position;
            p.z = player.transform.position.z;
            if ((player.transform.position - p).sqrMagnitude > 0.04f)
            {
                if (!toExitPlaced) Capture.Log("hook toexit: the player put at " + exit.name);
                toExitPlaced = true;
                player.transform.position = p;
            }
        }

        // Diagnostics (`bosstrace <n>`): Ruby and the level boss, the fields of RubTrace's RUB_TRACE, so a real-game run
        // lines up with a Radical run's traces (compare_traces.py).
        static void BossTrace()
        {
            try
            {
                LevelManager level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null;
                PlayerCore player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null;
                if (level == null || level.boss == null) return;
                var inv = CultureInfo.InvariantCulture;
                var sb = new System.Text.StringBuilder("bosstrace");
                if (player != null)
                    sb.Append(" player=(").Append(player.transform.position.x.ToString("F2", inv)).Append(',')
                      .Append(player.transform.position.y.ToString("F2", inv)).Append(") php=").Append(player.HP.ToString("0.#", inv))
                      .Append(" st=").Append(player.state);
                EnemyCoreBase b = level.boss;
                sb.Append(" boss=").Append(b.name).Append(" (").Append(b.transform.position.x.ToString("F2", inv)).Append(',')
                  .Append(b.transform.position.y.ToString("F2", inv)).Append(") hp=").Append(b.HP.ToString("0.#", inv))
                  .Append(" dead=").Append(b.isDead);
                var bbt = b.GetComponent<BehaviourTreeComponent>();
                if (bbt != null && bbt.tree != null && bbt.tree.CurrentNodes != null)
                {
                    sb.Append(" bossnodes=");
                    foreach (var n in bbt.tree.CurrentNodes) sb.Append(n != null ? n.GetType().Name : "null").Append(';');
                }
                if (b is PlagueRootCore)
                {
                    sb.Append(" worms=");
                    foreach (var w in FindObjectsByType<PlagueRootBodyManager>(FindObjectsSortMode.None))
                        sb.Append(w.name).Append(':').Append(w.HP.ToString("0.#", inv)).Append(w.isDead ? "(d)" : "").Append(',');
                }
                Capture.Log(sb.ToString());
            }
            catch (Exception e) { Capture.Log("bosstrace failed: " + e.Message); }
        }

        static void KeepAlive()
        {
            PlayerCore player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null;
            if (player == null || player.Attr == null) return;
            if (nearBoss)
            {
                LevelManager level = GamePlayCore.Instance.levelManager;
                if (level != null && level.boss != null && level.boss.isDead)
                {
                    bool playing = false;
                    foreach (CutSceneController c in FindObjectsByType<CutSceneController>(FindObjectsSortMode.None))
                        if (c.isPlaying) { playing = true; break; }
                    if (playing) { nearBoss = false; Capture.Log("hook nearboss off: a cutscene plays"); }
                    else
                    {
                        Vector3 p = ExecutePoint(level.boss);
                        p.z = player.transform.position.z;
                        if ((player.transform.position - p).sqrMagnitude > 0.04f) player.transform.position = p;
                    }
                }
            }
            if (!god) return;
            if (player.poison_Debuff != null) try { player.poison_Debuff.Clear(); } catch (Exception) { }
            float max = player.Attr.maxHP;
            if (max > 0 && player.HP > 0 && player.HP < max * godBelow) { player.HP = max; Capture.Log("hook god refill"); }
        }

        // A route's level warp (Radical's RubTrace.LoadLevel): the game's own ApplicationCore.LoadLevel, as there.
        static void LoadLevel(Anchored l)
        {
            l.Key = "done";
            try
            {
                Capture.Log("load " + l.Verb + " (" + l.Anchor + "+" + l.Offset + "): ApplicationCore.LoadLevel");
                PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(l.Verb);
            }
            catch (Exception e) { Capture.Log("load " + l.Verb + " failed: " + e); }
        }

        static void MuteFmod(bool log)
        {
            try
            {
                if (!FMODUnity.RuntimeManager.IsInitialized) return;
                FMODUnity.RuntimeManager.MuteAllEvents(true);
                FMODUnity.RuntimeManager.CoreSystem.getMasterChannelGroup(out FMOD.ChannelGroup master);
                master.setMute(true);
                master.setVolume(0f);
                if (log)
                {
                    FMODUnity.RuntimeManager.CoreSystem.getOutput(out FMOD.OUTPUTTYPE output);
                    Capture.Log("FMOD output " + output + ", master muted");
                }
            }
            catch (Exception e) { if (log) Capture.Log("FMOD mute: " + e.Message); }
        }

        IEnumerator EndOfFrame()
        {
            var wait = new WaitForEndOfFrame();
            while (true)
            {
                yield return wait;
                PulseWatch.Phase = "endframe";
                int f = Capture.CurrentFrame();
                foreach (Anchored s in Capture.Plan.Shots)
                {
                    if (s.Frame != f) continue;
                    try
                    {
                        Texture2D tex = ScreenCapture.CaptureScreenshotAsTexture();
                        string path = System.IO.Path.Combine(Capture.Plan.Out, s.Verb);
                        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(path));
                        // Encoding a PNG takes ~100 ms: off the main thread, so shots slow the game (and drift the wall
                        // clock) less. The game quits only once every file is written.
                        byte[] raw = tex.GetRawTextureData();
                        var format = tex.graphicsFormat;
                        uint w = (uint)tex.width, hgt = (uint)tex.height;
                        Interlocked.Increment(ref writing);
                        ThreadPool.QueueUserWorkItem(_ =>
                        {
                            try { File.WriteAllBytes(path, ImageConversion.EncodeArrayToPNG(raw, format, w, hgt)); }
                            catch (Exception e) { lock (writeErrors) writeErrors.Add(path + ": " + e.Message); }
                            finally { Interlocked.Decrement(ref writing); }
                        });
                        string drift = Capture.AnchorBase.TryGetValue(s.Anchor, out double b)
                            ? (Capture.WallMinusGame() - b).ToString("F4", CultureInfo.InvariantCulture) : "na";
                        string total = Capture.AnchorBase.TryGetValue("start", out double b0)
                            ? (Capture.WallMinusGame() - b0).ToString("F4", CultureInfo.InvariantCulture) : "na";
                        Capture.Log("shot " + s.Verb + " (" + s.Anchor + "+" + s.Offset + ") " + tex.width + "x" + tex.height +
                                    " scene '" + SceneManager.GetActiveScene().name + "' drift " + drift + " total " + total);
                        Destroy(tex);
                        foreach (string rtName in Capture.Plan.DumpRT) DumpRenderTexture(rtName, path);
                        if (Capture.Plan.Probe.Count > 0) ProbeRenderers(s.Verb);
                        if (Capture.Plan.Perf > 0) LogPerf(s.Verb);
                        taken++;
                    }
                    catch (Exception e) { Capture.Log("shot " + s.Verb + " failed: " + e); }
                }
                RecordFrameTime(f);
                bool pending = false;
                foreach (Anchored s in Capture.Plan.Shots) if (s.Frame < 0 || s.Frame > f) { pending = true; break; }
                // A route's level warp still to run (or still unresolved) keeps the run going: the shots taken so far may
                // all come before it, and the run is about what follows it.
                foreach (Anchored l in Capture.Plan.Loads) if (l.Key == null) { pending = true; break; }
                if (!quitting && Capture.Plan.Quits.Count == 0 && !pending && Capture.Plan.Shots.Count > 0 && AllResolved())
                    Quit("all " + taken + " shots taken");
            }
        }

        // frametimes.tsv in the run's folder, one row a frame at its end: the wall clock since the process started, the
        // time since the last frame's end (what a frame cost: with --pace 0 nothing waits between frames), and Unity's
        // FrameTimingManager figures for the latest frame it has (CPU main and render thread, GPU; 0 when the player
        // doesn't record them). Kept in memory and written every 600 frames and at the quit.
        static readonly System.Diagnostics.Stopwatch frameClock = System.Diagnostics.Stopwatch.StartNew();
        static readonly double startMs = (DateTime.Now - System.Diagnostics.Process.GetCurrentProcess().StartTime).TotalMilliseconds;
        static readonly System.Text.StringBuilder frameRows = new System.Text.StringBuilder();
        static readonly FrameTiming[] timings = new FrameTiming[1];
        static double lastFrameMs = -1;
        static int lastTimedFrame = -1;

        static void RecordFrameTime(int f)
        {
            if (f == lastTimedFrame) return;
            lastTimedFrame = f;
            double now = frameClock.Elapsed.TotalMilliseconds;
            double dt = lastFrameMs < 0 ? 0 : now - lastFrameMs;
            lastFrameMs = now;
            FrameTimingManager.CaptureFrameTimings();
            double cpuMain = 0, cpuRender = 0, gpu = 0;
            if (FrameTimingManager.GetLatestTimings(1, timings) > 0)
            {
                cpuMain = timings[0].cpuMainThreadFrameTime;
                cpuRender = timings[0].cpuRenderThreadFrameTime;
                gpu = timings[0].gpuFrameTime;
            }
            var inv = CultureInfo.InvariantCulture;
            if (frameRows.Length == 0 && !File.Exists(System.IO.Path.Combine(Capture.Plan.Out, "frametimes.tsv")))
                frameRows.Append("frame\tt_ms\tdt_ms\tcpu_main_ms\tcpu_render_ms\tgpu_ms\n");
            frameRows.Append(f).Append('\t').Append((startMs + now).ToString("F2", inv)).Append('\t').Append(dt.ToString("F3", inv))
                .Append('\t').Append(cpuMain.ToString("F3", inv)).Append('\t').Append(cpuRender.ToString("F3", inv))
                .Append('\t').Append(gpu.ToString("F3", inv)).Append('\n');
            if (f % 600 == 0) FlushFrameTimes();
        }

        static void FlushFrameTimes()
        {
            if (frameRows.Length == 0) return;
            try { File.AppendAllText(System.IO.Path.Combine(Capture.Plan.Out, "frametimes.tsv"), frameRows.ToString()); }
            catch (Exception e) { Capture.Log("frametimes.tsv: " + e.Message); }
            frameRows.Length = 0;
        }

        // Diagnostics (`dumprt`): the named RenderTexture's contents as a PNG beside the shot (synchronous; slow).
        static void DumpRenderTexture(string name, string shotPath)
        {
            foreach (RenderTexture rt in Resources.FindObjectsOfTypeAll<RenderTexture>())
            {
                if (rt.name != name || !rt.IsCreated()) continue;
                RenderTexture prev = RenderTexture.active;
                RenderTexture.active = rt;
                var t = new Texture2D(rt.width, rt.height, TextureFormat.RGBA32, false, true);
                t.ReadPixels(new Rect(0, 0, rt.width, rt.height), 0, 0, false);
                t.Apply(false);
                RenderTexture.active = prev;
                string p = System.IO.Path.ChangeExtension(shotPath, null) + "-rt-" + name + ".png";
                File.WriteAllBytes(p, t.EncodeToPNG());
                Capture.Log("dumprt " + name + " " + rt.width + "x" + rt.height + " " + rt.graphicsFormat + " -> " + p);
                Destroy(t);
                return;
            }
            Capture.Log("dumprt " + name + ": not found");
        }

        static bool AllResolved()
        {
            foreach (Anchored s in Capture.Plan.Shots) if (s.Frame < 0) return false;
            return true;
        }

        static int writing;
        static readonly List<string> writeErrors = new List<string>();

        static void DrainWriteErrors()
        {
            lock (writeErrors)
            {
                foreach (string e in writeErrors) Capture.Log("shot write failed: " + e);
                writeErrors.Clear();
            }
        }

        void Quit(string why)
        {
            quitting = true;
            for (int i = 0; i < 600 && Volatile.Read(ref writing) > 0; i++) Thread.Sleep(50);  // up to 30 s
            DrainWriteErrors();
            FlushFrameTimes();
            ExactTrace.Flush();
            Capture.Log("quit: " + why + "; " + taken + " shots");
            var missed = new List<string>();
            foreach (Anchored s in Capture.Plan.Shots) if (s.Frame < 0 || s.Frame > Capture.CurrentFrame()) missed.Add(s.Verb + "@" + s.Anchor + "+" + s.Offset);
            if (missed.Count > 0) Capture.Log("not taken: " + string.Join(", ", missed.ToArray()));
            Capture.Log("done");
            PulseWatch.Flush();
            Application.Quit();
        }
    }
}
