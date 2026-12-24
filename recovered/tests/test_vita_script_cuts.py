"""Unit tests for VitaScriptCuts HUD animator sleep/wake (HudScrub, HudPlay, HudShakeWake, KeepBossUiAnimatorState).

Compiles and executes production recovered/compat/VitaScriptCuts.cs + VitaEnv.cs (C# 5 /warnaserror+) against minimal
UnityEngine stubs to verify:
  1. Continuous-damage BossUI sequence: HudShakeWake resets Repeats even when !Slept so the post-shake Idle SetAlpha
     runs ChangeAnimation(Idle, 1.0f) and sleeps only on the 3rd consecutive steady Idle scrub.
  2. Active playback (speed != 0f), IsInTransition(0), !activeInHierarchy, and PlayerUI !HudMaySleep reset Repeats so
     stopping does not immediately sleep on frame 1; external speed != 0f while slept wakes the animator.
  3. HudPlay changing state or layer at the same normalizedTime (while awake at Repeats == 2 or while slept) wakes /
     resets Repeats = 0 and never skips Animator.Play(...), and value changes wake cleanly without extra lag.
  4. Game-disabled animators (!enabled && !Slept) are never re-enabled by HudScrub, HudShakeWake, or HudPlay.
  5. s_HudSleep == false wakes previously slept HudScrub and HudPlay entries, never skips, and never tracks when off
     from initialization.
  6. KeepBossUiAnimatorState sets keepAnimatorStateOnDisable = true unconditionally (including when RUBINITE_HUD_SLEEP=0),
     is null-safe, never touches writeDefaultValuesOnDisable, and preserves keepAnimatorStateOnDisable = true across
     HudScrub sleep, HudShakeWake, TickHudAnims inactive deactivation/reactivation, and s_HudSleep off transitions.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPAT = REPO / "recovered" / "compat"
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;
using RubCompat;

namespace Radical
{
    public static class Runtime
    {
        public static string CurrentTarget = "vita";
        public static string Target() { return CurrentTarget; }
    }
}

namespace UnityEngine
{
    public enum FindObjectsSortMode { None }

    public struct Color
    {
        public float r, g, b, a;
    }

    public class Object
    {
        static int s_NextId = 100;
        readonly int m_Id;
        public bool Destroyed;

        public Object() { m_Id = ++s_NextId; }
        public int GetInstanceID() { return m_Id; }
        public static void DontDestroyOnLoad(Object target) { }
        public static T[] FindObjectsByType<T>(FindObjectsSortMode sort) where T : Object { return new T[0]; }
    }

    public class GameObject : Object
    {
        public string name;
        public bool activeInHierarchy = true;
        public readonly List<Component> Components = new List<Component>();

        public GameObject() : this("GO") { }
        public GameObject(string name) { this.name = name; }

        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { gameObject = this };
            Components.Add(c);
            return c;
        }
    }

    public class Component : Object
    {
        public GameObject gameObject;

        public T GetComponent<T>() where T : class
        {
            if (gameObject == null) return null;
            for (int i = 0; i < gameObject.Components.Count; i++)
            {
                var found = gameObject.Components[i] as T;
                if (found != null) return found;
            }
            return null;
        }

        public T GetComponentInChildren<T>(bool includeInactive) where T : class
        {
            return GetComponent<T>();
        }
    }

    public class Behaviour : Component
    {
        public bool enabled = true;
        public bool isActiveAndEnabled { get { return enabled && gameObject != null && gameObject.activeInHierarchy; } }
    }

    public class MonoBehaviour : Behaviour { }

    public class SpriteRenderer : Behaviour
    {
        public Color color;
    }

    public class ParticleSystem : Component
    {
        public bool isPlaying;
        public int particleCount;
    }

    public class Canvas : Behaviour
    {
        public float scaleFactor = 1f;
        public float referencePixelsPerUnit = 100f;
    }

    public class Animator : Behaviour
    {
        public float speed;
        public bool keepAnimatorStateOnDisable;
        public bool writeDefaultValuesOnDisable;
        public bool InTransition;
        public int UpdateCalls;
        public int PlayCalls;
        public string LastPlayState;
        public int LastPlayLayer;
        public float LastPlayTime;

        public bool IsInTransition(int layerIndex) { return InTransition; }

        public void Update(float deltaTime) { UpdateCalls++; }

        public void Play(string stateName, int layer, float normalizedTime)
        {
            PlayCalls++;
            LastPlayState = stateName;
            LastPlayLayer = layer;
            LastPlayTime = normalizedTime;
        }
    }

    public static class Debug
    {
        public static void Log(object msg) { }
    }

    public static class Time
    {
        public static float realtimeSinceStartup;
        public static float deltaTime = 1f / 60f;
    }

    public static class Screen
    {
        public static int width = 960;
        public static int height = 544;
    }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; }
    public enum LoadSceneMode { Single, Additive }

    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static void EmitLoaded(Scene s, LoadSceneMode m)
        {
            var h = sceneLoaded;
            if (h != null) h(s, m);
        }
    }
}

namespace UnityEngine.UI
{
    public class CanvasScaler : Behaviour { }
    public class Image : Behaviour { public Color color; }
}

public class PlayerUI : MonoBehaviour
{
    public object[] HPBottles;
}

public class BossUI : MonoBehaviour { }

namespace RubCompat
{
    internal static class FrameClock
    {
        public static int Count = 0;
        public static void Check() { }
    }

    internal static class VitaArenaScriptCuts
    {
        public static bool s_SleepTick = false;
    }

    internal sealed class VitaAbHarness
    {
        public string Mode = null;
        public bool TitleReached = false;
        public bool HasWork { get { return !string.IsNullOrEmpty(Mode); } }
        public VitaAbHarness(string prefix) { }
        public void Configure(string ab, string warp) { }
        public void Tick(
            int frame,
            Action<bool, int> applyState,
            Func<bool, string> startExtra,
            Func<string> endExtra,
            Func<bool, string> sideLabel,
            Action<string> onScoreboardStart) { }
    }
}

static class VitaScriptCutsDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static FieldInfo GetPrivateStaticField(string name)
    {
        FieldInfo f = typeof(VitaScriptCuts).GetField(name, BindingFlags.Static | BindingFlags.NonPublic);
        Assert(f != null, "private static field not found: " + name);
        return f;
    }

    static void SetHudSleep(bool on)
    {
        GetPrivateStaticField("s_HudSleep").SetValue(null, on);
    }

    static void InvokeTickHudAnims()
    {
        MethodInfo m = typeof(VitaScriptCuts).GetMethod("TickHudAnims", BindingFlags.Static | BindingFlags.NonPublic);
        Assert(m != null, "private static method not found: TickHudAnims");
        m.Invoke(null, null);
    }

    static int TrackedHudCount()
    {
        var dict = (System.Collections.IDictionary)GetPrivateStaticField("s_HudById").GetValue(null);
        return dict.Count;
    }

    static Animator MakeAnim(out GameObject go, out BossUI boss)
    {
        go = new GameObject("BossUI");
        boss = go.AddComponent<BossUI>();
        var anim = go.AddComponent<Animator>();
        anim.enabled = true;
        anim.speed = 0f;
        anim.keepAnimatorStateOnDisable = false;
        return anim;
    }

    static int RunHudSleepOnTests()
    {
        // (a) Continuous-damage BossUI sequence:
        //     Initial SetAlpha(1.0f) + 2 steady repeats -> !Slept, Repeats == 2.
        //     HudShakeWake(anim) must reset Repeats = 0 even when !Slept.
        //     After HurtShake ends (speed = 0f), first SetAlpha(1.0f) MUST return false and keep anim.enabled == true
        //     so ChangeAnimation(Idle, 1.0f) runs; sleep happens only on the 3rd consecutive steady Idle scrub.
        {
            GameObject go; BossUI boss;
            Animator anim = MakeAnim(out go, out boss);
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a0: initial scrub runs");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a1: repeat 1 runs");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a2: repeat 2 runs (still awake)");
            Assert(anim.enabled && anim.UpdateCalls == 0, "a2: animator still enabled, no spurious wake update");

            // Hit 2 lands while !Slept (Repeats == 2):
            VitaScriptCuts.HudShakeWake(anim);
            Assert(anim.enabled && anim.UpdateCalls == 0, "a3: HudShakeWake while awake does not call Update(0f)");

            // HurtShake finishes, BossUI.Update sets speed = 0f and calls SetAlpha(1.0f):
            anim.speed = 0f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a4: 1st post-shake Idle scrub MUST NOT skip");
            Assert(anim.enabled, "a4: animator stays enabled so ChangeAnimation(Idle, 1.0f) runs");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a5: 2nd post-shake Idle scrub MUST NOT skip");
            Assert(anim.enabled, "a5: animator stays enabled on 2nd steady Idle scrub");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a6: 3rd consecutive steady Idle scrub sleeps");
            Assert(!anim.enabled && anim.keepAnimatorStateOnDisable, "a6: animator disabled with keepState=true");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a7: 4th steady Idle scrub stays slept");

            // Hit 3 lands while Slept:
            VitaScriptCuts.HudShakeWake(anim);
            Assert(anim.enabled && !anim.keepAnimatorStateOnDisable && anim.UpdateCalls == 1,
                "a8: HudShakeWake while slept wakes animator, restores keepState, and calls Update(0f)");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a9: 1st Idle scrub after slept wake runs");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a10: 2nd Idle scrub after slept wake runs");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 1.0f), "a11: 3rd Idle scrub after slept wake sleeps");
            Assert(!anim.enabled, "a11: slept again");

            // Hit 4 at Repeats == 1 (after waking via value change):
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.5f), "a12: value change wakes");
            Assert(anim.enabled, "a12: awake");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.5f), "a13: repeat 1");
            VitaScriptCuts.HudShakeWake(anim);
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.5f), "a14: post-wake scrub 1 runs");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.5f), "a15: post-wake scrub 2 runs");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 0.5f), "a16: post-wake scrub 3 sleeps");
        }

        // (b) Active playback (speed != 0f), IsInTransition(0), !activeInHierarchy, and PlayerUI !HudMaySleep
        //     must reset Repeats so stopping never immediately sleeps on frame 1.
        {
            // b1: Accumulating calls during speed != 0f from start, plus speed != 0f interrupting Repeats == 2.
            GameObject go; BossUI boss;
            Animator anim = MakeAnim(out go, out boss);
            anim.speed = 1f;
            for (int i = 0; i < 6; i++)
                Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: speed != 0f never sleeps (iter " + i + ")");
            anim.speed = 0f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: frame 1 after stopping must NOT sleep");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: frame 2 after stopping must NOT sleep");
            // Interrupt at Repeats == 2 with a single playing frame:
            anim.speed = 1f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: playing frame resets Repeats");
            anim.speed = 0f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: stopped frame 1 after interrupt must NOT sleep");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: stopped frame 2 after interrupt must NOT sleep");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1: stopped frame 3 sleeps");
            Assert(!anim.enabled, "b1: slept on 3rd eligible frame");

            // External speed != 0f while slept wakes the animator.
            anim.speed = 1f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b1b: speed != 0f while slept wakes");
            Assert(anim.enabled, "b1b: woke on speed != 0f");

            // b2: IsInTransition(0) resets Repeats.
            anim.speed = 0f;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: repeat 1");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: repeat 2");
            anim.InTransition = true;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: transitioning frame resets Repeats");
            anim.InTransition = false;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: frame 1 post-transition does not sleep");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: frame 2 post-transition does not sleep");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 1.0f), "b2: frame 3 post-transition sleeps");

            // b3: !activeInHierarchy resets Repeats.
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: wake on value change");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: repeat 1");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: repeat 2");
            go.activeInHierarchy = false;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: inactive resets Repeats");
            go.activeInHierarchy = true;
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: frame 1 reactivated does not sleep");
            Assert(!VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: frame 2 reactivated does not sleep");
            Assert(VitaScriptCuts.HudScrub(boss, anim, 0.25f), "b3: frame 3 reactivated sleeps");

            // b4: PlayerUI !HudMaySleep resets Repeats.
            var pGo = new GameObject("PlayerUI");
            var pui = pGo.AddComponent<PlayerUI>();
            pui.HPBottles = new object[0];
            var pAnim = pGo.AddComponent<Animator>();
            pAnim.speed = 0f;
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: initial");
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: empty HPBottles blocks sleep #1");
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: empty HPBottles blocks sleep #2");
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: empty HPBottles blocks sleep #3");
            pui.HPBottles = new object[] { new object() };
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: frame 1 after eligible does not sleep");
            Assert(!VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: frame 2 after eligible does not sleep");
            Assert(VitaScriptCuts.HudScrub(pui, pAnim, 1.0f), "b4: frame 3 after eligible sleeps");
        }

        // (c) HudPlay changing state or layer at the same normalizedTime (both awake at Repeats == 2 and while slept)
        //     wakes / resets Repeats = 0 and never skips Animator.Play(...).
        {
            var go = new GameObject("BloodDust");
            var anim = go.AddComponent<Animator>();
            anim.speed = 0f;

            // Initial + 2 repeats -> awake at Repeats == 2:
            VitaScriptCuts.HudPlay(anim, "Fill", 0, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Fill", 0, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Fill", 0, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 3, "c1: initial + 2 repeats all invoke Play and stay awake");

            // State change at SAME normalizedTime while awake with Repeats == 2:
            VitaScriptCuts.HudPlay(anim, "Full", 0, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 4 && anim.LastPlayState == "Full",
                "c2: state change at Repeats==2 resets Repeats and invokes Play");
            VitaScriptCuts.HudPlay(anim, "Full", 0, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 5, "c2: steady #1 runs");
            VitaScriptCuts.HudPlay(anim, "Full", 0, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 6, "c2: steady #2 runs");
            VitaScriptCuts.HudPlay(anim, "Full", 0, 0.5f);
            Assert(!anim.enabled && anim.PlayCalls == 6, "c2: steady #3 sleeps and skips Play");
            VitaScriptCuts.HudPlay(anim, "Full", 0, 0.5f);
            Assert(!anim.enabled && anim.PlayCalls == 6, "c2: steady #4 stays slept and skips Play");

            // State change at SAME normalizedTime while SLEPT:
            int updatesBefore = anim.UpdateCalls;
            VitaScriptCuts.HudPlay(anim, "Empty", 0, 0.5f);
            Assert(anim.enabled && anim.UpdateCalls == updatesBefore + 1 &&
                   anim.PlayCalls == 7 && anim.LastPlayState == "Empty" && anim.LastPlayLayer == 0,
                "c3: state change while slept wakes animator and invokes Play");

            // Layer change at SAME state & normalizedTime while awake with Repeats == 2:
            VitaScriptCuts.HudPlay(anim, "Empty", 0, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Empty", 0, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 9, "c4: awake at Repeats==2");
            VitaScriptCuts.HudPlay(anim, "Empty", 1, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 10 && anim.LastPlayLayer == 1,
                "c4: layer change at Repeats==2 resets Repeats and invokes Play");
            VitaScriptCuts.HudPlay(anim, "Empty", 1, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Empty", 1, 0.5f);
            Assert(anim.enabled && anim.PlayCalls == 12, "c4: layer 1 steady #1 & #2 run");
            VitaScriptCuts.HudPlay(anim, "Empty", 1, 0.5f);
            Assert(!anim.enabled && anim.PlayCalls == 12, "c4: layer 1 steady #3 sleeps and skips Play");

            // Layer change at SAME state & normalizedTime while SLEPT:
            updatesBefore = anim.UpdateCalls;
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.5f);
            Assert(anim.enabled && anim.UpdateCalls == updatesBefore + 1 &&
                   anim.PlayCalls == 13 && anim.LastPlayLayer == 2,
                "c5: layer change while slept wakes animator and invokes Play");

            // Sleep on layer 2, then change ONLY normalizedTime: wakes, runs Play, and re-sleeps in 3 steady frames:
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.5f);
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.5f);
            Assert(!anim.enabled && anim.PlayCalls == 15, "c6: slept on layer 2");
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.75f);
            Assert(anim.enabled && anim.PlayCalls == 16 && anim.LastPlayTime == 0.75f,
                "c6: normalizedTime change while slept wakes and invokes Play");
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.75f);
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.75f);
            Assert(anim.enabled && anim.PlayCalls == 18, "c6: steady #1 & #2 run");
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.75f);
            Assert(!anim.enabled && anim.PlayCalls == 18, "c6: steady #3 re-sleeps without extra frame lag");

            // Verify direct HudScrub on a separate BossUI animator does not interfere with BloodDust HudPlay state:
            GameObject bGo; BossUI boss;
            Animator bAnim = MakeAnim(out bGo, out boss);
            Assert(!VitaScriptCuts.HudScrub(boss, bAnim, 0.75f), "c7: BossUI HudScrub runs independently");
            VitaScriptCuts.HudPlay(anim, "Empty", 2, 0.75f);
            Assert(!anim.enabled && anim.PlayCalls == 18, "c7: BloodDust stays slept unaffected by BossUI HudScrub");
        }

        // (d) Game-disabled animator (!anim.enabled && !h.Slept) is NEVER re-enabled by HudScrub, HudShakeWake, or HudPlay.
        {
            GameObject go; BossUI boss;
            Animator anim = MakeAnim(out go, out boss);
            anim.enabled = false;
            for (int i = 0; i < 4; i++)
                Assert(!VitaScriptCuts.HudScrub(boss, anim, 1.0f), "d1: game-disabled HudScrub returns false");
            Assert(!anim.enabled && anim.UpdateCalls == 0, "d1: HudScrub never re-enables game-disabled animator");
            VitaScriptCuts.HudShakeWake(anim);
            Assert(!anim.enabled && anim.UpdateCalls == 0, "d2: HudShakeWake never re-enables game-disabled animator");

            var pGo = new GameObject("DisabledBloodDust");
            var pAnim = pGo.AddComponent<Animator>();
            pAnim.enabled = false;
            pAnim.speed = 0f;
            VitaScriptCuts.HudPlay(pAnim, "A", 0, 0.5f);
            VitaScriptCuts.HudPlay(pAnim, "A", 0, 0.5f);
            VitaScriptCuts.HudPlay(pAnim, "B", 0, 0.5f);
            VitaScriptCuts.HudPlay(pAnim, "B", 1, 0.5f);
            Assert(!pAnim.enabled && pAnim.UpdateCalls == 0 && pAnim.PlayCalls == 4,
                "d3: HudPlay never re-enables game-disabled animator across state/layer changes");

            // Tracked while enabled (Repeats == 2), then disabled by game -> HudShakeWake & HudPlay must not re-enable.
            GameObject go2; BossUI boss2;
            Animator anim2 = MakeAnim(out go2, out boss2);
            Assert(!VitaScriptCuts.HudScrub(boss2, anim2, 1.0f), "d4: init");
            Assert(!VitaScriptCuts.HudScrub(boss2, anim2, 1.0f), "d4: rep 1");
            Assert(!VitaScriptCuts.HudScrub(boss2, anim2, 1.0f), "d4: rep 2");
            anim2.enabled = false; // game disables it while !Slept
            VitaScriptCuts.HudShakeWake(anim2);
            Assert(!anim2.enabled && anim2.UpdateCalls == 0, "d4: HudShakeWake respects game-disabled animator");
            VitaScriptCuts.HudPlay(anim2, "X", 0, 1.0f);
            Assert(!anim2.enabled && anim2.UpdateCalls == 0 && anim2.PlayCalls == 1,
                "d4: HudPlay respects game-disabled animator");
        }

        // (e) s_HudSleep == false wakes previously slept entries (both HudScrub and HudPlay) and never skips,
        //     while still never re-enabling a game-disabled animator.
        {
            GameObject bGo; BossUI boss;
            Animator bAnim = MakeAnim(out bGo, out boss);
            bAnim.keepAnimatorStateOnDisable = false;
            for (int i = 0; i < 4; i++) VitaScriptCuts.HudScrub(boss, bAnim, 1.0f);
            Assert(!bAnim.enabled, "e1: BossUI slept before disabling s_HudSleep");

            var dGo = new GameObject("BloodDustOff");
            var dAnim = dGo.AddComponent<Animator>();
            dAnim.speed = 0f;
            dAnim.keepAnimatorStateOnDisable = false;
            for (int i = 0; i < 4; i++) VitaScriptCuts.HudPlay(dAnim, "Dust", 0, 0.5f);
            Assert(!dAnim.enabled && dAnim.PlayCalls == 3, "e2: BloodDust slept before disabling s_HudSleep");

            GameObject gdGo; BossUI gdBoss;
            Animator gdAnim = MakeAnim(out gdGo, out gdBoss);
            gdAnim.enabled = false;
            VitaScriptCuts.HudScrub(gdBoss, gdAnim, 1.0f);
            Assert(!gdAnim.enabled, "e3: game-disabled animator tracked while disabled");

            // Flip s_HudSleep off:
            SetHudSleep(false);

            Assert(!VitaScriptCuts.HudScrub(boss, bAnim, 1.0f), "e4: HudScrub wakes slept entry when s_HudSleep=false");
            Assert(bAnim.enabled && !bAnim.keepAnimatorStateOnDisable && bAnim.UpdateCalls == 1,
                "e4: BossUI animator restored and updated");
            for (int i = 0; i < 5; i++)
                Assert(!VitaScriptCuts.HudScrub(boss, bAnim, 1.0f) && bAnim.enabled, "e4: never re-sleeps when off");

            VitaScriptCuts.HudPlay(dAnim, "Dust", 0, 0.5f);
            Assert(dAnim.enabled && !dAnim.keepAnimatorStateOnDisable && dAnim.UpdateCalls == 1 && dAnim.PlayCalls == 4,
                "e5: HudPlay wakes slept entry and invokes Play when s_HudSleep=false");
            for (int i = 0; i < 5; i++)
                VitaScriptCuts.HudPlay(dAnim, "Dust", 0, 0.5f);
            Assert(dAnim.enabled && dAnim.PlayCalls == 9, "e5: HudPlay never skips when s_HudSleep=false");

            Assert(!VitaScriptCuts.HudScrub(gdBoss, gdAnim, 1.0f) && !gdAnim.enabled && gdAnim.UpdateCalls == 0,
                "e6: game-disabled animator stays disabled when s_HudSleep=false");
        }

        // (f) KeepBossUiAnimatorState: null-safe, sets keepAnimatorStateOnDisable = true (without touching
        //     writeDefaultValuesOnDisable), and preserves keepAnimatorStateOnDisable = true across HudScrub sleep,
        //     HudShakeWake, TickHudAnims inactive wake, and s_HudSleep flip-off.
        {
            SetHudSleep(true);
            VitaScriptCuts.KeepBossUiAnimatorState(null);

            GameObject kGo; BossUI kBoss;
            Animator kAnim = MakeAnim(out kGo, out kBoss);
            Assert(!kAnim.keepAnimatorStateOnDisable && !kAnim.writeDefaultValuesOnDisable, "f0: initial flags false");

            VitaScriptCuts.KeepBossUiAnimatorState(kAnim);
            Assert(kAnim.keepAnimatorStateOnDisable && !kAnim.writeDefaultValuesOnDisable && kAnim.enabled && kAnim.UpdateCalls == 0,
                "f1: KeepBossUiAnimatorState sets keepAnimatorStateOnDisable=true cleanly");

            // Sleep via HudScrub -> wake via HudShakeWake -> keepAnimatorStateOnDisable must stay true.
            for (int i = 0; i < 4; i++) VitaScriptCuts.HudScrub(kBoss, kAnim, 1.0f);
            Assert(!kAnim.enabled && kAnim.keepAnimatorStateOnDisable, "f2: slept with keepState=true");
            VitaScriptCuts.HudShakeWake(kAnim);
            Assert(kAnim.enabled && kAnim.keepAnimatorStateOnDisable && kAnim.UpdateCalls == 1,
                "f3: HudShakeWake restores keepAnimatorStateOnDisable=true");

            // Sleep again -> deactivate BossUI (GhostCore.Init SetActive(false)) -> TickHudAnims wakes while inactive.
            for (int i = 0; i < 4; i++) VitaScriptCuts.HudScrub(kBoss, kAnim, 0.0f);
            Assert(!kAnim.enabled && kAnim.keepAnimatorStateOnDisable, "f4: slept at alpha=0 with keepState=true");
            kGo.activeInHierarchy = false;
            InvokeTickHudAnims();
            Assert(kAnim.enabled && kAnim.keepAnimatorStateOnDisable && kAnim.UpdateCalls == 1,
                "f5: TickHudAnims wakes inactive BossUI preserving keepAnimatorStateOnDisable=true without Update(0f)");

            // Reactivate (Phase 2 SetActive(true)), re-sleep, then wake via s_HudSleep=false.
            kGo.activeInHierarchy = true;
            for (int i = 0; i < 4; i++) VitaScriptCuts.HudScrub(kBoss, kAnim, 1.0f);
            Assert(!kAnim.enabled && kAnim.keepAnimatorStateOnDisable, "f6: re-slept after reactivation");
            SetHudSleep(false);
            Assert(!VitaScriptCuts.HudScrub(kBoss, kAnim, 1.0f), "f7: HudScrub wakes on s_HudSleep=false");
            Assert(kAnim.enabled && kAnim.keepAnimatorStateOnDisable && !kAnim.writeDefaultValuesOnDisable,
                "f7: keepAnimatorStateOnDisable remains true and writeDefaultValuesOnDisable stays false");
        }

        // (g) SceneTransition (empty 0-GO holding scene) is skipped in OnSceneLoaded:
        //     must not clear s_IconPending while the old scene is still loaded, whereas a real scene does.
        {
            var iconGo = new GameObject("Icon");
            var iconOwner = iconGo.AddComponent<BossUI>();
            var iconImg = iconGo.AddComponent<Image>();
            iconImg.color = new Color { a = 0f };
            Assert(VitaScriptCuts.IconSkip(iconOwner, iconImg, null), "g1: hidden icon recorded in s_IconPending");
            SceneManager.EmitLoaded(new Scene { name = "SceneTransition" }, LoadSceneMode.Additive);
            iconImg.color = new Color { a = 1f };
            Assert(VitaScriptCuts.IconDue(iconOwner, iconImg, null),
                "g2: SceneTransition must not clear s_IconPending");

            iconImg.color = new Color { a = 0f };
            Assert(VitaScriptCuts.IconSkip(iconOwner, iconImg, null), "g3: hidden icon recorded again");
            SceneManager.EmitLoaded(new Scene { name = "NamelessChurch" }, LoadSceneMode.Single);
            iconImg.color = new Color { a = 1f };
            Assert(!VitaScriptCuts.IconDue(iconOwner, iconImg, null),
                "g4: real scene load clears s_IconPending");
        }

        Console.WriteLine("VITA_SCRIPT_CUTS_HUD_ON_OK");
        return 0;
    }

    static int RunHudSleepOffFromStartTests()
    {
        VitaScriptCuts.KeepBossUiAnimatorState(null);

        GameObject bGo; BossUI boss;
        Animator bAnim = MakeAnim(out bGo, out boss);
        VitaScriptCuts.KeepBossUiAnimatorState(bAnim);
        Assert(bAnim.keepAnimatorStateOnDisable && !bAnim.writeDefaultValuesOnDisable && bAnim.enabled,
            "off: KeepBossUiAnimatorState works even when RUBINITE_HUD_SLEEP=0");
        Assert(TrackedHudCount() == 0, "off: KeepBossUiAnimatorState does not track HUD entries");

        for (int i = 0; i < 6; i++)
            Assert(!VitaScriptCuts.HudScrub(boss, bAnim, 1.0f) && bAnim.enabled && bAnim.keepAnimatorStateOnDisable,
                "off: HudScrub never sleeps and preserves keepAnimatorStateOnDisable");

        var dGo = new GameObject("BloodDustPc");
        var dAnim = dGo.AddComponent<Animator>();
        dAnim.speed = 0f;
        for (int i = 0; i < 6; i++)
            VitaScriptCuts.HudPlay(dAnim, "Dust", 0, 0.5f);
        Assert(dAnim.enabled && dAnim.PlayCalls == 6, "off: HudPlay never skips");
        Assert(TrackedHudCount() == 0, "off: tracks zero HUD entries when s_HudSleep is off from start");

        Console.WriteLine("VITA_SCRIPT_CUTS_HUD_OFF_OK");
        return 0;
    }

    public static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "off")
            return RunHudSleepOffFromStartTests();
        return RunHudSleepOnTests();
    }
}
"""


