// TEST-ONLY: the phase-complete fight bench's coverage drivers (RubFightBench's phase mode, RADICAL_GAME_BENCH_PHASES;
// docs/vita.md, "Phase-complete fight bench"). Dormant unless the bench runs.
//
// PlayerKit: the bench's player has the whole kit a late-game player has. Every skill flag its actions check is set
// (shoot, special attack, critical strike, the strike skills), and the strike skill is the game's own all-in-one
// (AllInOneStrikeAction: every strike skill loaded in master mode), so each critical strike starts Blood Blade, Blood
// Needle and Detonate Blood together: the heaviest kit the game can draw. The bot drives it through the pad
// (RubFightBench.DriveFight): aim, the special attack (Square while aiming), the critical strike, the charged shot.
//
// Talismans (RUBINITE_BENCH_TALISMANS): all of them by default, past the notch limit (GamePlayCore.LoadTalisman's
// ignoreNotchLimit), so the effects they draw in a fight are in every phase: BloodFire's fire along the critical strike
// (it sets the boss on fire: its Combustion debuff draws Shader Graphs/Fire), BloodFly's flies, DodgeBomb's blasts, the
// Shield, FocusFlower, Wichihat, the projectile talismans. No player has them all at once: the kit is an upper bound.
//
// BossAttackCover: the boss picks its next attack in its behaviour tree's JudgeNode (the first of its conditions, by
// priority, that holds; most hold on a dice roll). Some attacks come round rarely or never in a 30 s phase. In each phase
// segment, when a judge of the boss (or of an enemy it spawned) is about to pick, the bench takes an attack it hasn't seen
// yet in that phase, asks the attack's own condition (a few times: the dice), and if the condition holds, enters it as the
// judge would. An attack whose condition never holds (a distance, an HP band, a state) is left alone, so the boss never
// does what its own code wouldn't. After a forced pick the next one is the boss's own.

using System.Collections.Generic;
using System.Globalization;
using System.Text;
using BehaviourTreeNode;
using BehaviourTreeNode.BaseNode;
using BehaviourTreeNode.GeneralNode;
using PugTool.Unity.Singleton;
using PugTool.Unity.StringList;
using UnityEngine;

namespace RubCompat
{
    sealed class PlayerKit
    {
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        PlayerCore equippedOn;
        GamePlayCore talismansOn;
        public string Talismans = "all";
        StrikeSkillActionBase allInOne;
        bool loggedMissing;

        // Per segment: how often the player entered each state the kit drives, and how long Blood Blade was up.
        readonly Dictionary<PlayerCore.State, int> entries = new Dictionary<PlayerCore.State, int>();
        PlayerCore.State lastState;
        public int Crits, Charged;
        public float BladeSeconds, NeedleSeconds;
        bool wasCharging;

        static readonly PlayerCore.State[] Logged =
        {
            PlayerCore.State.Aiming, PlayerCore.State.CriticalStrike, PlayerCore.State.SpecialAttack, PlayerCore.State.SpecialAttack_Reflect,
            PlayerCore.State.DetonateBlood, PlayerCore.State.Shoot, PlayerCore.State.PerfectDashing,
            PlayerCore.State.GrabAttackCounter, PlayerCore.State.CounterShot,
        };

        static void Grant(GameFlagBool flag)
        {
            if (flag != null && !flag.GetValue()) flag.SetValue(true, "RubFightBench");
        }

        static bool Wanted(string spec, TalismanData d)
        {
            if (spec == "all") return true;
            string n = (d.prefab != null ? d.prefab.name : "") + "|" + d.DataId + "|" + d.DisplayName;
            foreach (string w in spec.Split(','))
            {
                string t = w.Trim();
                if (t.Length > 0 && n.IndexOf(t, System.StringComparison.OrdinalIgnoreCase) >= 0) return true;
            }
            return false;
        }

        void EquipTalismans(GamePlayCore gp)
        {
            if (gp == null || talismansOn == gp) return;
            talismansOn = gp;
            string spec = (Talismans ?? "all").Trim();
            if (spec.Length == 0 || spec == "none") return;
            var names = new StringBuilder();
            int n = 0;
            foreach (TalismanData d in SingletonScriptableObject<TalismanDataOverview>.Instance.GetAllData())
            {
                if (d == null || d.prefab == null || !Wanted(spec, d)) continue;
                bool have = false;
                foreach (var t in gp.equippedTalismanList)
                    if (t != null && t.talismanData == d) { have = true; break; }
                if (!have)
                {
                    try { gp.LoadTalisman(d, true); }
                    catch (System.Exception e) { Debug.Log("RUB_BENCH_KIT talisman " + d.prefab.name + " failed: " + e.Message); continue; }
                }
                n++;
                // The save's equip flag too (its slot, from 1), as the game's equip menu sets it: some checks read it
                // (FocusItem.IsSpecialStrikeAngleEquipped). The bench's saves are sandboxed.
                if (d.isEquipped != null && d.isEquipped.GetValue() <= 0) d.isEquipped.SetValue(n, "RubFightBench");
                if (names.Length > 0) names.Append(',');
                names.Append(d.prefab.name).Append(':').Append(d.expendNotche);
            }
            Debug.Log("RUB_BENCH_KIT talismans " + n + " (" + gp.talismanNotches + " notches, the save's limit " +
                      (gp.talismanNotchesMax != null ? gp.talismanNotchesMax.GetValue().ToString(Inv) : "-") + "): " + names);
        }

