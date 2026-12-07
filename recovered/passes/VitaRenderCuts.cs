// PS Vita Render cuts (ShareGrass) Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/Render.cs (ShareGrass)
//
// Dispatches by types present in `module` (idempotent):
//   - Assembly-CSharp.dll:           ApplicationCore.Awake -> RubCompat.VitaRenderCuts.Install()
//   - Assembly-CSharp-firstpass.dll: _2dxFX_GrassFXManager.Update ->
//                                    if (RubCompat.VitaRenderCuts.ConsumeGrassRebuild()) RebuildPrimary();
//                                    _2dxFX_GrassFXManager.{Register,Unregister} ->
//                                    if (!RubCompat.VitaRenderCuts.DeferGrassRebuild()) RebuildPrimary();
//                                    _2dxFX_GrassFX.OnDisable ->
//                                    if (RubCompat.VitaRenderCuts.ShouldSkipGrassDisable()) return;

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaRenderCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaRenderCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isFirstpass = module.GetType("_2dxFX_GrassFXManager") != null;
        if (!isMain && !isFirstpass)
        {
            errors.Add("VitaRenderCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaRenderCuts", module, compatRef);

        int sites = 0;
        if (isMain)
            sites += PatchInstall(module, compatTypeRef, log, errors);
        if (isFirstpass)
            sites += PatchGrassManagerRebuild(module, compatTypeRef, log, errors);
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
        if (awake == null) { errors.Add("VitaRenderCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITARENDER: ApplicationCore.Awake -> Install()");
        return 1;
    }

    static int PatchGrassManagerRebuild(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition mgr = module.GetType("_2dxFX_GrassFXManager");
        MethodDefinition upd = mgr == null ? null : mgr.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        MethodDefinition rebuild = mgr == null ? null : mgr.Methods.FirstOrDefault(m => m.Name == "RebuildPrimary" && m.IsStatic && !m.HasParameters && m.HasBody);
        if (upd == null || rebuild == null)
        {
            errors.Add("VitaRenderCuts: _2dxFX_GrassFXManager.Update or RebuildPrimary not found");
            return 0;
        }

        int patched = 0;
        if (!HasCallTo(upd, "ConsumeGrassRebuild"))
        {
            MethodReference consume = MakeCompat(compat, "ConsumeGrassRebuild", module.TypeSystem.Boolean);
            Instruction first = upd.Body.Instructions[0];
            Prepend(upd,
                Instruction.Create(OpCodes.Call, consume),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Call, rebuild));
            log.Add("VITARENDER: _2dxFX_GrassFXManager.Update -> ConsumeGrassRebuild/RebuildPrimary");
            patched++;
        }

        MethodReference defer = MakeCompat(compat, "DeferGrassRebuild", module.TypeSystem.Boolean);
        string[] deferredCallers = { "Register", "Unregister" };
        for (int c = 0; c < deferredCallers.Length; c++)
        {
            string mname = deferredCallers[c];
            MethodDefinition caller = mgr.Methods.FirstOrDefault(m => m.Name == mname && m.IsStatic && m.HasBody);
            if (caller == null)
            {
                errors.Add("VitaRenderCuts: _2dxFX_GrassFXManager." + mname + " not found");
                continue;
            }
            if (HasCallTo(caller, "DeferGrassRebuild")) continue;

            Instruction callRebuild = null;
            foreach (Instruction ins in caller.Body.Instructions)
            {
                var mr = ins.Operand as MethodReference;
                if (ins.OpCode == OpCodes.Call && mr != null && mr.Name == "RebuildPrimary" &&
                    mr.DeclaringType != null && mr.DeclaringType.FullName == "_2dxFX_GrassFXManager")
                {
                    callRebuild = ins;
                    break;
                }
            }
            if (callRebuild == null || callRebuild.Next == null)
            {
                errors.Add("VitaRenderCuts: RebuildPrimary call not found in _2dxFX_GrassFXManager." + mname);
                continue;
            }

            ExpandShortBranches(caller.Body);
            Instruction after = callRebuild.Next;
            callRebuild.OpCode = OpCodes.Call;
            callRebuild.Operand = defer;
            ILProcessor il = caller.Body.GetILProcessor();
            Instruction br = Instruction.Create(OpCodes.Brtrue, after);
            Instruction call = Instruction.Create(OpCodes.Call, rebuild);
            il.InsertAfter(callRebuild, br);
            il.InsertAfter(br, call);
            log.Add("VITARENDER: _2dxFX_GrassFXManager." + mname + " -> DeferGrassRebuild");
            patched++;
        }

        TypeDefinition grass = module.GetType("_2dxFX_GrassFX");
        MethodDefinition onDisable = grass == null ? null : grass.Methods.FirstOrDefault(m => m.Name == "OnDisable" && !m.HasParameters && m.HasBody);
        if (onDisable == null)
        {
            errors.Add("VitaRenderCuts: _2dxFX_GrassFX.OnDisable not found");
        }
        else if (!HasCallTo(onDisable, "ShouldSkipGrassDisable"))
        {
            MethodReference skipDisable = MakeCompat(compat, "ShouldSkipGrassDisable", module.TypeSystem.Boolean);
            Instruction first = onDisable.Body.Instructions[0];
            Prepend(onDisable,
                Instruction.Create(OpCodes.Call, skipDisable),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            log.Add("VITARENDER: _2dxFX_GrassFX.OnDisable -> ShouldSkipGrassDisable");
            patched++;
        }

        return patched;
    }
}
