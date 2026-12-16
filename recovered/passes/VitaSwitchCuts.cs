// PS Vita Switch cuts and LightMask camera throttle Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf.cs  (RouteLightMaskThrottle)
//   - tools/downgrade/rewriter/Perf4.cs (RestoreSwitchCuts)
// Plus restores SwitchAnimatorHalfRate.Apply, PlagueRootCausticDisable.Start and SwitchParticleCroppedQuad, all
// reflection-free.
//
// Targets Assembly-CSharp.dll:
//   1. ApplicationCore.Awake:                     prepend RubCompat.VitaSwitchCuts.Install()
//   2. SwitchLightMaskCameraThrottle.LateUpdate:  prepend LightMaskThrottled(this.lightCamera)
//   3. SwitchFocusBarThrottle.Attach:             restore AddComponent<SwitchFocusBarThrottle>() when FocusThrottle()
//   4. SwitchAnimatorIdleSleep.LateUpdate:        call IdleSleep(animator, idleHash, layer, enabledFrame, holdAwake, globalEnabled, ref sleeping)
//   5. SwitchAnimatorHalfRate.Apply + LateUpdate: replace compiled-out false with WantAnimatorHalfRate(animator, switchUpdateInterval)
//   6. PlagueRootMaskCameraThrottle.LateUpdate:   reflection-free loop over maskCameras calling HasContent + MaskThrottleEntry
//   7. PlagueRootCausticDisable.Start:            call Rescan() + SetVisible(false) when DisableCaustics(hideOnSwitch)
//   8. SwitchParticleCroppedQuad.Awake (added):   call CroppedQuad(this, this.croppedQuad)
//   9. EllipsePolygonCollider.EffectiveTolerance: prepend `if (RingTolerance()) return rebuildTolerance;` (the Switch build's)
//  10. GameOverEffect.ApplySingleRender / RestoreSingleRender: restore Switch single-render main-camera culling mask override

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaSwitchCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaSwitchCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaSwitchCuts: module " + module.Name + " has no ApplicationCore");
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaSwitchCuts", module, compatRef);

        int sites = 0;
        sites += PatchApplicationCoreAwake(module, compatTypeRef, log, errors);
        sites += PatchLightMaskThrottle(module, compatTypeRef, log, errors);
        sites += PatchFocusBarThrottle(module, compatTypeRef, log, errors);
        sites += PatchAnimatorIdleSleep(module, compatTypeRef, log, errors);
        sites += PatchAnimatorHalfRate(module, compatTypeRef, log, errors);
        sites += PatchPlagueRootMaskThrottle(module, compatTypeRef, log, errors);
        sites += PatchPlagueRootCaustics(module, compatTypeRef, log, errors);
        sites += PatchParticleCroppedQuad(module, compatTypeRef, log, errors);
        sites += PatchRingTolerance(module, compatTypeRef, log, errors);
        sites += PatchGameOverSingleRender(module, compatTypeRef, log, errors);
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string typeFullName, string methodName)
    {
        if (method == null || !method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == methodName && mr.DeclaringType != null && mr.DeclaringType.FullName == typeFullName)
                return true;
        }
        return false;
    }

    static MethodReference MakeCompatCall(
        ModuleDefinition module,
        TypeReference compatTypeRef,
        string name,
        TypeReference returnType,
        params TypeReference[] paramTypes)
    {
        var mr = new MethodReference(name, returnType, compatTypeRef) { HasThis = false };
        for (int i = 0; i < paramTypes.Length; i++)
            mr.Parameters.Add(new ParameterDefinition(paramTypes[i]));
        return mr;
    }

    static void Prepend(MethodDefinition method, params Instruction[] instructions)
    {
        ILProcessor il = method.Body.GetILProcessor();
        Instruction first = method.Body.Instructions[0];
        for (int i = 0; i < instructions.Length; i++)
            il.InsertBefore(first, instructions[i]);
    }

    static void ReplaceBody(MethodDefinition method, params Instruction[] instructions)
    {
        method.Body.Instructions.Clear();
        method.Body.ExceptionHandlers.Clear();
        method.Body.Variables.Clear();
        method.Body.InitLocals = false;
        ILProcessor il = method.Body.GetILProcessor();
        for (int i = 0; i < instructions.Length; i++)
            il.Append(instructions[i]);
    }

    static MethodReference FindCalled(ModuleDefinition module, string fullName)
    {
        foreach (TypeDefinition t in module.Types)
            foreach (MethodDefinition m in t.Methods)
            {
                if (!m.HasBody) continue;
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var mr = ins.Operand as MethodReference;
                    if (mr != null && mr.FullName == fullName) return mr;
                }
            }
        return null;
    }

    static GenericInstanceMethod FindCalledGeneric(ModuleDefinition module, string declaringType, string methodName)
    {
        foreach (TypeDefinition t in module.Types)
            foreach (MethodDefinition m in t.Methods)
            {
                if (!m.HasBody) continue;
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var gm = ins.Operand as GenericInstanceMethod;
                    if (gm != null && gm.Name == methodName && gm.DeclaringType != null &&
                        gm.DeclaringType.FullName == declaringType && gm.GenericArguments.Count == 1)
                        return gm;
                }
            }
        return null;
    }

    static int PatchApplicationCoreAwake(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("VitaSwitchCuts: ApplicationCore.Awake not found");
            return 0;
        }
        if (HasCallTo(awake, CompatType, "Install")) return 0;

        MethodReference install = MakeCompatCall(module, compatTypeRef, "Install", module.TypeSystem.Void);
        Prepend(awake, Instruction.Create(OpCodes.Call, install));
        log.Add("VITASWITCH: ApplicationCore.Awake -> Install()");
        return 1;
    }

    static int PatchLightMaskThrottle(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SwitchLightMaskCameraThrottle");
        if (t == null) { errors.Add("VitaSwitchCuts: SwitchLightMaskCameraThrottle not found"); return 0; }
        MethodDefinition late = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        FieldDefinition cam = t.Fields.FirstOrDefault(f => f.Name == "lightCamera");
        if (late == null || cam == null)
        {
            errors.Add("VitaSwitchCuts: SwitchLightMaskCameraThrottle.LateUpdate or lightCamera not found");
            return 0;
        }
        if (HasCallTo(late, CompatType, "LightMaskThrottled")) return 0;

        MethodReference check = MakeCompatCall(module, compatTypeRef, "LightMaskThrottled", module.TypeSystem.Boolean, cam.FieldType);
        Instruction first = late.Body.Instructions[0];
        Prepend(late,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldfld, cam),
            Instruction.Create(OpCodes.Call, check),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASWITCH: SwitchLightMaskCameraThrottle.LateUpdate -> LightMaskThrottled");
        return 1;
    }

    static int PatchFocusBarThrottle(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SwitchFocusBarThrottle");
        if (t == null) { errors.Add("VitaSwitchCuts: SwitchFocusBarThrottle not found"); return 0; }
        MethodDefinition attach = t.Methods.FirstOrDefault(m => m.Name == "Attach" && m.IsStatic && m.Parameters.Count == 2 && m.HasBody);
        FieldDefinition item = t.Fields.FirstOrDefault(f => f.Name == "item");
        FieldDefinition ring = t.Fields.FirstOrDefault(f => f.Name == "ring");
        if (attach == null || item == null || ring == null)
        {
            errors.Add("VitaSwitchCuts: SwitchFocusBarThrottle.Attach/item/ring not found");
            return 0;
        }
        if (HasCallTo(attach, CompatType, "FocusThrottle")) return 0;

        MethodReference getGameObject = FindCalled(module, "UnityEngine.GameObject UnityEngine.Component::get_gameObject()");
        GenericInstanceMethod anyAdd = FindCalledGeneric(module, "UnityEngine.GameObject", "AddComponent");
        if (getGameObject == null || anyAdd == null)
        {
            errors.Add("VitaSwitchCuts: Component.get_gameObject or GameObject.AddComponent<T> not found");
            return 0;
        }
        var addComponent = new GenericInstanceMethod(anyAdd.ElementMethod);
        addComponent.GenericArguments.Add(t);

        MethodReference focusThrottle = MakeCompatCall(module, compatTypeRef, "FocusThrottle", module.TypeSystem.Boolean);
        Instruction add = Instruction.Create(OpCodes.Ldarg_0);
        ReplaceBody(attach,
            Instruction.Create(OpCodes.Call, focusThrottle),
            Instruction.Create(OpCodes.Brtrue, add),
            Instruction.Create(OpCodes.Ldnull),
            Instruction.Create(OpCodes.Ret),
            add,
            Instruction.Create(OpCodes.Callvirt, getGameObject),
            Instruction.Create(OpCodes.Callvirt, addComponent),
            Instruction.Create(OpCodes.Dup),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Stfld, item),
            Instruction.Create(OpCodes.Dup),
            Instruction.Create(OpCodes.Ldarg_1),
            Instruction.Create(OpCodes.Stfld, ring),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASWITCH: SwitchFocusBarThrottle.Attach restored");
        return 1;
    }

    static int PatchAnimatorIdleSleep(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SwitchAnimatorIdleSleep");
        if (t == null) { errors.Add("VitaSwitchCuts: SwitchAnimatorIdleSleep not found"); return 0; }
        MethodDefinition late = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaSwitchCuts: SwitchAnimatorIdleSleep.LateUpdate not found"); return 0; }
        if (HasCallTo(late, CompatType, "IdleSleep")) return 0;

        FieldDefinition animator = t.Fields.FirstOrDefault(f => f.Name == "animator");
        FieldDefinition idleHash = t.Fields.FirstOrDefault(f => f.Name == "idleHash");
        FieldDefinition layer = t.Fields.FirstOrDefault(f => f.Name == "layer");
        FieldDefinition enabledFrame = t.Fields.FirstOrDefault(f => f.Name == "enabledFrame");
        FieldDefinition holdAwake = t.Fields.FirstOrDefault(f => f.Name == "holdAwake");
        FieldDefinition globalEnabled = t.Fields.FirstOrDefault(f => f.Name == "globalEnabled");
        FieldDefinition sleeping = t.Fields.FirstOrDefault(f => f.Name == "sleeping");
        if (animator == null || idleHash == null || layer == null || enabledFrame == null ||
            holdAwake == null || globalEnabled == null || sleeping == null)
        {
            errors.Add("VitaSwitchCuts: SwitchAnimatorIdleSleep missing expected fields");
            return 0;
        }

        MethodReference idleSleep = MakeCompatCall(
            module, compatTypeRef, "IdleSleep", module.TypeSystem.Void,
            animator.FieldType,
            module.TypeSystem.Int32,
            module.TypeSystem.Int32,
            module.TypeSystem.Int32,
            module.TypeSystem.Boolean,
            module.TypeSystem.Boolean,
            new ByReferenceType(module.TypeSystem.Boolean));

        ReplaceBody(late,
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, animator),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, idleHash),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, layer),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, enabledFrame),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, holdAwake),
            Instruction.Create(OpCodes.Ldsfld, globalEnabled),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, sleeping),
            Instruction.Create(OpCodes.Call, idleSleep),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASWITCH: SwitchAnimatorIdleSleep.LateUpdate restored");
        return 1;
    }

    static int PatchAnimatorHalfRate(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SwitchAnimatorHalfRate");
        if (t == null) { errors.Add("VitaSwitchCuts: SwitchAnimatorHalfRate not found"); return 0; }
        MethodDefinition apply = t.Methods.FirstOrDefault(m => m.Name == "Apply" && !m.HasParameters && m.HasBody);
        MethodDefinition late = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        FieldDefinition animator = t.Fields.FirstOrDefault(f => f.Name == "animator");
        FieldDefinition interval = t.Fields.FirstOrDefault(f => f.Name == "switchUpdateInterval");
        if (apply == null || late == null || animator == null || interval == null)
        {
            errors.Add("VitaSwitchCuts: SwitchAnimatorHalfRate.Apply/LateUpdate/fields not found");
            return 0;
        }
        int patched = 0;
        if (!HasCallTo(apply, CompatType, "WantAnimatorHalfRate"))
        {
            var ins = apply.Body.Instructions;
            if (ins.Count < 2 || ins[0].OpCode != OpCodes.Ldc_I4_0 ||
                (ins[1].OpCode != OpCodes.Stloc_0 && ins[1].OpCode != OpCodes.Stloc_S && ins[1].OpCode != OpCodes.Stloc))
            {
                errors.Add("VitaSwitchCuts: unexpected SwitchAnimatorHalfRate.Apply prologue");
                return 0;
            }
            MethodReference want = MakeCompatCall(
                module, compatTypeRef, "WantAnimatorHalfRate", module.TypeSystem.Boolean,
                animator.FieldType, module.TypeSystem.Int32);
            ILProcessor il = apply.Body.GetILProcessor();
            Instruction zero = ins[0];
            il.InsertBefore(zero, Instruction.Create(OpCodes.Ldarg_0));
            il.InsertBefore(zero, Instruction.Create(OpCodes.Ldfld, animator));
            il.InsertBefore(zero, Instruction.Create(OpCodes.Ldarg_0));
            il.InsertBefore(zero, Instruction.Create(OpCodes.Ldfld, interval));
            zero.OpCode = OpCodes.Call;
            zero.Operand = want;
            log.Add("VITASWITCH: SwitchAnimatorHalfRate.Apply -> WantAnimatorHalfRate");
            patched++;
        }
        if (!HasCallTo(late, CompatType, "AnimHalfRateToggling"))
        {
            MethodReference toggling = MakeCompatCall(module, compatTypeRef, "AnimHalfRateToggling", module.TypeSystem.Boolean);
            Instruction first = late.Body.Instructions[0];
            Prepend(late,
                Instruction.Create(OpCodes.Call, toggling),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, apply));
            log.Add("VITASWITCH: SwitchAnimatorHalfRate.LateUpdate -> live A/B toggle hook");
            patched++;
        }
        return patched;
    }

    static int PatchPlagueRootMaskThrottle(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("PlagueRootMaskCameraThrottle");
        if (t == null) { errors.Add("VitaSwitchCuts: PlagueRootMaskCameraThrottle not found"); return 0; }
        MethodDefinition late = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        MethodDefinition hasContent = t.Methods.FirstOrDefault(m => m.Name == "HasContent" && m.IsStatic && m.Parameters.Count == 1);
        FieldDefinition maskCameras = t.Fields.FirstOrDefault(f => f.Name == "maskCameras");
        FieldDefinition interval = t.Fields.FirstOrDefault(f => f.Name == "switchUpdateInterval");
        TypeDefinition entryType = t.NestedTypes.FirstOrDefault(n => n.Name == "MaskCameraEntry");
        if (late == null || hasContent == null || maskCameras == null || interval == null || entryType == null)
        {
            errors.Add("VitaSwitchCuts: PlagueRootMaskCameraThrottle missing expected members");
            return 0;
        }
        if (HasCallTo(late, CompatType, "MaskThrottleEntry")) return 0;

        FieldDefinition fCam = entryType.Fields.FirstOrDefault(f => f.Name == "camera");
        FieldDefinition fLastTarget = entryType.Fields.FirstOrDefault(f => f.Name == "lastTarget");
        FieldDefinition fLastWidth = entryType.Fields.FirstOrDefault(f => f.Name == "lastWidth");
        FieldDefinition fLastHeight = entryType.Fields.FirstOrDefault(f => f.Name == "lastHeight");
        FieldDefinition fHadContent = entryType.Fields.FirstOrDefault(f => f.Name == "hadContent");
        if (fCam == null || fLastTarget == null || fLastWidth == null || fLastHeight == null || fHadContent == null)
        {
            errors.Add("VitaSwitchCuts: PlagueRootMaskCameraThrottle.MaskCameraEntry missing expected fields");
            return 0;
        }

        var listInst = maskCameras.FieldType as GenericInstanceType;
        if (listInst == null)
        {
            errors.Add("VitaSwitchCuts: PlagueRootMaskCameraThrottle.maskCameras is not List<T>");
            return 0;
        }
        TypeDefinition listDef = listInst.ElementType.Resolve();
        var getCount = new MethodReference("get_Count", module.TypeSystem.Int32, listInst) { HasThis = true };
        var getItem = new MethodReference("get_Item", listDef.GenericParameters[0], listInst) { HasThis = true };
        getItem.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));

        // BaseType of PlagueRootMaskCameraThrottle is UnityEngine.MonoBehaviour.
        TypeReference monoBehaviourRef = t.BaseType;
        MethodReference step = MakeCompatCall(
            module, compatTypeRef, "MaskThrottleEntry", module.TypeSystem.Void,
            monoBehaviourRef,
            module.TypeSystem.Int32,
            fCam.FieldType,
            module.TypeSystem.Boolean,
            module.TypeSystem.Int32,
            new ByReferenceType(fLastTarget.FieldType),
            new ByReferenceType(module.TypeSystem.Int32),
            new ByReferenceType(module.TypeSystem.Int32),
            new ByReferenceType(module.TypeSystem.Boolean));

        late.Body.Instructions.Clear();
        late.Body.ExceptionHandlers.Clear();
        late.Body.Variables.Clear();
        late.Body.InitLocals = true;

        var vList = new VariableDefinition(maskCameras.FieldType);
        var vCount = new VariableDefinition(module.TypeSystem.Int32);
        var vIdx = new VariableDefinition(module.TypeSystem.Int32);
        var vEntry = new VariableDefinition(entryType);
        late.Body.Variables.Add(vList);
        late.Body.Variables.Add(vCount);
        late.Body.Variables.Add(vIdx);
        late.Body.Variables.Add(vEntry);

        ILProcessor il = late.Body.GetILProcessor();
        Instruction retIns = il.Create(OpCodes.Ret);
        Instruction loopCond = il.Create(OpCodes.Ldloc, vIdx);
        Instruction loopNext = il.Create(OpCodes.Ldloc, vIdx);

        // vList = this.maskCameras; if (vList == null) return;
        il.Append(il.Create(OpCodes.Ldarg_0));
        il.Append(il.Create(OpCodes.Ldfld, maskCameras));
        il.Append(il.Create(OpCodes.Stloc, vList));
        il.Append(il.Create(OpCodes.Ldloc, vList));
        il.Append(il.Create(OpCodes.Brfalse, retIns));

        // vCount = vList.Count; vIdx = 0; goto loopCond;
        il.Append(il.Create(OpCodes.Ldloc, vList));
        il.Append(il.Create(OpCodes.Callvirt, getCount));
        il.Append(il.Create(OpCodes.Stloc, vCount));
        il.Append(il.Create(OpCodes.Ldc_I4_0));
        il.Append(il.Create(OpCodes.Stloc, vIdx));
        il.Append(il.Create(OpCodes.Br, loopCond));

        // loopBody: vEntry = vList[vIdx]; if (vEntry == null) goto loopNext;
        Instruction loopBody = il.Create(OpCodes.Ldloc, vList);
        il.Append(loopBody);
        il.Append(il.Create(OpCodes.Ldloc, vIdx));
        il.Append(il.Create(OpCodes.Callvirt, getItem));
        il.Append(il.Create(OpCodes.Stloc, vEntry));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Brfalse, loopNext));

        // VitaSwitchCuts.MaskThrottleEntry(this, vIdx, vEntry.camera, HasContent(vEntry), this.switchUpdateInterval,
        //                                  ref vEntry.lastTarget, ref vEntry.lastWidth, ref vEntry.lastHeight, ref vEntry.hadContent);
        il.Append(il.Create(OpCodes.Ldarg_0));
        il.Append(il.Create(OpCodes.Ldloc, vIdx));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Ldfld, fCam));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Call, hasContent));
        il.Append(il.Create(OpCodes.Ldarg_0));
        il.Append(il.Create(OpCodes.Ldfld, interval));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Ldflda, fLastTarget));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Ldflda, fLastWidth));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Ldflda, fLastHeight));
        il.Append(il.Create(OpCodes.Ldloc, vEntry));
        il.Append(il.Create(OpCodes.Ldflda, fHadContent));
        il.Append(il.Create(OpCodes.Call, step));

        // loopNext: vIdx++;
        il.Append(loopNext);
        il.Append(il.Create(OpCodes.Ldc_I4_1));
        il.Append(il.Create(OpCodes.Add));
        il.Append(il.Create(OpCodes.Stloc, vIdx));

        // loopCond: if (vIdx < vCount) goto loopBody;
        il.Append(loopCond);
        il.Append(il.Create(OpCodes.Ldloc, vCount));
        il.Append(il.Create(OpCodes.Blt, loopBody));

        il.Append(retIns);
        log.Add("VITASWITCH: PlagueRootMaskCameraThrottle.LateUpdate restored (reflection-free)");
        return 1;
    }

    static int PatchPlagueRootCaustics(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("PlagueRootCausticDisable");
        if (t == null) { errors.Add("VitaSwitchCuts: PlagueRootCausticDisable not found"); return 0; }
        MethodDefinition start = t.Methods.FirstOrDefault(m => m.Name == "Start" && !m.HasParameters && m.HasBody);
        MethodDefinition rescan = t.Methods.FirstOrDefault(m => m.Name == "Rescan" && !m.HasParameters);
        MethodDefinition setVisible = t.Methods.FirstOrDefault(m => m.Name == "SetVisible" && m.Parameters.Count == 1);
        FieldDefinition hideOnSwitch = t.Fields.FirstOrDefault(f => f.Name == "hideOnSwitch");
        if (start == null || rescan == null || setVisible == null || hideOnSwitch == null)
        {
            errors.Add("VitaSwitchCuts: PlagueRootCausticDisable missing expected members");
            return 0;
        }
        if (HasCallTo(start, CompatType, "DisableCaustics")) return 0;

        MethodReference disable = MakeCompatCall(module, compatTypeRef, "DisableCaustics", module.TypeSystem.Boolean, module.TypeSystem.Boolean);
        Instruction retIns = Instruction.Create(OpCodes.Ret);
        ReplaceBody(start,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldfld, hideOnSwitch),
            Instruction.Create(OpCodes.Call, disable),
            Instruction.Create(OpCodes.Brfalse, retIns),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, rescan),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldc_I4_0),
            Instruction.Create(OpCodes.Call, setVisible),
            retIns);
        log.Add("VITASWITCH: PlagueRootCausticDisable.Start restored");
        return 1;
    }

    static int PatchParticleCroppedQuad(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SwitchParticleCroppedQuad");
        if (t == null) { errors.Add("VitaSwitchCuts: SwitchParticleCroppedQuad not found"); return 0; }
        FieldDefinition croppedQuad = t.Fields.FirstOrDefault(f => f.Name == "croppedQuad");
        if (croppedQuad == null)
        {
            errors.Add("VitaSwitchCuts: SwitchParticleCroppedQuad.croppedQuad not found");
            return 0;
        }
        MethodDefinition awake = t.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters);
        if (awake != null)
        {
            if (HasCallTo(awake, CompatType, "CroppedQuad")) return 0;
            errors.Add("VitaSwitchCuts: SwitchParticleCroppedQuad already has an Awake");
            return 0;
        }
        MethodReference call = MakeCompatCall(module, compatTypeRef, "CroppedQuad", module.TypeSystem.Void, t,
            croppedQuad.FieldType);
        awake = new MethodDefinition("Awake", MethodAttributes.Private | MethodAttributes.HideBySig, module.TypeSystem.Void);
        ILProcessor il = awake.Body.GetILProcessor();
        il.Append(il.Create(OpCodes.Ldarg_0));
        il.Append(il.Create(OpCodes.Ldarg_0));
        il.Append(il.Create(OpCodes.Ldfld, croppedQuad));
        il.Append(il.Create(OpCodes.Call, call));
        il.Append(il.Create(OpCodes.Ret));
        t.Methods.Add(awake);
        log.Add("VITASWITCH: SwitchParticleCroppedQuad.Awake added");
        return 1;
    }

    // EllipsePolygonCollider.EffectiveTolerance returns its rebuildTolerance only on the Switch (toleranceSwitchOnly,
    // with IsSwitchRuntime compiled to false on PC). Prepended: if RubCompat.VitaSwitchCuts.RingTolerance() (the
    // Vita, RUBINITE_RING_TOLERANCE), return rebuildTolerance, as the Switch build does while playing.
    static int PatchRingTolerance(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("EllipsePolygonCollider");
        if (t == null) { errors.Add("VitaSwitchCuts: EllipsePolygonCollider not found"); return 0; }
        FieldDefinition tolerance = t.Fields.FirstOrDefault(f => f.Name == "rebuildTolerance" && f.FieldType.FullName == "System.Single");
        MethodDefinition m = t.Methods.FirstOrDefault(x => x.Name == "EffectiveTolerance" && !x.HasParameters && x.HasBody &&
                                                         x.ReturnType.FullName == "System.Single" && !x.IsStatic);
        if (tolerance == null || m == null)
        {
            errors.Add("VitaSwitchCuts: EllipsePolygonCollider.rebuildTolerance or EffectiveTolerance() not found");
            return 0;
        }
        if (HasCallTo(m, CompatType, "RingTolerance")) return 0;
        MethodReference call = MakeCompatCall(module, compatTypeRef, "RingTolerance", module.TypeSystem.Boolean);
        ILProcessor il = m.Body.GetILProcessor();
        Instruction first = m.Body.Instructions[0];
        il.InsertBefore(first, il.Create(OpCodes.Call, call));
        il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
        il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(first, il.Create(OpCodes.Ldfld, tolerance));
        il.InsertBefore(first, il.Create(OpCodes.Ret));
        log.Add("VITASWITCH: EllipsePolygonCollider.EffectiveTolerance -> RingTolerance()");
        return 1;
    }

    // Restores GameOverEffect.ApplySingleRender and RestoreSingleRender (compiled out by #if UNITY_SWITCH on PC).
    // GameOverEffect.KeepSingleRender, EnableMask, DisableMask, Reset and OnDestroy are already intact in Assembly-CSharp.
    static int PatchGameOverSingleRender(ModuleDefinition module, TypeReference compatTypeRef, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("GameOverEffect");
        if (t == null) { errors.Add("VitaSwitchCuts: GameOverEffect not found"); return 0; }
        MethodDefinition apply = t.Methods.FirstOrDefault(m => m.Name == "ApplySingleRender" && !m.HasParameters && m.HasBody);
        MethodDefinition restore = t.Methods.FirstOrDefault(m => m.Name == "RestoreSingleRender" && !m.HasParameters && m.HasBody);
        FieldDefinition cam = t.Fields.FirstOrDefault(f => f.Name == "camera");
        FieldDefinition overridden = t.Fields.FirstOrDefault(f => f.Name == "overriddenMainCamera");
        FieldDefinition origin = t.Fields.FirstOrDefault(f => f.Name == "mainMaskOrigin");
        FieldDefinition target = t.Fields.FirstOrDefault(f => f.Name == "mainMaskTarget");
        if (apply == null || restore == null || cam == null || overridden == null || origin == null || target == null)
        {
            errors.Add("VitaSwitchCuts: GameOverEffect missing ApplySingleRender/RestoreSingleRender or camera/mask fields");
            return 0;
        }
        int patched = 0;
        if (!HasCallTo(apply, CompatType, "GameOverApplySingleRender"))
        {
            MethodReference applyCall = MakeCompatCall(
                module, compatTypeRef, "GameOverApplySingleRender", module.TypeSystem.Void,
                cam.FieldType,
                new ByReferenceType(overridden.FieldType),
                new ByReferenceType(module.TypeSystem.Int32),
                new ByReferenceType(module.TypeSystem.Int32));
            ReplaceBody(apply,
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cam),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, overridden),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, origin),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, target),
                Instruction.Create(OpCodes.Call, applyCall),
                Instruction.Create(OpCodes.Ret));
            log.Add("VITASWITCH: GameOverEffect.ApplySingleRender restored");
            patched++;
        }
        if (!HasCallTo(restore, CompatType, "GameOverRestoreSingleRender"))
        {
            MethodReference restoreCall = MakeCompatCall(
                module, compatTypeRef, "GameOverRestoreSingleRender", module.TypeSystem.Void,
                new ByReferenceType(overridden.FieldType),
                new ByReferenceType(module.TypeSystem.Int32),
                new ByReferenceType(module.TypeSystem.Int32));
            ReplaceBody(restore,
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, overridden),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, origin),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, target),
                Instruction.Create(OpCodes.Call, restoreCall),
                Instruction.Create(OpCodes.Ret));
            log.Add("VITASWITCH: GameOverEffect.RestoreSingleRender restored");
            patched++;
        }
        return patched;
    }
}
