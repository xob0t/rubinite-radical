// PS Vita UpdateHub & Camera.main cache Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf.cs (HubManyUpdates, CacheCameraMain)
//
// Runs on Assembly-CSharp.dll and Assembly-CSharp-firstpass.dll (idempotent):
//   - ApplicationCore.Awake -> RubCompat.VitaHubCuts.Install()
//   - HubManyUpdates: folds the 3 purely visual/UI many-instance Update/LateUpdate classes
//     (_2dxFX_GrassFX, BlendModes.BlendModeEffect, CanvasIdleDisabler) into RubCompat.VitaHubCuts
//     (cached per-instance Action delegate field to avoid pooled re-enable allocations, plus
//     MarkStarted hook on classes with Start() so first-frame Start-before-Update ordering matches Radical).
//     Gameplay/trigger/RNG classes from the old port (ColliderTrigger, BrokenExplosion, BezierPoint,
//     AroundPoint, NestlingLavas, VariableString/Int/Bool) are intentionally excluded because reordering
//     them relative to PlayerCore/boss Update() alters trigger timing and RNG order.
//   - CacheCameraMain: routes all 52 UnityEngine.Camera::get_main() calls to RubCompat.VitaHubCuts.MainCamera().
//
// Must run AFTER VitaScriptCuts in game-pack.json so VitaScriptCuts patches CanvasIdleDisabler.LateUpdate
// and BlendModeEffect.LateUpdate before HubManyUpdates renames them to RubHubLateUpdate.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaHubCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaHubCuts";

    static readonly string[][] HubbedFrameMethods =
    {
        new[] { "_2dxFX_GrassFX", "Update" },
        new[] { "BlendModes.BlendModeEffect", "LateUpdate" },
        new[] { "CanvasIdleDisabler", "LateUpdate" },
    };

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
        sites += PatchHubManyUpdates(module, compatTypeRef, log, errors);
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

    static TypeReference FindTypeRef(ModuleDefinition module, string ns, string name)
    {
        foreach (TypeReference tr in module.GetTypeReferences())
            if (tr.Namespace == ns && tr.Name == name) return tr;
        return null;
    }

    static MethodDefinition EnsureEnableMethod(ModuleDefinition module, TypeDefinition type, string name)
    {
        MethodDefinition m = type.Methods.FirstOrDefault(x => x.Name == name && !x.HasParameters && !x.IsStatic);
        if (m != null) return m;
        m = new MethodDefinition(name, MethodAttributes.Private | MethodAttributes.HideBySig, module.TypeSystem.Void);
        m.Body.GetILProcessor().Emit(OpCodes.Ret);
        type.Methods.Add(m);
        return m;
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

    static MethodReference FindActionCtor(ModuleDefinition module, out TypeReference actionTypeRef)
    {
        actionTypeRef = FindTypeRef(module, "System", "Action");
        if (actionTypeRef == null)
        {
            AssemblyNameReference corlib = module.AssemblyReferences
                .FirstOrDefault(r => string.Equals(r.Name, "mscorlib", StringComparison.OrdinalIgnoreCase))
                ?? module.AssemblyReferences.FirstOrDefault(r => string.Equals(r.Name, "netstandard", StringComparison.OrdinalIgnoreCase));
            actionTypeRef = new TypeReference("System", "Action", module, corlib);
        }
        var ctor = new MethodReference(".ctor", module.TypeSystem.Void, actionTypeRef) { HasThis = true };
        ctor.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));
        ctor.Parameters.Add(new ParameterDefinition(module.TypeSystem.IntPtr));
        return ctor;
    }

    static int PatchHubManyUpdates(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference mbRef = FindTypeRef(module, "UnityEngine", "MonoBehaviour");
        if (mbRef == null)
        {
            errors.Add("VitaHubCuts: UnityEngine.MonoBehaviour ref not found in " + module.Name);
            return 0;
        }

        TypeReference actionTypeRef;
        MethodReference actionCtor = FindActionCtor(module, out actionTypeRef);

        MethodReference hubAdd = MakeCompat(compat, "HubAdd", module.TypeSystem.Void,
            mbRef, actionTypeRef, module.TypeSystem.Int32, module.TypeSystem.Boolean);
        MethodReference hubRemove = MakeCompat(compat, "HubRemove", module.TypeSystem.Void,
            mbRef, module.TypeSystem.Int32);
        MethodReference hubMarkStarted = MakeCompat(compat, "HubMarkStarted", module.TypeSystem.Void,
            mbRef, module.TypeSystem.Int32);

        int count = 0;
        for (int p = 0; p < HubbedFrameMethods.Length; p++)
        {
            string typeName = HubbedFrameMethods[p][0];
            string frame = HubbedFrameMethods[p][1];
            TypeDefinition type = module.GetType(typeName);
            if (type == null) continue;

            string renamed = "RubHub" + frame;
            if (type.Methods.Any(m => m.Name == renamed && !m.HasParameters && !m.IsStatic))
                continue; // idempotent

            MethodDefinition method = type.Methods.SingleOrDefault(m => m.Name == frame && !m.HasParameters && !m.IsStatic);
            if (method == null || !method.HasBody || method.ReturnType.FullName != "System.Void")
            {
                errors.Add("VitaHubCuts: " + typeName + "." + frame + " not found");
                continue;
            }
            if (method.IsVirtual || type.HasGenericParameters ||
                type.CustomAttributes.Any(a => a.AttributeType.Name == "DefaultExecutionOrder"))
            {
                log.Add("VITAHUB: skipped " + typeName + "." + frame + " (virtual/generic/order)");
                continue;
            }

            bool baseConflict = false;
            for (TypeReference b = type.BaseType; b != null; )
            {
                TypeDefinition based = b.Resolve();
                if (based == null || based.FullName.StartsWith("UnityEngine.", StringComparison.Ordinal)) break;
                if (based.Methods.Any(m => !m.HasParameters && (m.Name == frame || m.Name == "OnEnable" || m.Name == "OnDisable")))
                {
                    baseConflict = true;
                    break;
                }
                b = based.BaseType;
            }
            if (baseConflict)
            {
                log.Add("VITAHUB: skipped " + typeName + "." + frame + " (base class conflict)");
                continue;
            }

            method.Name = renamed;
            int kind = frame == "Update" ? 0 : 1;

            // Cache the Action delegate in a private field so pooled re-enables allocate zero garbage.
            string fieldName = kind == 0 ? "__rubHubUpdateAct" : "__rubHubLateAct";
            FieldDefinition actField = type.Fields.FirstOrDefault(f => f.Name == fieldName);
            if (actField == null)
            {
                actField = new FieldDefinition(fieldName, FieldAttributes.Private | FieldAttributes.NotSerialized, actionTypeRef);
                type.Fields.Add(actField);
            }

            MethodDefinition start = type.Methods.FirstOrDefault(m => m.Name == "Start" && !m.HasParameters && !m.IsStatic && m.HasBody);
            bool needsStart = start != null;

            MethodDefinition onEnable = EnsureEnableMethod(module, type, "OnEnable");
            if (!HasCallTo(onEnable, "HubAdd"))
            {
                Instruction callAdd = Instruction.Create(OpCodes.Ldarg_0);
                Prepend(onEnable,
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, actField),
                    Instruction.Create(OpCodes.Brtrue, callAdd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldftn, method),
                    Instruction.Create(OpCodes.Newobj, actionCtor),
                    Instruction.Create(OpCodes.Stfld, actField),
                    callAdd,
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, actField),
                    Instruction.Create(OpCodes.Ldc_I4, kind),
                    Instruction.Create(needsStart ? OpCodes.Ldc_I4_1 : OpCodes.Ldc_I4_0),
                    Instruction.Create(OpCodes.Call, hubAdd));
            }

            MethodDefinition onDisable = EnsureEnableMethod(module, type, "OnDisable");
            if (!HasCallTo(onDisable, "HubRemove"))
            {
                Prepend(onDisable,
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldc_I4, kind),
                    Instruction.Create(OpCodes.Call, hubRemove));
            }

            if (needsStart && !HasCallTo(start, "HubMarkStarted"))
            {
                Prepend(start,
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldc_I4, kind),
                    Instruction.Create(OpCodes.Call, hubMarkStarted));
            }

            log.Add("VITAHUB: " + typeName + "." + frame + " -> " + renamed + (needsStart ? " (with Start)" : ""));
            count++;
        }
        return count;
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
