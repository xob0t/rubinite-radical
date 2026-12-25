"""Vita boss/arena script cuts: a handler skips a write only when the target already holds the value.

The rule port#153 gave VitaHotScriptCuts, applied to VitaBossScriptCuts and VitaArenaScriptCuts. The game's scripts
write every frame; the Vita handlers skip redundant writes and must decide by the target's current value, not by what
they wrote last or by the inputs they last wrote from. Something else can change the target between two calls:
- an Animator (481 LightFlash objects' clips animate the light's m_Color.a; once the Animator stops writing, the
  game's next HubUpdate puts its own alpha back, a handler that compared with its last alpha didn't);
- for a world position, any ancestor that moves (the player's screen fire, GamePlayCore/Player/Debuffs/Combustion/
  ScreenFX, under the player's Rigidbody2D; the mask cameras CameraSizeSetFromMain aligns under WitchCore's and
  MasterCore's; ParallaxObjects under an animated parent; the witch cutscenes' PlayerTransforms);
- another script (ControlTipSpacingSet.Update sizes texts TextAutoSetRectSize also sizes).

The harness replays those frame orders with the old rule and the new one, and the source checks keep the new rule.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOSS = REPO / "recovered" / "compat" / "VitaBossScriptCuts.cs"
ARENA = REPO / "recovered" / "compat" / "VitaArenaScriptCuts.cs"
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

HARNESS = r"""
using System;