        // Every frame in a fight: grants the skills once per player, equips the talismans once per scene, and keeps the
        // all-in-one strike skill equipped (PlayerCore.Init re-reads the equipped skill; forcedStrikeSkillId wins over
        // it, as StrikeSkillMaster_Talisman does it).
        public void Ensure(GamePlayCore gp, PlayerCore p)
        {
            if (p == null) return;
            EquipTalismans(gp);
            if (equippedOn != p)
            {
                equippedOn = p;
                allInOne = null;
                if (p.shootAction != null) Grant(p.shootAction.hasSkill);
                if (p.specialAttackAction != null) Grant(p.specialAttackAction.hasSkill);
                if (p.criticalStrikeAction != null)
                {
                    Grant(p.criticalStrikeAction.hasSkill);
                    p.criticalStrikeAction.OnDoEffect += OnCrit;
                }
                if (p.bloodBladeAction != null) Grant(p.bloodBladeAction.hasSkill);
                if (p.bloodNeedleAction != null) Grant(p.bloodNeedleAction.hasSkill);
                var names = new StringBuilder();
                if (p.strikeSkillActions != null)
                    foreach (var s in p.strikeSkillActions)
                    {
                        if (s == null) continue;
                        var det = s as DetonateBloodAction;
                        if (det != null) Grant(det.hasSkill);
                        if (s is AllInOneStrikeAction) allInOne = s;
                        if (names.Length > 0) names.Append(',');
                        names.Append(s.GetType().Name);
                    }
                Debug.Log("RUB_BENCH_KIT skills granted; strike skills " + names + "; all-in-one " +
                          (allInOne != null ? allInOne.strikeSkillName.Id : "missing"));
            }
            if (allInOne == null)
            {
                if (!loggedMissing) Debug.Log("RUB_BENCH_KIT no AllInOneStrikeAction: the equipped strike skill stays");
                loggedMissing = true;
                return;
            }
            string id = allInOne.strikeSkillName.Id;
            if (p.forcedStrikeSkillId != id || p.currentStrikeSkillAction != allInOne)
            {
                p.forcedStrikeSkillId = id;
                p.ChangeStrikeSkill();
                Debug.Log("RUB_BENCH_KIT strike skill " + id + " at f=" + Time.frameCount);
            }
        }

        void OnCrit()
        {
            Crits++;
        }

        // A phase whose strikes haven't landed by 12 s (a boss that dodges or shields them, a target the aim doesn't
        // take): the strike's effect as a landed strike starts it (CriticalStrikeAction.OnDoEffect with the boss as
        // its target: Blood Blade, Blood Needle, the BloodBlade talisman), so the strike skills are in every phase.
        public void ForceStrikeEffect(PlayerCore p, EnemyCoreBase boss)
        {
            if (p == null || p.criticalStrikeAction == null || p.criticalStrikeAction.OnDoEffect == null) return;
            FocusItem f = boss != null ? boss.focusItem : null;
            if (f == null && boss != null) f = boss.GetComponentInChildren<FocusItem>();
            if (f == null) return;
            FocusItem keep = p.criticalStrikeAction.target;
            p.criticalStrikeAction.target = f;
            Debug.Log("RUB_BENCH_KIT no strike landed in 12 s: the strike's effect on " + f.name + " at f=" + Time.frameCount);
            try { p.criticalStrikeAction.OnDoEffect(); }
            catch (System.Exception e) { Debug.Log("RUB_BENCH_KIT strike effect failed: " + e.Message); }
            if (keep != null) p.criticalStrikeAction.target = keep;
        }

        // Every frame of a measured segment.
        public void Track(PlayerCore p, float dt)
        {
            if (p == null) return;
            if (p.state != lastState)
            {
                int n;
                entries.TryGetValue(p.state, out n);
                entries[p.state] = n + 1;
                lastState = p.state;
            }
            if (p.bloodBladeAction != null && p.bloodBladeAction.isBloodBlade) BladeSeconds += dt;
            if (p.bloodNeedleAction != null && p.bloodNeedleAction.isBloodNeedle) NeedleSeconds += dt;
            bool charging = p.shootAction != null && p.shootAction.performingChargeShooting;
            if (charging && !wasCharging) Charged++;
            wasCharging = charging;
        }

