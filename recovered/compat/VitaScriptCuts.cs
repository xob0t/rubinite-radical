// PS Vita hot-script and idle-animator cuts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (UnityCulls)
//   - tools/downgrade/compat/Perf3.cs      (SkipBlendCheck)
//   - tools/downgrade/compat/Perf4.cs      (NoKeyboard, FocusWallEvery, BurnPlaying/BurnCount)
//   - tools/downgrade/compat/Perf8.cs      (MaskCached, ScalerFreeze, LavaSleep, EyeSleep, HudSleep, IconQuiet)
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_NO_KEYBOARD       = 1|0      Unconditionally skip InControl keyboard GetKey scans (Vita default 1, PC default 0)
//   RUBINITE_CULL_SPRITES      = unity|game  Disable CullSpriteRenddereByCamera & use native culling (Vita unity, PC game)
//   RUBINITE_FOCUS_LITE        = 1|0      FocusItem wall-check every 4 frames (Vita 1, PC 0)
//   RUBINITE_BLEND_CHECK_EVERY = 1..8     Stagger BlendModeEffect.LateUpdate transparency checks (Vita 4, PC 1)
//   RUBINITE_MASK_CACHE        = 1|0      ToJ.Mask re-collects maskees every 30th frame while moving (Vita 1, PC 0)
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
        static bool s_FocusLite;
        static int s_BlendEvery = 1;
        static bool s_MaskCache;
        static bool s_ScalerFreeze;
        static bool s_BurnIdle;
        static bool s_LavaSleep;
        static bool s_EyeSleep;
        static bool s_HudSleep;
        static bool s_IconQuiet;

        // CullSpriteRenddereByCamera tracking (so A/B can re-enable).
        static readonly List<Behaviour> s_DisabledCullers = new List<Behaviour>();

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
            public int OwnerId;
            public MonoBehaviour Owner;
            public GameObject OwnerGo;
            public Animator Anim;
            public GameObject AnimGo;
            public bool NoAnim;
            public float AwakeTime;
            public bool Keep;
            public bool Slept;
            public bool IsEye;
        }
        static readonly List<SleepAnim> s_SleepAnims = new List<SleepAnim>();
        static readonly Dictionary<int, SleepAnim> s_SleepById = new Dictionary<int, SleepAnim>();
        const float LavaHoldSec = 1.2f;
        const float EyeHoldSec = 1.5f;

        // BossUI / PlayerUI / BloodDustDisplayWithAnimator scrubbed HUD sleep state.
        sealed class HudAnim
        {
            public int AnimId;
            public Component Owner;
            public Animator Anim;
            public GameObject AnimGo;
            public float Value = float.NaN;
            public int Repeats;
            public bool Keep;
            public bool Slept;
            public bool IsPlayerUi;
            public bool HasPlayTarget;
            public string State;
            public int Layer;
        }
        static readonly List<HudAnim> s_HudAnims = new List<HudAnim>();
        static readonly Dictionary<int, HudAnim> s_HudById = new Dictionary<int, HudAnim>();

        // ControllerIcon deferred swaps while hidden.
        static readonly HashSet<int> s_IconPending = new HashSet<int>();

        // Periodic tick & optional A-B-B-A harness.
        static bool s_RunnerSpawned;
        static readonly VitaAbHarness s_Ab = new VitaAbHarness("RUB_SCRIPT");

        static void EnsureInit()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = VitaEnv.Target();
            if (target.Length == 0) target = "pc";
            s_IsVita = VitaEnv.IsVita();

            s_NoKeyboard = VitaEnv.GetBool("RUBINITE_NO_KEYBOARD", "RADICAL_GAME_NO_KEYBOARD", s_IsVita);
            string cullRaw = VitaEnv.Get("RUBINITE_CULL_SPRITES", "RADICAL_GAME_CULL_SPRITES");
            s_UnityCulls = string.IsNullOrEmpty(cullRaw)
                ? s_IsVita
                : string.Equals(cullRaw, "unity", StringComparison.OrdinalIgnoreCase) || VitaEnv.ParseBool(cullRaw, s_IsVita);
            s_FocusLite = VitaEnv.GetBool("RUBINITE_FOCUS_LITE", "RADICAL_GAME_FOCUS_LITE", s_IsVita);
            s_BlendEvery = VitaEnv.ParseInt(VitaEnv.Get("RUBINITE_BLEND_CHECK_EVERY", "RADICAL_GAME_BLEND_CHECK_EVERY"), s_IsVita ? 4 : 1, 1, 8);
            s_MaskCache = VitaEnv.GetBool("RUBINITE_MASK_CACHE", "RADICAL_GAME_MASK_CACHE", s_IsVita);
            s_ScalerFreeze = VitaEnv.GetBool("RUBINITE_SCALER_FREEZE", "RADICAL_GAME_SCALER_FREEZE", s_IsVita);
            s_BurnIdle = VitaEnv.GetBool("RUBINITE_BURN_IDLE", "RADICAL_GAME_BURN_IDLE", s_IsVita);
            s_LavaSleep = VitaEnv.GetBool("RUBINITE_LAVA_SLEEP", "RADICAL_GAME_LAVA_SLEEP", s_IsVita);
            s_EyeSleep = VitaEnv.GetBool("RUBINITE_EYE_SLEEP", "RADICAL_GAME_EYE_SLEEP", s_IsVita);
            s_HudSleep = VitaEnv.GetBool("RUBINITE_HUD_SLEEP", "RADICAL_GAME_HUD_SLEEP", s_IsVita);
            s_IconQuiet = VitaEnv.GetBool("RUBINITE_ICON_QUIET", "RADICAL_GAME_ICON_QUIET", s_IsVita);

            s_Ab.Configure(VitaEnv.Get("RUBINITE_SCRIPT_AB", "RADICAL_GAME_SCRIPT_AB"), VitaEnv.Get("RUBINITE_SCRIPT_WARP", "RADICAL_GAME_SCRIPT_WARP"));

            SceneManager.sceneLoaded += OnSceneLoaded;

            bool needRunner = s_ScalerFreeze || s_LavaSleep || s_EyeSleep || s_HudSleep || s_Ab.HasWork;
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
                " focus=" + (s_FocusLite ? "1" : "0") +
                " blend=" + s_BlendEvery +
                " mask=" + (s_MaskCache ? "1" : "0") +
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
            if (string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                return;
            if (mode == LoadSceneMode.Single)
            {
                s_DisabledCullers.Clear();
                s_IconPending.Clear();
            }
            PruneSleepAnims();

            float now = Time.realtimeSinceStartup;
            if (s_ScalerFreeze || !string.IsNullOrEmpty(s_Ab.Mode))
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
            if (!string.IsNullOrEmpty(s_Ab.Mode)) s_DisabledCullers.Add(culler);
            return true;
        }

        // 3. FocusItem.Update wall-check interval
        public static int FocusWallEvery()
        {
            if (!s_Installed) EnsureInit();
            return s_FocusLite ? 4 : 1;
        }

        // 4. BlendModes.BlendModeEffect.LateUpdate staggered transparency check
        public static bool SkipBlendCheck(MonoBehaviour effect)
        {
            if (!s_Installed) EnsureInit();
            if (s_BlendEvery <= 1 || effect == null) return false;
            int slot = effect.GetInstanceID() & 0x7fffffff;
            return ((FrameClock.Count + slot) % s_BlendEvery) != 0;
        }

        // 6. ToJ.Mask.UpdateMasking maskee collection every 30th frame
        public static bool MaskCached(bool gameValue)
        {
            if (!s_Installed) EnsureInit();
            return gameValue || (s_MaskCache && (FrameClock.Count % 30) != 0);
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

        // 8. NestlingLava & SmallEye idle Animator sleep
        // Uses the game's own Animator (SmallEye.animator; NestlingLava.animator or active-children-only
        // GetComponentInChildren<Animator>(false)). Tracks only while the cut (or A/B) is enabled and
        // wakes only Animators that this cut itself disabled.
        static SleepAnim SleepOf(MonoBehaviour owner, Animator anim, bool isEye)
        {
            int id = owner.GetInstanceID();
            SleepAnim s;
            if (!s_SleepById.TryGetValue(id, out s) || s.Owner == null)
            {
                if (anim == null && !isEye) anim = owner.GetComponentInChildren<Animator>(false);
                s = new SleepAnim {
                    OwnerId = id,
                    Owner = owner,
                    OwnerGo = owner.gameObject,
                    Anim = anim,
                    AnimGo = anim != null ? anim.gameObject : null,
                    NoAnim = false,
                    IsEye = isEye
                };
                s_SleepById[id] = s;
                s_SleepAnims.Add(s);
            }
            else if (anim != null)
            {
                if (s.Anim != anim)
                {
                    s.Anim = anim;
                    s.AnimGo = anim.gameObject;
                }
                s.NoAnim = false;
            }
            else if (s.Anim == null && !isEye)
            {
                s.NoAnim = false;
                if (s.OwnerGo == null) s.OwnerGo = owner.gameObject;
                if (s.OwnerGo.activeInHierarchy)
                {
                    s.Anim = owner.GetComponentInChildren<Animator>(false);
                    if (s.Anim != null) s.AnimGo = s.Anim.gameObject;
                }
            }
            return s;
        }

        public static void LavaRegister(MonoBehaviour owner, Animator anim)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null || (!s_LavaSleep && string.IsNullOrEmpty(s_Ab.Mode))) return;
            SleepOf(owner, anim, false);
        }

        public static void LavaWake(MonoBehaviour owner, Animator anim)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null) return;
            if (!s_LavaSleep && string.IsNullOrEmpty(s_Ab.Mode))
            {
                if (s_SleepById.Count == 0) return;
                SleepAnim existing;
                if (s_SleepById.TryGetValue(owner.GetInstanceID(), out existing)) WakeSleepAnim(existing);
                return;
            }
            WakeSleepAnim(SleepOf(owner, anim, false));
        }

        public static void EyeRegister(MonoBehaviour owner, Animator anim)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null || (!s_EyeSleep && string.IsNullOrEmpty(s_Ab.Mode))) return;
            SleepOf(owner, anim, true);
        }

        public static void EyeWake(MonoBehaviour owner, Animator anim)
        {
            if (!s_Installed) EnsureInit();
            if (owner == null) return;
            if (!s_EyeSleep && string.IsNullOrEmpty(s_Ab.Mode))
            {
                if (s_SleepById.Count == 0) return;
                SleepAnim existing;
                if (s_SleepById.TryGetValue(owner.GetInstanceID(), out existing)) WakeSleepAnim(existing);
                return;
            }
            WakeSleepAnim(SleepOf(owner, anim, true));
        }

        static void WakeSleepAnim(SleepAnim s)
        {
            s.AwakeTime = 0f;
            if (!s.Slept) return;
            s.Slept = false;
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
                SleepAnim s = s_SleepAnims[i];
                if (s.Owner == null)
                {
                    s_SleepById.Remove(s.OwnerId);
                    s_SleepAnims.RemoveAt(i);
                }
            }
        }

        static void TickSleepAnims()
        {
            if (s_SleepAnims.Count == 0) return;
            float dt = Time.deltaTime;
            bool fast = VitaArenaScriptCuts.s_SleepTick;
            for (int i = s_SleepAnims.Count - 1; i >= 0; i--)
            {
                SleepAnim s = s_SleepAnims[i];
                if (s.Owner == null)
                {
                    s_SleepById.Remove(s.OwnerId);
                    s_SleepAnims.RemoveAt(i);
                    continue;
                }
                Animator a = s.Anim;
                if (a == null)
                {
                    if (!s.IsEye)
                    {
                        if (fast)
                        {
                            if (s.NoAnim) continue;
                            if (s.OwnerGo == null) s.OwnerGo = s.Owner.gameObject;
                            if (!s.OwnerGo.activeInHierarchy) continue;
                            a = s.Anim = s.Owner.GetComponentInChildren<Animator>(false);
                            if (a != null) s.AnimGo = a.gameObject;
                            else { s.NoAnim = true; continue; }
                        }
                        else
                        {
                            a = s.Anim = s.Owner.GetComponentInChildren<Animator>(false);
                            if (a != null) s.AnimGo = a.gameObject;
                        }
                    }
                    if (a == null) continue;
                }
                GameObject animGo = fast ? (s.AnimGo ?? (s.AnimGo = a.gameObject)) : a.gameObject;
                if (!animGo.activeInHierarchy)
                {
                    if (s.Slept) WakeSleepAnim(s);
                    else s.AwakeTime = 0f;
                    continue;
                }
                bool animEnabled = a.enabled;
                if (animEnabled) s.Slept = false;
                bool allow = s.IsEye ? s_EyeSleep : s_LavaSleep;
                if (!allow)
                {
                    if (s.Slept) WakeSleepAnim(s);
                    s.AwakeTime = 0f;
                    continue;
                }
                if (!animEnabled) continue;
                s.AwakeTime += dt;
                float hold = s.IsEye ? EyeHoldSec : LavaHoldSec;
                if (s.AwakeTime < hold || a.IsInTransition(0)) continue;
                s.Keep = a.keepAnimatorStateOnDisable;
                a.keepAnimatorStateOnDisable = true;
                a.enabled = false;
                s.Slept = true;
            }
        }

        // 9. BossUI / PlayerUI / BloodDustDisplayWithAnimator scrubbed HUD sleep
        // Tracks only when s_HudSleep is active and wakes only Animators that this cut itself disabled.
        static HudAnim HudOf(Component owner, Animator animator)
        {
            int id = animator.GetInstanceID();
            HudAnim h;
            if (!s_HudById.TryGetValue(id, out h) || h.Owner == null || h.Anim == null)
            {
                h = new HudAnim { AnimId = id, Owner = owner, Anim = animator, AnimGo = animator.gameObject, IsPlayerUi = (owner is PlayerUI) };
                s_HudById[id] = h;
                s_HudAnims.Add(h);
            }
            return h;
        }

        static void WakeHud(HudAnim h)
        {
            h.Repeats = 0;
            h.HasPlayTarget = false;
            h.State = null;
            h.Layer = 0;
            if (!h.Slept) return;
            h.Slept = false;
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
            if (!s_HudSleep)
            {
                if (s_HudById.Count > 0)
                {
                    HudAnim existing;
                    if (s_HudById.TryGetValue(animator.GetInstanceID(), out existing))
                        WakeHud(existing);
                }
                return false;
            }
            HudAnim h = HudOf(owner, animator);
            if (!animator.enabled)
            {
                if (!h.Slept)
                {
                    // Disabled by the game itself; never re-enable it.
                    h.Repeats = 0;
                    h.Value = value;
                    return false;
                }
                if (value == h.Value && animator.speed == 0f &&
                    animator.gameObject.activeInHierarchy && HudMaySleep(h, value))
                    return true;
                WakeHud(h);
                h.Value = value;
                return false;
            }
            h.Slept = false;
            if (value != h.Value)
            {
                h.Value = value;
                h.Repeats = 0;
                return false;
            }
            if (animator.speed != 0f || !animator.gameObject.activeInHierarchy ||
                animator.IsInTransition(0) || !HudMaySleep(h, value))
            {
                h.Repeats = 0;
                return false;
            }
            if (++h.Repeats >= 3)
            {
                h.Keep = animator.keepAnimatorStateOnDisable;
                animator.keepAnimatorStateOnDisable = true;
                animator.enabled = false;
                h.Slept = true;
                return true;
            }
            return false;
        }

        public static void HudPlay(Animator animator, string state, int layer, float normalizedTime)
        {
            if (!s_Installed) EnsureInit();
            if (animator != null)
            {
                if (!s_HudSleep)
                {
                    if (s_HudById.Count > 0)
                    {
                        HudAnim existing;
                        if (s_HudById.TryGetValue(animator.GetInstanceID(), out existing))
                            WakeHud(existing);
                    }
                    animator.Play(state, layer, normalizedTime);
                    return;
                }
                HudAnim h = HudOf(animator, animator);
                bool targetChanged = !h.HasPlayTarget || h.Layer != layer || !string.Equals(h.State, state, StringComparison.Ordinal);
                if (targetChanged)
                {
                    WakeHud(h);
                    h.HasPlayTarget = true;
                    h.State = state;
                    h.Layer = layer;
                    h.Value = normalizedTime;
                    animator.Play(state, layer, normalizedTime);
                    return;
                }
                if (HudScrub(animator, animator, normalizedTime))
                    return;
                h.HasPlayTarget = true;
                h.State = state;
                h.Layer = layer;
            }
            animator.Play(state, layer, normalizedTime);
        }

        public static void HudShakeWake(Animator animator)
        {
            if (animator == null || s_HudById.Count == 0) return;
            HudAnim h;
            if (s_HudById.TryGetValue(animator.GetInstanceID(), out h)) WakeHud(h);
        }

        // Preserve BossUI Animator's serialized WriteDefaults across SetActive(false)->SetActive(true)
        // cycles (e.g. GhostLevel KnightAppearCutscene -> GhostCore.Init() -> Phase 2) on both PC and Vita.
        // Intentionally not gated on s_HudSleep: deactivating BossUI after Idle(0.0) writes alpha=0.0
        // drops its runtime without restoring defaults, poisoning WriteDefaults to 0.0 on rebind so
        // BossUI_HurtShake blanks every unkeyed health-bar element on hit.
        public static void KeepBossUiAnimatorState(Animator animator)
        {
            if (animator != null) animator.keepAnimatorStateOnDisable = true;
        }

        static void TickHudAnims()
        {
            bool fast = VitaArenaScriptCuts.s_SleepTick;
            for (int i = s_HudAnims.Count - 1; i >= 0; i--)
            {
                HudAnim h = s_HudAnims[i];
                if (h.Owner == null || h.Anim == null)
                {
                    s_HudById.Remove(h.AnimId);
                    s_HudAnims.RemoveAt(i);
                    continue;
                }
                if (h.Slept)
                {
                    GameObject go = fast ? (h.AnimGo ?? (h.AnimGo = h.Anim.gameObject)) : h.Anim.gameObject;
                    if (!go.activeInHierarchy) WakeHud(h);
                }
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

        // 11. CanvasScaler freeze at fixed Vita resolution (zero reflection)
        public static void TryFreezeCanvasScaler(Canvas c)
        {
            if (!s_ScalerFreeze || c == null) return;
            CanvasScaler s = c.GetComponent<CanvasScaler>();
            if (s == null || !s.isActiveAndEnabled) return;
            if (s_ScreenW == 0)
            {
                s_ScreenW = Screen.width;
                s_ScreenH = Screen.height;
            }
            var f = new FrozenScaler { Scaler = s, Canvas = c, Scale = c.scaleFactor, Ppu = c.referencePixelsPerUnit };
            s.enabled = false;
            c.scaleFactor = f.Scale;
            c.referencePixelsPerUnit = f.Ppu;
            s_FrozenScalers.Add(f);
        }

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
            bool doKb = (s_Ab.Mode == "all" || s_Ab.Mode == "keyboard");
            bool doScripts = (s_Ab.Mode == "all" || s_Ab.Mode == "scripts");
            bool doAnims = (s_Ab.Mode == "all" || s_Ab.Mode == "anims");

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
                s_FocusLite = on;
                s_BlendEvery = on ? 4 : 1;
                s_MaskCache = on;
                s_BurnIdle = on;
                s_IconQuiet = on;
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
            FrameClock.Check();
            float now = Time.realtimeSinceStartup;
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

            if (VitaArenaScriptCuts.s_SleepTick && s_Ab.TitleReached && !s_Ab.HasWork)
                return;

            s_Ab.Tick(FrameClock.Count, delegate(bool isB, int seg) { ApplyAbState(isB); }, null, null, null, null);
        }
    }
}
