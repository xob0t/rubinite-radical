// Diagnostics (`exact` and `seed` in the plan): the real game's side of RubTrace's RUBINITE_TRACE_EXACT and
// RUBINITE_SEED_ON_LOAD (recovered/compat/RubTrace.cs). Every FixedUpdate and frame (the Driver's LateUpdate), a
// RUB_DET line with the same fields, in the same format, to <out>/det.log; tools/reference-capture/det_compare.py lines
// a run up with Radical's radical.log. `seed <scene> <n>` calls UnityEngine.Random.InitState(n) when the scene first
// loads: Unity seeds Random from the clock at start-up, so without it two runs of the real game pick differently
// wherever the game draws from Random.
using System;
using System.IO;
using System.Text;
using UnityEngine;

namespace RefCapture
{
    internal static class ExactTrace
    {
        static StreamWriter file;
        static bool seeded;

        static void Write(string line)
        {
            try
            {
                if (file == null) file = new StreamWriter(System.IO.Path.Combine(Capture.Plan.Out, "det.log"), false) { AutoFlush = false };
                file.WriteLine(line);
                if (Time.frameCount % 50 == 0) file.Flush();
            }
            catch (Exception e) { Capture.Log("exact trace failed: " + e.Message); }
        }

        // `overlaplog`: every Collider2D.Overlap(ContactFilter2D, List<Collider2D>) in the frame window, with its results
        // in order (a script that acts on each overlap, as ColliderTrigger does, depends on both).
        internal static void PatchOverlap(HarmonyLib.Harmony h)
        {
            var m = HarmonyLib.AccessTools.Method(typeof(Collider2D), "Overlap",
                new[] { typeof(ContactFilter2D), typeof(System.Collections.Generic.List<Collider2D>) });
            if (m == null) { Capture.Log("overlaplog: no Collider2D.Overlap(ContactFilter2D, List)"); return; }
            h.Patch(m, postfix: new HarmonyLib.HarmonyMethod(typeof(ExactTrace).GetMethod(nameof(OverlapPostfix),
                System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic)));
            Capture.Log("overlaplog: patched Collider2D.Overlap");
        }

        static void OverlapPostfix(Collider2D __instance, System.Collections.Generic.List<Collider2D> results, int __result)
        {
            int f = Time.frameCount;
            if (f < Capture.Plan.OverlapFrom || f > Capture.Plan.OverlapTo) return;
            var sb = new StringBuilder("RUB_OVL f=").Append(f).Append(' ').Append(__instance.name).Append('#')
                .Append(__instance.GetInstanceID()).Append(" at ").Append(__instance.bounds.center.x.ToString("F3")).Append(',')
                .Append(__instance.bounds.center.y.ToString("F3")).Append(" rb=").Append(__instance.attachedRigidbody != null ? __instance.attachedRigidbody.name : "-")
                .Append(" n=").Append(__result).Append(':');
            for (int i = 0; i < results.Count; i++)
                sb.Append(' ').Append(results[i] != null ? results[i].name + "/" + (results[i].attachedRigidbody != null ? results[i].attachedRigidbody.name : "-")
                    + (results[i].isTrigger ? "(t)" : "") : "null");
            Write(sb.ToString());
        }

        internal static void Flush()
        {
            try { file?.Flush(); } catch { }
        }

        internal static void SceneLoaded(string scene, int count)
        {
            if (Capture.Plan.Exact)
            {
                Write("RUB_DET load scene=" + scene + " f=" + Time.frameCount + " t=" + Time.time.ToString("R"));
                Flush();
            }
            if (seeded || Capture.Plan.SeedScene != scene || count != 1) return;
            seeded = true;
            UnityEngine.Random.InitState(Capture.Plan.SeedValue);
            Capture.Log("seed: Random.InitState(" + Capture.Plan.SeedValue + ") at the load of " + scene + ", f=" + Time.frameCount);
        }

        // RubTrace.DetLine's fields and format.
        internal static void Line(string phase)
        {
            var rs = UnityEngine.Random.state;
            float probe = UnityEngine.Random.value;
            UnityEngine.Random.state = rs;
            var sb = new StringBuilder(256);
            sb.Append("RUB_DET ").Append(phase).Append(" f=").Append(Time.frameCount).Append(" t=").Append(Time.time.ToString("R"))
              .Append(" dt=").Append(Time.deltaTime.ToString("R")).Append(" ut=").Append(Time.unscaledTime.ToString("R"))
              .Append(" td=").Append(Time.timeAsDouble.ToString("R")).Append(" ftd=").Append(Time.fixedTimeAsDouble.ToString("R"))
              .Append(" ft=").Append(Time.fixedTime.ToString("R")).Append(" fdt=").Append(Time.fixedDeltaTime.ToString("R"))
              .Append(" ts=").Append(Time.timeScale.ToString("R")).Append(" rnd=").Append(probe.ToString("R"));
            PlayerCore player = null;
            try { player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null; } catch (Exception) { }
            if (player != null)
            {
                Vector3 p = player.transform.position;
                sb.Append(" pl=").Append(p.x.ToString("R")).Append(',').Append(p.y.ToString("R"));
                var rb = player.GetComponent<Rigidbody2D>();
                if (rb != null) sb.Append(" plv=").Append(rb.linearVelocity.x.ToString("R")).Append(',').Append(rb.linearVelocity.y.ToString("R"));
                sb.Append(" php=").Append(player.HP.ToString("R")).Append(" st=").Append(player.state);
            }
            LevelManager level = null;
            try { level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null; } catch (Exception) { }
            if (level != null && level.boss != null)
            {
                Vector3 b = level.boss.transform.position;
                sb.Append(" boss=").Append(b.x.ToString("R")).Append(',').Append(b.y.ToString("R")).Append(" bhp=").Append(level.boss.HP.ToString("R"));
                var brb = level.boss.GetComponent<Rigidbody2D>();
                if (brb != null) sb.Append(" bv=").Append(brb.linearVelocity.x.ToString("R")).Append(',').Append(brb.linearVelocity.y.ToString("R"));
                var bbt = level.boss.GetComponent<BehaviourTreeComponent>();
                if (bbt != null && bbt.tree != null && bbt.tree.CurrentNodes != null)
                {
                    sb.Append(" node=");
                    foreach (var n in bbt.tree.CurrentNodes) sb.Append(n != null ? n.GetType().Name : "null").Append(';');
                }
            }
            if (phase == "late")
            {
                // Every playing PlayableDirector's time: when a Timeline starts advancing and stops.
                foreach (var d in UnityEngine.Object.FindObjectsByType<UnityEngine.Playables.PlayableDirector>(FindObjectsSortMode.InstanceID))
                    if (d.state == UnityEngine.Playables.PlayState.Playing)
                        sb.Append(" dir:").Append(d.name.Replace(' ', '_')).Append('=').Append(d.time.ToString("R"));
            }
            Write(sb.ToString());
        }
    }
}