        public void ResetSegment()
        {
            entries.Clear();
            Crits = Charged = 0;
            BladeSeconds = NeedleSeconds = 0f;
        }

        // " kit=crit:3,special:4,... blade_s=12.0 needle_s=11.5" for the RUB_PERF_SEG line.
        public string Describe()
        {
            var sb = new StringBuilder(" kit=");
            sb.Append("strikes:").Append(Crits).Append(",charged:").Append(Charged);
            foreach (var s in Logged)
            {
                int n;
                entries.TryGetValue(s, out n);
                sb.Append(',').Append(s.ToString()).Append(':').Append(n);
            }
            sb.Append(" blade_s=").Append(BladeSeconds.ToString("F1", Inv));
            sb.Append(" needle_s=").Append(NeedleSeconds.ToString("F1", Inv));
            return sb.ToString();
        }
    }

    sealed class BossAttackCover
    {
        const int Tries = 6;

        sealed class Attack
        {
            public ConditionNode cond;
            public string label;
            public string owner;
            public int natural, forced, probes;
        }

        readonly Dictionary<ConditionNode, Attack> attacks = new Dictionary<ConditionNode, Attack>();
        readonly List<Attack> order = new List<Attack>();
        // A judge's pick is seen as its condition's child becoming current.
        readonly Dictionary<Node, List<Attack>> byChild = new Dictionary<Node, List<Attack>>();
        readonly HashSet<Node> current = new HashSet<Node>();
        readonly HashSet<Node> previous = new HashSet<Node>();
        readonly List<BehaviourTreeComponent> comps = new List<BehaviourTreeComponent>();
        // After a forced pick the next judge to come up picks on its own (it stays in naturalJudges while current).
        bool skipNextJudge;
        readonly HashSet<JudgeNode> naturalJudges = new HashSet<JudgeNode>();
        readonly List<JudgeNode> drop = new List<JudgeNode>();
        int forcedTotal;

        static string Clean(Object o)
        {
            if (o == null) return "-";
            string n = o.name;
            if (string.IsNullOrEmpty(n)) return o.GetType().Name;
            int i = n.IndexOf("(Clone)", System.StringComparison.Ordinal);
            if (i >= 0) n = n.Substring(0, i);
            return n.Trim().Replace(' ', '_');
        }

        static bool IsEnemy(BehaviourTreeComponent c)
        {
            if (c == null || !c.isActiveAndEnabled || c.tree == null) return false;
            GameObject user = c.tree.user != null ? c.tree.user : c.gameObject;
            return user.GetComponentInParent<EnemyCoreBase>() != null || c.GetComponentInParent<EnemyCoreBase>() != null;
        }

        public void BeginPhase()
        {
            foreach (var a in order) a.natural = a.forced = a.probes = 0;
            skipNextJudge = false;
            naturalJudges.Clear();
            justForced = null;
        }

        // Every frame of the fight, before the boss's own Update (RubFightBench runs at execution order -29000). With
        // force, a judge about to pick may be given an attack not seen yet in this phase.
        public void Update(bool force)
        {
            previous.Clear();
            foreach (var n in current) previous.Add(n);
            current.Clear();
            comps.Clear();
            comps.AddRange(BehaviourTreeComponent.ActiveComponents);
            foreach (var c in comps)
            {
                if (!IsEnemy(c)) continue;
                if (Visit(c.tree, force, 0, Clean(c.gameObject))) force = false;
            }
            foreach (var n in current)
            {
                if (previous.Contains(n)) continue;
                List<Attack> l;
                if (!byChild.TryGetValue(n, out l)) continue;
                // The forced pick's child, entered this frame: counted already.
                if (justForced != null && justForced.cond.child == n)
                {
                    justForced = null;
                    continue;
                }
                // A child shared by two conditions is credited to the first.
                l[0].natural++;
            }
            drop.Clear();
            foreach (var j in naturalJudges) if (!current.Contains(j)) drop.Add(j);
            foreach (var j in drop) naturalJudges.Remove(j);
        }

        Attack justForced;

        // Returns true when it forced a pick.
        bool Visit(BehaviourTree t, bool force, int depth, string owner)
        {
            if (t == null || depth > 4) return false;
            IReadOnlyList<Node> cur = t.CurrentNodes;
            if (cur == null) return false;
            for (int i = 0; i < cur.Count; i++)
            {
                Node n = cur[i];
                if (n == null) continue;
                current.Add(n);
                var sub = n as SubTreeNode;
                if (sub != null)
                {
                    if (Visit(sub.targetTree, force, depth + 1, owner)) return true;
                    continue;
                }
                var judge = n as JudgeNode;
                if (judge == null || judge.conditionNodes == null) continue;
                Register(judge, owner);
                if (!force || naturalJudges.Contains(judge)) continue;
                if (skipNextJudge && !previous.Contains(judge))
                {
                    skipNextJudge = false;
                    naturalJudges.Add(judge);
                    continue;
                }
                if (TryForce(t, i, judge)) return true;
            }
            return false;
        }

