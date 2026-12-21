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

        TypeReference compatTypeRef = PassHelpers.FindOrMakeCompatType(module, "VitaRenderCuts");

        int sites = 0;
        if (isMain)
            sites += PassHelpers.PatchApplicationCoreInstall(module, compatTypeRef, "VitaRenderCuts", "VITARENDER: ApplicationCore.Awake -> Install()", log, errors);
        if (isFirstpass)
            sites += PatchGrassManagerRebuild(module, compatTypeRef, log, errors);
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static MethodReference MakeCompat(TypeReference compatTypeRef, string name, TypeReference ret, params TypeReference[] ptypes) { return PassHelpers.MakeCompatMethod(compatTypeRef, name, ret, ptypes); }
    static void Prepend(MethodDefinition method, params Instruction[] ins) { PassHelpers.Prepend(method, ins); }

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

            PassHelpers.ExpandShortBranches(caller.Body);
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