class VitaScriptCutsHudTest(unittest.TestCase):
    def test_hud_sleep_wake_and_play_production(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            driver = Path(td) / "driver.cs"
            exe = Path(td) / "driver.exe"
            driver.write_text(DRIVER_CS, encoding="utf-8")
            r = subprocess.run(
                [
                    str(csc),
                    "/nologo",
                    "/langversion:5",
                    "/optimize+",
                    "/warnaserror+",
                    f"/out:{exe}",
                    str(COMPAT / "VitaEnv.cs"),
                    str(COMPAT / "VitaScriptCuts.cs"),
                    str(driver),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

            env_on = dict(os.environ)
            env_on["RUBINITE_HUD_SLEEP"] = "1"
            r_on = subprocess.run([str(exe), "on"], capture_output=True, text=True, env=env_on)
            self.assertEqual(r_on.returncode, 0, r_on.stdout + r_on.stderr)
            self.assertIn("VITA_SCRIPT_CUTS_HUD_ON_OK", r_on.stdout)

            env_off = dict(os.environ)
            env_off["RUBINITE_HUD_SLEEP"] = "0"
            r_off = subprocess.run([str(exe), "off"], capture_output=True, text=True, env=env_off)
            self.assertEqual(r_off.returncode, 0, r_off.stdout + r_off.stderr)
            self.assertIn("VITA_SCRIPT_CUTS_HUD_OFF_OK", r_off.stdout)


if __name__ == "__main__":
    unittest.main()