static class Harness
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    // A child transform whose world x is parent + local (enough for a translation-only parent).
    sealed class Tr
    {
        public float parent, local;
        public float World { get { return parent + local; } set { local = value - parent; } }
    }

    // Combustion screen fire / CameraSizeSetFromMain / PlayerTransform: copy a source's world x to a child of a
    // moving parent. Returns the largest gap between the target and the source over the frames.
    static float Follow(bool current, float[] source, float[] parent)
    {
        var t = new Tr();
        float last = 0f; bool has = false;
        float worst = 0f;
        for (int f = 0; f < source.Length; f++)
        {
            t.parent = parent[f];                 // physics / Animator moves the parent
            float want = source[f];               // LateUpdate: the main camera's (or player's) position
            if (current) { if (t.World != want) t.World = want; }
            else if (!has || want != last) { t.World = want; last = want; has = true; }
            worst = Math.Max(worst, Math.Abs(t.World - want));
        }
        return worst;
    }

    // LightFlash: the game's HubUpdate writes alpha; the light's Animator (write defaults) writes its own alpha after it
    // while it runs, then stops (the cutscene's art Animator turned off). Returns the alpha drawn on the last frame.
    static float Light(bool current, float lightAlpha, float animAlpha, int animFrames, int frames)
    {
        float a = 1f, last = 0f; bool has = false;
        for (int f = 0; f < frames; f++)
        {
            if (current) { if (a != lightAlpha) a = lightAlpha; }
            else if (!has || lightAlpha != last) { a = lightAlpha; last = lightAlpha; has = true; }
            if (f < animFrames) a = animAlpha;    // Animator update, after Update
        }
        return a;
    }

    // TextAutoSetRectSize: another script sets the text's bare size in Update; the game's LateUpdate puts the padded size
    // back. Returns the size drawn on the last frame.
    static float Text(bool current, int frames)
    {
        float size = 0f, applied = 0f; int stable = 0;
        const float bare = 100f, padded = 120f;
        for (int f = 0; f < frames; f++)
        {
            size = bare;                                    // ControlTipSpacingSet.Update
            bool skip = stable >= 2 && (!current || size == applied);
            if (!skip)
            {
                if (size != padded) size = padded;          // LateUpdate
                stable = applied == padded ? stable + 1 : 0;
                applied = padded;
            }
        }
        return size;
    }

    public static int Main()
    {
        // The player walks while burning; the camera is held at the arena's edge.
        float[] cam = { 0f, 0f, 0f, 0f, 0f, 0f };
        float[] player = { 0f, 0.5f, 1f, 1.5f, 2f, 2.5f };
        Assert(Follow(false, cam, player) > 2f, "old rule: the screen fire walks off with the player");
        Assert(Follow(true, cam, player) == 0f, "new rule: the screen fire stays on the camera");

        // The camera moves and the parent doesn't: both rules follow.
        float[] still = { 0f, 0f, 0f, 0f, 0f, 0f };
        Assert(Follow(false, player, still) == 0f && Follow(true, player, still) == 0f, "both follow a moving source");

        Assert(Light(false, 0.3f, 0.9f, 3, 6) == 0.9f, "old rule: the Animator's alpha stands once it stops");
        Assert(Light(true, 0.3f, 0.9f, 3, 6) == 0.3f, "new rule: the game's alpha comes back");

        Assert(Text(false, 6) == 100f, "old rule: the other script's size stands once the text is steady");
        Assert(Text(true, 6) == 120f, "new rule: the game's size comes back every frame");

        Console.WriteLine("VITA_CUT_CURRENT_VALUES_OK");
        return 0;
    }
}
"""


def handler_body(src, name):
    m = re.search(r"public static \w+ " + name + r"\(.*?\n        \}\n", src, re.S)
    if not m:
        raise AssertionError(name + " not found")
    return m.group(0)


def class_body(src, name):
    m = re.search(r"sealed class " + name + r"\s*\{.*?\n        \}\n", src, re.S)
    if not m:
        raise AssertionError(name + " not found")
    return m.group(0)


class VitaCutCurrentValuesTest(unittest.TestCase):
    def test_boss_cuts_compare_current_values(self):
        src = BOSS.read_text(encoding="utf-8")
        light = handler_body(src, "HandleLightFlashHubUpdate")
        self.assertIn("Color col = lightRenderer.color;", light)
        self.assertIn("if (col.a != a)", light)
        for stale in ("BaseR", "LastAlpha", "HasColor"):
            self.assertNotIn(stale, src)

        parallax = handler_body(src, "HandleParallaxLateUpdate")
        self.assertIn("Vec3Exact(c.SelfTr.position, want)", parallax)
        self.assertNotIn("LastPos", class_body(src, "ParallaxCache"))

        fx = handler_body(src, "SyncCombustionScreenFX")
        self.assertIn("Vec3Exact(tr.position, wantPos)", fx)
        self.assertIn("Vec3Exact(tr.localScale, wantScale)", fx)
        self.assertNotIn("LastPos", class_body(src, "CombustionCache"))

        text = handler_body(src, "HandleTextAutoSizeLateUpdate")
        self.assertIn("Vec2Exact(target.sizeDelta, c.LastApplied)", text)

    def test_arena_cuts_compare_current_values(self):
        src = ARENA.read_text(encoding="utf-8")
        for name, checks in (
            ("HandleGameOverLateUpdate", ("Vec3Exact(c.CamTr.position, mainPos)", "cam.fieldOfView != mainFov",
                                          "Vec3Exact(c.FollowPlayerTr.position, pPos)",
                                          "Vec3Exact(c.FollowCamTr.position, mainPos)")),
            ("HandleGameWinLateUpdate", ("Vec3Exact(c.CamTr.position, mainPos)", "cam.fieldOfView != mainFov")),
            ("HandleSliceScreenLateUpdate", ("Vec3Exact(fp.position, fpPos)", "Vec3Exact(c.PlayerCamTr.position, mainPos)",
                                             "Vec3Exact(c.EnemyCamTr.position, mainPos)")),
            ("HandleCameraSizeSetLateUpdate", ("camField.orthographicSize != mainOrtho", "c.CamTr.position != mainPos")),
            ("HandlePlayerTransformLateUpdate", ("Vec3Exact(selfTr.position, targetPos)",
                                                 "Vec3Exact(selfTr.localScale, newScale)")),
        ):
            body = handler_body(src, name)
            for check in checks:
                self.assertIn(check, body, name)
            for stale in ("c.Last", "c.Has"):
                self.assertNotIn(stale, body, name)
        for cls in ("GameOverCache", "GameWinCache", "SliceScreenCache", "CamSizeCache", "PlayerTransformCache"):
            self.assertNotIn("Last", class_body(src, cls), cls)

    def test_frame_order(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "t.cs"
            exe = Path(td) / "t.exe"
            cs.write_text(HARNESS, encoding="utf-8")
            r = subprocess.run([str(csc), "-nologo", f"-out:{exe}", str(cs)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("VITA_CUT_CURRENT_VALUES_OK", r2.stdout)

    def test_production_attack_trigger_cull_live_bounds_and_late_spawns(self):
        """Compiles and executes production VitaArenaColliderTrigger.cs (C# 5 /warnaserror+) to verify:
        (a) pooled enemy reactivated mid-frame after the frame's first scan is NOT skipped,
        (b) enemy or player moved into an attack later in the SAME frame is NOT skipped,
        (c) late-spawned Layer-14 interactable (NoisyItem/PoisonPustule) and dynamically spawned
            Layer-6 TriggerableItem are NOT skipped, while Layer-6 FootCollider ground fires still
            pre-cull cleanly when Ruby is far away and no Layer-6 TriggerableItem exists.
        """
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Events;
using RubCompat;

namespace UnityEngine
{
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
    }

    public struct Bounds
    {
        public Vector3 min;
        public Vector3 max;
        public Bounds(Vector3 min, Vector3 max) { this.min = min; this.max = max; }
    }

    public struct LayerMask
    {
        public int value;
    }

    public enum FindObjectsInactive { Exclude, Include }
    public enum FindObjectsSortMode { None }

    public class Object
    {
        public static readonly List<Object> All = new List<Object>();
        public static T[] FindObjectsByType<T>(FindObjectsInactive inc, FindObjectsSortMode sort) where T : Object
        {
            var res = new List<T>();
            for (int i = 0; i < All.Count; i++)
            {
                var item = All[i] as T;
                if (item != null) res.Add(item);
            }
            return res.ToArray();
        }
    }

    public class GameObject : Object
    {
        public int layer;
        public bool activeInHierarchy = true;
        public Transform transform;
        public readonly List<Component> Components = new List<Component>();
        public readonly List<GameObject> Children = new List<GameObject>();
        public GameObject(int layer)
        {
            this.layer = layer;
            transform = new Transform { gameObject = this };
            transform.transform = transform;
            Components.Add(transform);
        }
        public void AddChild(GameObject child)
        {
            child.transform.parent = this.transform;
            Children.Add(child);
        }
        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { gameObject = this, transform = this.transform };
            Components.Add(c);
            Object.All.Add(c);
            return c;
        }
    }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform;
        void CollectInChildren<T>(GameObject go, List<T> res) where T : class
        {
            if (go == null) return;
            for (int i = 0; i < go.Components.Count; i++)
            {
                var t = go.Components[i] as T;
                if (t != null) res.Add(t);
            }
            for (int i = 0; i < go.Children.Count; i++)
                CollectInChildren<T>(go.Children[i], res);
        }
        public T GetComponentInChildren<T>(bool includeInactive) where T : class
        {
            var res = new List<T>();
            CollectInChildren<T>(gameObject, res);
            return res.Count > 0 ? res[0] : null;
        }
        public T[] GetComponentsInChildren<T>(bool includeInactive) where T : class
        {
            var res = new List<T>();
            CollectInChildren<T>(gameObject, res);
            return res.ToArray();
        }
        public T GetComponentInParent<T>(bool includeInactive) where T : class
        {
            for (Transform cur = transform; cur != null; cur = cur.parent)
            {
                if (cur.gameObject == null) continue;
                for (int i = 0; i < cur.gameObject.Components.Count; i++)
                {
                    var t = cur.gameObject.Components[i] as T;
                    if (t != null) return t;
                }
            }
            return null;
        }
    }

    public class Transform : Component
    {
        public Transform parent;
        public Vector3 position;
    }

    public class Behaviour : Component
    {
        public bool enabled = true;
    }

    public class MonoBehaviour : Behaviour { }
    public class Rigidbody2D : Component { }
    public class Animator : Behaviour { }

    public class Collider2D : Behaviour
    {
        public Rigidbody2D attachedRigidbody;
        public Bounds bounds;
    }
}

namespace UnityEngine.Events
{
    public delegate void UnityAction<T0>(T0 arg0);
}

public enum TeamType { Player = 0, Enemy = 1, All = 2 }

public class ColliderTrigger : MonoBehaviour
{
    public LayerMask layerMask;
}

public class NestlingLava : MonoBehaviour { }

public class CombustionTrigger : MonoBehaviour
{
    public TeamType teamType;
}

public class PoisonTrigger : MonoBehaviour
{
    public TeamType teamType;
}

public class AttackTrigger : MonoBehaviour
{
    public float atk = 1f;
    public bool canInteract;
    public TeamType userTeam;
}

public class TriggerableItem : MonoBehaviour { }

public class EnemyCoreBase : MonoBehaviour
{
    public object combustion_Debuff;
    public object poison_Debuff;
}

public class NestlingCore : EnemyCoreBase { }

public class EnemyHurtTrigger : MonoBehaviour
{
    public EnemyCoreBase enemy;
}

public class PlayerHurtTrigger : MonoBehaviour { }

public class PlayerCore : MonoBehaviour
{
    public Collider2D bodyCollier;
    public Collider2D footCollider;
}

public class GamePlayCore
{
    public static GamePlayCore Instance;
    public PlayerCore player;
}

static class AttackTriggerCullDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static Bounds Box(float cx, float cy, float half)
    {
        return new Bounds(new Vector3(cx - half, cy - half, 0f), new Vector3(cx + half, cy + half, 0f));
    }

    public static int Main()
    {
        UnityEngine.Object.All.Clear();
        VitaArenaScriptCuts.ResetColliderTriggerState();

        // Setup Ruby at (0, 0) with body (layer 14) and foot (layer 6) colliders.
        var playerGo = new GameObject(14);
        var player = playerGo.AddComponent<PlayerCore>();
        var bodyCol = playerGo.AddComponent<Collider2D>();
        bodyCol.bounds = Box(0f, 0f, 0.5f);
        var footGo = new GameObject(6);
        var footCol = footGo.AddComponent<Collider2D>();
        footCol.bounds = Box(0f, 0f, 0.4f);
        player.bodyCollier = bodyCol;
        player.footCollider = footCol;
        GamePlayCore.Instance = new GamePlayCore { player = player };

        // Setup initial active enemy far away at (100, 100) on layer 14 (BodyCollider).
        var enemy1Go = new GameObject(14);
        var enemy1Core = enemy1Go.AddComponent<EnemyCoreBase>();
        var enemy1Hurt = enemy1Go.AddComponent<EnemyHurtTrigger>();
        enemy1Hurt.enemy = enemy1Core;
        var enemy1Col = enemy1Go.AddComponent<Collider2D>();
        enemy1Col.bounds = Box(100f, 100f, 0.5f);

        // Setup a Player-team AttackTrigger at (10, 0) hitting layer 14 (BodyCollider).
        var atkGo = new GameObject(0);
        var atkTrig = atkGo.AddComponent<ColliderTrigger>();
        atkTrig.layerMask = new LayerMask { value = (1 << 14) };
        var atkCol = atkGo.AddComponent<Collider2D>();
        atkCol.bounds = Box(10f, 0f, 1.0f);
        var atk = atkGo.AddComponent<AttackTrigger>();
        atk.userTeam = TeamType.Player;
        atk.atk = 10f;
        atk.canInteract = false;

        UnityAction<Collider2D> cb = delegate(Collider2D c) { };
        object cache = null;
        var res = new List<Collider2D>();
        VitaArenaScriptCuts.RegisterAttackTrigger(atk, atkTrig, null, cb, ref cache);

        // Baseline: enemy1 is at (100, 100), attack at (10, 0) -> safely skipped.
        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(atkTrig, cb, atkCol, res, ref cache),
            "baseline: distant enemy safely skipped");

        // (a) Pooled enemy reactivated mid-frame INSIDE the attack AFTER the frame's first scan
        //     (via EnemyHurtTrigger.OnEnable -> TrackEnemyHurtTrigger): MUST NOT skip!
        var pooledGo = new GameObject(14);
        pooledGo.activeInHierarchy = false;
        var pooledCore = pooledGo.AddComponent<EnemyCoreBase>();
        var pooledHurt = pooledGo.AddComponent<EnemyHurtTrigger>();
        pooledHurt.enemy = pooledCore;
        var pooledCol = pooledGo.AddComponent<Collider2D>();
        pooledCol.bounds = Box(10f, 0f, 0.5f);
        // Simulate pool reactivation: activate + OnEnable hook
        pooledGo.activeInHierarchy = true;
        VitaArenaScriptCuts.TrackEnemyHurtTrigger(pooledHurt);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(atkTrig, cb, atkCol, res, ref cache),
            "(a) pooled enemy reactivated mid-frame inside attack MUST NOT be skipped");

        // Deactivate pooled enemy again -> skipped again.
        pooledGo.activeInHierarchy = false;
        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(atkTrig, cb, atkCol, res, ref cache),
            "deactivated pooled enemy skipped again");

        // (b1) Enemy moved into the attack LATER in the SAME frame after earlier scan -> MUST NOT skip!
        enemy1Col.bounds = Box(10.2f, 0f, 0.5f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(atkTrig, cb, atkCol, res, ref cache),
            "(b1) enemy moved into attack later in same frame MUST NOT be skipped");
        enemy1Col.bounds = Box(100f, 100f, 0.5f);

        // (b2) Enemy-team ground fire (layer 6 FootCollider, canInteract=true) at (20, 0):
        //      Ruby at (0, 0) -> skipped; Ruby moves to (20, 0) in the SAME frame -> MUST NOT skip!
        var fireGo = new GameObject(0);
        var fireTrig = fireGo.AddComponent<ColliderTrigger>();
        fireTrig.layerMask = new LayerMask { value = (1 << 6) };
        var fireCol = fireGo.AddComponent<Collider2D>();
        fireCol.bounds = Box(20f, 0f, 1.0f);
        var fireAtk = fireGo.AddComponent<AttackTrigger>();
        fireAtk.userTeam = TeamType.Enemy;
        fireAtk.atk = 5f;
        fireAtk.canInteract = true;
        object fireCache = null;
        VitaArenaScriptCuts.RegisterAttackTrigger(fireAtk, fireTrig, null, cb, ref fireCache);

        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(fireTrig, cb, fireCol, res, ref fireCache),
            "Layer-6 ground fire with distant Ruby and no Layer-6 TriggerableItem is pre-culled");
        footCol.bounds = Box(20f, 0f, 0.4f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(fireTrig, cb, fireCol, res, ref fireCache),
            "(b2) player moved into enemy fire later in same frame MUST NOT be skipped");
        footCol.bounds = Box(0f, 0f, 0.4f);
        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(fireTrig, cb, fireCol, res, ref fireCache),
            "Layer-6 ground fire skipped again after player leaves");

        // (c1) Layer-14 interactable (NoisyItem / PoisonPustule) spawned AFTER initial scene scan:
        //      even BEFORE any TrackTriggerableItem call, ConservativeTriggerableLayerMask includes
        //      Layer 14 so any canInteract AttackTrigger targeting Layer 14 MUST NOT be skipped!
        var slashGo = new GameObject(0);
        var slashTrig = slashGo.AddComponent<ColliderTrigger>();
        slashTrig.layerMask = new LayerMask { value = (1 << 14) };
        var slashCol = slashGo.AddComponent<Collider2D>();
        slashCol.bounds = Box(30f, 0f, 1.0f);
        var slashAtk = slashGo.AddComponent<AttackTrigger>();
        slashAtk.userTeam = TeamType.Player;
        slashAtk.atk = 10f;
        slashAtk.canInteract = true;
        object slashCache = null;
        VitaArenaScriptCuts.RegisterAttackTrigger(slashAtk, slashTrig, null, cb, ref slashCache);
        // Spawn a late Layer-14 TriggerableItem without even calling TrackTriggerableItem.
        var noisyGo = new GameObject(14);
        noisyGo.AddComponent<TriggerableItem>();
        noisyGo.AddComponent<Collider2D>().bounds = Box(30f, 0f, 0.5f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(slashTrig, cb, slashCol, res, ref slashCache),
            "(c1) canInteract AttackTrigger targeting Layer 14 MUST NOT skip late-spawned TriggerableItem");

        // (c2) Dynamic Layer-6 TriggerableItem spawned mid-scene via TriggerableItem.Awake -> TrackTriggerableItem:
        //      immediately opts Layer-6 canInteract ground fire out of pre-culling!
        var lateL6Go = new GameObject(6);
        var lateL6 = lateL6Go.AddComponent<TriggerableItem>();
        lateL6Go.AddComponent<Collider2D>().bounds = Box(20f, 0f, 0.5f);
        VitaArenaScriptCuts.TrackTriggerableItem(lateL6);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(fireTrig, cb, fireCol, res, ref fireCache),
            "(c2) dynamic Layer-6 TriggerableItem via TrackTriggerableItem immediately disables Layer-6 fire pre-cull");

        // (d) PoisonTrigger spatial AABB pre-cull (Enemy team -> player body/foot; Player team -> poisonable enemies):
        //     live bounds update each frame so moving/growing poison clouds never miss!
        var pWaterGo = new GameObject(0);
        var pWaterTrig = pWaterGo.AddComponent<ColliderTrigger>();
        pWaterTrig.layerMask = new LayerMask { value = (1 << 6) | (1 << 14) };
        var pWaterCol = pWaterGo.AddComponent<Collider2D>();
        pWaterCol.bounds = Box(40f, 0f, 1.0f);
        var pWater = pWaterGo.AddComponent<PoisonTrigger>();
        pWater.teamType = TeamType.Enemy;
        object pWaterCache = null;
        VitaArenaScriptCuts.RegisterPoisonTrigger(pWater, pWaterTrig, null, cb, ref pWaterCache);

        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(pWaterTrig, cb, pWaterCol, res, ref pWaterCache),
            "(d1) Enemy PoisonTrigger skipped when Ruby is far away");
        // Move Ruby into poison cloud -> MUST NOT skip!
        footCol.bounds = Box(40.2f, 0f, 0.4f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(pWaterTrig, cb, pWaterCol, res, ref pWaterCache),
            "(d2) Enemy PoisonTrigger fires when Ruby enters");
        footCol.bounds = Box(0f, 0f, 0.4f);
        // Move/expand poison cloud onto Ruby -> MUST NOT skip!
        pWaterCol.bounds = Box(0f, 0f, 1.0f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(pWaterTrig, cb, pWaterCol, res, ref pWaterCache),
            "(d3) Enemy PoisonTrigger uses live collider bounds when moved/resized");

        // Player-team PoisonTrigger checks poison_Debuff-bearing enemies.
        enemy1Core.poison_Debuff = new object();
        VitaArenaScriptCuts.ResetColliderTriggerState();
        var pSmokeGo = new GameObject(0);
        var pSmokeTrig = pSmokeGo.AddComponent<ColliderTrigger>();
        pSmokeTrig.layerMask = new LayerMask { value = (1 << 14) };
        var pSmokeCol = pSmokeGo.AddComponent<Collider2D>();
        pSmokeCol.bounds = Box(50f, 0f, 1.0f);
        var pSmoke = pSmokeGo.AddComponent<PoisonTrigger>();
        pSmoke.teamType = TeamType.Player;
        object pSmokeCache = null;
        VitaArenaScriptCuts.RegisterPoisonTrigger(pSmoke, pSmokeTrig, null, cb, ref pSmokeCache);

        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(pSmokeTrig, cb, pSmokeCol, res, ref pSmokeCache),
            "(d4) Player PoisonTrigger skipped when poisonable enemy is far away");
        // (d4b) Attaching a second Layer-14 collider to an ALREADY-TRACKED poisonable enemy inside the poison
        //       bounds and calling TrackEnemyHurtTrigger MUST refresh cached colliders and NOT skip!
        var secondCol = enemy1Go.AddComponent<Collider2D>();
        secondCol.bounds = Box(50.2f, 0f, 0.5f);
        VitaArenaScriptCuts.TrackEnemyHurtTrigger(enemy1Hurt);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(pSmokeTrig, cb, pSmokeCol, res, ref pSmokeCache),
            "(d4b) newly attached collider on already-tracked poisonable enemy MUST NOT be skipped");
        secondCol.bounds = Box(100f, 100f, 0.5f);
        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(pSmokeTrig, cb, pSmokeCol, res, ref pSmokeCache),
            "(d4c) skipped again once second collider moves away");
        enemy1Col.bounds = Box(50.3f, 0f, 0.5f);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(pSmokeTrig, cb, pSmokeCol, res, ref pSmokeCache),
            "(d5) Player PoisonTrigger fires when poisonable enemy enters");

        // (e) P1 regression: CombustionTrigger MUST use dynamicBounds so animated/scaled colliders
        //     whose transform.position does NOT change still detect player overlap immediately!
        var combGo = new GameObject(0);
        var combTrig = combGo.AddComponent<ColliderTrigger>();
        combTrig.layerMask = new LayerMask { value = (1 << 14) };
        var combCol = combGo.AddComponent<Collider2D>();
        combCol.bounds = Box(80f, 0f, 0.5f);
        var comb = combGo.AddComponent<CombustionTrigger>();
        comb.teamType = TeamType.Enemy;
        object combCache = null;
        VitaArenaScriptCuts.RegisterCombustionTrigger(comb, combTrig, null, cb, ref combCache);
        Assert(VitaArenaScriptCuts.ShouldSkipColliderTrigger(combTrig, cb, combCol, res, ref combCache),
            "(e1) distant CombustionTrigger safely skipped");
        // Expand collider bounds onto Ruby WITHOUT changing combGo.transform.position (simulates Animator scale/size).
        combCol.bounds = new Bounds(new Vector3(-1f, -1f, 0f), new Vector3(81f, 1f, 0f));
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(combTrig, cb, combCol, res, ref combCache),
            "(e2) animated/scaled CombustionTrigger MUST NOT use stale cached AABB");

        // (f) P1 regression: OverlapsLivePlayer MUST collect ALL Collider2Ds under ALL PlayerHurtTrigger children,
        //     not just the first PlayerHurtTrigger!
        VitaArenaScriptCuts.ResetColliderTriggerState();
        var hurt1Go = new GameObject(14);
        hurt1Go.AddComponent<PlayerHurtTrigger>();
        var hurt1Col = hurt1Go.AddComponent<Collider2D>();
        hurt1Col.bounds = Box(0f, 0f, 0.5f);
        playerGo.AddChild(hurt1Go);
        var hurt2Go = new GameObject(14);
        hurt2Go.AddComponent<PlayerHurtTrigger>();
        var hurt2ChildGo = new GameObject(14);
        var hurt2Col = hurt2ChildGo.AddComponent<Collider2D>();
        hurt2Col.bounds = Box(65f, 0f, 0.5f);
        hurt2Go.AddChild(hurt2ChildGo);
        playerGo.AddChild(hurt2Go);

        var eAtkGo = new GameObject(0);
        var eAtkTrig = eAtkGo.AddComponent<ColliderTrigger>();
        eAtkTrig.layerMask = new LayerMask { value = (1 << 14) };
        var eAtkCol = eAtkGo.AddComponent<Collider2D>();
        eAtkCol.bounds = Box(65f, 0f, 0.5f);
        var eAtk = eAtkGo.AddComponent<AttackTrigger>();
        eAtk.userTeam = TeamType.Enemy;
        eAtk.atk = 5f;
        object eAtkCache = null;
        VitaArenaScriptCuts.RegisterAttackTrigger(eAtk, eAtkTrig, null, cb, ref eAtkCache);
        Assert(!VitaArenaScriptCuts.ShouldSkipColliderTrigger(eAtkTrig, cb, eAtkCol, res, ref eAtkCache),
            "(f) enemy AttackTrigger overlapping second PlayerHurtTrigger child collider MUST NOT be skipped");

        Console.WriteLine("ATTACK_TRIGGER_CULL_PROD_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "driver.cs"
            exe = Path(td) / "driver.exe"
            cs.write_text(driver, encoding="utf-8")
            prod_cs = REPO / "recovered" / "compat" / "VitaArenaColliderTrigger.cs"
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{exe}", str(prod_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("ATTACK_TRIGGER_CULL_PROD_OK", r2.stdout)

    def test_production_world_canvas_sleep_and_image_color_setter(self):
        """Compiles and executes production VitaBossCanvasRules.cs (C# 5 /warnaserror+) to verify:
        (a) FocusItem WorldSpace Canvas sleeps iff alpha <= 0, focusFillAmount <= 0, and finish is inactive,
        (b) WorldSpace BossUI Canvas stays enabled for animator-less visible world HP bars (Ghost_Puppet corpses)
            while sleeping when alwaysHide or animator-faded to alpha <= 0 (and wakes immediately when hideSpeed > 0),
        (c) ImageColorSetter writes only when current RGBA differs from target RGBA.
        """
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        driver = r"""
using System;
using RubCompat;

static class WorldCanvasRulesDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        // (a) FocusItem WorldSpace Canvas sleep rules.
        Assert(!VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(0f, 0f, 0, false),
            "idle FocusItem (alpha=0, fill=0, ringState=Idle, finish=false) sleeps");
        Assert(!VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(1f, 0f, 0, false),
            "idle FocusItem with alpha=1 (Ghost_Puppet corpse, FocusBar_Idle disables Bar_States) sleeps");
        Assert(!VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(0f, 0.2f, 1, false),
            "fully faded-out FocusItem (alpha=0, finish=false) sleeps");
        Assert(VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(0.01f, 0f, 1, false),
            "active Increase FocusItem (alpha>0, ringState=Increase) stays enabled immediately");
        Assert(VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(0.5f, 0.2f, 0, false),
            "filling FocusItem (alpha>0, fill>0) stays enabled");
        Assert(VitaBossScriptCuts.ShouldFocusItemCanvasBeEnabled(0f, 0f, 0, true),
            "Finish-active FocusItem stays enabled even at alpha=0 and ringState=Idle");

        // (b) WorldSpace BossUI Canvas sleep rules.
        Assert(VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(false, true, true, 0f, 0f),
            "non-WorldSpace HUD BossUI is never disabled by world-space sleep");
        Assert(VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, false, false, 0f, 0f),
            "animator-less WorldSpace BossUI (e.g. Ghost_Puppet corpse HP bar with alpha=0) MUST stay enabled");
        Assert(!VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, true, false, 0f, 0f),
            "alwaysHide WorldSpace BossUI sleeps");
        Assert(!VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, false, true, 0f, 0f),
            "animator-faded WorldSpace BossUI at alpha=0, hideSpeed=0 sleeps");
        Assert(!VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, false, true, 0f, -1f),
            "animator-faded WorldSpace BossUI at alpha=0, hideSpeed<0 sleeps");
        Assert(VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, false, true, 0f, 1f),
            "animator WorldSpace BossUI waking up (hideSpeed>0) enables immediately");
        Assert(VitaBossScriptCuts.ShouldWorldBossUiCanvasBeEnabled(true, false, true, 0.5f, -1f),
            "animator WorldSpace BossUI still fading out (alpha>0) stays enabled");

        // (c) ImageColorSetter current-value compare.
        Assert(!VitaBossScriptCuts.ShouldWriteImageColor(1f, 0.5f, 0.25f, 0.8f, 1f, 0.5f, 0.25f, 0.8f),
            "identical RGBA skips write");
        Assert(VitaBossScriptCuts.ShouldWriteImageColor(1f, 0.5f, 0.25f, 0.8f, 1f, 0.5f, 0.25f, 0.0f),
            "alpha change writes");
        Assert(VitaBossScriptCuts.ShouldWriteImageColor(1f, 0.5f, 0.25f, 0.8f, 0.9f, 0.5f, 0.25f, 0.8f),
            "RGB change writes");

        Console.WriteLine("WORLD_CANVAS_RULES_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "driver.cs"
            exe = Path(td) / "driver.exe"
            cs.write_text(driver, encoding="utf-8")
            prod_cs = REPO / "recovered" / "compat" / "VitaBossCanvasRules.cs"
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+", f"/out:{exe}", str(prod_cs), str(cs)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("WORLD_CANVAS_RULES_OK", r2.stdout)

    def test_bezier_sync_detects_same_frame_point_movement(self):
        """Regression: querying an unlocked or locked/dirty BezierCurve, moving a point in the SAME frame,
        or calling TryBezierGetPointAt twice while dirty MUST never return stale cached points."""
        src = ARENA.read_text(encoding="utf-8")
        sync_body = handler_body(src, "SyncCurvePointsIfClean")
        self.assertNotIn("SyncFrame", sync_body, "SyncCurvePointsIfClean must not skip same-frame movement checks")
        self.assertNotIn("SyncFrame", class_body(src, "BezierCurveCache"))
        self.assertNotIn("LastDirty", class_body(src, "BezierCurveCache"))
        get_pt_body = handler_body(src, "TryBezierGetPointAt")
        self.assertIn("c.Frame = dirty ? -1 : frame;", get_pt_body)
        self.assertNotIn("(dirty && !c.LastDirty)", get_pt_body)

        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        # Extract and execute the exact SyncCurvePointsIfClean + TryBezierGetPointAt + HandleBasicEnemyFlip contracts.
        m_sync = re.search(r"(public static void SyncCurvePointsIfClean\(.*?\n        \})", src, re.S)
        m_get = re.search(r"(public static bool TryBezierGetPointAt\(.*?\n        \})", src, re.S)
        m_flip = re.search(r"(public static void HandleBasicEnemyFlip\(.*?\n        \})", src, re.S)
        self.assertIsNotNone(m_sync)
        self.assertIsNotNone(m_get)
        self.assertIsNotNone(m_flip)
        driver = r"""
using System;
using UnityEngine;

namespace UnityEngine
{
    public struct Vector2 { public float x, y; }
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static Vector3 zero { get { return new Vector3(0f, 0f, 0f); } }
        public static bool operator ==(Vector3 a, Vector3 b) { return a.x == b.x && a.y == b.y && a.z == b.z; }
        public static bool operator !=(Vector3 a, Vector3 b) { return !(a == b); }
        public override bool Equals(object o) { return o is Vector3 && this == (Vector3)o; }
        public override int GetHashCode() { return 0; }
    }
    public struct Matrix4x4
    {
        public float m00, m01, m02, m03, m10, m11, m12, m13, m20, m21, m22, m23, m30, m31, m32, m33;
        public static Matrix4x4 identity { get { return new Matrix4x4 { m00 = 1f, m11 = 1f, m22 = 1f, m33 = 1f }; } }
    }
    public static class Mathf { public static float Abs(float v) { return v < 0f ? -v : v; } }
    public class Transform
    {
        public Vector3 position;
        public Vector3 localScale = new Vector3(1f, 1f, 1f);
        public Matrix4x4 localToWorldMatrix = Matrix4x4.identity;
    }
    public class Component { public Transform transform = new Transform(); }
    public class Behaviour : Component { public bool enabled = true; }
    public class MonoBehaviour : Behaviour { }
    public class Animator : Behaviour { }
}

public class BezierPoint : MonoBehaviour
{
    public Vector3 position { get { return transform.position; } }
    public Vector3 handle1;
    public Vector3 handle2;
    public Vector3 globalHandle1 { get { return new Vector3(position.x + handle1.x, position.y + handle1.y, position.z + handle1.z); } }
    public Vector3 globalHandle2 { get { return new Vector3(position.x + handle2.x, position.y + handle2.y, position.z + handle2.z); } }
}

public class BezierCurve : MonoBehaviour
{
    public bool dirty;
    public void SetDirty() { dirty = true; }
    public static Vector3 GetLinearPoint(Vector3 p1, Vector3 p2, float t)
    {
        return new Vector3(p1.x + (p2.x - p1.x) * t, p1.y + (p2.y - p1.y) * t, p1.z + (p2.z - p1.z) * t);
    }
    public static Vector3 GetQuadraticCurvePoint(Vector3 p1, Vector3 c, Vector3 p2, float t) { return p1; }
    public static Vector3 GetCubicCurvePoint(Vector3 p1, Vector3 c1, Vector3 c2, Vector3 p2, float t) { return p1; }
}

public class FocusItem : MonoBehaviour { }
public class BasicEnemyCore : MonoBehaviour
{
    public bool enableFlip = true;
    public Vector2 currentDirection;
    public Animator animator;
    public FocusItem focusItem;
}

static class FrameClock { public static int Count = 42; }

static class BezierAndFlipHarness
{
    static bool s_ColliderTrigger = false;
    static void TrackEnemy(BasicEnemyCore self) { }

    sealed class BezierCurveCache
    {
        public Transform CurveTr;
        public int Frame = -1;
        public bool PointsTracked;
        public BezierPoint[] TrackedPoints;
        public Transform[] PointTrs;
        public Vector3[] LastPointPos;
        public Matrix4x4 Matrix;
        public int Count;
        public Vector3[] Pos;
        public Vector3[] GlobalH1;
        public Vector3[] GlobalH2;
        public bool[] HasH1;
        public bool[] HasH2;
    }

    sealed class EnemyFlipCache
    {
        public Transform SelfTr;
        public Animator Anim;
        public Transform AnimTr;
        public FocusItem Focus;
        public Transform FocusTr;
        public bool Tracked;
    }

    static bool Vec3Exact(Vector3 a, Vector3 b) { return a.x == b.x && a.y == b.y && a.z == b.z; }
    static bool Mat4Exact(ref Matrix4x4 a, ref Matrix4x4 b) { return a.m00 == b.m00 && a.m03 == b.m03 && a.m11 == b.m11 && a.m13 == b.m13; }

    """ + m_sync.group(1) + "\n" + m_get.group(1) + "\n" + m_flip.group(1) + r"""

    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    public static int Main()
    {
        var curve = new BezierCurve { dirty = false };
        var p0 = new BezierPoint(); p0.transform.position = new Vector3(0f, 0f, 0f);
        var p1 = new BezierPoint(); p1.transform.position = new Vector3(1f, 0f, 0f);
        var pts = new[] { p0, p1 };
        var segs = new[] { 1f };
        object cache = null;

        // 1. Clean unlocked curve: same-frame point move marks dirty immediately.
        FrameClock.Count = 42;
        SyncCurvePointsIfClean(curve, pts, false, ref cache);
        Assert(!curve.dirty, "initial clean query keeps curve clean");
        p1.transform.position = new Vector3(2f, 0f, 0f);
        SyncCurvePointsIfClean(curve, pts, false, ref cache);
        Assert(curve.dirty, "moving point 2 in the SAME frame MUST mark curve dirty immediately");

        // 2. Locked curve (lockLength == true): moving a point MUST still invalidate cache and reflect new position!
        curve.dirty = false;
        Vector3 res;
        Assert(TryBezierGetPointAt(curve, 0.5f, pts, segs, 1f, false, true, ref cache, out res), "locked query 1");
        Assert(Math.Abs(res.x - 1f) < 1e-5f, "locked query 1 midpoint x==1");
        p1.transform.position = new Vector3(6f, 0f, 0f);
        Assert(TryBezierGetPointAt(curve, 0.5f, pts, segs, 1f, false, true, ref cache, out res), "locked query 2");
        Assert(Math.Abs(res.x - 3f) < 1e-5f, "locked query 2 after same-frame move MUST return updated midpoint x==3, got " + res.x);

        // 3. Two consecutive queries in the SAME frame while dirty == true (e.g. handle/point updated while already dirty):
        //    MUST refresh on EVERY dirty query (never skipped by stale LastDirty!).
        curve.dirty = true;
        p1.transform.position = new Vector3(10f, 0f, 0f);
        Assert(TryBezierGetPointAt(curve, 0.5f, pts, segs, 1f, false, true, ref cache, out res), "dirty query 1");
        Assert(Math.Abs(res.x - 5f) < 1e-5f, "dirty query 1 x==5");
        p1.transform.position = new Vector3(20f, 0f, 0f);
        Assert(TryBezierGetPointAt(curve, 0.5f, pts, segs, 1f, false, true, ref cache, out res), "dirty query 2");
        Assert(Math.Abs(res.x - 10f) < 1e-5f, "dirty query 2 in same frame MUST refresh to x==10, got " + res.x);

        // 4. HandleBasicEnemyFlip: derives animTr.localScale from root selfTr.localScale (not animTr.localScale)
        //    and compares focus scale directly against live FocusTr.localScale!
        var enemy = new BasicEnemyCore
        {
            enableFlip = true,
            currentDirection = new Vector2 { x = -1f, y = 0f },
            animator = new Animator(),
            focusItem = new FocusItem(),
        };
        enemy.transform.localScale = new Vector3(1.5f, 2.0f, 1.0f);
        enemy.animator.transform.localScale = new Vector3(0.5f, 0.5f, 0.5f);
        object flipCache = null;
        HandleBasicEnemyFlip(enemy, ref flipCache);
        Assert(Vec3Exact(enemy.animator.transform.localScale, new Vector3(-1.5f, 2.0f, 1.0f)),
            "HandleBasicEnemyFlip MUST derive animTr.localScale from root selfTr.localScale");
        Assert(Vec3Exact(enemy.focusItem.transform.localScale, new Vector3(-1f, 1f, 1f)),
            "HandleBasicEnemyFlip sets focus scale (-1,1,1)");
        // External script/animator mutates focusItem.localScale while facing sign stays -1 -> next Flip restores it!
        enemy.focusItem.transform.localScale = new Vector3(1f, 2f, 1f);
        HandleBasicEnemyFlip(enemy, ref flipCache);
        Assert(Vec3Exact(enemy.focusItem.transform.localScale, new Vector3(-1f, 1f, 1f)),
            "HandleBasicEnemyFlip MUST compare against live FocusTr.localScale and restore (-1,1,1)");

        Console.WriteLine("BEZIER_SAME_FRAME_SYNC_OK");
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as td:
            cs = Path(td) / "bz.cs"
            exe = Path(td) / "bz.exe"
            cs.write_text(driver, encoding="utf-8")
            r = subprocess.run([str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{exe}", str(cs)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("BEZIER_SAME_FRAME_SYNC_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
