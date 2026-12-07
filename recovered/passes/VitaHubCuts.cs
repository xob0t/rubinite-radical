// PS Vita per-frame Camera.main cache Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf.cs (CacheCameraMain)
//
// Runs on Assembly-CSharp.dll and Assembly-CSharp-firstpass.dll (idempotent):
//   - ApplicationCore.Awake -> RubCompat.VitaHubCuts.Install()
//   - CacheCameraMain: routes all 52 UnityEngine.Camera::get_main() calls
//     (51 in Assembly-CSharp.dll, 1 in Assembly-CSharp-firstpass.dll) to RubCompat.VitaHubCuts.MainCamera().
//
// Note: UpdateHub (HubManyUpdates) is intentionally omitted here because eliminating native->managed
// Update/LateUpdate crossings requires build-time method renaming, which cannot be runtime-gated off on PC
// without per-target pass filtering in Radical's game-pack.json pipeline.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaHubCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaHubCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isFirstpass = module.GetType("BlendModes.BlendModeEffect") != null;
        if (!isMain && !isFirstpass)
        {
            errors.Add("VitaHubCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaHubCuts", module, compatRef);

        int sites = 0;
        if (isMain)
            sites += PatchInstall(module, compatTypeRef, log, errors);
        sites += PatchCacheCameraMain(module, compatTypeRef, log, errors);
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName)
    {
        if (method == null || !method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == methodName && mr.DeclaringType != null && mr.DeclaringType.FullName == CompatType)
                return true;
        }
        return false;
    }

    static MethodReference MakeCompat(
        TypeReference compatTypeRef,
        string name,
        TypeReference ret,
        params TypeReference[] ptypes)
    {
        var mr = new MethodReference(name, ret, compatTypeRef) { HasThis = false };
        for (int i = 0; i < ptypes.Length; i++)
            mr.Parameters.Add(new ParameterDefinition(ptypes[i]));
        return mr;
    }

    static void ExpandShortBranches(MethodBody body)
    {
        foreach (Instruction ins in body.Instructions)
        {
            if (ins.OpCode == OpCodes.Br_S) ins.OpCode = OpCodes.Br;
            else if (ins.OpCode == OpCodes.Brfalse_S) ins.OpCode = OpCodes.Brfalse;
            else if (ins.OpCode == OpCodes.Brtrue_S) ins.OpCode = OpCodes.Brtrue;
            else if (ins.OpCode == OpCodes.Beq_S) ins.OpCode = OpCodes.Beq;
            else if (ins.OpCode == OpCodes.Bge_S) ins.OpCode = OpCodes.Bge;
            else if (ins.OpCode == OpCodes.Bgt_S) ins.OpCode = OpCodes.Bgt;
            else if (ins.OpCode == OpCodes.Ble_S) ins.OpCode = OpCodes.Ble;
            else if (ins.OpCode == OpCodes.Blt_S) ins.OpCode = OpCodes.Blt;
            else if (ins.OpCode == OpCodes.Bne_Un_S) ins.OpCode = OpCodes.Bne_Un;
            else if (ins.OpCode == OpCodes.Bge_Un_S) ins.OpCode = OpCodes.Bge_Un;
            else if (ins.OpCode == OpCodes.Bgt_Un_S) ins.OpCode = OpCodes.Bgt_Un;
            else if (ins.OpCode == OpCodes.Ble_Un_S) ins.OpCode = OpCodes.Ble_Un;
            else if (ins.OpCode == OpCodes.Blt_Un_S) ins.OpCode = OpCodes.Blt_Un;
            else if (ins.OpCode == OpCodes.Leave_S) ins.OpCode = OpCodes.Leave;
        }
    }

    static void Prepend(MethodDefinition method, params Instruction[] ins)
    {
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        Instruction first = method.Body.Instructions[0];
        for (int i = 0; i < ins.Length; i++)
            il.InsertBefore(first, ins[i]);
    }

    static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
    {
        foreach (TypeDefinition t in types)
        {
            yield return t;
            foreach (TypeDefinition n in AllTypes(t.NestedTypes))
                yield return n;
        }
    }

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null) { errors.Add("VitaHubCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITAHUB: ApplicationCore.Awake -> Install()");
        return 1;
    }

    static int PatchCacheCameraMain(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        MethodReference cached = null;
        int count = 0;
        foreach (TypeDefinition type in AllTypes(module.Types))
        {
            foreach (MethodDefinition method in type.Methods.Where(m => m.HasBody))
            {
                foreach (Instruction call in method.Body.Instructions)
                {
                    var called = call.Operand as MethodReference;
                    if ((call.OpCode != OpCodes.Call && call.OpCode != OpCodes.Callvirt) ||
                        called == null || called.Name != "get_main" ||
                        called.DeclaringType == null || called.DeclaringType.FullName != "UnityEngine.Camera")
                        continue;
                    if (cached == null)
                        cached = MakeCompat(compat, "MainCamera", called.ReturnType);
                    call.OpCode = OpCodes.Call;
                    call.Operand = cached;
                    count++;
                }
            }
        }
        if (count > 0) log.Add("VITAHUB: Camera.get_main -> MainCamera (" + count + " sites in " + module.Name + ")");
        return count;
    }
}
