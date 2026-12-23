// ColliderTrigger exact spatial AABB pre-cull helpers for VitaArenaScriptCuts.
// Partial of VitaArenaScriptCuts kept decoupled from unrelated arena types so unit tests compile
// and execute the exact production culling implementation directly (C# 5, zero reflection).

using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Events;

namespace RubCompat
{
    public static partial class VitaArenaScriptCuts
    {
        // ============================================================
        // 1. ColliderTrigger exact spatial pre-cull (NestlingLava, CombustionTrigger & AttackTrigger)
        // ============================================================

        const int TargetNestling = 1;
        const int TargetPlayer = 2;
        const int TargetBurnableEnemy = 4;
        const int TargetAllEnemies = 8;
        const int TargetPoisonableEnemy = 16;
        const float BoundsSafetyMargin = 0.5f;

        // Conservative floor of layers inhabited by dynamically spawned TriggerableItem prefabs
        // across Rubinite: Default (0: Mirror/BrokenExplosion/Needle_ForCounter), Enemy (9: PoisonPustule),
        // Projectile (10: GhostBullet/Needle/SurroundBall), and BodyCollider (14: NoisyItem/PoisonPustule
        // TriggerableCollider). FootCollider (6) ground fires (FireOnGround/FireWall/RandomDownArrow) only
        // opt out when a scene actually contains or dynamically spawns a Layer-6 TriggerableItem.
        const int ConservativeTriggerableLayerMask = (1 << 0) | (1 << 9) | (1 << 10) | (1 << 14);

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
            public PoisonTrigger Poison;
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
        static int s_DynamicTriggerableLayerMask;
        static readonly List<EnemyColEntry> s_Nestlings = new List<EnemyColEntry>(2);
        static readonly List<EnemyColEntry> s_BurnEnemies = new List<EnemyColEntry>(8);
        static readonly List<EnemyColEntry> s_PoisonEnemies = new List<EnemyColEntry>(8);
        static readonly List<HurtColEntry> s_EnemyHurts = new List<HurtColEntry>(16);

        static PlayerCore s_PlayerHurtColsOwner;
        static Collider2D[] s_PlayerHurtCols;

        public static void ResetColliderTriggerState()
        {
            s_TargetsScanned = false;
            s_TriggerablesScanned = false;
            s_SceneTriggerableLayerMask = 0;
            s_DynamicTriggerableLayerMask = 0;
            s_PlayerHurtCols = null;
            s_PlayerHurtColsOwner = null;
            s_Nestlings.Clear();
            s_BurnEnemies.Clear();
            s_PoisonEnemies.Clear();
            s_EnemyHurts.Clear();
        }

        static bool TrigVec3Exact(Vector3 a, Vector3 b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z;
        }

        static int CollectTriggerableLayers(TriggerableItem ti)
        {
            if (ti == null) return 0;
            int mask = 0;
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
            return mask;
        }

        public static void TrackTriggerableItem(TriggerableItem ti)
        {
            if (ti == null) return;
            s_DynamicTriggerableLayerMask |= CollectTriggerableLayers(ti);
        }

