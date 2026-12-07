// PS Vita hot-script and idle-animator cuts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (UnityCulls)
//   - tools/downgrade/compat/Perf3.cs      (SkipBlendCheck)
//   - tools/downgrade/compat/Perf4.cs      (NoKeyboard, SkipTrigger, FocusWallEvery, SetRotation/LocalPositionIfChanged,
//                                           CanvasGraphic, BurnPlaying/BurnCount, CineLate)
//   - tools/downgrade/compat/Perf8.cs      (MaskCached, ScalerFreeze, LavaSleep, EyeSleep, HudSleep, IconQuiet)
//   - tools/downgrade/compat/Perf9.cs      (BezierSkip, SetLocalScaleIfChanged)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_NO_KEYBOARD       = 1|0      Skip InControl keyboard GetKey scans on Vita (Vita default 1, PC default 0)
//   RUBINITE_CULL_SPRITES      = unity|game  Disable CullSpriteRenddereByCamera & use native culling (Vita unity, PC game)
//   RUBINITE_HAZARD_EVERY      = 1..8     Throttle static hazard ColliderTrigger (Combustion/Lava) (Vita default 3, PC 1)
//   RUBINITE_FOCUS_LITE        = 1|0      FocusItem wall-check every 4 frames + write-on-change arrow (Vita 1, PC 0)
//   RUBINITE_CANVAS_CACHE      = 1|0      Cache active Graphic in CanvasIdleDisabler.LateUpdate (Vita 1, PC 0)
//   RUBINITE_BLEND_CHECK_EVERY = 1..8     Stagger BlendModeEffect.LateUpdate transparency checks (Vita 4, PC 1)
//   RUBINITE_BEZIER_SKIP       = 1|0      Skip BezierPoint.Update when curve dirty or !transform.hasChanged (Vita 1, PC 0)
//   RUBINITE_FLIP_CHANGE       = 1|0      PlagueRootBody.SetFlip writes localScale only on change (Vita 1, PC 0)
//   RUBINITE_MASK_CACHE        = 1|0      ToJ.Mask re-collects maskees every 30th frame while moving (Vita 1, PC 0)
//   RUBINITE_CINE_LATE         = 1|0      CinemachineBrain.m_UpdateMethod = LateUpdate (Vita 1, PC 0)
//   RUBINITE_SCALER_FREEZE     = 1|0      Freeze CanvasScaler after layout at fixed Vita resolution (Vita 1, PC 0)
//   RUBINITE_BURN_IDLE         = 1|0      Skip inactive Combustion_Debuff ParticleSystem queries (Vita 1, PC 0)
//   RUBINITE_LAVA_SLEEP        = 1|0      Sleep finished NestlingLava Animators (Vita 1, PC 0)
//   RUBINITE_EYE_SLEEP         = 1|0      Sleep finished SmallEye Animators (Vita 1, PC 0)
//   RUBINITE_HUD_SLEEP         = 1|0      Sleep steady scrubbed BossUI/PlayerUI/BloodDust Animators (Vita 1, PC 0)
//   RUBINITE_ICON_QUIET        = 1|0      Defer ControllerIcon swaps while alpha == 0 (Vita 1, PC 0)
//   RUBINITE_SCRIPT_AB         = <mode>:<secs> Optional in-session A-B-B-A toggler (all, keyboard, scripts, anims)
//   RUBINITE_SCRIPT_WARP       = <SceneName>   Optional clean scene warp via ApplicationCore.LoadLevel after TitleMenu

