// TEST-ONLY: drives a boss fight through every one of its phases for RubFightBench's phase-complete mode
// (RADICAL_GAME_BENCH_PHASES; docs/vita.md, "Phase-complete fight bench"). Dormant unless the bench runs in that mode.
//
// A boss's phases are what its own code and data switch on: the HP thresholds its behaviour tree's conditions compare
// against (CompareHp, CompareHpAndRandom, the Witch's PhaseCondition, the Priest's SummonApostleCondition, EyesTree's
// LevelCompare, Guardian's StageTwoCondition), the constants its condition classes hold in code (Beast's half HP,
// Ghost's 180, Nestling's 200, Master's second HP bar, EyesTree's kernel at 180), and its HP bar's segments
// (EnemyAttr.hpBarMaxValue). They are read from the running boss, so a game update that moves a threshold moves the
// bench with it. The HP between two thresholds is one phase. The bench sets the boss's HP just under each threshold in
// turn (the game's conditions poll HP, as they do after a hit) and holds it inside the phase with a floor while its bot
// fights, so no phase is skipped and each lasts as long as the bench measures it.
//
// PlagueRoot has no HP phases: its phases are the worms. The big worm (stage 3) splits into a stage-2 worm and a stage-1
// one when it dies, and the stage-2 worm into two more stage-1 ones (PlagueRootBodyManager.SpawnChildren_3/_2). The
// bench kills the worms of the stage it is leaving and holds the others above a floor.

using System.Collections.Generic;
using System.Globalization;
using System.Text;
using BehaviourTreeNode;
using UnityEngine;

namespace RubCompat
{
    abstract class FightPhaseDriver
    {
        protected static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        public abstract int Count { get; }
        // The plan, logged once (RUB_BENCH_PHASE plan).
        public abstract string Describe();
        // Applies phase i's trigger (i >= 1): the boss's HP just under the threshold, or the stage's worms killed.
        // Called every frame of the transition until Entered(i).
        public abstract void Enter(int i);
        public abstract bool Entered(int i);
        // Every frame while phase i runs (its transition included): keeps the fight inside the phase.
        public abstract void Hold(int i);
        // Phase i's range, e.g. "hp492-328" or "stage2".
        public abstract string Label(int i);
        // The boss's own phase state now, from its fields (WitchCore.phase, GhostCore.levelType, ...): "-" when it
        // has none.
        public abstract string State();
        // The death segment: kills the boss (its own Hurt, so its death and execution run as in the game). Called
        // every frame of the segment until it returns true.
        public abstract bool Kill();
        // Where the player goes for the execution.
        public abstract Transform Focus();

        public static FightPhaseDriver Create(EnemyCoreBase boss, float startHP)
        {
            if (boss == null) return null;
            // PlagueRoot's core is active from the scene's load; its fight is in once the first worm is out (null until
            // then: the bench asks again next frame).
            if (boss is PlagueRootCore) return WormStageDriver.Plan();
            return HpBandDriver.Plan(boss, startHP);
        }

        protected static string F(float v)
        {
            return v.ToString("0.#", Inv);
        }

        // The boss's own phase fields (read from its class in the game's code).
        public static string BossState(EnemyCoreBase b)
        {
            if (b == null) return "-";
            var witch = b as WitchCore;
            if (witch != null) return witch.phase.ToString();
            var ghost = b as GhostCore;
            if (ghost != null) return ghost.levelType.ToString();
            var eyes = b as EyesTreeCore;
            if (eyes != null) return eyes.levelType.ToString();
            var master = b as MasterCore;
            if (master != null) return master.levelType.ToString();
            var nestling = b as NestlingCore;
            if (nestling != null) return nestling.levelType.ToString();
            var beast = b as BeastCore;
            if (beast != null) return beast.isStageTwo ? "StageTwo" : "StageOne";
            var guardian = b as GuardianCore;
            if (guardian != null) return guardian.isStageTwo ? "StageTwo" : "StageOne";
            var queen = b as QueenCore;
            if (queen != null) return queen.phase.ToString();
            var priest = b as PriestCore;
            if (priest != null) return priest.apostle != null && priest.apostle.gameObject.activeInHierarchy ? "Apostle" : "Alone";
            return "-";
        }
    }

    sealed class HpBandDriver : FightPhaseDriver
    {
        readonly EnemyCoreBase boss;
        // Descending: the start HP, the thresholds, 0.
        readonly float[] cuts;
        readonly string sources;
        // Whether crossing cuts[i] switches the boss's own phase state (a condition that sets WitchCore.phase,
        // GhostCore.levelType, ...): then phase i is in only once State() has changed. The game polls those
        // conditions only from some nodes of its tree (Ghost's IsFinalCondition between attacks), so that can take a
        // while after the HP is under the threshold.
        readonly bool[] stateCut;
        readonly bool[] entered;
        readonly string[] stateAtEnter;

