// PS Vita boss-specific performance cuts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf9.cs (WarmGhostPuppets)
//   - tools/downgrade/compat/Perf9.cs   (WarmGhostPuppets)
//
// Runs on Assembly-CSharp.dll (3 sites, idempotent):
//   1. ApplicationCore.Awake             -> RubCompat.VitaBossCuts.Install()
//   2. GhostCore.Init                    -> RubCompat.VitaBossCuts.OnGhostCoreInit(this)
//   3. GhostBullet2.LateUpdate           -> Object.Instantiate<GhostPuppetCore>(orig, pos, rot)
//                                           routed to RubCompat.VitaBossCuts.InstantiateWarmPuppet

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaBossCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaBossCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaBossCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaBossCuts", module, compatRef);

        int sites = 0;
        sites += PatchInstall(module, compatTypeRef, log, errors);
        sites += PatchGhostCoreInit(module, compatTypeRef, log, errors);
        sites += PatchWarmGhostPuppets(module, compatTypeRef, log, errors);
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

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null) { errors.Add("VitaBossCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITABOSS: ApplicationCore.Awake -> Install()");
        return 1;
    }

    static int PatchGhostCoreInit(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition ghost = module.GetType("GhostCore");
        MethodDefinition init = ghost == null ? null : ghost.Methods.FirstOrDefault(m => m.Name == "Init" && !m.HasParameters && m.HasBody);
        if (init == null) { errors.Add("VitaBossCuts: GhostCore.Init not found"); return 0; }
        if (HasCallTo(init, "OnGhostCoreInit")) return 0;
        Prepend(init,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, MakeCompat(compat, "OnGhostCoreInit", module.TypeSystem.Void, ghost)));
        log.Add("VITABOSS: GhostCore.Init -> OnGhostCoreInit");
        return 1;
    }

    static int PatchWarmGhostPuppets(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition bullet = module.GetType("GhostBullet2");
        MethodDefinition late = bullet == null ? null : bullet.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaBossCuts: GhostBullet2.LateUpdate not found"); return 0; }
        if (HasCallTo(late, "InstantiateWarmPuppet")) return 0;

        int n = 0;
        foreach (Instruction ins in late.Body.Instructions)
        {
            var gm = ins.Operand as GenericInstanceMethod;
            if (gm == null || (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt)) continue;
            if (gm.Name != "Instantiate" || gm.DeclaringType.FullName != "UnityEngine.Object") continue;
            if (gm.GenericArguments.Count != 1 || gm.Parameters.Count != 3) continue;
            TypeReference puppetType = gm.GenericArguments[0];
            if (puppetType.Name != "GhostPuppetCore") continue;
            TypeReference vec3Type = gm.Parameters[1].ParameterType;
            TypeReference quatType = gm.Parameters[2].ParameterType;
            ins.OpCode = OpCodes.Call;
            ins.Operand = MakeCompat(compat, "InstantiateWarmPuppet", puppetType, puppetType, vec3Type, quatType);
            n++;
        }
        if (n == 0) errors.Add("VitaBossCuts: GhostBullet2.LateUpdate had no Object.Instantiate<GhostPuppetCore>(orig, pos, rot)");
        else log.Add("VITABOSS: GhostBullet2.LateUpdate -> InstantiateWarmPuppet (" + n + ")");
        return n;
    }
}