using System;
using System.Collections.Generic;
using System.Globalization;
using Cinemachine;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RubCompat
{
    public static class VitaScriptCuts
    {
        static bool s_Installed;
        static bool s_IsVita;

        static bool s_NoKeyboard;
        static bool s_UnityCulls;
        static int s_HazardEvery = 1;
        static bool s_FocusLite;
        static bool s_CanvasCache;
        static int s_BlendEvery = 1;
        static bool s_BezierSkip;
        static bool s_FlipChange;
        static bool s_MaskCache;
        static bool s_CineLate;
        static bool s_ScalerFreeze;
        static bool s_BurnIdle;
        static bool s_LavaSleep;
        static bool s_EyeSleep;
        static bool s_HudSleep;
        static bool s_IconQuiet;

        // CullSpriteRenddereByCamera tracking (so A/B can re-enable).
        static readonly List<Behaviour> s_DisabledCullers = new List<Behaviour>();

        // Static hazard ColliderTrigger slot cache.
        static readonly Dictionary<int, int> s_HazardSlot = new Dictionary<int, int>();
        static readonly List<MonoBehaviour> s_ParentsScratch = new List<MonoBehaviour>();
        static int s_HazardCount;

        // CanvasIdleDisabler active Graphic cache.
        static readonly Dictionary<int, Graphic> s_CanvasGraphic = new Dictionary<int, Graphic>();

        // CinemachineBrain original UpdateMethod cache.
        static readonly Dictionary<int, CinemachineBrain.UpdateMethod> s_BrainOrig =
            new Dictionary<int, CinemachineBrain.UpdateMethod>();
        static float s_CineScan1 = -1f;
        static float s_CineScan2 = -1f;

        // CanvasScaler freeze state.
        sealed class FrozenScaler
        {
            public CanvasScaler Scaler;
            public Canvas Canvas;
            public float Scale;
            public float Ppu;
        }
        static readonly List<FrozenScaler> s_FrozenScalers = new List<FrozenScaler>();
        static readonly List<float> s_ScalerScans = new List<float>();
        static int s_ScreenW;
        static int s_ScreenH;
        static float s_ScalerCheckAt;

        // NestlingLava / SmallEye animator sleep state.
        sealed class SleepAnim
        {
            public MonoBehaviour Owner;
            public Animator Anim;
            public float AwakeTime;
            public bool Keep;
            public bool IsEye;
        }
        static readonly List<SleepAnim> s_SleepAnims = new List<SleepAnim>();
        static readonly Dictionary<int, SleepAnim> s_SleepById = new Dictionary<int, SleepAnim>();
        const float LavaHoldSec = 1.2f;
        const float EyeHoldSec = 1.5f;

        // BossUI / PlayerUI / BloodDustDisplayWithAnimator scrubbed HUD sleep state.
        sealed class HudAnim
        {
            public Component Owner;
            public Animator Anim;
            public float Value = float.NaN;
            public int Repeats;
            public bool Keep;
            public bool IsPlayerUi;
        }
        static readonly List<HudAnim> s_HudAnims = new List<HudAnim>();
        static readonly Dictionary<int, HudAnim> s_HudById = new Dictionary<int, HudAnim>();

        // ControllerIcon deferred swaps while hidden.
        static readonly HashSet<int> s_IconPending = new HashSet<int>();

        // Periodic tick & optional A-B-B-A harness.
        static bool s_RunnerSpawned;
        static string s_AbMode;
        static float s_AbSegSeconds = 10f;
        static int s_AbSegment = -1;
        static float s_AbStartTime = -1f;
        static string s_AbScene;
        static int s_AbSegFrames;
        static float s_AbSegStartReal;
        static int s_AbSettleFrame = -1;
        static string s_WarpScene;
        static bool s_Warped;
        static bool s_TitleReached;
        static int s_TitleFrame = -1;

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v.Trim();
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v.Trim();
        }

        static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        static int ParseInt(string raw, int fallback, int minVal, int maxVal)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            int n;
            if (int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out n))
                return Mathf.Clamp(n, minVal, maxVal);
            return fallback;
        }

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            s_IsVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            s_NoKeyboard = ParseBool(GetEnv("RUBINITE_NO_KEYBOARD", "RADICAL_GAME_NO_KEYBOARD"), s_IsVita);
            string cullRaw = GetEnv("RUBINITE_CULL_SPRITES", "RADICAL_GAME_CULL_SPRITES");
            s_UnityCulls = string.IsNullOrEmpty(cullRaw)
                ? s_IsVita
                : string.Equals(cullRaw, "unity", StringComparison.OrdinalIgnoreCase) || ParseBool(cullRaw, s_IsVita);
            s_HazardEvery = ParseInt(GetEnv("RUBINITE_HAZARD_EVERY", "RADICAL_GAME_HAZARD_EVERY"), s_IsVita ? 3 : 1, 1, 8);
            s_FocusLite = ParseBool(GetEnv("RUBINITE_FOCUS_LITE", "RADICAL_GAME_FOCUS_LITE"), s_IsVita);
            s_CanvasCache = ParseBool(GetEnv("RUBINITE_CANVAS_CACHE", "RADICAL_GAME_CANVAS_CACHE"), s_IsVita);
            s_BlendEvery = ParseInt(GetEnv("RUBINITE_BLEND_CHECK_EVERY", "RADICAL_GAME_BLEND_CHECK_EVERY"), s_IsVita ? 4 : 1, 1, 8);
            s_BezierSkip = ParseBool(GetEnv("RUBINITE_BEZIER_SKIP", "RADICAL_GAME_BEZIER_SKIP"), s_IsVita);
            s_FlipChange = ParseBool(GetEnv("RUBINITE_FLIP_CHANGE", "RADICAL_GAME_FLIP_CHANGE"), s_IsVita);
            s_MaskCache = ParseBool(GetEnv("RUBINITE_MASK_CACHE", "RADICAL_GAME_MASK_CACHE"), s_IsVita);
            s_CineLate = ParseBool(GetEnv("RUBINITE_CINE_LATE", "RADICAL_GAME_CINE_LATE"), s_IsVita);
            s_ScalerFreeze = ParseBool(GetEnv("RUBINITE_SCALER_FREEZE", "RADICAL_GAME_SCALER_FREEZE"), s_IsVita);
            s_BurnIdle = ParseBool(GetEnv("RUBINITE_BURN_IDLE", "RADICAL_GAME_BURN_IDLE"), s_IsVita);
            s_LavaSleep = ParseBool(GetEnv("RUBINITE_LAVA_SLEEP", "RADICAL_GAME_LAVA_SLEEP"), s_IsVita);
            s_EyeSleep = ParseBool(GetEnv("RUBINITE_EYE_SLEEP", "RADICAL_GAME_EYE_SLEEP"), s_IsVita);
            s_HudSleep = ParseBool(GetEnv("RUBINITE_HUD_SLEEP", "RADICAL_GAME_HUD_SLEEP"), s_IsVita);
            s_IconQuiet = ParseBool(GetEnv("RUBINITE_ICON_QUIET", "RADICAL_GAME_ICON_QUIET"), s_IsVita);

            string ab = GetEnv("RUBINITE_SCRIPT_AB", "RADICAL_GAME_SCRIPT_AB");
            if (!string.IsNullOrEmpty(ab))
            {
                string[] parts = ab.Split(':');
                s_AbMode = parts[0].Trim().ToLowerInvariant();
                float secs = 10f;
                if (parts.Length >= 2)
                {
                    float parsed;
                    if (float.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed >= 3f)
                        secs = parsed;
                }
                s_AbSegSeconds = secs;
            }
            s_WarpScene = GetEnv("RUBINITE_SCRIPT_WARP", "RADICAL_GAME_SCRIPT_WARP");

            SceneManager.sceneLoaded += OnSceneLoaded;

            bool needRunner = s_CineLate || s_ScalerFreeze || s_LavaSleep || s_EyeSleep || s_HudSleep ||
                              !string.IsNullOrEmpty(s_AbMode) || !string.IsNullOrEmpty(s_WarpScene);
            if (needRunner && !s_RunnerSpawned)
            {
                s_RunnerSpawned = true;
                var host = new GameObject("RubVitaScriptCuts");
                UnityEngine.Object.DontDestroyOnLoad(host);
                host.AddComponent<ScriptCutsRunner>();
            }

            Debug.Log(
                "RubCompat.VitaScriptCuts: target=" + target +
                " nokb=" + (s_NoKeyboard ? "1" : "0") +
                " cull=" + (s_UnityCulls ? "unity" : "game") +
                " hazard=" + s_HazardEvery +
                " focus=" + (s_FocusLite ? "1" : "0") +
                " canvas=" + (s_CanvasCache ? "1" : "0") +
                " blend=" + s_BlendEvery +
                " bezier=" + (s_BezierSkip ? "1" : "0") +
                " flip=" + (s_FlipChange ? "1" : "0") +
                " mask=" + (s_MaskCache ? "1" : "0") +
                " cine=" + (s_CineLate ? "1" : "0") +
                " scaler=" + (s_ScalerFreeze ? "1" : "0") +
                " burn=" + (s_BurnIdle ? "1" : "0") +
                " sleep=" + (s_LavaSleep ? "L" : "-") + (s_EyeSleep ? "E" : "-") + (s_HudSleep ? "H" : "-") +
                " icon=" + (s_IconQuiet ? "1" : "0"));
        }

        public static void Install()
        {
            EnsureInit();
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_DisabledCullers.Clear();
            s_HazardSlot.Clear();
            s_CanvasGraphic.Clear();
            s_IconPending.Clear();
            PruneSleepAnims();

            float now = Time.realtimeSinceStartup;
            if (s_CineLate || !string.IsNullOrEmpty(s_AbMode))
            {
                s_CineScan1 = now + 1f;
                s_CineScan2 = now + 4f;
            }
            if (s_ScalerFreeze || !string.IsNullOrEmpty(s_AbMode))
            {
                s_ScalerScans.Clear();
                s_ScalerScans.Add(now + 1f);
                s_ScalerScans.Add(now + 4f);
            }
        }

        // 1. InControl.UnityKeyboardProvider.KeyMapping.get_IsPressed
        public static bool NoKeyboard()
        {
            if (!s_Installed) EnsureInit();
            return s_NoKeyboard;
        }

        // 2. CullSpriteRenddereByCamera.Update
        public static bool UnityCulls(Behaviour culler)
        {
            if (!s_Installed) EnsureInit();
            if (!s_UnityCulls || culler == null) return false;
            SpriteRenderer sr = culler.GetComponent<SpriteRenderer>();
            if (sr != null) sr.enabled = true;
            culler.enabled = false;
            if (!string.IsNullOrEmpty(s_AbMode)) s_DisabledCullers.Add(culler);
            return true;
        }

        // 3. ColliderTrigger.Update (static hazards only: CombustionTrigger / NestlingLava)
        public static bool SkipTrigger(MonoBehaviour trigger)
        {
            if (!s_Installed) EnsureInit();
            if (s_HazardEvery <= 1 || trigger == null) return false;
            int id = trigger.GetInstanceID();
            int slot;
            if (!s_HazardSlot.TryGetValue(id, out slot))
            {
                slot = IsHazard(trigger) ? (s_HazardCount++ % s_HazardEvery) : -1;
                s_HazardSlot[id] = slot;
            }
            return slot >= 0 && ((Time.frameCount + slot) % s_HazardEvery) != 0;
        }

        static bool IsHazard(MonoBehaviour trigger)
        {
            s_ParentsScratch.Clear();
            trigger.GetComponentsInParent(true, s_ParentsScratch);
            bool hazard = false;
            for (int i = 0; i < s_ParentsScratch.Count; i++)
            {
                MonoBehaviour b = s_ParentsScratch[i];
                if (b is CombustionTrigger || b is NestlingLava)
                {
                    hazard = true;
                    break;
                }
            }
            s_ParentsScratch.Clear();
            return hazard;
        }

        // 4. FocusItem.Update wall-check interval + SetDistanceWarningArrowAngle write-on-change
        public static int FocusWallEvery()
        {
            if (!s_Installed) EnsureInit();
            return s_FocusLite ? 4 : 1;
        }

        public static void SetRotationIfChanged(Transform t, Quaternion q)
        {
            if (s_FocusLite && t.rotation == q) return;
            t.rotation = q;
        }

        public static void SetLocalPositionIfChanged(Transform t, Vector3 v)
        {
            if (s_FocusLite && t.localPosition == v) return;
            t.localPosition = v;
        }

        // 5. CanvasIdleDisabler.LateUpdate GetComponentInChildren<Graphic>(false) cache
        public static Graphic CanvasGraphic(Component self, bool includeInactive)
        {
            if (!s_Installed) EnsureInit();
            if (!s_CanvasCache || includeInactive || self == null)
                return self.GetComponentInChildren<Graphic>(includeInactive);
            int id = self.GetInstanceID();
            Graphic g;
            if (s_CanvasGraphic.TryGetValue(id, out g) && g != null && g.gameObject.activeInHierarchy && g.transform.IsChildOf(self.transform))
                return g;
            g = self.GetComponentInChildren<Graphic>(false);
            s_CanvasGraphic[id] = g;
            return g;
        }

        // 6. BlendModes.BlendModeEffect.LateUpdate staggered transparency check
        public static bool SkipBlendCheck(MonoBehaviour effect)
        {
            if (!s_Installed) EnsureInit();
            if (s_BlendEvery <= 1 || effect == null) return false;
            int slot = effect.GetInstanceID() & 0x7fffffff;
            return ((Time.frameCount + slot) % s_BlendEvery) != 0;
        }

        // 7. BezierPoint.Update Transform.hasChanged skip
        public static bool BezierSkip(Transform t, bool curveDirty)
        {
            if (!s_Installed) EnsureInit();
            if (!s_BezierSkip) return false;
            if (curveDirty) return true;
            if (!t.hasChanged) return true;
            t.hasChanged = false;
            return false;
        }

        // 8. PlagueRootBody.SetFlip write localScale only when changed
        public static void SetLocalScaleIfChanged(Transform t, Vector3 v)
        {
            if (s_FlipChange && t.localScale == v) return;
            t.localScale = v;
        }

        // 9. ToJ.Mask.UpdateMasking maskee collection every 30th frame
        public static bool MaskCached(bool gameValue)
        {
            if (!s_Installed) EnsureInit();
            return gameValue || (s_MaskCache && (Time.frameCount % 30) != 0);
        }

        // 10. Combustion_Debuff inactive ParticleSystem read skip
        public static bool BurnPlaying(ParticleSystem ps)
        {
            if (!s_Installed) EnsureInit();
            if (s_BurnIdle && ps != null && !ps.gameObject.activeInHierarchy) return false;
            return ps.isPlaying;
        }

        public static int BurnCount(ParticleSystem ps)
        {
            if (!s_Installed) EnsureInit();
            if (s_BurnIdle && ps != null && !ps.gameObject.activeInHierarchy) return 0;
            return ps.particleCount;
        }

        // 11. NestlingLava & SmallEye idle Animator sleep
        static SleepAnim SleepOf(MonoBehaviour owner, bool isEye)
        {
            int id = owner.GetInstanceID();
            SleepAnim s;
            if (!s_SleepById.TryGetValue(id, out s) || s.Owner == null)
            {
                s = new SleepAnim { Owner = owner, Anim = owner.GetComponentInChildren<Animator>(true), IsEye = isEye };
                s_SleepById[id] = s;
                s_SleepAnims.Add(s);
            }
            return s;
        }

        public static void LavaRegister(MonoBehaviour owner)
        {
            if (!s_Installed) EnsureInit();
            if (owner != null) SleepOf(owner, false);
        }

        public static void LavaWake(MonoBehaviour owner)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null) return;
            WakeSleepAnim(SleepOf(owner, false));
        }

        public static void EyeRegister(MonoBehaviour owner)
        {
            if (!s_Installed) EnsureInit();
            if (owner != null) SleepOf(owner, true);
        }

        public static void EyeWake(MonoBehaviour owner)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null) return;
            WakeSleepAnim(SleepOf(owner, true));
        }

        static void WakeSleepAnim(SleepAnim s)
        {
            if (s.Anim == null) s.Anim = s.Owner.GetComponentInChildren<Animator>(true);
            s.AwakeTime = 0f;
            if (s.Anim != null && !s.Anim.enabled)
            {
                s.Anim.keepAnimatorStateOnDisable = s.Keep;
                s.Anim.enabled = true;
                if (s.Anim.gameObject.activeInHierarchy) s.Anim.Update(0f);
            }
        }

        static void PruneSleepAnims()
        {
            for (int i = s_SleepAnims.Count - 1; i >= 0; i--)
            {
                if (s_SleepAnims[i].Owner == null) s_SleepAnims.RemoveAt(i);
            }
            var dead = new List<int>();
            foreach (KeyValuePair<int, SleepAnim> kv in s_SleepById)
                if (kv.Value.Owner == null) dead.Add(kv.Key);
            for (int i = 0; i < dead.Count; i++) s_SleepById.Remove(dead[i]);
        }

        static void TickSleepAnims()
        {
            if (s_SleepAnims.Count == 0) return;
            float dt = Time.deltaTime;
            for (int i = s_SleepAnims.Count - 1; i >= 0; i--)
            {
                SleepAnim s = s_SleepAnims[i];
                if (s.Owner == null)
                {
                    s_SleepAnims.RemoveAt(i);
                    continue;
                }
                Animator a = s.Anim;
                if (a == null)
                {
                    a = s.Anim = s.Owner.GetComponentInChildren<Animator>(true);
                    if (a == null) continue;
                }
                if (!a.gameObject.activeInHierarchy)
                {
                    if (!a.enabled)
                    {
                        a.keepAnimatorStateOnDisable = s.Keep;
                        a.enabled = true;
                    }
                    s.AwakeTime = 0f;
                    continue;
                }
                bool allow = s.IsEye ? s_EyeSleep : s_LavaSleep;
                if (!a.enabled || !allow) continue;
                s.AwakeTime += dt;
                float hold = s.IsEye ? EyeHoldSec : LavaHoldSec;
                if (s.AwakeTime < hold || a.IsInTransition(0)) continue;
                s.Keep = a.keepAnimatorStateOnDisable;
                a.keepAnimatorStateOnDisable = true;
                a.enabled = false;
            }
        }

        // 12. BossUI / PlayerUI / BloodDustDisplayWithAnimator scrubbed HUD sleep
        static HudAnim HudOf(Component owner, Animator animator)
        {
            int id = animator.GetInstanceID();
            HudAnim h;
            if (!s_HudById.TryGetValue(id, out h) || h.Owner == null)
            {
                h = new HudAnim { Owner = owner, Anim = animator, IsPlayerUi = (owner is PlayerUI) };
                s_HudById[id] = h;
                s_HudAnims.Add(h);
            }
            return h;
        }

        static void WakeHud(HudAnim h)
        {
            h.Repeats = 0;
            if (h.Anim == null || h.Anim.enabled) return;
            h.Anim.keepAnimatorStateOnDisable = h.Keep;
            h.Anim.enabled = true;
            if (h.Anim.gameObject.activeInHierarchy) h.Anim.Update(0f);
        }

        static bool HudMaySleep(HudAnim h, float value)
        {
            if (!h.IsPlayerUi) return true;
            if (value < 0.75f) return false;
            var pui = h.Owner as PlayerUI;
            return pui != null && pui.HPBottles != null && pui.HPBottles.Length != 0;
        }

        public static bool HudScrub(Component owner, Animator animator, float value)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null || animator == null) return false;
            HudAnim h = HudOf(owner, animator);
            if (!animator.enabled)
            {
                if (value == h.Value && s_HudSleep && animator.gameObject.activeInHierarchy) return true;
                WakeHud(h);
                h.Value = value;
                return false;
            }
            if (value != h.Value)
            {
                h.Value = value;
                h.Repeats = 0;
                return false;
            }
            if (s_HudSleep && ++h.Repeats >= 3 && animator.speed == 0f &&
                animator.gameObject.activeInHierarchy && !animator.IsInTransition(0) && HudMaySleep(h, value))
            {
                h.Keep = animator.keepAnimatorStateOnDisable;
                animator.keepAnimatorStateOnDisable = true;
                animator.enabled = false;
                return true;
            }
            return false;
        }

        public static void HudPlay(Animator animator, string state, int layer, float normalizedTime)
        {
            if (animator != null && HudScrub(animator, animator, normalizedTime)) return;
            animator.Play(state, layer, normalizedTime);
        }

        public static void HudShakeWake(Animator animator)
        {
            if (animator == null) return;
            HudAnim h;
            if (s_HudById.TryGetValue(animator.GetInstanceID(), out h)) WakeHud(h);
        }

        static void TickHudAnims()
        {
            for (int i = s_HudAnims.Count - 1; i >= 0; i--)
            {
                HudAnim h = s_HudAnims[i];
                if (h.Owner == null || h.Anim == null)
                {
                    if (h.Anim != null) s_HudById.Remove(h.Anim.GetInstanceID());
                    s_HudAnims.RemoveAt(i);
                    continue;
                }
                if (!h.Anim.enabled && !h.Anim.gameObject.activeInHierarchy) WakeHud(h);
            }
        }

        // 13. ControllerIcon deferred swaps while hidden
        static bool IconHidden(Image image, SpriteRenderer sprite)
        {
            if (image == null && sprite == null) return false;
            if (image != null && image.color.a > 0f) return false;
            if (sprite != null && sprite.enabled && sprite.color.a > 0f) return false;
            return true;
        }

        public static bool IconSkip(MonoBehaviour owner, Image image, SpriteRenderer sprite)
        {
            if (!s_Installed) EnsureInit();
            if (!s_IconQuiet || owner == null || !IconHidden(image, sprite)) return false;
            s_IconPending.Add(owner.GetInstanceID());
            return true;
        }

        public static bool IconDue(MonoBehaviour owner, Image image, SpriteRenderer sprite)
        {
            if (s_IconPending.Count == 0 || owner == null) return false;
            int id = owner.GetInstanceID();
            if (!s_IconPending.Contains(id)) return false;
            if (s_IconQuiet && IconHidden(image, sprite)) return false;
            s_IconPending.Remove(id);
            return true;
        }

        // 14. CinemachineBrain LateUpdate (zero reflection)
        static void ApplyCineLate()
        {
            CinemachineBrain[] brains = UnityEngine.Object.FindObjectsByType<CinemachineBrain>(FindObjectsSortMode.None);
            for (int i = 0; i < brains.Length; i++)
            {
                CinemachineBrain b = brains[i];
                if (b == null) continue;
                int id = b.GetInstanceID();
                CinemachineBrain.UpdateMethod orig;
                if (!s_BrainOrig.TryGetValue(id, out orig))
                    s_BrainOrig[id] = orig = b.m_UpdateMethod;
                CinemachineBrain.UpdateMethod want = s_CineLate ? CinemachineBrain.UpdateMethod.LateUpdate : orig;
                if (b.m_UpdateMethod != want) b.m_UpdateMethod = want;
            }
        }

        // 15. CanvasScaler freeze at fixed Vita resolution (zero reflection)
        static void FreezeScalers()
        {
            s_ScreenW = Screen.width;
            s_ScreenH = Screen.height;
            CanvasScaler[] scalers = UnityEngine.Object.FindObjectsByType<CanvasScaler>(FindObjectsSortMode.None);
            for (int i = 0; i < scalers.Length; i++)
            {
                CanvasScaler s = scalers[i];
                if (s == null || !s.isActiveAndEnabled) continue;
                Canvas c = s.GetComponent<Canvas>();
                if (c == null) continue;
                var f = new FrozenScaler { Scaler = s, Canvas = c, Scale = c.scaleFactor, Ppu = c.referencePixelsPerUnit };
                s.enabled = false;
                c.scaleFactor = f.Scale;
                c.referencePixelsPerUnit = f.Ppu;
                s_FrozenScalers.Add(f);
            }
        }

        static void ThawScalers()
        {
            for (int i = 0; i < s_FrozenScalers.Count; i++)
            {
                FrozenScaler f = s_FrozenScalers[i];
                if (f.Scaler != null && !f.Scaler.enabled) f.Scaler.enabled = true;
            }
            s_FrozenScalers.Clear();
        }

        sealed class ScriptCutsRunner : MonoBehaviour
        {
            void Update() { Tick(); }
        }

        static void ApplyAbState(bool on)
        {
            bool doKb = (s_AbMode == "all" || s_AbMode == "keyboard");
            bool doScripts = (s_AbMode == "all" || s_AbMode == "scripts");
            bool doAnims = (s_AbMode == "all" || s_AbMode == "anims");

            if (doKb) s_NoKeyboard = on;
            if (doScripts)
            {
                s_UnityCulls = on;
                if (!on)
                {
                    for (int i = 0; i < s_DisabledCullers.Count; i++)
                        if (s_DisabledCullers[i] != null) s_DisabledCullers[i].enabled = true;
                    s_DisabledCullers.Clear();
                }
                s_HazardEvery = on ? 3 : 1;
                s_FocusLite = on;
                s_CanvasCache = on;
                s_BlendEvery = on ? 4 : 1;
                s_BezierSkip = on;
                s_FlipChange = on;
                s_MaskCache = on;
                s_BurnIdle = on;
                s_IconQuiet = on;
                s_CineLate = on;
                ApplyCineLate();
                s_ScalerFreeze = on;
                if (on) FreezeScalers();
                else ThawScalers();
            }
            if (doAnims)
            {
                s_LavaSleep = on;
                s_EyeSleep = on;
                s_HudSleep = on;
                if (!on)
                {
                    for (int i = 0; i < s_SleepAnims.Count; i++) WakeSleepAnim(s_SleepAnims[i]);
                    for (int i = 0; i < s_HudAnims.Count; i++) WakeHud(s_HudAnims[i]);
                }
            }
        }

        static void Tick()
        {
            float now = Time.realtimeSinceStartup;
            if (s_CineScan1 > 0f && now >= s_CineScan1)
            {
                s_CineScan1 = s_CineScan2;
                s_CineScan2 = -1f;
                if (s_CineLate) ApplyCineLate();
            }
            if (s_ScalerScans.Count > 0)
            {
                bool due = false;
                for (int i = s_ScalerScans.Count - 1; i >= 0; i--)
                {
                    if (now >= s_ScalerScans[i])
                    {
                        s_ScalerScans.RemoveAt(i);
                        due = true;
                    }
                }
                if (due && s_ScalerFreeze) FreezeScalers();
            }
            if (s_FrozenScalers.Count > 0 && now >= s_ScalerCheckAt)
            {
                s_ScalerCheckAt = now + 1f;
                if (Screen.width != s_ScreenW || Screen.height != s_ScreenH) ThawScalers();
                for (int i = s_FrozenScalers.Count - 1; i >= 0; i--)
                    if (s_FrozenScalers[i].Scaler == null) s_FrozenScalers.RemoveAt(i);
            }

            TickSleepAnims();
            TickHudAnims();

            string active = SceneManager.GetActiveScene().name ?? "";
            if (!s_TitleReached && string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                s_TitleReached = true;
                s_TitleFrame = Time.frameCount;
            }

            if (!s_Warped && !string.IsNullOrEmpty(s_WarpScene) && s_TitleReached && Time.frameCount >= s_TitleFrame + 90)
            {
                s_Warped = true;
                if (!string.Equals(s_WarpScene, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                {
                    Debug.Log("RUB_SCRIPT_WARP loading scene=" + s_WarpScene + " via ApplicationCore.LoadLevel at frame=" + Time.frameCount);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(s_WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log("RUB_SCRIPT_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
                        SceneManager.LoadScene(s_WarpScene);
                    }
                }
                return;
            }
            if (s_AbScene == null && !string.IsNullOrEmpty(active) && !string.IsNullOrEmpty(s_AbMode))
            {
                bool matchTarget = !string.IsNullOrEmpty(s_WarpScene)
                    ? string.Equals(active, s_WarpScene, StringComparison.OrdinalIgnoreCase)
                    : (!string.Equals(active, "GameStartup", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "SceneTransition", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase));
                if (matchTarget)
                {
                    s_AbScene = active;
                    s_AbSettleFrame = Time.frameCount + 30;
                    s_AbStartTime = -1f;
                    s_AbSegment = -1;
                    s_AbSegFrames = 0;
                    Debug.Log("RUB_SCRIPT_AB armed on scene=" + active + " mode=" + s_AbMode + " seg=" + s_AbSegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + s_AbSettleFrame);
                }
            }
            if (string.IsNullOrEmpty(s_AbMode) || string.IsNullOrEmpty(s_AbScene)) return;
            if (s_AbStartTime < 0f)
            {
                if (s_AbSettleFrame < 0 || Time.frameCount < s_AbSettleFrame) return;
                s_AbStartTime = now;
            }
            int seg = (int)((now - s_AbStartTime) / s_AbSegSeconds);
            if (seg != s_AbSegment)
            {
                if (s_AbSegment >= 0 && s_AbSegFrames > 0)
                {
                    float dt = Mathf.Max(0.001f, now - s_AbSegStartReal);
                    float avgMs = (dt * 1000f) / (float)s_AbSegFrames;
                    Debug.Log("RUB_SCRIPT_AB_END seg=" + s_AbSegment + " scene=" + s_AbScene +
                        " end_frame=" + Time.frameCount + " frames=" + s_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (s_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                }
                if (seg >= 4)
                {
                    Debug.Log("RUB_SCRIPT_AB_DONE scene=" + s_AbScene + " mode=" + s_AbMode + " frame=" + Time.frameCount);
                    s_AbScene = null;
                    Application.Quit();
                    return;
                }
                s_AbSegment = seg;
                s_AbSegFrames = 0;
                s_AbSegStartReal = now;
                int phase = seg % 4;
                bool isB = (phase == 1 || phase == 2);
                ApplyAbState(isB);
                Debug.Log("RUB_SCRIPT_AB_START seg=" + seg + " side=" + (isB ? "B(ON)" : "A(OFF)") +
                    " scene=" + s_AbScene + " frame=" + Time.frameCount);
            }
            s_AbSegFrames++;
        }
    }
}
