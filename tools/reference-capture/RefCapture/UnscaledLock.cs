// Frame-locked unscaled time for the game's managed code (docs/reference-capture.md, "Time").
//
// Time.captureFramerate fixes Time.deltaTime only: Time.unscaledDeltaTime, unscaledTime(AsDouble) and
// realtimeSinceStartup(AsDouble) follow the wall clock, which the frame cap holds near the capture rate but which runs
// ahead on every slow frame (a scene load, a shot). Radical's RADICAL_FIXED_DT gives all of them the virtual clock: frame
// N is N / fps seconds. These properties are engine internal calls, which Harmony can't patch, but every managed read
// of them is an IL call. Once the first scene has loaded, Patch() rewrites those calls, in every loaded assembly but the
// runtime's, Harmony's, this one's and UnityEngine.CoreModule (where Time lives), to the frame-locked values below.
// Native readers (an Animator or ParticleSystem on unscaled time) still see the wall clock: the Driver measures that
// drift and logs it with each shot.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using UnityEngine;

namespace RefCapture
{
    public static class UnscaledLock
    {
        static float step = 0.02f;
        static readonly Dictionary<MethodInfo, MethodInfo> map = new Dictionary<MethodInfo, MethodInfo>();

        // Frame N of the capture (frame 0 = GameStartup's first) is N / fps seconds; its delta 1 / fps (0 at frame 0).
        public static float UnscaledDeltaTime() => Capture.CurrentFrame() > 0 ? step : 0f;
        public static float UnscaledTime() => Math.Max(0, Capture.CurrentFrame()) * step;
        public static double UnscaledTimeAsDouble() => Math.Max(0, Capture.CurrentFrame()) * (double)step;

        static readonly string[] Skip = { "mscorlib", "System", "Mono.", "netstandard", "0Harmony", "HarmonyLib", "RefCapture",
                                          "UnityEngine.CoreModule", "MonoMod", "Unity.Burst.Unsafe" };

        static bool Skipped(string name)
        {
            foreach (string s in Skip)
                if (name == s || name.StartsWith(s + ".", StringComparison.Ordinal) || (s.EndsWith(".") && name.StartsWith(s, StringComparison.Ordinal)))
                    return true;
            return false;
        }

        // Rewrites the calls; returns how many methods were patched. Runs after the first scene has loaded (the
        // properties' internal calls are bound by then, see Capture.Now()).
        internal static int Patch(Harmony h, int fps)
        {
            step = 1f / fps;
            void Add(string property, string replacement)
            {
                MethodInfo get = typeof(Time).GetProperty(property, BindingFlags.Public | BindingFlags.Static)?.GetGetMethod();
                if (get != null) map[get] = typeof(UnscaledLock).GetMethod(replacement, BindingFlags.Public | BindingFlags.Static);
            }
            Add("unscaledDeltaTime", nameof(UnscaledDeltaTime));
            Add("unscaledTime", nameof(UnscaledTime));
            Add("unscaledTimeAsDouble", nameof(UnscaledTimeAsDouble));
            Add("realtimeSinceStartup", nameof(UnscaledTime));
            Add("realtimeSinceStartupAsDouble", nameof(UnscaledTimeAsDouble));

            var transpiler = new HarmonyMethod(typeof(UnscaledLock).GetMethod(nameof(Transpiler), BindingFlags.Static | BindingFlags.NonPublic));
            int patched = 0, generic = 0, failed = 0;
            var perAssembly = new List<string>();
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                string name = asm.GetName().Name;
                if (Skipped(name) || asm.IsDynamic) continue;
                int before = patched;
                foreach (MethodBase m in Readers(asm))
                {
                    if (m.ContainsGenericParameters || (m.DeclaringType != null && m.DeclaringType.ContainsGenericParameters))
                    {
                        generic++;
                        continue;
                    }
                    try { h.Patch(m, transpiler: transpiler); patched++; }
                    catch (Exception e) { failed++; Capture.Log("unscaled lock: " + m.DeclaringType + "." + m.Name + ": " + e.Message); }
                }
                if (patched > before) perAssembly.Add(name + " " + (patched - before));
            }
            Capture.Log("unscaled lock: " + patched + " method(s) read unscaled time frame-locked (" +
                        string.Join(", ", perAssembly.ToArray()) + "); " + generic + " generic one(s) left on the wall clock, " +
                        failed + " failed");
            return patched;
        }

        // The methods of `asm` whose IL calls one of the properties.
        static IEnumerable<MethodBase> Readers(Assembly asm)
        {
            Type[] types;
            try { types = asm.GetTypes(); }
            catch (ReflectionTypeLoadException e) { types = e.Types; }
            const BindingFlags all = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;
            var resolved = new Dictionary<int, bool>();  // per assembly: does this call token name one of the properties
            foreach (Type t in types)
            {
                if (t == null) continue;
                var methods = new List<MethodBase>();
                try { methods.AddRange(t.GetMethods(all)); methods.AddRange(t.GetConstructors(all)); }
                catch { continue; }
                foreach (MethodBase m in methods)
                {
                    byte[] il;
                    try { il = m.GetMethodBody()?.GetILAsByteArray(); }
                    catch { continue; }
                    if (il == null) continue;
                    bool reads = false;
                    for (int i = 0; i + 4 < il.Length && !reads; i++)
                    {
                        if (il[i] != 0x28 && il[i] != 0x6F) continue;  // call, callvirt (a stray byte only costs a lookup)
                        int token = BitConverter.ToInt32(il, i + 1);
                        int table = token >> 24;
                        if (table != 0x0A && table != 0x06) continue;  // MemberRef, MethodDef
                        if (!resolved.TryGetValue(token, out bool hit))
                        {
                            try { hit = m.Module.ResolveMethod(token) is MethodInfo mi && map.ContainsKey(mi); }
                            catch { hit = false; }
                            resolved[token] = hit;
                        }
                        reads = hit;
                    }
                    if (reads) yield return m;
                }
            }
        }

        static IEnumerable<CodeInstruction> Transpiler(IEnumerable<CodeInstruction> instructions)
        {
            foreach (CodeInstruction ci in instructions)
            {
                if ((ci.opcode == OpCodes.Call || ci.opcode == OpCodes.Callvirt) && ci.operand is MethodInfo mi &&
                    map.TryGetValue(mi, out MethodInfo locked))
                {
                    ci.opcode = OpCodes.Call;
                    ci.operand = locked;
                }
                yield return ci;
            }
        }
    }
}