        // The sources whose threshold switches the boss's phase state.
        static readonly string[] StateSources =
        {
            "Witch.PhaseCondition", "Beast.AngryCondition", "Guardian.StageTwoCondition", "Ghost.IsFinalCondition",
            "Nestling.ToFinalCondition", "Master.MaskOutCondition", "EyesTree.LevelCompare", "SummonApostleCondition",
        };

        HpBandDriver(EnemyCoreBase boss, float[] cuts, bool[] stateCut, string sources)
        {
            this.boss = boss;
            this.cuts = cuts;
            this.stateCut = stateCut;
            this.sources = sources;
            entered = new bool[cuts.Length];
            stateAtEnter = new string[cuts.Length];
        }

        static bool IsStateSource(string why)
        {
            foreach (string s in StateSources)
                if (why.StartsWith(s, System.StringComparison.Ordinal)) return true;
            return false;
        }

        public override int Count { get { return cuts.Length - 1; } }

        float Hi(int i) { return cuts[i]; }
        float Lo(int i) { return cuts[i + 1]; }
        float W(int i) { return cuts[i] - cuts[i + 1]; }

        public static HpBandDriver Plan(EnemyCoreBase boss, float startHP)
        {
            var found = new List<KeyValuePair<float, string>>();
            Collect(boss, found);
            // A boss the bench treats as one: Queen and King share their HP (KingCore.Update, QueenCore.Hurt), the
            // Apostle mirrors the Priest.
            var queen = boss as QueenCore;
            if (queen != null && queen.king != null) Collect(queen.king, found);
            var king = boss as KingCore;
            if (king != null && king.queen != null) Collect(king.queen, found);

            // Thresholds strictly inside (0, startHP), descending. Two closer than 3% of the start HP are one phase
            // boundary (the lower one is kept: Ghost's 190 and 180 leave one phase above 180, its Final).
            float minGap = Mathf.Max(2f, startHP * 0.03f);
            var ts = new List<float>();
            var tsState = new List<bool>();
            var srcs = new StringBuilder();
            found.Sort((a, b) => b.Key.CompareTo(a.Key));
            foreach (var kv in found)
            {
                float t = kv.Key;
                if (srcs.Length > 0) srcs.Append(',');
                srcs.Append(kv.Value).Append('=').Append(F(t));
                if (t <= 1f || t >= startHP - 1f) continue;
                bool st = IsStateSource(kv.Value);
                if (ts.Count > 0 && ts[ts.Count - 1] - t < minGap)
                {
                    ts[ts.Count - 1] = t;
                    tsState[ts.Count - 1] |= st;
                    continue;
                }
                ts.Add(t);
                tsState.Add(st);
            }
            var cuts = new float[ts.Count + 2];
            var stateCut = new bool[ts.Count + 2];
            cuts[0] = startHP;
            for (int i = 0; i < ts.Count; i++)
            {
                cuts[i + 1] = ts[i];
                stateCut[i + 1] = tsState[i];
            }
            cuts[cuts.Length - 1] = 0f;
            return new HpBandDriver(boss, cuts, stateCut, srcs.ToString());
        }

        static void Add(List<KeyValuePair<float, string>> found, float v, string why)
        {
            found.Add(new KeyValuePair<float, string>(v, why));
        }

        static EnemyAttr Attr(EnemyCoreBase b)
        {
            var basic = b as BasicEnemyCore;
            if (basic != null) return basic.enemyAttr;
            var eyes = b as EyesTreeCore;
            if (eyes != null) return eyes.enemyAttr;
            return null;
        }

        static void Collect(EnemyCoreBase b, List<KeyValuePair<float, string>> found)
        {
            if (b == null) return;
            EnemyAttr attr = Attr(b);
            float maxHP = attr != null ? attr.maxHP : b.HP;
            if (attr != null && attr.hpBarMaxValue != null)
                for (int i = 0; i < attr.hpBarMaxValue.Length; i++)
                    Add(found, attr.hpBarMaxValue[i], "hpBar" + i);

            // Thresholds the condition classes hold in code, not in the tree's data.
            if (b is BeastCore) Add(found, maxHP / 2f, "Beast.AngryCondition");
            if (b is GhostCore)
            {
                Add(found, 190f, "Ghost.IntoPuppetCondition");
                Add(found, 180f, "Ghost.IsFinalCondition");
            }
            if (b is NestlingCore) Add(found, 200f, "Nestling.ToFinalCondition");
            if (b is MasterCore && attr != null && attr.hpBarMaxValue != null && attr.hpBarMaxValue.Length > 1)
                Add(found, attr.hpBarMaxValue[1], "Master.MaskOutCondition");
            if (b is EyesTreeCore) Add(found, 180f, "EyesTreeKernal");

            var btc = b.GetComponent<BehaviourTreeComponent>();
            if (btc != null && btc.tree != null) CollectTree(btc.tree, b, attr, maxHP, found, new HashSet<BehaviourTree>(), 0);
        }

