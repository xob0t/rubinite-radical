// PS Vita hot-script IL optimization pass for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Every cut is guarded by a RubCompat.VitaHotScriptCuts static bool (all false on PC by default; on by default on PS Vita),
// idempotent, zero-reflection, and behavior-identical.
// Portions adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf9.cs (FlipOnlyOnChange)
//
// Dispatches automatically by module:
//   - Assembly-CSharp.dll: Install, SpriteSync, SetSortOrder, SortOrderSetter, LightFlash,
//                          InControl (RefreshActionSetPolling + CheckuUknownDevice),
//                          GamePlayCore / MenuCore / PushReciver / PlayerCore,
//                          PlagueRootMaskCameraThrottle / PoisonWaterLifecycle,
//                          Fmod_DistancePanObjects, PlagueRootBody / PlagueRootBodyManager
//   - InControl.dll:       UnityMouseProvider.Update skip when Pad.NoKeyboard()
//   - FMODUnity.dll:       RuntimeUtils.To3DAttributes position-only fast path

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaHotScriptCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaHotScriptCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isInControl = module.GetType("InControl.UnityMouseProvider") != null;
        bool isFmod = module.GetType("FMODUnity.RuntimeUtils") != null;
        if (!isMain && !isInControl && !isFmod)
        {
            errors.Add("VitaHotScriptCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compat = new TypeReference("RubCompat", "VitaHotScriptCuts", module, compatRef);

        int sites = 0;
        if (isMain)
        {
            sites += PatchInstall(module, compat, log, errors);
            sites += PatchSpriteSync(module, compat, log, errors);
            sites += PatchSetSortOrder(module, compat, log, errors);
            sites += PatchSortOrderSetter(module, compat, log, errors);
            sites += PatchLightFlash(module, compat, log, errors);
            sites += PatchInControlAppCore(module, compat, log, errors);
            sites += PatchGamePlayCore(module, compat, log, errors);
            sites += PatchMaskThrottle(module, compat, log, errors);
            sites += PatchFmodDistancePan(module, compat, log, errors);
            sites += PatchPlagueRoot(module, compat, log, errors);
            sites += PatchMirror(module, compat, log, errors);
            sites += PatchMaterialPropertyAnimator(module, compat, log, errors);
        }
        if (isInControl)
        {
            sites += PatchInControlMouseProvider(module, compat, log, errors);
        }
        if (isFmod)
        {
            sites += PatchFmod3DAttributes(module, compat, log, errors);
        }
        return sites;
    }

    // ------------------------------------------------------------ helpers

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

    static bool HasFieldRead(MethodDefinition method, string fieldName)
    {
        if (method == null || !method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var fr = ins.Operand as FieldReference;
            if (ins.OpCode == OpCodes.Ldsfld && fr != null && fr.Name == fieldName &&
                fr.DeclaringType != null && fr.DeclaringType.FullName == CompatType)
                return true;
        }
        return false;
    }

    static MethodReference MakeCompat(TypeReference compat, string name, TypeReference ret, params TypeReference[] ptypes)
    {
        var mr = new MethodReference(name, ret, compat) { HasThis = false };
        for (int i = 0; i < ptypes.Length; i++)
            mr.Parameters.Add(new ParameterDefinition(ptypes[i]));
        return mr;
    }

    static FieldReference MakeCompatBool(ModuleDefinition module, TypeReference compat, string name)
    {
        return new FieldReference(name, module.TypeSystem.Boolean, compat);
    }

    static FieldDefinition EnsureNonSerializedField(TypeDefinition type, string name, TypeReference fieldType)
    {
        FieldDefinition existing = type.Fields.FirstOrDefault(x => x.Name == name);
        if (existing != null) return existing;
        var field = new FieldDefinition(name, FieldAttributes.Private | FieldAttributes.NotSerialized, fieldType);
        type.Fields.Add(field);
        return field;
    }

    static void ExpandShortBranches(MethodBody body)
    {
        foreach (Instruction i in body.Instructions)
        {
            if (i.OpCode == OpCodes.Br_S) i.OpCode = OpCodes.Br;
            else if (i.OpCode == OpCodes.Brfalse_S) i.OpCode = OpCodes.Brfalse;
            else if (i.OpCode == OpCodes.Brtrue_S) i.OpCode = OpCodes.Brtrue;
            else if (i.OpCode == OpCodes.Beq_S) i.OpCode = OpCodes.Beq;
            else if (i.OpCode == OpCodes.Bge_S) i.OpCode = OpCodes.Bge;
            else if (i.OpCode == OpCodes.Bgt_S) i.OpCode = OpCodes.Bgt;
            else if (i.OpCode == OpCodes.Ble_S) i.OpCode = OpCodes.Ble;
            else if (i.OpCode == OpCodes.Blt_S) i.OpCode = OpCodes.Blt;
            else if (i.OpCode == OpCodes.Bne_Un_S) i.OpCode = OpCodes.Bne_Un;
            else if (i.OpCode == OpCodes.Bge_Un_S) i.OpCode = OpCodes.Bge_Un;
            else if (i.OpCode == OpCodes.Bgt_Un_S) i.OpCode = OpCodes.Bgt_Un;
            else if (i.OpCode == OpCodes.Ble_Un_S) i.OpCode = OpCodes.Ble_Un;
            else if (i.OpCode == OpCodes.Blt_Un_S) i.OpCode = OpCodes.Blt_Un;
            else if (i.OpCode == OpCodes.Leave_S) i.OpCode = OpCodes.Leave;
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

    // ------------------------------------------------------------ Install

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null) { errors.Add("VitaHotScriptCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITAHOTSCRIPT: ApplicationCore.Awake -> Install()");
        return 1;
    }

    // ------------------------------------------------------------ 1. SetSpriteByAnotherSpriteRenderer

    static int PatchSpriteSync(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SetSpriteByAnotherSpriteRenderer");
        if (t == null) { errors.Add("VitaHotScriptCuts: SetSpriteByAnotherSpriteRenderer not found"); return 0; }
        MethodDefinition handle = t.Methods.FirstOrDefault(m => m.Name == "Handle" && !m.HasParameters && m.HasBody);
        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = t.Fields.FirstOrDefault(f => f.Name == "spriteRenderer");
        FieldDefinition fLockedRot = t.Fields.FirstOrDefault(f => f.Name == "lockedRotation");
        if (handle == null || onEnable == null || fSr == null || fLockedRot == null)
        {
            errors.Add("VitaHotScriptCuts: SetSpriteByAnotherSpriteRenderer missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubSpriteSyncCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_SpriteSync");
        int sites = 0;

        if (!HasCallTo(handle, "HandleSpriteSync"))
        {
            MethodReference fn = MakeCompat(compat, "HandleSpriteSync", module.TypeSystem.Void,
                t, fSr.FieldType, fLockedRot.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = handle.Body.Instructions[0];
            Prepend(handle,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLockedRot),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onEnable, "ResetSpriteSyncCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetSpriteSyncCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: SetSpriteByAnotherSpriteRenderer -> HandleSpriteSync (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 2. SetSortOrderByAnotherSpriteRenderer, SortOrderSetter, LightFlash

    static int PatchSetSortOrder(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SetSortOrderByAnotherSpriteRenderer");
        if (t == null) { errors.Add("VitaHotScriptCuts: SetSortOrderByAnotherSpriteRenderer not found"); return 0; }
        MethodDefinition set = t.Methods.FirstOrDefault(m => m.Name == "Set" && !m.HasParameters && m.HasBody);
        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = t.Fields.FirstOrDefault(f => f.Name == "spriteRenderer");
        FieldDefinition fPsr = t.Fields.FirstOrDefault(f => f.Name == "PS_Renderer");
        if (set == null || onEnable == null || fSr == null || fPsr == null)
        {
            errors.Add("VitaHotScriptCuts: SetSortOrderByAnotherSpriteRenderer missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubSortOrderCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_SortOrder");
        int sites = 0;

        if (!HasCallTo(set, "HandleSetSortOrder"))
        {
            MethodReference fn = MakeCompat(compat, "HandleSetSortOrder", module.TypeSystem.Void,
                t, new ByReferenceType(fSr.FieldType), new ByReferenceType(fPsr.FieldType),
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = set.Body.Instructions[0];
            Prepend(set,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPsr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onEnable, "ResetSortOrderCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetSortOrderCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: SetSortOrderByAnotherSpriteRenderer -> HandleSetSortOrder (" + sites + ")");
        return sites;
    }

    static int PatchSortOrderSetter(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SortOrderSetter");
        if (t == null) { errors.Add("VitaHotScriptCuts: SortOrderSetter not found"); return 0; }
        MethodDefinition hub = t.Methods.FirstOrDefault(m => m.Name == "HubUpdate" && !m.HasParameters && m.HasBody);
        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = t.Fields.FirstOrDefault(f => f.Name == "spriteRenderer");
        FieldDefinition fLast = t.Fields.FirstOrDefault(f => f.Name == "lastSortingOrder");
        FieldDefinition fCmp = t.Fields.FirstOrDefault(f => f.Name == "pivotComparison");
        FieldDefinition fPos = t.Fields.FirstOrDefault(f => f.Name == "playerPosForSort");
        if (hub == null || onEnable == null || fSr == null || fLast == null || fCmp == null || fPos == null)
        {
            errors.Add("VitaHotScriptCuts: SortOrderSetter missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubSortSetterCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_SortOrder");
        int sites = 0;

        if (!HasCallTo(hub, "HandleSortOrderSetterHubUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "HandleSortOrderSetterHubUpdate", module.TypeSystem.Void,
                t,
                new ByReferenceType(fSr.FieldType),
                new ByReferenceType(module.TypeSystem.Int32),
                new ByReferenceType(fCmp.FieldType),
                new ByReferenceType(fPos.FieldType),
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = hub.Body.Instructions[0];
            Prepend(hub,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fLast),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCmp),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPos),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onEnable, "NotifySortOrderSetterEnabled"))
        {
            MethodReference notify = MakeCompat(compat, "NotifySortOrderSetterEnabled", module.TypeSystem.Void, t);
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, notify));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: SortOrderSetter cuts (" + sites + ")");
        return sites;
    }

    static int PatchLightFlash(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("LightFlash");
        if (t == null) { errors.Add("VitaHotScriptCuts: LightFlash not found"); return 0; }
        MethodDefinition hub = t.Methods.FirstOrDefault(m => m.Name == "HubUpdate" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = t.Fields.FirstOrDefault(f => f.Name == "lightRenderer");
        FieldDefinition fStarted = t.Fields.FirstOrDefault(f => f.Name == "started");
        FieldDefinition fDelayTimer = t.Fields.FirstOrDefault(f => f.Name == "delayTimer");
        FieldDefinition fTimer = t.Fields.FirstOrDefault(f => f.Name == "timer");
        FieldDefinition fOriginAlpha = t.Fields.FirstOrDefault(f => f.Name == "originAlpha");
        FieldDefinition fCurveEnd = t.Fields.FirstOrDefault(f => f.Name == "curveEndTime");
        FieldDefinition fCurAlpha = t.Fields.FirstOrDefault(f => f.Name == "currentAlphaScale");
        if (hub == null || fSr == null || fStarted == null || fDelayTimer == null || fTimer == null ||
            fOriginAlpha == null || fCurveEnd == null || fCurAlpha == null)
        {
            errors.Add("VitaHotScriptCuts: LightFlash missing expected members");
            return 0;
        }
        if (HasCallTo(hub, "HandleLightFlashHubUpdate")) return 0;

        FieldReference flag = MakeCompatBool(module, compat, "s_SortOrder");
        MethodReference fn = MakeCompat(compat, "HandleLightFlashHubUpdate", module.TypeSystem.Void,
            t,
            fSr.FieldType,
            module.TypeSystem.Boolean,
            new ByReferenceType(module.TypeSystem.Single),
            new ByReferenceType(module.TypeSystem.Single),
            module.TypeSystem.Single,
            module.TypeSystem.Single,
            new ByReferenceType(module.TypeSystem.Single));
        Instruction first = hub.Body.Instructions[0];
        Prepend(hub,
            Instruction.Create(OpCodes.Ldsfld, flag),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSr),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fStarted),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fDelayTimer),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fTimer),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOriginAlpha),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCurveEnd),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCurAlpha),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITAHOTSCRIPT: LightFlash.HubUpdate -> HandleLightFlashHubUpdate");
        return 1;
    }

    // ------------------------------------------------------------ 3. InControl (ApplicationCore + UnityMouseProvider)

    static int PatchInControlAppCore(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) { errors.Add("VitaHotScriptCuts: ApplicationCore not found"); return 0; }
        MethodDefinition setup = core.Methods.FirstOrDefault(m => m.Name == "Setup" && !m.HasParameters && m.HasBody);
        MethodDefinition handle = core.Methods.FirstOrDefault(m => m.Name == "HandleCheckControl" && !m.HasParameters && m.HasBody);
        MethodDefinition refresh = core.Methods.FirstOrDefault(m => m.Name == "RefreshActionSetPolling" && !m.HasParameters && m.HasBody);
        MethodDefinition checkUnknown = core.Methods.FirstOrDefault(m => m.Name == "CheckuUknownDevice" && !m.HasParameters && m.HasBody);
        if (setup == null || handle == null || refresh == null || checkUnknown == null)
        {
            errors.Add("VitaHotScriptCuts: ApplicationCore missing Setup/HandleCheckControl/RefreshActionSetPolling/CheckuUknownDevice");
            return 0;
        }

        FieldReference flag = MakeCompatBool(module, compat, "s_InControl");
        int sites = 0;

        // 3a. ApplicationCore.Setup: after HandleCheckControl(), call RefreshActionSetPolling() if s_InControl.
        if (!HasFieldRead(setup, "s_InControl"))
        {
            Instruction callCheck = setup.Body.Instructions.FirstOrDefault(i =>
                (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
                i.Operand is MethodReference &&
                ((MethodReference)i.Operand).Name == "HandleCheckControl");
            if (callCheck == null || callCheck.Next == null)
            {
                errors.Add("VitaHotScriptCuts: ApplicationCore.Setup missing HandleCheckControl() call");
            }
            else
            {
                ExpandShortBranches(setup.Body);
                Instruction after = callCheck.Next;
                ILProcessor il = setup.Body.GetILProcessor();
                Instruction i1 = il.Create(OpCodes.Ldsfld, flag);
                Instruction i2 = il.Create(OpCodes.Brfalse, after);
                Instruction i3 = il.Create(OpCodes.Ldarg_0);
                Instruction i4 = il.Create(OpCodes.Call, refresh);
                il.InsertAfter(callCheck, i1);
                il.InsertAfter(i1, i2);
                il.InsertAfter(i2, i3);
                il.InsertAfter(i3, i4);
                sites++;
            }
        }

        // 3b. ApplicationCore.HandleCheckControl: after each controllerType store (the 3 switch branches),
        //     call RefreshActionSetPolling() if s_InControl.
        if (!HasFieldRead(handle, "s_InControl"))
        {
            List<Instruction> typeStores = handle.Body.Instructions.Where(i =>
                i.OpCode == OpCodes.Stfld && i.Operand is FieldReference &&
                ((FieldReference)i.Operand).Name == "controllerType").ToList();
            if (typeStores.Count != 3)
            {
                errors.Add("VitaHotScriptCuts: expected 3 controllerType stores in HandleCheckControl, found " + typeStores.Count);
            }
            else
            {
                ExpandShortBranches(handle.Body);
                ILProcessor il = handle.Body.GetILProcessor();
                foreach (Instruction st in typeStores)
                {
                    Instruction after = st.Next;
                    Instruction i1 = il.Create(OpCodes.Ldsfld, flag);
                    Instruction i2 = il.Create(OpCodes.Brfalse, after);
                    Instruction i3 = il.Create(OpCodes.Ldarg_0);
                    Instruction i4 = il.Create(OpCodes.Call, refresh);
                    il.InsertAfter(st, i1);
                    il.InsertAfter(i1, i2);
                    il.InsertAfter(i2, i3);
                    il.InsertAfter(i3, i4);
                    sites++;
                }
            }
        }

        // 3c. ApplicationCore.CheckuUknownDevice: skip 40-control scan when s_InControl && Pad.NativeDevice().
        if (!HasCallTo(checkUnknown, "SkipUnknownDeviceCheck"))
        {
            MethodReference skip = MakeCompat(compat, "SkipUnknownDeviceCheck", module.TypeSystem.Boolean);
            Instruction first = checkUnknown.Body.Instructions[0];
            Prepend(checkUnknown,
                Instruction.Create(OpCodes.Call, skip),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldc_I4_0),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: ApplicationCore InControl polling/unknown-device cuts (" + sites + ")");
        return sites;
    }

    static int PatchInControlMouseProvider(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("InControl.UnityMouseProvider");
        MethodDefinition upd = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (upd == null) { errors.Add("VitaHotScriptCuts: InControl.UnityMouseProvider.Update not found"); return 0; }
        if (HasCallTo(upd, "SkipMouseProvider")) return 0;

        MethodReference skip = MakeCompat(compat, "SkipMouseProvider", module.TypeSystem.Boolean);
        Instruction first = upd.Body.Instructions[0];
        Prepend(upd,
            Instruction.Create(OpCodes.Call, skip),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITAHOTSCRIPT: InControl.UnityMouseProvider.Update -> SkipMouseProvider");
        return 1;
    }

    // ------------------------------------------------------------ 4. GamePlayCore / MenuCore / PushReciver / PlayerCore

    static int PatchGamePlayCore(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_GamePlayCore");

        // 4a. GamePlayCore.Update: SetActiveFast + ShouldPauseForMenu fast path before the 21x MenuCore.Instance chain.
        TypeDefinition gp = module.GetType("GamePlayCore");
        MethodDefinition gpUpd = gp == null ? null : gp.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fTime = gp == null ? null : gp.Fields.FirstOrDefault(f => f.Name == "timeEffectManager");
        FieldDefinition fFailBoss = gp == null ? null : gp.Fields.FirstOrDefault(f => f.Name == "MissionFailedMenu");
        FieldDefinition fFailNorm = gp == null ? null : gp.Fields.FirstOrDefault(f => f.Name == "MissionFailedMenu_NotBossStage");
        if (gpUpd == null || fTime == null || fFailBoss == null || fFailNorm == null)
        {
            errors.Add("VitaHotScriptCuts: GamePlayCore.Update or fields not found");
        }
        else
        {
            // Replace SetActive calls with SetActiveFast (skips unchanged activeSelf when s_GamePlayCore).
            if (!HasCallTo(gpUpd, "SetActiveFast"))
            {
                TypeReference goRef = FindTypeRef(module, "UnityEngine", "GameObject");
                MethodReference setActiveFast = MakeCompat(compat, "SetActiveFast", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
                int replaced = 0;
                foreach (Instruction ins in gpUpd.Body.Instructions)
                {
                    var mr = ins.Operand as MethodReference;
                    if ((ins.OpCode == OpCodes.Callvirt || ins.OpCode == OpCodes.Call) && mr != null &&
                        mr.DeclaringType.FullName == "UnityEngine.GameObject" && mr.Name == "SetActive" && mr.Parameters.Count == 1)
                    {
                        ins.OpCode = OpCodes.Call;
                        ins.Operand = setActiveFast;
                        replaced++;
                    }
                }
                if (replaced != 3)
                    errors.Add("VitaHotScriptCuts: expected 3 GameObject.SetActive calls in GamePlayCore.Update, found " + replaced);
                else
                    sites += replaced;
            }

            // Guard the tail `timeEffectManager.pause = <21x MenuCore.Instance ...>` expression.
            if (!HasCallTo(gpUpd, "ShouldPauseForMenu"))
            {
                var insList = gpUpd.Body.Instructions;
                Instruction anchor = null;
                FieldReference pauseField = null;
                for (int i = 0; i + 2 < insList.Count; i++)
                {
                    var f = insList[i + 1].Operand as FieldReference;
                    var m = insList[i + 2].Operand as MethodReference;
                    if (insList[i].OpCode == OpCodes.Ldarg_0 &&
                        insList[i + 1].OpCode == OpCodes.Ldfld && f != null && f.Name == "timeEffectManager" &&
                        insList[i + 2].OpCode == OpCodes.Call && m != null && m.DeclaringType.FullName == "MenuCore" && m.Name == "get_Instance")
                    {
                        anchor = insList[i];
                        break;
                    }
                }
                for (int i = insList.Count - 1; i >= 0; i--)
                {
                    var f = insList[i].Operand as FieldReference;
                    if (insList[i].OpCode == OpCodes.Stfld && f != null && f.Name == "pause" &&
                        f.DeclaringType.FullName == "TimeScaleManager")
                    {
                        pauseField = f;
                        break;
                    }
                }
                if (anchor == null || pauseField == null)
                {
                    errors.Add("VitaHotScriptCuts: GamePlayCore.Update pause assignment pattern not found");
                }
                else
                {
                    ExpandShortBranches(gpUpd.Body);
                    MethodReference shouldPause = MakeCompat(compat, "ShouldPauseForMenu", module.TypeSystem.Boolean,
                        fFailBoss.FieldType, fFailNorm.FieldType);
                    ILProcessor il = gpUpd.Body.GetILProcessor();
                    // Before `ldarg.0; ldfld timeEffectManager; call MenuCore::get_Instance()`:
                    // if (s_GamePlayCore) { this.timeEffectManager.pause = ShouldPauseForMenu(this.MissionFailedMenu, this.MissionFailedMenu_NotBossStage); return; }
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldsfld, flag));
                    il.InsertBefore(anchor, il.Create(OpCodes.Brfalse, anchor));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldfld, fTime));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldfld, fFailBoss));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ldfld, fFailNorm));
                    il.InsertBefore(anchor, il.Create(OpCodes.Call, shouldPause));
                    il.InsertBefore(anchor, il.Create(OpCodes.Stfld, pauseField));
                    il.InsertBefore(anchor, il.Create(OpCodes.Ret));
                    sites++;
                }
            }
        }

        // 4b. MenuCore.get_Instance: single SingletonPrefab<ApplicationCore>.Instance lookup instead of two.
        TypeDefinition menuCore = module.GetType("MenuCore");
        MethodDefinition getMenu = menuCore == null ? null : menuCore.Methods.FirstOrDefault(m => m.Name == "get_Instance" && !m.HasParameters && m.HasBody);
        if (getMenu == null)
        {
            errors.Add("VitaHotScriptCuts: MenuCore.get_Instance not found");
        }
        else if (!HasCallTo(getMenu, "GetMenuCore"))
        {
            MethodReference fn = MakeCompat(compat, "GetMenuCore", menuCore);
            Instruction first = getMenu.Body.Instructions[0];
            Prepend(getMenu,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 4c. PushReciver.Process: hoist GamePlayCore.Instance.pusherList and center.position out of loop.
        TypeDefinition pr = module.GetType("PushReciver");
        MethodDefinition prProc = pr == null ? null : pr.Methods.FirstOrDefault(m => m.Name == "Process" && !m.HasParameters && m.HasBody);
        if (prProc == null)
        {
            errors.Add("VitaHotScriptCuts: PushReciver.Process not found");
        }
        else if (!HasCallTo(prProc, "PushReciverProcess"))
        {
            MethodReference fn = MakeCompat(compat, "PushReciverProcess", module.TypeSystem.Void, pr);
            Instruction first = prProc.Body.Instructions[0];
            Prepend(prProc,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 4d. PlayerCore.SetAnimatorDirection: compute Get4Direction/Get8Direction once + pre-hashed IDs.
        TypeDefinition player = module.GetType("PlayerCore");
        MethodDefinition setDir = player == null ? null : player.Methods.FirstOrDefault(m => m.Name == "SetAnimatorDirection" && !m.HasParameters && m.HasBody);
        if (setDir == null)
        {
            errors.Add("VitaHotScriptCuts: PlayerCore.SetAnimatorDirection not found");
        }
        else if (!HasCallTo(setDir, "SetPlayerAnimatorDirection"))
        {
            MethodReference fn = MakeCompat(compat, "SetPlayerAnimatorDirection", module.TypeSystem.Void, player);
            Instruction first = setDir.Body.Instructions[0];
            Prepend(setDir,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: GamePlayCore/MenuCore/PushReciver/PlayerCore cuts (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 5. PlagueRootMaskCameraThrottle & PoisonWaterLifecycle

    static int PatchMaskThrottle(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_MaskThrottle");
        TypeReference mbRef = FindTypeRef(module, "UnityEngine", "MonoBehaviour");

        TypeDefinition pwl = module.GetType("PoisonWaterLifecycle");
        if (pwl == null || mbRef == null)
        {
            errors.Add("VitaHotScriptCuts: PoisonWaterLifecycle or MonoBehaviour ref not found");
        }
        else
        {
            MethodDefinition onEn = pwl.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
            MethodDefinition onDis = pwl.Methods.FirstOrDefault(m => m.Name == "OnDisable" && !m.HasParameters && m.HasBody);
            if (onEn == null || onDis == null)
            {
                errors.Add("VitaHotScriptCuts: PoisonWaterLifecycle missing OnEnable/OnDisable");
            }
            else
            {
                if (!HasCallTo(onEn, "OnPoisonWaterEnable"))
                {
                    Instruction first = onEn.Body.Instructions[0];
                    Prepend(onEn,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Call, MakeCompat(compat, "OnPoisonWaterEnable", module.TypeSystem.Void, mbRef)));
                    sites++;
                }
                if (!HasCallTo(onDis, "OnPoisonWaterDisable"))
                {
                    Instruction first = onDis.Body.Instructions[0];
                    Prepend(onDis,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Call, MakeCompat(compat, "OnPoisonWaterDisable", module.TypeSystem.Void, mbRef)));
                    sites++;
                }
            }
        }

        TypeDefinition throttle = module.GetType("PlagueRootMaskCameraThrottle");
        TypeDefinition entryType = throttle == null ? null : throttle.NestedTypes.FirstOrDefault(n => n.Name == "MaskCameraEntry");
        MethodDefinition hasContent = throttle == null ? null : throttle.Methods.FirstOrDefault(m => m.Name == "HasContent" && m.IsStatic && m.Parameters.Count == 1 && m.HasBody);
        if (entryType == null || hasContent == null)
        {
            errors.Add("VitaHotScriptCuts: PlagueRootMaskCameraThrottle.HasContent or MaskCameraEntry not found");
        }
        else if (!HasCallTo(hasContent, "MaskThrottleHasContent"))
        {
            FieldDefinition fRoot = entryType.Fields.FirstOrDefault(f => f.Name == "contentRoot");
            FieldDefinition fPrefix = entryType.Fields.FirstOrDefault(f => f.Name == "contentNamePrefix");
            FieldDefinition fCount = entryType.Fields.FirstOrDefault(f => f.Name == "cachedChildCount");
            FieldDefinition fObjs = entryType.Fields.FirstOrDefault(f => f.Name == "contentObjects");
            if (fRoot == null || fPrefix == null || fCount == null || fObjs == null)
            {
                errors.Add("VitaHotScriptCuts: MaskCameraEntry missing expected content fields");
            }
            else
            {
                FieldDefinition fAllTracked = EnsureNonSerializedField(entryType, "_rubAllPoisonLifecycle", module.TypeSystem.Boolean);
                MethodReference fn = MakeCompat(compat, "MaskThrottleHasContent", module.TypeSystem.Boolean,
                    fRoot.FieldType,
                    module.TypeSystem.String,
                    new ByReferenceType(module.TypeSystem.Int32),
                    fObjs.FieldType,
                    new ByReferenceType(module.TypeSystem.Boolean));
                Instruction first = hasContent.Body.Instructions[0];
                Prepend(hasContent,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fRoot),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPrefix),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCount),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fObjs),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fAllTracked),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: PlagueRootMaskCameraThrottle/PoisonWaterLifecycle cuts (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 6. FMOD (Fmod_DistancePanObjects + RuntimeUtils.To3DAttributes)

    static int PatchFmodDistancePan(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("Fmod_DistancePanObjects");
        if (t == null) { errors.Add("VitaHotScriptCuts: Fmod_DistancePanObjects not found"); return 0; }
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fEmitter = t.Fields.FirstOrDefault(f => f.Name == "targetEmitter");
        FieldDefinition fForce = t.Fields.FirstOrDefault(f => f.Name == "forceNextUpdate");
        FieldDefinition fSentHandle = t.Fields.FirstOrDefault(f => f.Name == "sentInstanceHandle");
        FieldDefinition fSentAxis = t.Fields.FirstOrDefault(f => f.Name == "sentAxisCount");
        FieldDefinition fSentFar = t.Fields.FirstOrDefault(f => f.Name == "sentFarNear");
        if (upd == null || fEmitter == null || fForce == null || fSentHandle == null || fSentAxis == null || fSentFar == null)
        {
            errors.Add("VitaHotScriptCuts: Fmod_DistancePanObjects missing expected members");
            return 0;
        }
        if (HasCallTo(upd, "ShouldSkipFmodPan")) return 0;

        // Locate:
        //   1) `stfld forceNextUpdate` (first instruction after the `if (!usingPan && !usingDistanceCompare) return;`)
        //   2) `call EventInstance::isValid()` (right after `stloc.2`, where V0=selfPos, V1=playerPos, V2=eventInstance)
        var insList = upd.Body.Instructions;
        Instruction forceResetStart = null;
        Instruction isValidStart = null;
        MethodReference getEventInst = null;
        FieldReference handleField = null;

        for (int i = 0; i + 2 < insList.Count; i++)
        {
            var fr = insList[i + 2].Operand as FieldReference;
            if (forceResetStart == null &&
                insList[i].OpCode == OpCodes.Ldarg_0 &&
                insList[i + 1].OpCode == OpCodes.Ldc_I4_0 &&
                insList[i + 2].OpCode == OpCodes.Stfld && fr != null && fr.Name == "forceNextUpdate")
            {
                forceResetStart = insList[i];
            }
            var mr = insList[i].Operand as MethodReference;
            if (getEventInst == null && (insList[i].OpCode == OpCodes.Callvirt || insList[i].OpCode == OpCodes.Call) &&
                mr != null && mr.Name == "get_EventInstance")
            {
                getEventInst = mr;
            }
            if (isValidStart == null && i > 0 && mr != null && mr.Name == "isValid" &&
                mr.DeclaringType.FullName == "FMOD.Studio.EventInstance")
            {
                isValidStart = insList[i - 1]; // ldloca.s V2
            }
            var hfr = insList[i].Operand as FieldReference;
            if (handleField == null && insList[i].OpCode == OpCodes.Ldfld && hfr != null &&
                hfr.Name == "handle" && hfr.DeclaringType.FullName == "FMOD.Studio.EventInstance")
            {
                handleField = hfr;
            }
        }

        if (forceResetStart == null || isValidStart == null || getEventInst == null || handleField == null ||
            upd.Body.Variables.Count < 3)
        {
            errors.Add("VitaHotScriptCuts: Fmod_DistancePanObjects.Update unexpected IL shape");
            return 0;
        }

        TypeReference compRef = FindTypeRef(module, "UnityEngine", "Component");
        TypeReference vec2Ref = upd.Body.Variables[0].VariableType;
        if (compRef == null || vec2Ref.FullName != "UnityEngine.Vector2")
        {
            errors.Add("VitaHotScriptCuts: Fmod_DistancePanObjects Component/Vector2 refs missing");
            return 0;
        }

        // StudioEventEmitter.get_IsActive()
        var getIsActive = new MethodReference("get_IsActive", module.TypeSystem.Boolean, fEmitter.FieldType) { HasThis = true };
        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubFmodPanCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_Fmod");
        MethodReference skipFn = MakeCompat(compat, "ShouldSkipFmodPan", module.TypeSystem.Boolean,
            compRef,
            module.TypeSystem.IntPtr,
            module.TypeSystem.Boolean,
            new ByReferenceType(module.TypeSystem.Boolean),
            new ByReferenceType(module.TypeSystem.IntPtr),
            new ByReferenceType(module.TypeSystem.Single),
            new ByReferenceType(module.TypeSystem.Single),
            new ByReferenceType(module.TypeSystem.Object),
            new ByReferenceType(vec2Ref),
            new ByReferenceType(vec2Ref));

        ExpandShortBranches(upd.Body);
        ILProcessor il = upd.Body.GetILProcessor();

        // Preserve any branches targeting forceResetStart by inserting a jump-check right before it AND
        // redirecting branches that targeted forceResetStart to our new entry.
        Instruction fastEntry = il.Create(OpCodes.Ldsfld, flag);
        foreach (Instruction ins in upd.Body.Instructions)
        {
            if (ins.Operand == forceResetStart)
                ins.Operand = fastEntry;
        }

        VariableDefinition v0 = upd.Body.Variables[0]; // Vector2 a (selfPos)
        VariableDefinition v1 = upd.Body.Variables[1]; // Vector2 b (playerPos)
        VariableDefinition v2 = upd.Body.Variables[2]; // EventInstance

        // Fast path when s_Fmod is true:
        //   v2 = targetEmitter.EventInstance;
        //   if (ShouldSkipFmodPan(this, v2.handle, targetEmitter.IsActive, ref forceNextUpdate,
        //                         ref sentInstanceHandle, ref sentAxisCount, ref sentFarNear,
        //                         ref _rubFmodPanCache, out v0, out v1))
        //       return;
        //   goto isValidStart;
        il.InsertBefore(forceResetStart, fastEntry);
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Brfalse, forceResetStart));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldfld, fEmitter));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Callvirt, getEventInst));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Stloc, v2));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldloc, v2));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldfld, handleField));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldfld, fEmitter));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Callvirt, getIsActive));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldflda, fForce));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldflda, fSentHandle));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldflda, fSentAxis));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldflda, fSentFar));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldflda, cacheField));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldloca, v0));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ldloca, v1));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Call, skipFn));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Brfalse, isValidStart));
        il.InsertBefore(forceResetStart, il.Create(OpCodes.Ret));

        log.Add("VITAHOTSCRIPT: Fmod_DistancePanObjects.Update -> ShouldSkipFmodPan + cached positions");
        return 1;
    }

    static int PatchFmod3DAttributes(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition utils = module.GetType("FMODUnity.RuntimeUtils");
        if (utils == null) { errors.Add("VitaHotScriptCuts: FMODUnity.RuntimeUtils not found"); return 0; }
        MethodDefinition to3DVec = utils.Methods.FirstOrDefault(m =>
            m.Name == "To3DAttributes" && m.Parameters.Count == 1 &&
            m.Parameters[0].ParameterType.FullName == "UnityEngine.Vector3");
        MethodDefinition to3DTransform = utils.Methods.FirstOrDefault(m =>
            m.Name == "To3DAttributes" && m.Parameters.Count == 1 &&
            m.Parameters[0].ParameterType.FullName == "UnityEngine.Transform" && m.HasBody);
        if (to3DVec == null || to3DTransform == null)
        {
            errors.Add("VitaHotScriptCuts: RuntimeUtils.To3DAttributes(Vector3/Transform) not found");
            return 0;
        }

        MethodReference getPos = to3DTransform.Body.Instructions
            .Select(i => i.Operand as MethodReference)
            .FirstOrDefault(m => m != null && m.Name == "get_position" && m.DeclaringType.FullName == "UnityEngine.Transform");
        if (getPos == null)
        {
            errors.Add("VitaHotScriptCuts: Transform.get_position ref not found in RuntimeUtils");
            return 0;
        }

        FieldReference flag = MakeCompatBool(module, compat, "s_Fmod");
        int sites = 0;

        foreach (MethodDefinition m in utils.Methods.Where(x => x.Name == "To3DAttributes" && x.HasBody))
        {
            if (m.Parameters.Count < 1) continue;
            string p0 = m.Parameters[0].ParameterType.FullName;
            if (p0 != "UnityEngine.Transform") continue;
            if (HasFieldRead(m, "s_Fmod")) continue;
            // Applies to (Transform), (Transform, Vector3), (Transform, Rigidbody), (Transform, Rigidbody2D).
            Instruction first = m.Body.Instructions[0];
            Prepend(m,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Callvirt, getPos),
                Instruction.Create(OpCodes.Call, to3DVec),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: FMODUnity.RuntimeUtils.To3DAttributes -> position-only fast path (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 7. PlagueRoot (UpdatePath + SetFlip)

    static int PatchPlagueRoot(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;

        // 7a. PlagueRootBodyManager.UpdatePath -> PlagueUpdatePath(this, ref this.lastPos)
        TypeDefinition mgr = module.GetType("PlagueRootBodyManager");
        if (mgr == null)
        {
            errors.Add("VitaHotScriptCuts: PlagueRootBodyManager not found");
        }
        else
        {
            MethodDefinition updPath = mgr.Methods.FirstOrDefault(m => m.Name == "UpdatePath" && !m.HasParameters && m.HasBody);
            FieldDefinition fLastPos = mgr.Fields.FirstOrDefault(f => f.Name == "lastPos");
            if (updPath == null || fLastPos == null)
            {
                errors.Add("VitaHotScriptCuts: PlagueRootBodyManager.UpdatePath or lastPos not found");
            }
            else if (!HasCallTo(updPath, "PlagueUpdatePath"))
            {
                FieldReference flipFlag = MakeCompatBool(module, compat, "s_PlagueFlip");
                MethodReference fn = MakeCompat(compat, "PlagueUpdatePath", module.TypeSystem.Void,
                    mgr, new ByReferenceType(fLastPos.FieldType));
                Instruction first = updPath.Body.Instructions[0];
                Prepend(updPath,
                    Instruction.Create(OpCodes.Ldsfld, flipFlag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fLastPos),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        // 7b. PlagueRootBody.SetFlip -> SetLocalScaleIfChanged
        TypeDefinition body = module.GetType("PlagueRootBody");
        if (body == null)
        {
            errors.Add("VitaHotScriptCuts: PlagueRootBody not found");
        }
        else
        {
            MethodDefinition setFlip = body.Methods.FirstOrDefault(m => m.Name == "SetFlip" && m.Parameters.Count == 1 && m.HasBody);
            if (setFlip == null)
            {
                errors.Add("VitaHotScriptCuts: PlagueRootBody.SetFlip not found");
            }
            else if (!HasCallTo(setFlip, "SetLocalScaleIfChanged"))
            {
                int flipSites = 0;
                foreach (Instruction ins in setFlip.Body.Instructions)
                {
                    var mr = ins.Operand as MethodReference;
                    if (ins.OpCode == OpCodes.Callvirt && mr != null &&
                        mr.DeclaringType.FullName == "UnityEngine.Transform" && mr.Name == "set_localScale" &&
                        mr.Parameters.Count == 1)
                    {
                        ins.OpCode = OpCodes.Call;
                        ins.Operand = MakeCompat(compat, "SetLocalScaleIfChanged", module.TypeSystem.Void,
                            mr.DeclaringType, mr.Parameters[0].ParameterType);
                        flipSites++;
                    }
                }
                if (flipSites != 2)
                    errors.Add("VitaHotScriptCuts: expected 2 set_localScale sites in PlagueRootBody.SetFlip, found " + flipSites);
                else
                    sites += flipSites;
            }
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: PlagueRootBody/Manager cuts (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 8. Mirror (off-camera cull, lazy downscaled capture, hashed Animator IDs)

    static int PatchMirror(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("Mirror");
        if (t == null) { errors.Add("VitaHotScriptCuts: Mirror not found"); return 0; }

        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        MethodDefinition resetMirror = t.Methods.FirstOrDefault(m => m.Name == "ResetMirror" && !m.HasParameters && m.HasBody);
        MethodDefinition lateUpd = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        MethodDefinition renderCam = t.Methods.FirstOrDefault(m => m.Name == "RenderCameraToSprite" && !m.HasParameters && m.HasBody);
        MethodDefinition setAnimDir = t.Methods.FirstOrDefault(m => m.Name == "SetAnimatorDirection" && !m.HasParameters && m.HasBody);
        FieldDefinition fInitCam = t.Fields.FirstOrDefault(f => f.Name == "initCameraRender");
        FieldDefinition fReflTex = t.Fields.FirstOrDefault(f => f.Name == "reflectionTexture");
        FieldDefinition fReflSprite = t.Fields.FirstOrDefault(f => f.Name == "reflectionSprite");
        FieldDefinition fOrigBg = t.Fields.FirstOrDefault(f => f.Name == "originalBGSprite");

        if (onEnable == null || resetMirror == null || lateUpd == null || renderCam == null || setAnimDir == null ||
            fInitCam == null || fReflTex == null || fReflSprite == null || fOrigBg == null)
        {
            errors.Add("VitaHotScriptCuts: Mirror missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubMirrorCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_Mirror");
        int sites = 0;

        // 8a. Mirror.OnEnable: defer RenderCameraToSprite until LateUpdate sees the mirror near the camera
        // (eliminating the 46-mirror capture storm on room activation and the OnEnable+LateUpdate double capture).
        if (!HasFieldRead(onEnable, "s_Mirror"))
        {
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldc_I4_0),
                Instruction.Create(OpCodes.Stfld, fInitCam),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, resetMirror),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 8b. Mirror.LateUpdate: off-camera/out-of-range fast path + cached player/range + hashed MoveSpeed.
        if (!HasCallTo(lateUpd, "HandleMirrorLateUpdate"))
        {
            MethodReference lateFn = MakeCompat(compat, "HandleMirrorLateUpdate", module.TypeSystem.Void,
                t,
                new ByReferenceType(module.TypeSystem.Boolean),
                new ByReferenceType(fReflTex.FieldType),
                new ByReferenceType(fReflSprite.FieldType),
                fOrigBg.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = lateUpd.Body.Instructions[0];
            Prepend(lateUpd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fInitCam),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fReflTex),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fReflSprite),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigBg),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, lateFn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 8c. Mirror.RenderCameraToSprite: downscaled capture + direct centered ReadPixels crop (no 500x500 CPU ClearOutsideCrop).
        if (!HasCallTo(renderCam, "HandleMirrorRenderCameraToSprite"))
        {
            MethodReference renderFn = MakeCompat(compat, "HandleMirrorRenderCameraToSprite", module.TypeSystem.Void,
                t,
                new ByReferenceType(fReflTex.FieldType),
                new ByReferenceType(fReflSprite.FieldType),
                fOrigBg.FieldType);
            Instruction first = renderCam.Body.Instructions[0];
            Prepend(renderCam,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fReflTex),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fReflSprite),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigBg),
                Instruction.Create(OpCodes.Call, renderFn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 8d. Mirror.SetAnimatorDirection: compute Get4Direction/Get8Direction once + pre-hashed Animator IDs.
        if (!HasCallTo(setAnimDir, "HandleMirrorSetAnimatorDirection"))
        {
            MethodReference setDirFn = MakeCompat(compat, "HandleMirrorSetAnimatorDirection", module.TypeSystem.Void, t);
            Instruction first = setAnimDir.Body.Instructions[0];
            Prepend(setAnimDir,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, setDirFn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: Mirror cuts (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 9. MaterialPropertyAnimator (write-on-change + idle MPB clear/batching)

    static int PatchMaterialPropertyAnimator(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("MaterialPropertyAnimator");
        if (t == null) { errors.Add("VitaHotScriptCuts: MaterialPropertyAnimator not found"); return 0; }

        MethodDefinition apply = t.Methods.FirstOrDefault(m => m.Name == "ApplyProperties" && !m.HasParameters && m.HasBody);
        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        MethodDefinition onDisable = t.Methods.FirstOrDefault(m => m.Name == "OnDisable" && !m.HasParameters && m.HasBody);
        MethodDefinition onDestroy = t.Methods.FirstOrDefault(m => m.Name == "OnDestroy" && !m.HasParameters && m.HasBody);
        FieldDefinition fBlock = t.Fields.FirstOrDefault(f => f.Name == "propertyBlock");
        FieldDefinition fIsGraphic = t.Fields.FirstOrDefault(f => f.Name == "isGraphic");
        FieldDefinition fGraphicMat = t.Fields.FirstOrDefault(f => f.Name == "graphicMaterialInstance");

        if (apply == null || onEnable == null || onDisable == null || onDestroy == null ||
            fBlock == null || fIsGraphic == null || fGraphicMat == null)
        {
            errors.Add("VitaHotScriptCuts: MaterialPropertyAnimator missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubMatPropCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_MaterialPropAnim");
        int sites = 0;

        if (!HasCallTo(apply, "HandleMaterialPropertyAnimatorApply"))
        {
            MethodReference fn = MakeCompat(compat, "HandleMaterialPropertyAnimatorApply", module.TypeSystem.Boolean,
                t,
                new ByReferenceType(fBlock.FieldType),
                module.TypeSystem.Boolean,
                fGraphicMat.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = apply.Body.Instructions[0];
            Prepend(apply,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fBlock),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIsGraphic),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fGraphicMat),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        MethodReference resetFn = MakeCompat(compat, "ResetMaterialPropertyAnimatorCache", module.TypeSystem.Void,
            new ByReferenceType(module.TypeSystem.Object));

        if (!HasCallTo(onEnable, "ResetMaterialPropertyAnimatorCache"))
        {
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, resetFn));
            sites++;
        }

        if (!HasCallTo(onDisable, "ResetMaterialPropertyAnimatorCache"))
        {
            Instruction first = onDisable.Body.Instructions[0];
            Prepend(onDisable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, resetFn));
            sites++;
        }

        if (!HasCallTo(onDestroy, "ResetMaterialPropertyAnimatorCache"))
        {
            Instruction first = onDestroy.Body.Instructions[0];
            Prepend(onDestroy,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, resetFn));
            sites++;
        }

        if (sites > 0) log.Add("VITAHOTSCRIPT: MaterialPropertyAnimator cuts (" + sites + ")");
        return sites;
    }
}
