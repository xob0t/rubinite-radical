// PS Vita arena hot-script IL optimization helpers for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Behaviour is strictly identical to unpatched game scripts (same gameplay, hitboxes, ordering, traces, and frames).
// Targeted from real-console per-class profiling (`RADICAL_PROFILE=1`) on NestlingLevel and BeastLevel.
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_ARENA_SCRIPTS          = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_ARENA_COLLIDER_TRIGGER = 1|0  ColliderTrigger.Update exact AABB spatial pre-cull for NestlingLava/CombustionTrigger (default: master)
//   RUBINITE_ARENA_AROUND_POINT     = 1|0  AroundPoint.Update + BezierCurve.GetPointAt per-frame snapshot + AroundGroup.LateUpdate cache (default: master)
//   RUBINITE_ARENA_ANIM_CTRL        = 1|0  AnimatorController<T>.Process loop hoist + BasicEnemyCore.Flip + ShellCore.CheckFilp (default: master)
//   RUBINITE_ARENA_CAMERA_SYNC      = 1|0  Shared Camera.main + write-on-change in GameOverEffect/GameWinEffect/SliceScreenCore/CameraSizeSetFromMain/CameraConfinerPostClamp (default: master)
//   RUBINITE_ARENA_PLAYER_HUD       = 1|0  PlayerTransform/BossUI/Arrow/AimingAction write-on-change and hoisting (default: master)
//   RUBINITE_ARENA_INTERACT         = 1|0  InteractAction.Update cached layer mask, no-InteractItem skip, RaycastNonAlloc (default: master)
//   RUBINITE_ARENA_LIQUID_FX        = 1|0  _2dxFX_Liquid.Update PropertyToID + write-on-change (default: master)
//   RUBINITE_ARENA_CANVAS_IDLE      = 1|0  CanvasIdleDisabler.LateUpdate per-instance active Graphic cache (default: master)
//   RUBINITE_ARENA_CINEMACHINE      = 1|0  Cinemachine cached Application.isPlaying + PushStateToUnityCamera constant lens write-on-change (default: master)
//   RUBINITE_ARENA_SLEEP_TICK       = 1|0  VitaScriptCuts TickSleepAnims/TickHudAnims/Tick cached GameObject & no-anim fast path (default: master)
//   RUBINITE_ARENA_PROP_ID          = 1|0  Cache Shader.PropertyToID for AmplifyColorBase/UIMaterialModifier/hot Material string setters (default: master)