        // "Cond>ApproachPlayer>Attack4": the condition and the actions it leads to, up to the next branch, so the
        // attack is named and not only the walk to it.
        static string Chain(ConditionNode c)
        {
            var sb = new StringBuilder(Clean(c));
            Node n = c.child;
            for (int i = 0; i < 4 && n != null; i++)
            {
                sb.Append('>').Append(Clean(n));
                if (n is JudgeNode || n is EndNode || n is SubTreeNode) break;
                var act = n as ActionNode;
                if (act == null) break;
                n = act.child;
            }
            return sb.ToString();
        }

        void Register(JudgeNode judge, string owner)
        {
            foreach (var e in judge.conditionNodes)
            {
                ConditionNode c = e.Item1;
                if (c == null || attacks.ContainsKey(c)) continue;
                // A condition straight back to a judge (a wait, a re-check) isn't an attack.
                Node child = c.child;
                if (child == null || child is JudgeNode) continue;
                var a = new Attack { cond = c, owner = owner, label = Chain(c) };
                attacks[c] = a;
                order.Add(a);
                List<Attack> l;
                if (!byChild.TryGetValue(child, out l)) byChild[child] = l = new List<Attack>();
                l.Add(a);
            }
        }

        bool TryForce(BehaviourTree t, int index, JudgeNode judge)
        {
            for (int k = 0; k < judge.conditionNodes.Count; k++)
            {
                var e = judge.conditionNodes[k];
                Attack a;
                if (e.Item1 == null || !attacks.TryGetValue(e.Item1, out a)) continue;
                // DefaultCondition is an always-true else fallback: forcing it overrides higher-priority state gates
                // (e.g. Nestling's IsShieldModeComdition -> RollAttack -> HurtWallAttack). Let JudgeNode pick it naturally.
                if (e.Item1 is DefaultCondition) continue;
                if (a.natural > 0 || a.forced > 0) continue;
                bool holds = false;
                for (int r = 0; r < Tries && !holds; r++)
                {
                    a.probes++;
                    holds = e.Item1.Condition();
                }
                if (!holds) continue;
                a.forced++;
                forcedTotal++;
                justForced = a;
                skipNextJudge = true;
                Debug.Log("RUB_BENCH_ATTACK force " + a.owner + " " + a.label + " at f=" + Time.frameCount);
                if (e.Item2 == null)
                {
                    t.SwitchNode(index, e.Item1);
                    return true;
                }
                // The condition is in a sub-tree's judge: enter the sub-tree (its start runs straight into the judge),
                // then pick the condition there.
                t.SwitchNode(index, e.Item2);
                EnterInSubTree(e.Item2.targetTree, e.Item1, 0);
                return true;
            }
            return false;
        }

        static void EnterInSubTree(BehaviourTree t, ConditionNode cond, int depth)
        {
            if (t == null || depth > 4 || t.CurrentNodes == null) return;
            for (int i = 0; i < t.CurrentNodes.Count; i++)
            {
                var judge = t.CurrentNodes[i] as JudgeNode;
                if (judge == null) continue;
                if (judge.conditionNodes == null || judge.conditionNodes.Count == 0) judge.SetConditionNodes();
                foreach (var e in judge.conditionNodes)
                {
                    if (e.Item1 != cond) continue;
                    if (e.Item2 == null)
                    {
                        t.SwitchNode(i, cond);
                        return;
                    }
                    t.SwitchNode(i, e.Item2);
                    EnterInSubTree(e.Item2.targetTree, cond, depth + 1);
                    return;
                }
            }
        }

        // One line per phase segment: each attack the judges offered, how often the boss picked it and the bench forced
        // it, and the ones whose condition never held when asked.
        public string Describe(string phase)
        {
            int seen = 0;
            var sb = new StringBuilder();
            foreach (var a in order) if (a.natural + a.forced > 0) seen++;
            sb.Append("RUB_BENCH_ATTACKS phase=").Append(phase).Append(" seen=").Append(seen).Append('/').Append(order.Count)
              .Append(" forced_total=").Append(forcedTotal).Append(" |");
            foreach (var a in order)
            {
                sb.Append(' ').Append(a.owner).Append(':').Append(a.label).Append('=').Append(a.natural);
                if (a.forced > 0) sb.Append("+f").Append(a.forced);
                else if (a.natural == 0 && a.probes > 0) sb.Append("(never_held/").Append(a.probes).Append(')');
                else if (a.natural == 0) sb.Append("(not_offered)");
            }
            return sb.ToString();
        }
    }
}
