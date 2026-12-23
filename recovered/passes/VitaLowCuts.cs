// PS Vita Low-preset cosmetic pruning, ParkCosmeticScripts, & universal Object.Instantiate Cecil pass
// (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//   - tools/downgrade/compat/Low.cs     (Low-preset cosmetic renderer, camera & particle pruning)
//
// Dispatches by types present in `module` (all idempotent):
//   - Assembly-CSharp.dll (49 sites):
//       1. ApplicationCore.Awake    -> RubCompat.VitaLowCuts.Install()
//       2. EyeMoveController.Update -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;
//       3. MoveOnWaterFX.Update     -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;
//       4-49. All 46 UnityEngine.Object.Instantiate calls -> RubCompat.VitaLowCuts.Instantiate(...)
//   - Assembly-CSharp-firstpass.dll (5 sites):
//       All 5 UnityEngine.Object.Instantiate calls -> RubCompat.VitaLowCuts.Instantiate(...)
//   - PugTool.dll (1 site):
//       All 1 UnityEngine.Object.Instantiate calls -> RubCompat.VitaLowCuts.Instantiate(...)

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
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isFirstpass = module.GetType("_2dxFX_GrassFXManager") != null || module.GetType("DemoShooting") != null;
        bool isPugTool = module.GetType("PugTool.Unity.Singleton.SingletonPrefab`1") != null;
        if (!isMain && !isFirstpass && !isPugTool)
        {
            errors.Add("VitaLowCuts: unexpected module " + module.Name);
            return 0;
        }

        TypeReference compatTypeRef = PassHelpers.FindOrMakeCompatType(module, "VitaLowCuts");

        int sites = 0;
        if (isMain)
        {
            sites += PassHelpers.PatchApplicationCoreInstall(module, compatTypeRef, "VitaLowCuts", "VITALOW: ApplicationCore.Awake -> Install()", log, errors);
            sites += PatchParkCosmeticScripts(module, compatTypeRef, log, errors);
            sites += PatchEllipseParticleCountControl(module, compatTypeRef, log, errors);
            sites += PatchAllInstantiateCalls(module, compatTypeRef, 46, log, errors);
        }
        else if (isFirstpass)
        {
            sites += PatchAllInstantiateCalls(module, compatTypeRef, 5, log, errors);
        }
        else if (isPugTool)
        {
            sites += PatchAllInstantiateCalls(module, compatTypeRef, 1, log, errors);
        }
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static MethodReference MakeCompat(TypeReference compatTypeRef, string name, TypeReference ret, params TypeReference[] ptypes) { return PassHelpers.MakeCompatMethod(compatTypeRef, name, ret, ptypes); }
    static void Prepend(MethodDefinition method, params Instruction[] ins) { PassHelpers.Prepend(method, ins); }
    static TypeReference FindCoreType(ModuleDefinition module, string ns, string name) { return PassHelpers.FindTypeRef(module, ns, name); }

    static bool IsSupportedInstantiateSignature(MethodReference elem)
    {
        int n = elem.Parameters.Count;
        if (n < 1 || n > 4) return false;
        if (n == 1) return true;
        string p1 = elem.Parameters[1].ParameterType.FullName;
        if (n == 2) return p1 == "UnityEngine.Transform";
        string p2 = elem.Parameters[2].ParameterType.FullName;
        if (n == 3)
            return (p1 == "UnityEngine.Transform" && p2 == "System.Boolean") ||
                   (p1 == "UnityEngine.Vector3" && p2 == "UnityEngine.Quaternion");
        string p3 = elem.Parameters[3].ParameterType.FullName;
        return p1 == "UnityEngine.Vector3" && p2 == "UnityEngine.Quaternion" && p3 == "UnityEngine.Transform";
    }

    static MethodReference MakeInstantiateWrapperRef(
        ModuleDefinition module,
        TypeReference compat,
        MethodReference origCall,
        Dictionary<string, MethodReference> cache)
    {
        var gim = origCall as GenericInstanceMethod;
        MethodReference elem = gim != null ? gim.ElementMethod : origCall;
        if (!IsSupportedInstantiateSignature(elem)) return null;

        string key = (gim != null ? "G:" : "N:") + elem.FullName;
        MethodReference wrapperElem;
        if (!cache.TryGetValue(key, out wrapperElem))
        {
            if (gim != null)
            {
                wrapperElem = new MethodReference("Instantiate", module.TypeSystem.Void, compat) { HasThis = false };
                var gp = new GenericParameter("T", wrapperElem);
                wrapperElem.GenericParameters.Add(gp);
                wrapperElem.ReturnType = gp;
                wrapperElem.Parameters.Add(new ParameterDefinition(gp));
                for (int i = 1; i < elem.Parameters.Count; i++)
                    wrapperElem.Parameters.Add(new ParameterDefinition(elem.Parameters[i].ParameterType));
            }
            else
            {
                wrapperElem = new MethodReference("Instantiate", elem.ReturnType, compat) { HasThis = false };
                for (int i = 0; i < elem.Parameters.Count; i++)
                    wrapperElem.Parameters.Add(new ParameterDefinition(elem.Parameters[i].ParameterType));
            }
            cache[key] = wrapperElem;
        }

        if (gim != null)
        {
            var inst = new GenericInstanceMethod(wrapperElem);
            inst.GenericArguments.Add(gim.GenericArguments[0]);
            return inst;
        }
        return wrapperElem;
    }

    static int PatchAllInstantiateCalls(
        ModuleDefinition module,
        TypeReference compat,
        int expectedSites,
        List<string> log,
        List<string> errors)
    {
        var cache = new Dictionary<string, MethodReference>();
        int patched = 0;
        int alreadyPatched = 0;

        foreach (TypeDefinition type in PassHelpers.AllTypes(module.Types))
        {
            foreach (MethodDefinition method in type.Methods)
            {
                if (!method.HasBody) continue;
                foreach (Instruction ins in method.Body.Instructions)
                {
                    if (ins.OpCode != OpCodes.Call) continue;
                    var mr = ins.Operand as MethodReference;
                    if (mr == null || mr.Name != "Instantiate" || mr.DeclaringType == null) continue;
                    if (mr.DeclaringType.FullName == CompatType)
                    {
                        alreadyPatched++;
                        continue;
                    }
                    if (mr.DeclaringType.FullName != "UnityEngine.Object") continue;

                    MethodReference wrapper = MakeInstantiateWrapperRef(module, compat, mr, cache);
                    if (wrapper == null)
                    {
                        errors.Add("VitaLowCuts: unsupported Object.Instantiate overload " + mr.FullName + " in " + method.FullName);
                        continue;
                    }
                    ins.Operand = wrapper;
                    patched++;
                }
            }
        }

        if (patched > 0)
        {
            if (patched + alreadyPatched != expectedSites)
                errors.Add("VitaLowCuts: expected " + expectedSites + " Object.Instantiate sites in " + module.Name + ", found " + (patched + alreadyPatched));
            else
                log.Add("VITALOW: " + module.Name + " -> redirected " + patched + " Object.Instantiate site(s) to VitaLowCuts.Instantiate");
        }
        else if (alreadyPatched != expectedSites)
        {
            errors.Add("VitaLowCuts: expected " + expectedSites + " Object.Instantiate sites in " + module.Name + ", found " + alreadyPatched + " already patched");
        }
        return patched;
    }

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

    // Scales EllipseParticleCountControl.SetEmission() emission rate dynamically on Vita Low
    // (ldsfld s_Active guard -> zero overhead on PC default; instant revert on A/B toggle).
    static int PatchEllipseParticleCountControl(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("EllipseParticleCountControl");
        if (t == null) { errors.Add("VitaLowCuts: EllipseParticleCountControl not found"); return 0; }
        MethodDefinition setEm = t.Methods.FirstOrDefault(m =>
            m.Name == "SetEmission" && m.Parameters.Count == 1 && !m.IsStatic && m.HasBody);
        if (setEm == null) { errors.Add("VitaLowCuts: EllipseParticleCountControl.SetEmission not found"); return 0; }
        if (HasCallTo(setEm, "ScaleEllipseEmission")) return 0;

        Instruction setConst = null;
        foreach (Instruction ins in setEm.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if ((ins.OpCode == OpCodes.Call || ins.OpCode == OpCodes.Callvirt) && mr != null &&
                mr.Name == "set_constant" && mr.DeclaringType != null &&
                mr.DeclaringType.Name == "MinMaxCurve")
            {
                setConst = ins;
                break;
            }
        }
        if (setConst == null)
        {
            errors.Add("VitaLowCuts: EllipseParticleCountControl.SetEmission missing MinMaxCurve.set_constant");
            return 0;
        }

        FieldReference activeFlag = PassHelpers.MakeCompatBool(module, compat, "s_Active");
        MethodReference scaleFn = MakeCompat(compat, "ScaleEllipseEmission", module.TypeSystem.Single, module.TypeSystem.Single);
        PassHelpers.ExpandShortBranches(setEm.Body);
        ILProcessor il = setEm.Body.GetILProcessor();
        il.InsertBefore(setConst, il.Create(OpCodes.Ldsfld, activeFlag));
        il.InsertBefore(setConst, il.Create(OpCodes.Brfalse, setConst));
        il.InsertBefore(setConst, il.Create(OpCodes.Call, scaleFn));
        log.Add("VITALOW: EllipseParticleCountControl.SetEmission -> ScaleEllipseEmission");
        return 1;
    }
}