        static int GetSceneTriggerableLayerMask()
        {
            if (!s_TriggerablesScanned)
            {
                s_TriggerablesScanned = true;
                int mask = ConservativeTriggerableLayerMask;
                TriggerableItem[] items = UnityEngine.Object.FindObjectsByType<TriggerableItem>(
                    FindObjectsInactive.Include, FindObjectsSortMode.None);
                if (items != null)
                {
                    for (int i = 0; i < items.Length; i++)
                        mask |= CollectTriggerableLayers(items[i]);
                }
                s_SceneTriggerableLayerMask = mask;
            }
            return s_SceneTriggerableLayerMask | s_DynamicTriggerableLayerMask;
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
            bool found = false;
            for (int i = 0; i < s_EnemyHurts.Count; i++)
            {
                if (ReferenceEquals(s_EnemyHurts[i].Hurt, hurt))
                {
                    if (s_EnemyHurts[i].Colliders == null || s_EnemyHurts[i].Colliders.Length == 0)
                        s_EnemyHurts[i].Colliders = hurt.GetComponentsInChildren<Collider2D>(true);
                    found = true;
                    break;
                }
            }
            if (!found)
            {
                s_EnemyHurts.Add(new HurtColEntry
                {
                    Hurt = hurt,
                    Colliders = hurt.GetComponentsInChildren<Collider2D>(true)
                });
            }
            EnemyCoreBase enemy = hurt.enemy;
            if (enemy != null) TrackEnemy(enemy);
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
                }
            }
            if (enemy.poison_Debuff != null)
            {
                bool found = false;
                for (int i = 0; i < s_PoisonEnemies.Count; i++)
                    if (s_PoisonEnemies[i].Enemy == enemy) { found = true; break; }
                if (!found)
                {
                    s_PoisonEnemies.Add(new EnemyColEntry {
                        Enemy = enemy,
                        Colliders = enemy.GetComponentsInChildren<Collider2D>(true)
                    });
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

        public static void RegisterPoisonTrigger(
            PoisonTrigger pt,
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
            if (c.OnlyKnown && c.Poison == null && (prev == null || ReferenceEquals(prev, c.KnownDelegate)))
            {
                c.KnownDelegate = after;
                c.Poison = pt;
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

        static bool BoxesOverlap(
            float aMinX, float aMaxX, float aMinY, float aMaxY,
            float bMinX, float bMaxX, float bMinY, float bMaxY)
        {
            return !(aMaxX < bMinX || aMinX > bMaxX || aMaxY < bMinY || aMinY > bMaxY);
        }

        static bool OverlapsLiveCollider(
            Collider2D col,
            int triggerLayerMask,
            float aMinX, float aMaxX, float aMinY, float aMaxY)
        {
            if (col == null || !col.enabled || !col.gameObject.activeInHierarchy) return false;
            if (triggerLayerMask != 0)
            {
                int lyr = col.gameObject.layer;
                if ((uint)lyr < 32u && (triggerLayerMask & (1 << lyr)) == 0) return false;
            }
            Bounds b = col.bounds;
            return BoxesOverlap(
                aMinX, aMaxX, aMinY, aMaxY,
                b.min.x - BoundsSafetyMargin, b.max.x + BoundsSafetyMargin,
                b.min.y - BoundsSafetyMargin, b.max.y + BoundsSafetyMargin);
        }

        // Checks Ruby's live colliders directly (no frozen per-frame snapshot) so mid-frame player
        // movement between two ColliderTrigger.Update calls can never miss an overlap.
        static bool OverlapsLivePlayer(
            int triggerLayerMask,
            float aMinX, float aMaxX, float aMinY, float aMaxY)
        {
            GamePlayCore gp = GamePlayCore.Instance;
            if (gp == null) return true;
            PlayerCore player = gp.player;
            if (player == null) return true;

            if (!ReferenceEquals(player, s_PlayerHurtColsOwner))
            {
                s_PlayerHurtColsOwner = player;
                PlayerHurtTrigger pht = player.GetComponentInChildren<PlayerHurtTrigger>(true);
                s_PlayerHurtCols = pht != null ? pht.GetComponentsInChildren<Collider2D>(true) : null;
            }

            if (OverlapsLiveCollider(player.bodyCollier, triggerLayerMask, aMinX, aMaxX, aMinY, aMaxY))
                return true;
            if (OverlapsLiveCollider(player.footCollider, triggerLayerMask, aMinX, aMaxX, aMinY, aMaxY))
                return true;
            if (s_PlayerHurtCols != null)
            {
                for (int i = 0; i < s_PlayerHurtCols.Length; i++)
                {
                    Collider2D hc = s_PlayerHurtCols[i];
                    if (ReferenceEquals(hc, player.bodyCollier) || ReferenceEquals(hc, player.footCollider)) continue;
                    if (OverlapsLiveCollider(hc, triggerLayerMask, aMinX, aMaxX, aMinY, aMaxY))
                        return true;
                }
            }
            return false;
        }

        static bool OverlapsLiveEnemyList(
            List<EnemyColEntry> list,
            int triggerLayerMask,
            float aMinX, float aMaxX, float aMinY, float aMaxY)
        {
            EnsureEnemiesScanned();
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
                for (int j = 0; j < cols.Length; j++)
                {
                    if (OverlapsLiveCollider(cols[j], triggerLayerMask, aMinX, aMaxX, aMinY, aMaxY))
                        return true;
                }
            }
            return false;
        }

        static bool OverlapsLiveAllEnemies(
            int triggerLayerMask,
            float aMinX, float aMaxX, float aMinY, float aMaxY)
        {
            EnsureEnemiesScanned();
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
                for (int j = 0; j < cols.Length; j++)
                {
                    if (OverlapsLiveCollider(cols[j], triggerLayerMask, aMinX, aMaxX, aMinY, aMaxY))
                        return true;
                }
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

            int triggerLayerMask = self != null ? self.layerMask.value : 0;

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
                if (c.Attack.canInteract && (triggerLayerMask & GetSceneTriggerableLayerMask()) != 0)
                    return false;
                hasLiveAttack = true;
                TeamType ut = c.Attack.userTeam;
                if (ut == TeamType.Enemy) mask |= TargetPlayer;
                else if (ut == TeamType.Player) mask |= TargetAllEnemies;
                else mask |= (TargetPlayer | TargetAllEnemies);
            }
            bool hasLivePoison = false;
            if (c.Poison != null)
            {
                hasLivePoison = true;
                TeamType pt = c.Poison.teamType;
                if (pt == TeamType.Enemy) mask |= TargetPlayer;
                else if (pt == TeamType.Player) mask |= TargetPoisonableEnemy;
            }
            if (mask == 0)
            {
                if (result != null && result.Count > 0) result.Clear();
                return true;
            }

            // Non-Attack/PoisonTrigger dynamic rigidbodies keep the conservative Physics2D path.
            // Live AttackTriggers and PoisonTriggers always read synced live col.bounds directly, so
            // parent Rigidbodies or animated colliders (PoisonWater/PoisonSmoke) are safe to pre-cull.
            if (!c.IsStatic && !hasLiveAttack && !hasLivePoison) return false;

            if (c.Lava != null && !c.LavaAnimChecked)
            {
                c.LavaAnimChecked = true;
                c.LavaAnim = c.Lava.GetComponentInChildren<Animator>(true);
            }

            // Live AttackTriggers / PoisonTriggers may have Animator-resized or moving colliders,
            // so read live col.bounds directly (1 synced AABB read vs full Box2D OverlapCollider narrowphase).
            bool dynamicBounds = hasLiveAttack || hasLivePoison || (c.LavaAnim != null && c.LavaAnim.enabled);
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
                if (!TrigVec3Exact(pos, c.Pos))
                {
                    Bounds b = col.bounds;
                    c.MinX = b.min.x; c.MaxX = b.max.x;
                    c.MinY = b.min.y; c.MaxY = b.max.y;
                    c.Pos = pos;
                }
            }

            if ((mask & TargetPlayer) != 0 &&
                OverlapsLivePlayer(triggerLayerMask, c.MinX, c.MaxX, c.MinY, c.MaxY))
                return false;

            if ((mask & TargetNestling) != 0 &&
                OverlapsLiveEnemyList(s_Nestlings, triggerLayerMask, c.MinX, c.MaxX, c.MinY, c.MaxY))
                return false;

            if ((mask & TargetBurnableEnemy) != 0 &&
                OverlapsLiveEnemyList(s_BurnEnemies, triggerLayerMask, c.MinX, c.MaxX, c.MinY, c.MaxY))
                return false;

            if ((mask & TargetPoisonableEnemy) != 0 &&
                OverlapsLiveEnemyList(s_PoisonEnemies, triggerLayerMask, c.MinX, c.MaxX, c.MinY, c.MaxY))
                return false;

            if ((mask & TargetAllEnemies) != 0 &&
                OverlapsLiveAllEnemies(triggerLayerMask, c.MinX, c.MaxX, c.MinY, c.MaxY))
                return false;

            if (result != null && result.Count > 0) result.Clear();
            return true;
        }
    }
}