        static void CollectTree(BehaviourTree tree, EnemyCoreBase b, EnemyAttr attr, float maxHP,
                                List<KeyValuePair<float, string>> found, HashSet<BehaviourTree> seen, int depth)
        {
            if (tree == null || depth > 4 || !seen.Add(tree) || tree.nodes == null) return;
            foreach (Node n in tree.nodes)
            {
                if (n == null) continue;
                var c1 = n as BehaviourTreeNode.EnemyNode.CompareHp;
                if (c1 != null) { Add(found, c1.compareHP, "CompareHp"); continue; }
                var c2 = n as BehaviourTreeNode.EnemyNode.CompareHpAndRandom;
                if (c2 != null) { Add(found, c2.compareHP, "CompareHpAndRandom"); continue; }
                var c3 = n as BehaviourTreeNode.PriestNode.SummonApostleCondition;
                if (c3 != null) { Add(found, c3.compareHP, "SummonApostleCondition"); continue; }
                var c4 = n as BehaviourTreeNode.WitchNode.PhaseCondition;
                if (c4 != null)
                {
                    if (c4.enableHPComparing && attr != null && attr.hpBarMaxValue != null &&
                        (int)c4.comparePhase_HP < attr.hpBarMaxValue.Length)
                        Add(found, attr.hpBarMaxValue[(int)c4.comparePhase_HP] + c4.compareHP_Offset,
                            "Witch.PhaseCondition(" + c4.phase + ")");
                    continue;
                }
                var c5 = n as BehaviourTreeNode.EyesTreeNode.LevelCompare;
                if (c5 != null) { Add(found, (float)(int)c5.levelType, "EyesTree.LevelCompare(" + c5.levelType + ")"); continue; }
                var c6 = n as BehaviourTreeNode.GuardianNode.StageTwoCondition;
                if (c6 != null) { Add(found, maxHP * (c6.isFirstBattle ? 0.6f : 0.5f), "Guardian.StageTwoCondition"); continue; }
                var sub = n as BehaviourTreeNode.GeneralNode.SubTreeNode;
                if (sub != null) CollectTree(sub.targetTree, b, attr, maxHP, found, seen, depth + 1);
            }
        }

        public override string Describe()
        {
            var sb = new StringBuilder();
            sb.Append("boss=").Append(boss.name).Append(" type=").Append(boss.GetType().Name).Append(" phases=").Append(Count).Append(" cuts=");
            for (int i = 0; i < cuts.Length; i++)
            {
                if (i > 0) sb.Append('>');
                sb.Append(F(cuts[i]));
                if (stateCut[i]) sb.Append('*');
            }
            sb.Append(" from=").Append(sources.Length > 0 ? sources : "-");
            return sb.ToString();
        }

        public override string Label(int i)
        {
            return "hp" + F(Hi(i)) + "-" + F(Lo(i));
        }

        public override string State()
        {
            return BossState(boss);
        }

        public override void Enter(int i)
        {
            if (entered[i] || boss == null || boss.isDead) return;
            // Just under the threshold: the game's conditions compare with < or <=.
            float w = W(i);
            float target = Hi(i) - Mathf.Min(Mathf.Max(0.5f, w * 0.03f), w * 0.25f);
            stateAtEnter[i] = State();
            SetHP(target);
            entered[i] = true;
        }

        public override bool Entered(int i)
        {
            if (i == 0) return true;
            if (!entered[i]) return false;
            return !stateCut[i] || State() != stateAtEnter[i];
        }

        public override void Hold(int i)
        {
            if (boss == null || boss.isDead || !boss.gameObject.activeInHierarchy) return;
            float w = W(i);
            float floor = Lo(i) + w * 0.3f;
            if (boss.HP < floor) SetHP(Lo(i) + w * 0.7f);
        }

        public override bool Kill()
        {
            if (boss == null) return true;
            if (boss.isDead) return true;
            if (!boss.enableHurt) return false;
            var queen = boss as QueenCore;
            var king = boss as KingCore;
            if (queen != null && queen.king != null) king = queen.king;
            if (king != null && !king.isDead && king.enableHurt) king.Hurt(king.HP + 1f, Vector2.zero, 0f, null);
            if (!boss.isDead) boss.Hurt(boss.HP + 1f, Vector2.zero, 0f, null);
            return boss.isDead;
        }

        public override Transform Focus()
        {
            return boss != null ? boss.transform : null;
        }

