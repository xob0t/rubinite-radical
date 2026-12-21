// PS Vita Low-preset cosmetic pruning & ParkCosmeticScripts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//   - tools/downgrade/compat/Low.cs     (Low-preset cosmetic renderer, camera & particle pruning)
//
// Runs on Assembly-CSharp.dll (3 sites, idempotent):
//   1. ApplicationCore.Awake    -> RubCompat.VitaLowCuts.Install()
//   2. EyeMoveController.Update -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;
//   3. MoveOnWaterFX.Update     -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaLowCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaLowCuts";

    static readonly string[][] CosmeticFrameMethods =
    {
        new[] { "EyeMoveController", "Update" },
        new[] { "MoveOnWaterFX", "Update" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaLowCuts: unexpected module " + module.Name);
            return 0;
        }

        TypeReference compatTypeRef = PassHelpers.FindOrMakeCompatType(module, "VitaLowCuts");

        int sites = 0;
        sites += PassHelpers.PatchApplicationCoreInstall(module, compatTypeRef, "VitaLowCuts", "VITALOW: ApplicationCore.Awake -> Install()", log, errors);
        sites += PatchParkCosmeticScripts(module, compatTypeRef, log, errors);
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static MethodReference MakeCompat(TypeReference compatTypeRef, string name, TypeReference ret, params TypeReference[] ptypes) { return PassHelpers.MakeCompatMethod(compatTypeRef, name, ret, ptypes); }
    static void Prepend(MethodDefinition method, params Instruction[] ins) { PassHelpers.Prepend(method, ins); }
    static TypeReference FindCoreType(ModuleDefinition module, string ns, string name) { return PassHelpers.FindTypeRef(module, ns, name); }

    static int PatchParkCosmeticScripts(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference mbRef = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        if (mbRef == null) { errors.Add("VitaLowCuts: UnityEngine.MonoBehaviour ref not found"); return 0; }
        MethodReference parkFn = MakeCompat(compat, "ParkCosmetic", module.TypeSystem.Boolean, mbRef);
        int n = 0;
        for (int i = 0; i < CosmeticFrameMethods.Length; i++)
        {
            string typeName = CosmeticFrameMethods[i][0];
            string methodName = CosmeticFrameMethods[i][1];
            TypeDefinition t = module.GetType(typeName);
            if (t == null) { errors.Add("VitaLowCuts: type " + typeName + " not found"); continue; }
            if (t.Methods.Any(m => (m.Name == "OnEnable" || m.Name == "OnDisable") && !m.HasParameters))
            {
                errors.Add("VitaLowCuts: " + typeName + " has OnEnable/OnDisable (refusing to park)");
                continue;
            }
            MethodDefinition method = t.Methods.FirstOrDefault(m => m.Name == methodName && !m.HasParameters && m.HasBody && !m.IsStatic);
            if (method == null) { errors.Add("VitaLowCuts: " + typeName + "." + methodName + " not found"); continue; }
            if (HasCallTo(method, "ParkCosmetic")) continue;
            Instruction first = method.Body.Instructions[0];
            Prepend(method,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, parkFn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            log.Add("VITALOW: " + typeName + "." + methodName + " -> ParkCosmetic");
            n++;
        }
        return n;
    }
}