using System;
using System.Collections.Generic;
using Cinemachine;
using PugTool.Unity.Singleton;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RubCompat
{
    public static partial class VitaArenaScriptCuts
    {
        // Public static flags checked directly in Cecil-injected IL BEFORE evaluating helper arguments,
        // keeping PC default builds (all false) completely untouched with zero overhead.
        public static bool s_ColliderTrigger;
        public static bool s_AroundPoint;
        public static bool s_AnimCtrl;
        public static bool s_CameraSync;
        public static bool s_PlayerHud;
        public static bool s_Interact;
        public static bool s_LiquidFx;
        public static bool s_CanvasIdle;
        public static bool s_Cinemachine;
        public static bool s_SleepTick;

        static bool s_Installed;
        static bool s_IsVita;
        static bool s_AppPlaying;

        // Shared per-frame Time cache (sampled at most once per FrameClock.Count).
        static int s_TimeFrame = -1;
        static float s_TimeNow;
        static float s_DeltaTime;
        static float s_UnscaledDeltaTime;

        // Shared per-frame GamePlayCore.Instance cache.
        static int s_GpFrame = -1;
        static GamePlayCore s_Gp;

        // Static Animator / Shader property IDs (initialized lazily once).
        static bool s_ShellHashesInit;
        static int s_HashDX;
        static int s_HashDY;

        static bool s_LiquidPropsInit;
        static int s_PropAlpha;
        static int s_PropDistortion;
        static int s_PropSpeed;
        static int s_PropEValue;
        static int s_PropLight;

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = VitaEnv.IsVita();
            s_AppPlaying = Application.isPlaying;

            bool master = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_SCRIPTS", "RADICAL_GAME_ARENA_SCRIPTS"), s_IsVita);
            s_ColliderTrigger = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_COLLIDER_TRIGGER", "RADICAL_GAME_ARENA_COLLIDER_TRIGGER"), master);
            s_AroundPoint = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_AROUND_POINT", "RADICAL_GAME_ARENA_AROUND_POINT"), master);
            s_AnimCtrl = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_ANIM_CTRL", "RADICAL_GAME_ARENA_ANIM_CTRL"), master);
            s_CameraSync = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_CAMERA_SYNC", "RADICAL_GAME_ARENA_CAMERA_SYNC"), master);
            s_PlayerHud = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_PLAYER_HUD", "RADICAL_GAME_ARENA_PLAYER_HUD"), master);
            s_Interact = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_INTERACT", "RADICAL_GAME_ARENA_INTERACT"), master);
            s_LiquidFx = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_LIQUID_FX", "RADICAL_GAME_ARENA_LIQUID_FX"), master);
            s_CanvasIdle = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_CANVAS_IDLE", "RADICAL_GAME_ARENA_CANVAS_IDLE"), master);
            s_Cinemachine = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_CINEMACHINE", "RADICAL_GAME_ARENA_CINEMACHINE"), master);
            s_SleepTick = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_SLEEP_TICK", "RADICAL_GAME_ARENA_SLEEP_TICK"), master);
            s_PropIdCache = VitaEnv.ParseBool(VitaEnv.Get("RUBINITE_ARENA_PROP_ID", "RADICAL_GAME_ARENA_PROP_ID"), master);

            bool any = s_ColliderTrigger || s_AroundPoint || s_AnimCtrl || s_CameraSync ||
                       s_PlayerHud || s_Interact || s_LiquidFx || s_CanvasIdle ||
                       s_Cinemachine || s_SleepTick || s_PropIdCache;
            if (!any) return;

            SceneManager.sceneLoaded += OnSceneLoaded;

            Debug.Log(
                "RUB_ARENA_SCRIPTS target=" + (s_IsVita ? "vita" : "pc") +
                " coltrig=" + (s_ColliderTrigger ? "1" : "0") +
                " around=" + (s_AroundPoint ? "1" : "0") +
                " anim=" + (s_AnimCtrl ? "1" : "0") +
                " camsync=" + (s_CameraSync ? "1" : "0") +
                " hud=" + (s_PlayerHud ? "1" : "0") +
                " interact=" + (s_Interact ? "1" : "0") +
                " liquid=" + (s_LiquidFx ? "1" : "0") +
                " canvas=" + (s_CanvasIdle ? "1" : "0") +
                " cm=" + (s_Cinemachine ? "1" : "0") +
                " sleep=" + (s_SleepTick ? "1" : "0") +
                " propid=" + (s_PropIdCache ? "1" : "0"));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            s_TimeFrame = -1;
            FrameClock.ClearMainCamera();
            s_GpFrame = -1;
            s_Gp = null;

            // Reset ColliderTrigger target tracking.
            s_TargetsScanned = false;
            s_TriggerablesScanned = false;
            s_SceneTriggerableLayerMask = 0;
            s_PlayerBoxFrame = -1;
            s_PlayerHurtCols = null;
            s_PlayerHurtColsOwner = null;
            s_NestlingBoxFrame = -1;
            s_BurnEnemyBoxFrame = -1;
            s_AllEnemyBoxFrame = -1;
            s_Nestlings.Clear();
            s_BurnEnemies.Clear();
            s_EnemyHurts.Clear();
            s_NestlingBoxes.Clear();
            s_BurnEnemyBoxes.Clear();
            s_AllEnemyBoxes.Clear();

            // Reset InteractItem scene tracking.
            s_InteractScanned = false;
            s_SceneInteractCount = 0;

            // Reset Cinemachine lens cache.
            s_LastCmBrain = null;
            s_LastCmCam = null;
            s_CmLensValid = false;
        }

        static void RefreshTime()
        {
            int frame = FrameClock.Count;
            if (frame == s_TimeFrame) return;
            s_TimeFrame = frame;
            s_TimeNow = Time.time;
            s_DeltaTime = Time.deltaTime;
            s_UnscaledDeltaTime = Time.unscaledDeltaTime;
        }

        static Camera GetMainCamera(out Transform camTr)
        {
            return FrameClock.MainCamera(out camTr);
        }

        static GamePlayCore GetGamePlayCore()
        {
            int frame = FrameClock.Count;
            if (frame != s_GpFrame || s_Gp == null)
            {
                s_GpFrame = frame;
                s_Gp = GamePlayCore.Instance;
            }
            return s_Gp;
        }

        static bool Vec3Exact(Vector3 a, Vector3 b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z;
        }

        static bool Vec2Exact(Vector2 a, Vector2 b)
        {
            return a.x == b.x && a.y == b.y;
        }

        static bool Mat4Exact(ref Matrix4x4 a, ref Matrix4x4 b)
        {
            return a.m00 == b.m00 && a.m01 == b.m01 && a.m02 == b.m02 && a.m03 == b.m03 &&
                   a.m10 == b.m10 && a.m11 == b.m11 && a.m12 == b.m12 && a.m13 == b.m13 &&
                   a.m20 == b.m20 && a.m21 == b.m21 && a.m22 == b.m22 && a.m23 == b.m23 &&
                   a.m30 == b.m30 && a.m31 == b.m31 && a.m32 == b.m32 && a.m33 == b.m33;
        }

        // ============================================================
        // 1. ColliderTrigger exact spatial pre-cull (NestlingLava, CombustionTrigger & AttackTrigger)
        // ============================================================

        const int TargetNestling = 1;
        const int TargetPlayer = 2;
        const int TargetBurnableEnemy = 4;
        const int TargetAllEnemies = 8;
        const float BoundsSafetyMargin = 0.5f;

        sealed class TrigCache
        {
            public bool OnlyKnown = true;
            public UnityAction<Collider2D> KnownDelegate;
            public bool HasLava;
            public NestlingLava Lava;
            public Animator LavaAnim;
            public bool LavaAnimChecked;
            public CombustionTrigger Combustion;
            public AttackTrigger Attack;
            public bool StaticChecked;
            public bool IsStatic;
            public Transform ColTr;
            public bool HasBounds;
            public float MinX, MaxX, MinY, MaxY;
            public Vector3 Pos;
        }

        sealed class EnemyColEntry
        {
            public EnemyCoreBase Enemy;
            public Collider2D[] Colliders;
        }

        sealed class HurtColEntry
        {
            public EnemyHurtTrigger Hurt;
            public Collider2D[] Colliders;
        }

        static bool s_TargetsScanned;
        static bool s_TriggerablesScanned;
        static int s_SceneTriggerableLayerMask;
        static readonly List<EnemyColEntry> s_Nestlings = new List<EnemyColEntry>(2);
        static readonly List<EnemyColEntry> s_BurnEnemies = new List<EnemyColEntry>(8);
        static readonly List<HurtColEntry> s_EnemyHurts = new List<HurtColEntry>(16);

        static int s_PlayerBoxFrame = -1;
        static bool s_PlayerBoxValid;
        static bool s_PlayerBoxEmpty;
        static float s_PlayerMinX, s_PlayerMaxX, s_PlayerMinY, s_PlayerMaxY;
        static PlayerCore s_PlayerHurtColsOwner;
        static Collider2D[] s_PlayerHurtCols;

        // Per-enemy padded AABBs (flat 4-float tuples: minX, maxX, minY, maxY) so multi-enemy arenas
        // (e.g., GhostLevel Phase 2 with 4 spread-out targets) don't collapse into a whole-arena union AABB.
        static int s_NestlingBoxFrame = -1;
        static bool s_NestlingBoxValid;
        static readonly List<float> s_NestlingBoxes = new List<float>(8);

        static int s_BurnEnemyBoxFrame = -1;
        static bool s_BurnEnemyBoxValid;
        static readonly List<float> s_BurnEnemyBoxes = new List<float>(32);

        static int s_AllEnemyBoxFrame = -1;
        static bool s_AllEnemyBoxValid;
        static readonly List<float> s_AllEnemyBoxes = new List<float>(64);

        static int GetSceneTriggerableLayerMask()
        {
            if (!s_TriggerablesScanned)
            {
                s_TriggerablesScanned = true;
                // Conservatively include Default (0) and Projectile (10) so dynamically spawned projectile
                // TriggerableItems (Needle, ThrowingKnife, GhostBullet, etc.) are always reachable by
                // AttackTriggers whose layerMask includes those layers, while FootCollider (6) / BodyCollider (14)
                // triggers skip cleanly unless a scene TriggerableItem actually occupies those layers.
                int mask = (1 << 0) | (1 << 10);
                TriggerableItem[] items = UnityEngine.Object.FindObjectsByType<TriggerableItem>(
                    FindObjectsInactive.Include, FindObjectsSortMode.None);
                if (items != null)
                {
                    for (int i = 0; i < items.Length; i++)
                    {
                        TriggerableItem ti = items[i];
                        if (ti == null) continue;
                        int lyr = ti.gameObject.layer;
                        if ((uint)lyr < 32u) mask |= (1 << lyr);
                        Collider2D[] cols = ti.GetComponentsInChildren<Collider2D>(true);
                        if (cols != null)
                        {
                            for (int j = 0; j < cols.Length; j++)
                            {
                                if (cols[j] == null) continue;
                                int cl = cols[j].gameObject.layer;
                                if ((uint)cl < 32u) mask |= (1 << cl);
                            }
                        }
                    }
                }
                s_SceneTriggerableLayerMask = mask;
            }
            return s_SceneTriggerableLayerMask;
        }

        static void EnsureEnemiesScanned()
        {
            if (s_TargetsScanned) return;
            s_TargetsScanned = true;
            EnemyCoreBase[] all = UnityEngine.Object.FindObjectsByType<EnemyCoreBase>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            if (all != null)
            {
                for (int i = 0; i < all.Length; i++)
                    TrackEnemy(all[i]);
            }
            EnemyHurtTrigger[] hurts = UnityEngine.Object.FindObjectsByType<EnemyHurtTrigger>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            if (hurts != null)
            {
                for (int i = 0; i < hurts.Length; i++)
                    TrackEnemyHurtTrigger(hurts[i]);
            }
        }

        public static void TrackEnemyHurtTrigger(EnemyHurtTrigger hurt)
        {
            if (hurt == null) return;
            for (int i = 0; i < s_EnemyHurts.Count; i++)
                if (ReferenceEquals(s_EnemyHurts[i].Hurt, hurt)) return;
            s_EnemyHurts.Add(new HurtColEntry
            {
                Hurt = hurt,
                Colliders = hurt.GetComponentsInChildren<Collider2D>(true)
            });
            s_AllEnemyBoxFrame = -1;
        }

        public static void TrackEnemy(EnemyCoreBase enemy)
        {
            if (enemy == null) return;
            if (enemy is NestlingCore)
            {
                bool found = false;
                for (int i = 0; i < s_Nestlings.Count; i++)
                    if (s_Nestlings[i].Enemy == enemy) { found = true; break; }
                if (!found)
                {
                    s_Nestlings.Add(new EnemyColEntry {
                        Enemy = enemy,
                        Colliders = enemy.GetComponentsInChildren<Collider2D>(true)
                    });
                    s_NestlingBoxFrame = -1;
                }
            }
            if (enemy.combustion_Debuff != null)
            {
                bool found = false;
                for (int i = 0; i < s_BurnEnemies.Count; i++)
                    if (s_BurnEnemies[i].Enemy == enemy) { found = true; break; }
                if (!found)
                {
                    s_BurnEnemies.Add(new EnemyColEntry {
                        Enemy = enemy,
                        Colliders = enemy.GetComponentsInChildren<Collider2D>(true)
                    });
                    s_BurnEnemyBoxFrame = -1;
                }
            }
        }

        public static void RegisterLavaTrigger(
            NestlingLava lava,
            ColliderTrigger trig,
            UnityAction<Collider2D> prev,
            UnityAction<Collider2D> after,
            ref object cacheObj)
        {
            if (trig == null) return;
            var c = cacheObj as TrigCache;
            if (c == null)
            {
                c = new TrigCache();
                cacheObj = c;
            }
            if (c.OnlyKnown && (prev == null || ReferenceEquals(prev, c.KnownDelegate)))
            {
                c.KnownDelegate = after;
                c.HasLava = true;
                c.Lava = lava;
            }
            else
            {
                c.OnlyKnown = false;
            }
        }

        public static void RegisterCombustionTrigger(
            CombustionTrigger ct,
            ColliderTrigger trig,
            UnityAction<Collider2D> prev,
            UnityAction<Collider2D> after,
            ref object cacheObj)
        {
            if (trig == null) return;
            var c = cacheObj as TrigCache;
            if (c == null)
            {
                c = new TrigCache();
                cacheObj = c;
            }
            if (c.OnlyKnown && c.Combustion == null && (prev == null || ReferenceEquals(prev, c.KnownDelegate)))
            {
                c.KnownDelegate = after;
                c.Combustion = ct;
            }
            else
            {
                c.OnlyKnown = false;
            }
        }

        public static void RegisterAttackTrigger(
            AttackTrigger at,
            ColliderTrigger trig,
            UnityAction<Collider2D> prev,
            UnityAction<Collider2D> after,
            ref object cacheObj)
        {
            if (trig == null) return;
            var c = cacheObj as TrigCache;
            if (c == null)
            {
                c = new TrigCache();
                cacheObj = c;
            }
            if (c.OnlyKnown && c.Attack == null && (prev == null || ReferenceEquals(prev, c.KnownDelegate)))
            {
                c.KnownDelegate = after;
                c.Attack = at;
            }
            else
            {
                c.OnlyKnown = false;
            }
        }

        public static void InvalidateTriggerCache(object cacheObj)
        {
            var c = cacheObj as TrigCache;
            if (c != null) c.HasBounds = false;
        }

        public static void InvalidateLavaTrigger(ColliderTrigger trig, Animator anim, ref object cacheObj)
        {
            var c = cacheObj as TrigCache;
            if (c == null) return;
            c.HasBounds = false;
            if (anim != null)
            {
                c.LavaAnim = anim;
                c.LavaAnimChecked = true;
            }
        }

        static void ExpandBox(
            Collider2D col,
            ref bool any,
            ref float minX, ref float maxX, ref float minY, ref float maxY)
        {
            if (col == null || !col.enabled || !col.gameObject.activeInHierarchy) return;
            Bounds b = col.bounds;
            if (!any) { minX = b.min.x; maxX = b.max.x; minY = b.min.y; maxY = b.max.y; any = true; }
            else
            {
                if (b.min.x < minX) minX = b.min.x;
                if (b.max.x > maxX) maxX = b.max.x;
                if (b.min.y < minY) minY = b.min.y;
                if (b.max.y > maxY) maxY = b.max.y;
            }
        }

        static bool RefreshPlayerBox(int frame)
        {
            if (frame == s_PlayerBoxFrame) return s_PlayerBoxValid;
            s_PlayerBoxFrame = frame;
            s_PlayerBoxValid = false;
            s_PlayerBoxEmpty = true;

            GamePlayCore gp = GetGamePlayCore();
            if (gp == null) return false;
            PlayerCore player = gp.player;
            if (player == null) return false;

            if (!ReferenceEquals(player, s_PlayerHurtColsOwner))
            {
                s_PlayerHurtColsOwner = player;
                PlayerHurtTrigger pht = player.GetComponentInChildren<PlayerHurtTrigger>(true);
                s_PlayerHurtCols = pht != null ? pht.GetComponentsInChildren<Collider2D>(true) : null;
            }

            float minX = float.PositiveInfinity, maxX = float.NegativeInfinity;
            float minY = float.PositiveInfinity, maxY = float.NegativeInfinity;
            bool any = false;

            ExpandBox(player.bodyCollier, ref any, ref minX, ref maxX, ref minY, ref maxY);
            ExpandBox(player.footCollider, ref any, ref minX, ref maxX, ref minY, ref maxY);
            if (s_PlayerHurtCols != null)
            {
                for (int i = 0; i < s_PlayerHurtCols.Length; i++)
                {
                    Collider2D hc = s_PlayerHurtCols[i];
                    if (ReferenceEquals(hc, player.bodyCollier) || ReferenceEquals(hc, player.footCollider)) continue;
                    ExpandBox(hc, ref any, ref minX, ref maxX, ref minY, ref maxY);
                }
            }

            s_PlayerBoxValid = true;
            s_PlayerBoxEmpty = !any;
            if (any)
            {
                s_PlayerMinX = minX - BoundsSafetyMargin;
                s_PlayerMaxX = maxX + BoundsSafetyMargin;
                s_PlayerMinY = minY - BoundsSafetyMargin;
                s_PlayerMaxY = maxY + BoundsSafetyMargin;
            }
            return true;
        }

        static bool RefreshEnemyListBoxes(List<EnemyColEntry> list, List<float> outBoxes)
        {
            EnsureEnemiesScanned();
            outBoxes.Clear();

            for (int i = list.Count - 1; i >= 0; i--)
            {
                EnemyColEntry entry = list[i];
                if (entry.Enemy == null)
                {
                    list.RemoveAt(i);
                    continue;
                }
                if (!entry.Enemy.gameObject.activeInHierarchy) continue;
                Collider2D[] cols = entry.Colliders;
                if (cols == null) continue;
                float minX = float.PositiveInfinity, maxX = float.NegativeInfinity;
                float minY = float.PositiveInfinity, maxY = float.NegativeInfinity;
                bool any = false;
                for (int j = 0; j < cols.Length; j++)
                    ExpandBox(cols[j], ref any, ref minX, ref maxX, ref minY, ref maxY);
                if (any)
                {
                    outBoxes.Add(minX - BoundsSafetyMargin);
                    outBoxes.Add(maxX + BoundsSafetyMargin);
                    outBoxes.Add(minY - BoundsSafetyMargin);
                    outBoxes.Add(maxY + BoundsSafetyMargin);
                }
            }
            return true;
        }

        static bool RefreshAllEnemiesBox(int frame)
        {
            if (frame == s_AllEnemyBoxFrame) return s_AllEnemyBoxValid;
            s_AllEnemyBoxFrame = frame;
            EnsureEnemiesScanned();
            s_AllEnemyBoxes.Clear();

            for (int i = s_EnemyHurts.Count - 1; i >= 0; i--)
            {
                HurtColEntry entry = s_EnemyHurts[i];
                if (entry.Hurt == null)
                {
                    s_EnemyHurts.RemoveAt(i);
                    continue;
                }
                if (!entry.Hurt.gameObject.activeInHierarchy) continue;
                Collider2D[] cols = entry.Colliders;
                if (cols == null) continue;
                float minX = float.PositiveInfinity, maxX = float.NegativeInfinity;
                float minY = float.PositiveInfinity, maxY = float.NegativeInfinity;
                bool any = false;
                for (int j = 0; j < cols.Length; j++)
                    ExpandBox(cols[j], ref any, ref minX, ref maxX, ref minY, ref maxY);
                if (any)
                {
                    s_AllEnemyBoxes.Add(minX - BoundsSafetyMargin);
                    s_AllEnemyBoxes.Add(maxX + BoundsSafetyMargin);
                    s_AllEnemyBoxes.Add(minY - BoundsSafetyMargin);
                    s_AllEnemyBoxes.Add(maxY + BoundsSafetyMargin);
                }
            }

            s_AllEnemyBoxValid = true;
            return true;
        }

        static bool RefreshNestlingBox(int frame)
        {
            if (frame == s_NestlingBoxFrame) return s_NestlingBoxValid;
            s_NestlingBoxFrame = frame;
            s_NestlingBoxValid = RefreshEnemyListBoxes(s_Nestlings, s_NestlingBoxes);
            return s_NestlingBoxValid;
        }

        static bool RefreshBurnEnemyBox(int frame)
        {
            if (frame == s_BurnEnemyBoxFrame) return s_BurnEnemyBoxValid;
            s_BurnEnemyBoxFrame = frame;
            s_BurnEnemyBoxValid = RefreshEnemyListBoxes(s_BurnEnemies, s_BurnEnemyBoxes);
            return s_BurnEnemyBoxValid;
        }

        static bool BoxesOverlap(
            float aMinX, float aMaxX, float aMinY, float aMaxY,
            float bMinX, float bMaxX, float bMinY, float bMaxY)
        {
            return !(aMaxX < bMinX || aMinX > bMaxX || aMaxY < bMinY || aMinY > bMaxY);
        }

        static bool OverlapsAnyBox(
            float aMinX, float aMaxX, float aMinY, float aMaxY,
            List<float> boxes)
        {
            int count = boxes.Count;
            for (int i = 0; i < count; i += 4)
            {
                if (BoxesOverlap(aMinX, aMaxX, aMinY, aMaxY,
                        boxes[i], boxes[i + 1], boxes[i + 2], boxes[i + 3]))
                    return true;
            }
            return false;
        }

        public static bool ShouldSkipColliderTrigger(
            ColliderTrigger self,
            UnityAction<Collider2D> onTrigger,
            Collider2D col,
            List<Collider2D> result,
            ref object cacheObj)
        {
            if (onTrigger == null) return true;
            if (col == null) return false;

            var c = cacheObj as TrigCache;
            if (c == null || !c.OnlyKnown || !ReferenceEquals(onTrigger, c.KnownDelegate))
                return false;

            if (!c.StaticChecked)
            {
                c.StaticChecked = true;
                c.IsStatic = (col.attachedRigidbody == null);
                c.ColTr = col.transform;
            }

            if (!col.enabled)
            {
                if (result != null && result.Count > 0) result.Clear();
                return true;
            }

            int mask = c.HasLava ? TargetNestling : 0;
            if (c.Combustion != null)
            {
                TeamType tt = c.Combustion.teamType;
                if (tt == TeamType.Enemy) mask |= TargetPlayer;
                else if (tt == TeamType.Player) mask |= TargetBurnableEnemy;
            }
            bool hasLiveAttack = false;
            if (c.Attack != null && c.Attack.atk != 0f)
            {
                if (c.Attack.canInteract && (self.layerMask.value & GetSceneTriggerableLayerMask()) != 0)
                    return false;
                hasLiveAttack = true;
                TeamType ut = c.Attack.userTeam;
                if (ut == TeamType.Enemy) mask |= TargetPlayer;
                else if (ut == TeamType.Player) mask |= TargetAllEnemies;
                else mask |= (TargetPlayer | TargetAllEnemies);
            }
            if (mask == 0)
            {
                if (result != null && result.Count > 0) result.Clear();
                return true;
            }

            // Non-AttackTrigger dynamic rigidbodies keep the conservative Physics2D path.
            // Live AttackTriggers always read synced live col.bounds directly, so parent Rigidbodies
            // (e.g., Ghost_Puppet melee hitboxes) are safe to pre-cull.
            if (!c.IsStatic && !hasLiveAttack) return false;

            int frame = FrameClock.Count;
            if ((mask & TargetPlayer) != 0 && !RefreshPlayerBox(frame)) return false;
            if ((mask & TargetNestling) != 0 && !RefreshNestlingBox(frame)) return false;
            if ((mask & TargetBurnableEnemy) != 0 && !RefreshBurnEnemyBox(frame)) return false;
            if ((mask & TargetAllEnemies) != 0 && !RefreshAllEnemiesBox(frame)) return false;

            bool anyTargetActive =
                ((mask & TargetPlayer) != 0 && !s_PlayerBoxEmpty) ||
                ((mask & TargetNestling) != 0 && s_NestlingBoxes.Count > 0) ||
                ((mask & TargetBurnableEnemy) != 0 && s_BurnEnemyBoxes.Count > 0) ||
                ((mask & TargetAllEnemies) != 0 && s_AllEnemyBoxes.Count > 0);
            if (!anyTargetActive)
            {
                if (result != null && result.Count > 0) result.Clear();
                return true;
            }

            if (c.Lava != null && !c.LavaAnimChecked)
            {
                c.LavaAnimChecked = true;
                c.LavaAnim = c.Lava.GetComponentInChildren<Animator>(true);
            }

            // Live AttackTriggers may have Animator-resized BoxCollider2Ds (RandomDownArrow), animated
            // transforms (Ghost_Puppet sword/halberd), or PolygonCollider2Ds (FireWall), so read live
            // col.bounds directly (1 synced AABB read vs full Box2D OverlapCollider narrowphase).
            bool dynamicBounds = hasLiveAttack || (c.LavaAnim != null && c.LavaAnim.enabled);
            if (!c.HasBounds || dynamicBounds)
            {
                Bounds b = col.bounds;
                c.MinX = b.min.x; c.MaxX = b.max.x;
                c.MinY = b.min.y; c.MaxY = b.max.y;
                if (!dynamicBounds)
                {
                    c.Pos = c.ColTr.position;
                    c.HasBounds = true;
                }
                else
                {
                    c.HasBounds = false;
                }
            }
            else
            {
                Vector3 pos = c.ColTr.position;
                if (!Vec3Exact(pos, c.Pos))
                {
                    Bounds b = col.bounds;
                    c.MinX = b.min.x; c.MaxX = b.max.x;
                    c.MinY = b.min.y; c.MaxY = b.max.y;
                    c.Pos = pos;
                }
            }

            if ((mask & TargetPlayer) != 0 && !s_PlayerBoxEmpty &&
                BoxesOverlap(c.MinX, c.MaxX, c.MinY, c.MaxY, s_PlayerMinX, s_PlayerMaxX, s_PlayerMinY, s_PlayerMaxY))
                return false;

            if ((mask & TargetNestling) != 0 && s_NestlingBoxes.Count > 0 &&
                OverlapsAnyBox(c.MinX, c.MaxX, c.MinY, c.MaxY, s_NestlingBoxes))
                return false;

            if ((mask & TargetBurnableEnemy) != 0 && s_BurnEnemyBoxes.Count > 0 &&
                OverlapsAnyBox(c.MinX, c.MaxX, c.MinY, c.MaxY, s_BurnEnemyBoxes))
                return false;

            if ((mask & TargetAllEnemies) != 0 && s_AllEnemyBoxes.Count > 0 &&
                OverlapsAnyBox(c.MinX, c.MaxX, c.MinY, c.MaxY, s_AllEnemyBoxes))
                return false;

            if (result != null && result.Count > 0) result.Clear();
            return true;
        }

        // PooledObjectReturnByTime.Update(): hoists Time.deltaTime / Time.unscaledDeltaTime (and
        // GamePlayCore.Instance) once per frame across 47-59 simultaneous pooled fires/arrows.
        public static void HandlePooledReturnByTimeUpdate(
            PooledObjectReturnByTime self,
            ref float timer,
            float time,
            bool unScaleTime,
            bool returnWhenBossIsDead)
        {
            RefreshTime();
            timer += unScaleTime ? s_UnscaledDeltaTime : s_DeltaTime;
            if (timer > time)
                self.ReturnPoolObject();
            if (returnWhenBossIsDead)
            {
                GamePlayCore gp = GetGamePlayCore();
                if (gp.levelManager.boss.isDead)
                    self.ReturnPoolObject();
            }
        }

        // ============================================================
        // 2. AroundPoint + BezierCurve.GetPointAt + AroundGroup.LateUpdate
        // ============================================================

        sealed class AroundPointCache
        {
            public Transform SelfTr;
            public bool HasPos;
            public Vector3 LastPos;
        }

        public static void ResetAroundPointCache(object cacheObj)
        {
            var c = cacheObj as AroundPointCache;
            if (c != null) c.HasPos = false;
        }

        public static void HandleAroundPointUpdate(
            AroundPoint self,
            float maxSpeed,
            float addSpeed,
            ref float currentSpeed,
            ref object cacheObj)
        {
            var c = cacheObj as AroundPointCache;
            if (c == null)
            {
                c = new AroundPointCache { SelfTr = self.transform };
                cacheObj = c;
            }
            else if (c.SelfTr == null)
            {
                c.SelfTr = self.transform;
            }

            float target = self.targetPosition + self.offsetPosition;
            if (target < 0f) target += 1f;
            else if (target > 1f) target -= 1f;

            float dist = Mathf.Abs(self.currentPosition - target);
            if (dist > 0.5f)
            {
                dist = 1f - dist;
                if (self.currentPosition < 0.5f && target > 0.5f)
                    dist *= -1f;
                else if (self.currentPosition > 0.5f && target < 0.5f)
                    dist *= 1f;
            }
            else
            {
                dist *= (float)(-self.currentPosition.CompareTo(target));
            }
            self.distance = dist;

            RefreshTime();
            float dt = s_DeltaTime;

            currentSpeed += addSpeed * dt;
            currentSpeed = Mathf.Clamp(currentSpeed, 0f, Mathf.Clamp(Mathf.Abs(dist) * 4f, 0f, maxSpeed));

            if ((double)Mathf.Abs(self.currentPosition - target) < 0.0001)
            {
                currentSpeed = 0f;
                self.currentPosition = target;
            }

            self.currentPosition += currentSpeed * (float)dist.CompareTo(0f) * dt;
            if (self.currentPosition < 0f) self.currentPosition += 1f;
            else if (self.currentPosition > 1f) self.currentPosition -= 1f;

            Vector3 pos = self.path.GetPointAt(self.currentPosition);
            if (!c.HasPos || !Vec3Exact(pos, c.LastPos))
            {
                c.SelfTr.position = pos;
                c.LastPos = pos;
                c.HasPos = true;
            }
        }

        sealed class BezierCurveCache
        {
            public Transform CurveTr;
            public int Frame = -1;
            public bool LastDirty;
            public Matrix4x4 Matrix;
            public int Count;
            public Vector3[] Pos;
            public Vector3[] GlobalH1;
            public Vector3[] GlobalH2;
            public bool[] HasH1;
            public bool[] HasH2;
        }

        public static bool TryBezierGetPointAt(
            BezierCurve curve,
            float t,
            BezierPoint[] points,
            float[] segLengths,
            float totalLength,
            bool closed,
            bool lockLength,
            ref object cacheObj,
            out Vector3 result)
        {
            result = default(Vector3);
            if (points == null || points.Length == 0) return false;
            bool dirty = curve.dirty;
            if (t > 0f && t < 1f)
            {
                if (!lockLength && dirty) return false;
                if (segLengths == null || segLengths.Length == 0) return false;
            }

            var c = cacheObj as BezierCurveCache;
            if (c == null)
            {
                c = new BezierCurveCache { CurveTr = curve.transform };
                cacheObj = c;
            }
            else if (c.CurveTr == null)
            {
                c.CurveTr = curve.transform;
            }

            int n = points.Length;
            int frame = FrameClock.Count;
            Matrix4x4 mat = c.CurveTr.localToWorldMatrix;
            if (c.Frame != frame || c.Count != n || (dirty && !c.LastDirty) || !Mat4Exact(ref mat, ref c.Matrix))
            {
                if (c.Pos == null || c.Pos.Length != n)
                {
                    c.Pos = new Vector3[n];
                    c.GlobalH1 = new Vector3[n];
                    c.GlobalH2 = new Vector3[n];
                    c.HasH1 = new bool[n];
                    c.HasH2 = new bool[n];
                }
                Vector3 zero = Vector3.zero;
                for (int i = 0; i < n; i++)
                {
                    BezierPoint bp = points[i];
                    if (bp == null) { c.Frame = -1; return false; }
                    c.Pos[i] = bp.position;
                    Vector3 h1 = bp.handle1;
                    Vector3 h2 = bp.handle2;
                    bool hh1 = h1 != zero;
                    bool hh2 = h2 != zero;
                    c.HasH1[i] = hh1;
                    c.HasH2[i] = hh2;
                    if (hh1) c.GlobalH1[i] = bp.globalHandle1;
                    if (hh2) c.GlobalH2[i] = bp.globalHandle2;
                }
                c.Count = n;
                c.Matrix = mat;
                c.LastDirty = dirty;
                c.Frame = frame;
            }
            else if (!dirty && c.LastDirty)
            {
                c.LastDirty = false;
            }

            if (t <= 0f || t >= 1f)
            {
                result = c.Pos[0];
                return true;
            }

            float accum = 0f;
            float segFrac = 0f;
            float invLen = totalLength > 0f ? (1f / totalLength) : 0f;
            int idx1 = -1;
            int idx2 = -1;
            int segCount = n - 1;
            for (int i = 0; i < segCount; i++)
            {
                segFrac = segLengths[i] * invLen;
                if (accum + segFrac > t)
                {
                    idx1 = i;
                    idx2 = i + 1;
                    break;
                }
                accum += segFrac;
            }
            if (closed && idx1 < 0)
            {
                idx1 = n - 1;
                idx2 = 0;
                segFrac = segLengths[n - 1] * invLen;
            }
            if (idx1 < 0) return false;

            float localT = (t - accum) / segFrac;
            bool p1h2 = c.HasH2[idx1];
            bool p2h1 = c.HasH1[idx2];
            if (p1h2)
            {
                if (p2h1)
                    result = BezierCurve.GetCubicCurvePoint(c.Pos[idx1], c.GlobalH2[idx1], c.GlobalH1[idx2], c.Pos[idx2], localT);
                else
                    result = BezierCurve.GetQuadraticCurvePoint(c.Pos[idx1], c.GlobalH2[idx1], c.Pos[idx2], localT);
            }
            else if (p2h1)
            {
                result = BezierCurve.GetQuadraticCurvePoint(c.Pos[idx1], c.GlobalH1[idx2], c.Pos[idx2], localT);
            }
            else
            {
                result = BezierCurve.GetLinearPoint(c.Pos[idx1], c.Pos[idx2], localT);
            }
            return true;
        }

        sealed class AroundGroupCache
        {
            public BezierCurve Path;
            public Transform PathTr;
            public BezierPoint[] Points;
            public Transform[] PointTrs;
        }

        public static void HandleAroundGroupLateUpdate(
            AroundGroup self,
            ref Vector3[] shapePositions,
            ref Vector3[] shapeHandles,
            ref Vector3 shapeScale,
            ref object cacheObj)
        {
            BezierCurve path = self.path;
            if (path == null) return;

            var c = cacheObj as AroundGroupCache;
            if (c == null)
            {
                c = new AroundGroupCache();
                cacheObj = c;
            }

            int count = path.pointCount;
            bool changed = (shapePositions == null || shapePositions.Length != count);
            if (changed)
            {
                shapePositions = new Vector3[count];
                shapeHandles = new Vector3[count * 2];
            }

            if (c.Path != path || c.Points == null || c.Points.Length != count)
            {
                c.Path = path;
                c.PathTr = path.transform;
                c.Points = new BezierPoint[count];
                c.PointTrs = new Transform[count];
                for (int i = 0; i < count; i++)
                {
                    BezierPoint bp = path[i];
                    c.Points[i] = bp;
                    c.PointTrs[i] = bp != null ? bp.transform : null;
                }
            }

            for (int i = 0; i < count; i++)
            {
                BezierPoint bp = c.Points[i];
                Transform tr = c.PointTrs[i];
                if (bp == null || tr == null)
                {
                    bp = path[i];
                    c.Points[i] = bp;
                    tr = bp.transform;
                    c.PointTrs[i] = tr;
                }
                Vector3 lp = tr.localPosition;
                Vector3 h1 = bp.handle1;
                Vector3 h2 = bp.handle2;
                int hIdx = i * 2;
                if (lp != shapePositions[i] || h1 != shapeHandles[hIdx] || h2 != shapeHandles[hIdx + 1])
                {
                    changed = true;
                    shapePositions[i] = lp;
                    shapeHandles[hIdx] = h1;
                    shapeHandles[hIdx + 1] = h2;
                }
            }

            Vector3 scale = c.PathTr.lossyScale;
            if (scale != shapeScale)
            {
                changed = true;
                shapeScale = scale;
            }

            if (changed)
            {
                path.lockLength = false;
                path.SetDirty();
            }
            else
            {
                path.lockLength = true;
            }
        }

        // ============================================================
        // 3. AnimatorController<T>.Process hoist + BasicEnemyCore.Flip + ShellCore.CheckFilp
        // ============================================================

        public static float ComputeAnimCtrlStep(
            Animator animator,
            float speedChangeStartTime,
            float speedChangeDuration,
            bool speedChangeOnlyDurateCurrentAnimation,
            float baseSpeed)
        {
            RefreshTime();
            float speed = animator.speed;
            if (s_TimeNow > speedChangeStartTime + speedChangeDuration && !speedChangeOnlyDurateCurrentAnimation)
            {
                if (speed != baseSpeed)
                {
                    animator.speed = baseSpeed;
                    speed = baseSpeed;
                }
            }
            float dt = (animator.updateMode == AnimatorUpdateMode.UnscaledTime) ? s_UnscaledDeltaTime : s_DeltaTime;
            return dt * speed;
        }

        sealed class EnemyFlipCache
        {
            public Animator Anim;
            public Transform AnimTr;
            public FocusItem Focus;
            public Transform FocusTr;
            public bool HasFocusScale;
            public float LastFocusSign;
            public bool Tracked;
        }

        public static void HandleBasicEnemyFlip(BasicEnemyCore self, ref object cacheObj)
        {
            var c = cacheObj as EnemyFlipCache;
            if (c == null)
            {
                c = new EnemyFlipCache();
                cacheObj = c;
            }
            if (s_ColliderTrigger && !c.Tracked)
            {
                c.Tracked = true;
                TrackEnemy(self);
            }

            if (!self.enableFlip) return;

            Animator anim = self.animator;
            if (anim != c.Anim || c.AnimTr == null)
            {
                c.Anim = anim;
                c.AnimTr = anim != null ? anim.transform : null;
            }
            Transform animTr = c.AnimTr;
            Vector3 curScale = animTr.localScale;
            float dx = self.currentDirection.x;
            if (Mathf.Abs(dx) > 0.05f)
            {
                float targetX = dx > 0f ? Mathf.Abs(curScale.x) : -Mathf.Abs(curScale.x);
                if (targetX != curScale.x)
                {
                    curScale.x = targetX;
                    animTr.localScale = curScale;
                }
            }

            FocusItem fi = self.focusItem;
            if (fi != null)
            {
                if (fi != c.Focus || c.FocusTr == null)
                {
                    c.Focus = fi;
                    c.FocusTr = fi.transform;
                    c.HasFocusScale = false;
                }
                float sign = curScale.x > 0f ? 1f : -1f;
                if (!c.HasFocusScale || sign != c.LastFocusSign)
                {
                    Vector3 fScale = new Vector3(sign, 1f, 1f);
                    if (!Vec3Exact(c.FocusTr.localScale, fScale))
                        c.FocusTr.localScale = fScale;
                    c.LastFocusSign = sign;
                    c.HasFocusScale = true;
                }
            }
        }

        sealed class ShellFlipCache
        {
            public Transform SelfTr;
            public NestlingCore User;
            public Transform UserTr;
            public bool HasState;
            public bool LastFlipX;
            public float LastDX;
            public float LastDY;
        }

        public static void ResetShellFlipCache(object cacheObj)
        {
            var c = cacheObj as ShellFlipCache;
            if (c != null) c.HasState = false;
        }

        public static void HandleShellCheckFlip(ShellCore self, ref object cacheObj)
        {
            if (!s_ShellHashesInit)
            {
                s_ShellHashesInit = true;
                s_HashDX = Animator.StringToHash("D_X");
                s_HashDY = Animator.StringToHash("D_Y");
            }
            var c = cacheObj as ShellFlipCache;
            if (c == null)
            {
                c = new ShellFlipCache { SelfTr = self.transform };
                cacheObj = c;
            }
            else if (c.SelfTr == null)
            {
                c.SelfTr = self.transform;
            }
            NestlingCore user = self.user;
            if (user != c.User || c.UserTr == null)
            {
                c.User = user;
                c.UserTr = user != null ? user.transform : null;
            }

            Vector3 diff = c.SelfTr.position - c.UserTr.position;
            float vx = diff.x;
            float vy = diff.y;
            if ((double)Mathf.Abs(vx) < 0.01) return;

            bool flip = vx < 0f;
            if (!c.HasState || flip != c.LastFlipX)
            {
                self.spriteRenderer.flipX = flip;
                c.LastFlipX = flip;
            }
            if (!c.HasState || vx != c.LastDX)
            {
                self.animator.SetFloat(s_HashDX, vx);
                c.LastDX = vx;
            }
            if (!c.HasState || vy != c.LastDY)
            {
                self.animator.SetFloat(s_HashDY, vy);
                c.LastDY = vy;
            }
            c.HasState = true;
        }

        // ============================================================
        // 4. CameraSync: GameOverEffect, GameWinEffect, SliceScreenCore, CameraSizeSetFromMain, CameraConfinerPostClamp
        // ============================================================

        // These copy the main camera (or the player) to other objects in world space. A handler here may skip a write
        // only when the target already holds the value: it compares with the target's CURRENT value, never with the
        // source it last copied (the rule VitaHotScriptCuts gives, port#153). The game writes every LateUpdate, and a
        // world position also moves when any ancestor moves, turns or scales: mask cameras that CameraSizeSetFromMain
        // aligns sit under WitchCore's and MasterCore's Rigidbody2Ds (execution and memory cutscenes) and under the
        // camera rig's animated LightingCore, so a static main camera no longer means a static target.
        sealed class GameOverCache
        {
            public Camera Cam;
            public Transform CamTr;
            public GameObject FollowPlayerGo;
            public Transform FollowPlayerTr;
            public GameObject FollowCamGo;
            public Transform FollowCamTr;
            public PlayerCore Player;
            public Transform PlayerTr;
        }

        public static void HandleGameOverLateUpdate(GameOverEffect self, ref object cacheObj)
        {
            Transform mainTr;
            Camera main = GetMainCamera(out mainTr);
            if (main == null) return;
            GamePlayCore gp = GetGamePlayCore();
            if (gp == null) return;

            var c = cacheObj as GameOverCache;
            if (c == null)
            {
                c = new GameOverCache();
                cacheObj = c;
            }

            Camera cam = self.camera;
            if (cam != c.Cam || c.CamTr == null)
            {
                c.Cam = cam;
                c.CamTr = cam.transform;
            }

            Vector3 mainPos = mainTr.position;
            if (!Vec3Exact(c.CamTr.position, mainPos)) c.CamTr.position = mainPos;

            float mainFov = main.fieldOfView;
            if (cam.fieldOfView != mainFov) cam.fieldOfView = mainFov;

            GameObject fpGo = self.followPlayerObjects;
            if (fpGo != null)
            {
                if (fpGo != c.FollowPlayerGo || c.FollowPlayerTr == null)
                {
                    c.FollowPlayerGo = fpGo;
                    c.FollowPlayerTr = fpGo.transform;
                }
                PlayerCore p = gp.player;
                if (p != c.Player || c.PlayerTr == null)
                {
                    c.Player = p;
                    c.PlayerTr = p.transform;
                }
                Vector3 pPos = c.PlayerTr.position;
                if (!Vec3Exact(c.FollowPlayerTr.position, pPos)) c.FollowPlayerTr.position = pPos;
            }

            GameObject fcGo = self.PlayerCam_followCamPos;
            if (fcGo != null)
            {
                if (fcGo != c.FollowCamGo || c.FollowCamTr == null)
                {
                    c.FollowCamGo = fcGo;
                    c.FollowCamTr = fcGo.transform;
                }
                // The game copies the GameOver camera's position, which is the main camera's after the write above.
                if (!Vec3Exact(c.FollowCamTr.position, mainPos)) c.FollowCamTr.position = mainPos;
            }
        }

        sealed class GameWinCache
        {
            public Camera Cam;
            public Transform CamTr;
        }

        public static void HandleGameWinLateUpdate(GameWinEffect self, ref object cacheObj)
        {
            Transform mainTr;
            Camera main = GetMainCamera(out mainTr);
            if (main == null) return;

            var c = cacheObj as GameWinCache;
            if (c == null)
            {
                c = new GameWinCache();
                cacheObj = c;
            }

            Camera cam = self.camera;
            if (cam != c.Cam || c.CamTr == null)
            {
                c.Cam = cam;
                c.CamTr = cam.transform;
            }

            Vector3 mainPos = mainTr.position;
            if (!Vec3Exact(c.CamTr.position, mainPos)) c.CamTr.position = mainPos;

            float mainFov = main.fieldOfView;
            if (cam.fieldOfView != mainFov) cam.fieldOfView = mainFov;
        }

        sealed class SliceScreenCache
        {
            public Camera PlayerCam;
            public Transform PlayerCamTr;
            public Camera EnemyCam;
            public Transform EnemyCamTr;
        }

        public static void HandleSliceScreenLateUpdate(SliceScreenCore self, ref object cacheObj)
        {
            Transform mainTr;
            Camera main = GetMainCamera(out mainTr);
            if (main == null) return;

            var c = cacheObj as SliceScreenCache;
            if (c == null)
            {
                c = new SliceScreenCache();
                cacheObj = c;
            }

            Vector3 mainPos = mainTr.position;
            if (!self.wasSlice)
            {
                Transform fp = self.followMainCameraPoint;
                Vector3 fpPos = new Vector3(mainPos.x, mainPos.y, 0f);
                if (!Vec3Exact(fp.position, fpPos)) fp.position = fpPos;
            }

            Camera pCam = self.playerCamera;
            Camera eCam = self.enemyCamera;
            if (pCam != c.PlayerCam || c.PlayerCamTr == null)
            {
                c.PlayerCam = pCam;
                c.PlayerCamTr = pCam.transform;
            }
            if (eCam != c.EnemyCam || c.EnemyCamTr == null)
            {
                c.EnemyCam = eCam;
                c.EnemyCamTr = eCam.transform;
            }
            if (!Vec3Exact(c.PlayerCamTr.position, mainPos)) c.PlayerCamTr.position = mainPos;
            if (!Vec3Exact(c.EnemyCamTr.position, mainPos)) c.EnemyCamTr.position = mainPos;
        }

        sealed class CamSizeCache
        {
            public Camera Cam;
            public Transform CamTr;
        }

        // The game's own rule (CameraSizeSetFromMain.LateUpdate compares both with the camera's current values); the cut
        // keeps it and only shares one Camera.main lookup per frame.
        public static void HandleCameraSizeSetLateUpdate(
            CameraSizeSetFromMain self,
            ref Camera camField,
            ref object cacheObj)
        {
            if (camField == null)
            {
                camField = self.GetComponent<Camera>();
                return;
            }
            Transform mainTr;
            Camera main = GetMainCamera(out mainTr);
            if (main == null) return;

            var c = cacheObj as CamSizeCache;
            if (c == null)
            {
                c = new CamSizeCache();
                cacheObj = c;
            }
            if (camField != c.Cam || c.CamTr == null)
            {
                c.Cam = camField;
                c.CamTr = camField.transform;
            }

            float mainOrtho = main.orthographicSize;
            if (camField.orthographicSize != mainOrtho)
                camField.orthographicSize = mainOrtho;

            if (self.setPosition)
            {
                Vector3 mainPos = mainTr.position;
                if (c.CamTr.position != mainPos)
                    c.CamTr.position = mainPos;
            }
        }

        sealed class ConfinerCache
        {
            public ICinemachineCamera LastVCam;
            public CinemachineConfiner2D LastConfiner;
            public bool HasLookup;
        }

        public static void ResetConfinerCache(object cacheObj)
        {
            var c = cacheObj as ConfinerCache;
            if (c != null)
            {
                c.LastVCam = null;
                c.LastConfiner = null;
                c.HasLookup = false;
            }
        }

        public static bool TrySkipConfinerRefresh(
            CinemachineBrain brain,
            CinemachineConfiner2D cachedConfiner,
            Collider2D cachedBoundingShape,
            HashSet<CinemachineConfiner2D> disabledConfiners,
            ref object cacheObj)
        {
            if (brain == null) return false;
            ICinemachineCamera active = brain.ActiveVirtualCamera;
            var c = cacheObj as ConfinerCache;
            if (c == null)
            {
                c = new ConfinerCache();
                cacheObj = c;
            }
            if (c.HasLookup && ReferenceEquals(active, c.LastVCam))
            {
                CinemachineConfiner2D conf = c.LastConfiner;
                if (conf != null && conf == cachedConfiner && !conf.enabled &&
                    disabledConfiners != null && disabledConfiners.Contains(conf) &&
                    conf.m_BoundingShape2D == cachedBoundingShape)
                {
                    return true;
                }
                return false;
            }
            // Populate lookup cache on miss without duplicating ClearCache/BuildVertexData logic:
            // let original RefreshCacheFromActiveVCam run this frame, and remember (active, confiner).
            CinemachineConfiner2D found = null;
            if (active != null)
            {
                GameObject go = active.VirtualCameraGameObject;
                if (go != null) found = go.GetComponent<CinemachineConfiner2D>();
            }
            c.LastVCam = active;
            c.LastConfiner = found;
            c.HasLookup = true;
            return false;
        }

        // ============================================================
        // 5. PlayerHud: PlayerTransform, BossUI, Arrow, AimingAction
        // ============================================================

        // Position (world) and scale compared with the transform's current values: the game writes both every
        // LateUpdate, and a PlayerTransform under an animated parent (the witch cutscenes' SpawnStarProjectile_Follower
        // under WitchiAnimator / Witch1_Animator, whose clips move it) is carried off by the parent between two calls.
        sealed class PlayerTransformCache
        {
            public Transform SelfTr;
            public PlayerCore Player;
            public Transform PlayerTr;
            public Animator PlayerAnim;
            public Transform PlayerAnimTr;
        }

        public static void ResetPlayerTransformCache(object cacheObj)
        {
            // Nothing to reset: only lookups are cached, and they are checked against the live objects on every call.
        }

        public static void HandlePlayerTransformLateUpdate(
            PlayerTransform self,
            Vector3 originPos,
            Vector3 originScale,
            ref object cacheObj)
        {
            GamePlayCore gp = GetGamePlayCore();
            if (gp == null) return;

            var c = cacheObj as PlayerTransformCache;
            if (c == null)
            {
                c = new PlayerTransformCache { SelfTr = self.transform };
                cacheObj = c;
            }
            else if (c.SelfTr == null)
            {
                c.SelfTr = self.transform;
            }

            Transform selfTr = c.SelfTr;
            bool haveTargetPos = false;
            Vector3 targetPos = default(Vector3);

            if (!gp.disablePlayer)
            {
                PlayerCore p = gp.player;
                if (self.followCenter)
                {
                    targetPos = p.center.position;
                }
                else
                {
                    if (p != c.Player || c.PlayerTr == null)
                    {
                        c.Player = p;
                        c.PlayerTr = p.transform;
                    }
                    targetPos = c.PlayerTr.position;
                }
                haveTargetPos = true;

                if (self.followFlip)
                {
                    Animator pAnim = p.animator;
                    if (pAnim != c.PlayerAnim || c.PlayerAnimTr == null)
                    {
                        c.PlayerAnim = pAnim;
                        c.PlayerAnimTr = pAnim.transform;
                    }
                    float sign = c.PlayerAnimTr.localScale.x > 0f ? 1f : -1f;
                    Vector3 newScale = new Vector3(sign * Mathf.Abs(originScale.x), originScale.y, originScale.z);
                    if (!Vec3Exact(selfTr.localScale, newScale)) selfTr.localScale = newScale;
                }
            }
            else
            {
                IDummyPlayer dp = gp.dummyPlayer;
                if (dp != null)
                {
                    DummyPlayer dummy = dp as DummyPlayer;
                    if (dummy != null)
                    {
                        Transform animTr = dummy.animator.transform;
                        targetPos = animTr.position;
                        haveTargetPos = true;
                        if (self.followFlip)
                        {
                            float sign = animTr.localScale.x > 0f ? 1f : -1f;
                            Vector3 newScale = new Vector3(sign * Mathf.Abs(originScale.x), originScale.y, originScale.z);
                            if (!Vec3Exact(selfTr.localScale, newScale)) selfTr.localScale = newScale;
                        }
                    }
                }
            }

            if (haveTargetPos)
            {
                if (self.disableXFollow) targetPos.x = originPos.x;
                if (self.disableYFollow) targetPos.y = originPos.y;
                if (!Vec3Exact(selfTr.position, targetPos)) selfTr.position = targetPos;
            }
            else if (self.disableXFollow || self.disableYFollow)
            {
                Vector3 cur = selfTr.position;
                Vector3 next = cur;
                if (self.disableXFollow) next.x = originPos.x;
                if (self.disableYFollow) next.y = originPos.y;
                if (!Vec3Exact(next, cur)) selfTr.position = next;
            }

            if (self.OnUpdate != null) self.OnUpdate.Invoke();
        }

        // Handles the steady HP-bar update portion of BossUI.Update (before the `if (animator)` section).
        // Returns true if handled (caller jumps straight to `if (animator)`), false to run original IL from start.
        public static bool TryBossUiHpUpdate(
            BossUI self,
            bool alwaysHide,
            ref float speed,
            float addSpeed,
            ref float lastValue,
            ref float afterValue,
            int index)
        {
            if (alwaysHide || self.isFilling) return false;
            List<BossHPUIDetail> details = self.hPDetails;
            if (details == null || index < 0 || index >= details.Count) return false;

            float prevMax = (index < details.Count - 1) ? details[index + 1].maxHP : 0f;
            if (self.currentHP < prevMax) return false;

            RefreshTime();
            float dt = s_DeltaTime;
            speed += addSpeed * dt;

            BossHPUIDetail det = details[index];
            float rawFill = (self.currentHP - prevMax) / (det.maxHP - prevMax);
            float clampedFill = Mathf.Clamp01(rawFill);
            Image hpBar = det.HpBar;
            if (hpBar.fillAmount != clampedFill)
                hpBar.fillAmount = rawFill;
            float curFill = hpBar.fillAmount;

            if (self.currentHP > prevMax && curFill != lastValue)
            {
                speed = 0f;
                lastValue = curFill;
            }

            if (curFill < afterValue)
                afterValue -= speed * dt;
            else
                afterValue = curFill;

            float clampedAfter = Mathf.Clamp01(afterValue);
            Image hpAfter = det.HpBar_After;
            if (hpAfter.fillAmount != clampedAfter)
                hpAfter.fillAmount = afterValue;

            return true;
        }

        sealed class ArrowCache
        {
            public Transform Pivot;
            public GameObject PivotGo;
            public PlayerUI PlayerUi;
            public GameObject PlayerUiGo;
            public bool HasDir;
            public Vector2 LastDir;
        }

        public static void ResetArrowCache(object cacheObj)
        {
            var c = cacheObj as ArrowCache;
            if (c != null) c.HasDir = false;
        }

        public static void HandleArrowUpdate(Arrow self, ref object cacheObj)
        {
            var c = cacheObj as ArrowCache;
            if (c == null)
            {
                c = new ArrowCache();
                cacheObj = c;
            }
            Transform pivot = self.pivot;
            if (pivot != c.Pivot || c.PivotGo == null)
            {
                c.Pivot = pivot;
                c.PivotGo = pivot.gameObject;
                c.HasDir = false;
            }

            GamePlayCore gp = GetGamePlayCore();
            LevelManager lm = gp.levelManager;
            bool show = false;
            if (lm.enableAttack.activeSelf || lm.enableAiming.activeSelf)
            {
                PlayerUI pui = lm.playerUI;
                if (pui.alpha > 0f)
                {
                    if (pui != c.PlayerUi || c.PlayerUiGo == null)
                    {
                        c.PlayerUi = pui;
                        c.PlayerUiGo = pui.gameObject;
                    }
                    show = c.PlayerUiGo.activeSelf;
                }
            }

            if (!show)
            {
                if (c.PivotGo.activeSelf) c.PivotGo.SetActive(false);
                c.HasDir = false;
                return;
            }

            if (!c.PivotGo.activeSelf)
            {
                c.PivotGo.SetActive(true);
                c.HasDir = false;
            }

            Vector2 dir = gp.player.aimingDirection;
            if (!c.HasDir || !Vec2Exact(dir, c.LastDir))
            {
                float angle = Vector2.SignedAngle(Vector2.down, dir);
                pivot.rotation = Quaternion.Euler(new Vector3(0f, 0f, angle));
                c.LastDir = dir;
                c.HasDir = true;
            }
        }

        sealed class AimingLateCache
        {
            public GameObject PivotGo;
            public Transform PivotTr;
            public bool HasDir;
            public Vector2 LastDir;
        }

        public static void ResetAimingLateCache(object cacheObj)
        {
            var c = cacheObj as AimingLateCache;
            if (c != null) c.HasDir = false;
        }

        public static void HandleAimingLateUpdate(AimingAction self, ref object cacheObj)
        {
            var c = cacheObj as AimingLateCache;
            if (c == null)
            {
                c = new AimingLateCache();
                cacheObj = c;
            }
            GameObject pivotGo = self.aimPivot;
            if (pivotGo != c.PivotGo || c.PivotTr == null)
            {
                c.PivotGo = pivotGo;
                c.PivotTr = pivotGo.transform;
                c.HasDir = false;
            }
            Vector2 dir = self.currentAimingDirection;
            if (!c.HasDir || !Vec2Exact(dir, c.LastDir))
            {
                float deg = Mathf.Atan2(dir.y, dir.x) * 57.29578f - 90f;
                c.PivotTr.eulerAngles = new Vector3(0f, 0f, deg);
                c.LastDir = dir;
                c.HasDir = true;
            }
        }

        // ============================================================
        // 6. InteractAction.Update: cached layer mask, no-InteractItem skip, RaycastNonAlloc
        // ============================================================

        static bool s_InteractLayerInit;
        static int s_InteractLayerMask;
        static bool s_InteractScanned;
        static int s_SceneInteractCount;
        static readonly RaycastHit2D[] s_InteractHits = new RaycastHit2D[16];

        public static void NotifyInteractItemAwake()
        {
            if (s_InteractScanned) s_SceneInteractCount++;
        }

        static void EnsureInteractScanned()
        {
            if (s_InteractScanned) return;
            s_InteractScanned = true;
            InteractItem[] items = UnityEngine.Object.FindObjectsByType<InteractItem>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            s_SceneInteractCount = items != null ? items.Length : 0;
        }

        public static bool HandleInteractUpdate(
            InteractAction self,
            PlayerCore player,
            float startTime,
            ref Collider2D selectionHitCollider)
        {
            if (player.state == (PlayerCore.State)11) return true;
            RefreshTime();
            if (s_TimeNow < startTime + 0.5f) return true;
            GamePlayCore gp = GetGamePlayCore();
            if (gp.enablePlotControl) return true;

            EnsureInteractScanned();
            if (self.selection == null && s_SceneInteractCount == 0)
                return true;

            if (!s_InteractLayerInit)
            {
                s_InteractLayerInit = true;
                s_InteractLayerMask = 1 << (LayerMask.NameToLayer("InteractItem") & 31);
            }

            Vector2 curDir = player.currentDirection;
            float ax = Mathf.Abs(curDir.x);
            float ay = Mathf.Abs(curDir.y);
            Vector3 dir = new Vector3(ax < ay ? 0f : curDir.x, ax < ay ? curDir.y : 0f, 0f);
            Vector2 origin = player.center.position - dir * 0.5f;
            Vector2 rayDir = dir;

            int count = Physics2D.RaycastNonAlloc(origin, rayDir, s_InteractHits, 1f, s_InteractLayerMask);
            if (count >= s_InteractHits.Length)
            {
                // Rare overflow: fall back to exact RaycastAll so no hits are ever dropped.
                return false;
            }

            if (self.selection == null)
            {
                for (int i = 0; i < count; i++)
                {
                    Collider2D col = s_InteractHits[i].collider;
                    InteractItem item = col.GetComponent<InteractItem>();
                    if (item != null)
                    {
                        self.selection = item;
                        selectionHitCollider = col;
                        item.SelectEnter();
                        return true;
                    }
                }
                return true;
            }

            bool stillHit = false;
            for (int i = 0; i < count; i++)
            {
                if (s_InteractHits[i].collider.Equals(selectionHitCollider))
                {
                    stillHit = true;
                    break;
                }
            }
            if (!stillHit)
            {
                self.selection.SelectExit();
                self.selection = null;
                return true;
            }
            if (self.target == null && SingletonPrefab<ApplicationCore>.Instance.menuCore.currentMenu == null)
            {
                self.selection.SelectStay();
            }
            return true;
        }

        // ============================================================
        // 7. _2dxFX_Liquid.Update: PropertyToID + write-on-change
        // ============================================================

        sealed class LiquidCache
        {
            public Material Mat;
            public float Alpha;
            public float Heat;
            public float Speed;
            public float EValue;
            public float Light;
        }

        public static void ResetLiquidCache(object cacheObj)
        {
            var c = cacheObj as LiquidCache;
            if (c != null) c.Mat = null;
        }

        public static bool TryLiquidFastUpdate(
            _2dxFX_Liquid self,
            SpriteRenderer sr,
            ref object cacheObj)
        {
            if (!self.ActiveUpdate) return true;
            if (sr == null) return false;
            if (self.ShaderChange == 0 && self.ForceMaterial != null) return false;
            if (self.ShaderChange == 1 && self.ForceMaterial == null) return false;
            if (!self.ActiveChange) return true;

            Material mat = sr.sharedMaterial;
            if (mat == null) return false;

            if (!s_LiquidPropsInit)
            {
                s_LiquidPropsInit = true;
                s_PropAlpha = Shader.PropertyToID("_Alpha");
                s_PropDistortion = Shader.PropertyToID("_Distortion");
                s_PropSpeed = Shader.PropertyToID("_Speed");
                s_PropEValue = Shader.PropertyToID("EValue");
                s_PropLight = Shader.PropertyToID("Light");
            }

            var c = cacheObj as LiquidCache;
            if (c == null)
            {
                c = new LiquidCache();
                cacheObj = c;
            }

            float alpha = 1f - self._Alpha;
            float heat = self.Heat;
            float spd = self.Speed;
            float ev = self.EValue;
            float light = self.Light;

            if (ReferenceEquals(mat, c.Mat) &&
                alpha == c.Alpha && heat == c.Heat && spd == c.Speed && ev == c.EValue && light == c.Light)
            {
                return true;
            }

            bool sameMat = ReferenceEquals(mat, c.Mat);
            if (!sameMat || alpha != c.Alpha) mat.SetFloat(s_PropAlpha, alpha);
            if (!sameMat || heat != c.Heat) mat.SetFloat(s_PropDistortion, heat);
            if (!sameMat || spd != c.Speed) mat.SetFloat(s_PropSpeed, spd);
            if (!sameMat || ev != c.EValue) mat.SetFloat(s_PropEValue, ev);
            if (!sameMat || light != c.Light) mat.SetFloat(s_PropLight, light);

            c.Mat = mat;
            c.Alpha = alpha;
            c.Heat = heat;
            c.Speed = spd;
            c.EValue = ev;
            c.Light = light;
            return true;
        }

        // ============================================================
        // 8. CanvasIdleDisabler.LateUpdate: per-instance active Graphic cache (zero Dictionary)
        // ============================================================

        sealed class CanvasIdleCache
        {
            public Transform SelfTr;
            public Graphic Graphic;
            public GameObject GraphicGo;
            public Transform GraphicTr;
        }

        public static void ResetCanvasIdleCache(object cacheObj)
        {
            var c = cacheObj as CanvasIdleCache;
            if (c != null)
            {
                c.Graphic = null;
                c.GraphicGo = null;
                c.GraphicTr = null;
            }
        }

        public static void HandleCanvasIdleLateUpdate(
            CanvasIdleDisabler self,
            Canvas canvas,
            ref object cacheObj)
        {
            var c = cacheObj as CanvasIdleCache;
            if (c == null)
            {
                c = new CanvasIdleCache { SelfTr = self.transform };
                cacheObj = c;
            }
            else if (c.SelfTr == null)
            {
                c.SelfTr = self.transform;
            }

            Graphic g = c.Graphic;
            bool active;
            if (g != null && c.GraphicGo != null && c.GraphicGo.activeInHierarchy && c.GraphicTr.IsChildOf(c.SelfTr))
            {
                active = true;
            }
            else
            {
                g = self.GetComponentInChildren<Graphic>(false);
                c.Graphic = g;
                if (g != null)
                {
                    c.GraphicGo = g.gameObject;
                    c.GraphicTr = g.transform;
                    active = true;
                }
                else
                {
                    c.GraphicGo = null;
                    c.GraphicTr = null;
                    active = false;
                }
            }

            if (canvas.enabled != active)
                canvas.enabled = active;
        }

        // ============================================================
        // 9. Cinemachine: cached Application.isPlaying + constant lens write-on-change
        // ============================================================

        public static bool FastIsPlaying()
        {
            return s_Cinemachine ? s_AppPlaying : Application.isPlaying;
        }

        static CinemachineBrain s_LastCmBrain;
        static Camera s_LastCmCam;
        static bool s_CmLensValid;
        static float s_CmNear;
        static float s_CmFar;
        static Vector2 s_CmShift;
        static bool s_CmPhys;

        public static void SetCmNearClip(Camera cam, float val, CinemachineBrain brain)
        {
            if (!s_Cinemachine) { cam.nearClipPlane = val; return; }
            if (s_CmLensValid && ReferenceEquals(brain, s_LastCmBrain) && ReferenceEquals(cam, s_LastCmCam) && val == s_CmNear)
                return;
            cam.nearClipPlane = val;
            if (!ReferenceEquals(brain, s_LastCmBrain) || !ReferenceEquals(cam, s_LastCmCam))
            {
                s_LastCmBrain = brain;
                s_LastCmCam = cam;
                s_CmLensValid = false;
            }
            s_CmNear = val;
        }

        public static void SetCmFarClip(Camera cam, float val, CinemachineBrain brain)
        {
            if (!s_Cinemachine) { cam.farClipPlane = val; return; }
            if (s_CmLensValid && ReferenceEquals(brain, s_LastCmBrain) && ReferenceEquals(cam, s_LastCmCam) && val == s_CmFar)
                return;
            cam.farClipPlane = val;
            s_CmFar = val;
        }

        public static void SetCmLensShift(Camera cam, Vector2 val, CinemachineBrain brain)
        {
            if (!s_Cinemachine) { cam.lensShift = val; return; }
            if (s_CmLensValid && ReferenceEquals(brain, s_LastCmBrain) && ReferenceEquals(cam, s_LastCmCam) && Vec2Exact(val, s_CmShift))
                return;
            cam.lensShift = val;
            s_CmShift = val;
        }

        public static void SetCmUsePhysical(Camera cam, bool val, CinemachineBrain brain)
        {
            if (!s_Cinemachine) { cam.usePhysicalProperties = val; return; }
            if (s_CmLensValid && ReferenceEquals(brain, s_LastCmBrain) && ReferenceEquals(cam, s_LastCmCam) && val == s_CmPhys)
                return;
            cam.usePhysicalProperties = val;
            s_CmPhys = val;
            if (ReferenceEquals(brain, s_LastCmBrain) && ReferenceEquals(cam, s_LastCmCam))
                s_CmLensValid = true;
        }
    }
}