        // Sets the boss's HP, and the HP of the core it shares HP with. KingCore.Update takes what the King lost since
        // its last frame off the Queen too, so lowering the King's HP lowers both; a raise is written to both.
        void SetHP(float v)
        {
            var king = boss as KingCore;
            var queen = boss as QueenCore;
            if (queen != null) king = queen.king;
            if (king != null && king.queen != null)
            {
                float kingBefore = king.HP;
                king.HP = v;
                king.queen.HP = v < kingBefore ? v + (kingBefore - v) : v;
                return;
            }
            boss.HP = v;
        }
    }

    sealed class WormStageDriver : FightPhaseDriver
    {
        readonly List<PlagueRootBodyManager> worms;
        readonly int[] stages;  // descending
        readonly HashSet<PlagueRootBodyManager> killRequested = new HashSet<PlagueRootBodyManager>();

        WormStageDriver(List<PlagueRootBodyManager> worms, int[] stages)
        {
            this.worms = worms;
            this.stages = stages;
        }

        public static WormStageDriver Plan()
        {
            var worms = new List<PlagueRootBodyManager>();
            foreach (var w in Object.FindObjectsByType<PlagueRootBodyManager>(FindObjectsSortMode.InstanceID))
                AddWithChildren(w, worms);
            if (worms.Count == 0) return null;
            var st = new List<int>();
            foreach (var w in worms)
                if (!st.Contains(w.stage)) st.Add(w.stage);
            st.Sort((a, b) => b.CompareTo(a));
            return new WormStageDriver(worms, st.ToArray());
        }

        static void AddWithChildren(PlagueRootBodyManager w, List<PlagueRootBodyManager> all)
        {
            if (w == null || all.Contains(w)) return;
            all.Add(w);
            if (w.children != null)
                foreach (var c in w.children) AddWithChildren(c, all);
        }

        public override int Count { get { return stages.Length; } }

        public override string Describe()
        {
            var sb = new StringBuilder();
            sb.Append("boss=PlagueRoot type=WormStages phases=").Append(Count).Append(" worms=");
            for (int i = 0; i < worms.Count; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(worms[i].name).Append(":s").Append(worms[i].stage).Append(":hp").Append(F(worms[i].HP));
            }
            return sb.ToString();
        }

        public override string Label(int i)
        {
            return "stage" + stages[i];
        }

        public override string State()
        {
            var sb = new StringBuilder();
            foreach (var w in worms)
            {
                if (w == null || !w.gameObject.activeInHierarchy || w.isDead) continue;
                if (sb.Length > 0) sb.Append('+');
                sb.Append('s').Append(w.stage);
            }
            return sb.Length > 0 ? sb.ToString() : "-";
        }

        public override void Enter(int i)
        {
            // Kill the live worms of every earlier stage; their death splits them (the Dead node spawns the children).
            foreach (var w in worms)
            {
                if (w == null || w.isDead || !w.gameObject.activeInHierarchy || w.stage <= stages[i]) continue;
                if (!w.enableHurt) continue;  // under water or in a cut-off: next frame
                if (killRequested.Add(w))
                    Debug.Log("RUB_BENCH_PHASE kill worm " + w.name + " stage=" + w.stage + " hp=" + F(w.HP) + " at f=" + Time.frameCount);
                w.Hurt(w.HP + 1f, Vector2.zero, 0f, null);
            }
        }

        public override bool Entered(int i)
        {
            bool any = false;
            foreach (var w in worms)
            {
                if (w == null || w.isDead || !w.gameObject.activeInHierarchy) continue;
                if (w.stage > stages[i]) return false;
                if (w.stage == stages[i]) any = true;
            }
            return any;
        }

        public override bool Kill()
        {
            bool all = true;
            foreach (var w in worms)
            {
                if (w == null || w.isDead || !w.gameObject.activeInHierarchy) continue;
                all = false;
                if (!w.enableHurt) continue;
                if (killRequested.Add(w))
                    Debug.Log("RUB_BENCH_PHASE kill worm " + w.name + " stage=" + w.stage + " hp=" + F(w.HP) + " at f=" + Time.frameCount);
                w.Hurt(w.HP + 1f, Vector2.zero, 0f, null);
            }
            return all;
        }

        public override Transform Focus()
        {
            foreach (var w in worms)
                if (w != null && w.gameObject.activeInHierarchy) return w.transform;
            return null;
        }

        public override void Hold(int i)
        {
            foreach (var w in worms)
            {
                if (w == null || w.isDead || !w.gameObject.activeInHierarchy || w.stage > stages[i]) continue;
                float max = w.enemyAttr != null && w.enemyAttr.maxHP > 0 ? w.enemyAttr.maxHP : 0f;
                if (max > 0f && w.HP < max * 0.3f) w.HP = max * 0.7f;
            }
        }
    }
}
