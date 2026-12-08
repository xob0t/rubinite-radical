// PS Vita boss-scene hot-script IL optimization pass for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Every cut is guarded by a RubCompat.VitaBossScriptCuts static bool (all false on PC by default; on by default on PS Vita),
// idempotent, zero-reflection, and behavior-identical.
//
// Runs on Assembly-CSharp.dll:
//   - Install: ApplicationCore.Awake
//   - LightFlash: FrameCallbackHub/Runner.Update + LightFlash.HubUpdate (runs before VitaHotScriptCuts fallback)
//   - FocusItem: SetAlpha, SetDistanceWarningArrowAngle, HandleDistanceWarningInput
//   - TreeRootLine: LateUpdate, OnEnable
//   - EyeMoveController: Update (inserted after VitaLowCuts.ParkCosmetic)
//   - ParallaxObject: LateUpdate
//   - PlayerUI: Update (SetActive guard), setHPBarWithAttrMaxHP
//   - Combustion_Debuff: Update (SetActive guards + screenFX sync), Clear (SetActive guards)
//   - TextAutoSetRectSize: LateUpdate, OnEnable
//   - Misc: RenderTextureResizeWithScreen (Update + OnEnable), ChangeAllInOneValue.Update, ShootAction.Update (SetActive guards)

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaBossScriptCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaBossScriptCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaBossScriptCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compat = new TypeReference("RubCompat", "VitaBossScriptCuts", module, compatRef);

        int sites = 0;
        sites += PatchInstall(module, compat, log, errors);
        sites += PatchLightFlash(module, compat, log, errors);
        sites += PatchFocusItem(module, compat, log, errors);
        sites += PatchTreeRootLine(module, compat, log, errors);
        sites += PatchEyeMove(module, compat, log, errors);
        sites += PatchParallax(module, compat, log, errors);
        sites += PatchPlayerUI(module, compat, log, errors);
        sites += PatchCombustion(module, compat, log, errors);
        sites += PatchTextAutoSize(module, compat, log, errors);
        sites += PatchMisc(module, compat, log, errors);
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

    static MethodDefinition EnsureEnableMethod(ModuleDefinition module, TypeDefinition type, string name)
    {
        MethodDefinition m = type.Methods.FirstOrDefault(x => x.Name == name && !x.HasParameters && !x.IsStatic);
        if (m != null) return m;
        m = new MethodDefinition(name, MethodAttributes.Private | MethodAttributes.HideBySig, module.TypeSystem.Void);
        m.Body.GetILProcessor().Emit(OpCodes.Ret);
        type.Methods.Add(m);
        return m;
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

    static void RedirectBranches(MethodBody body, Instruction oldTarget, Instruction newTarget, Instruction skipInstruction)
    {
        foreach (Instruction ins in body.Instructions)
        {
            if (ins == skipInstruction) continue;
            if (ins.Operand == oldTarget)
            {
                ins.Operand = newTarget;
            }
            else if (ins.Operand is Instruction[])
            {
                var targets = (Instruction[])ins.Operand;
                for (int i = 0; i < targets.Length; i++)
                    if (targets[i] == oldTarget) targets[i] = newTarget;
            }
        }
        foreach (ExceptionHandler eh in body.ExceptionHandlers)
        {
            if (eh.TryStart == oldTarget) eh.TryStart = newTarget;
            if (eh.TryEnd == oldTarget) eh.TryEnd = newTarget;
            if (eh.HandlerStart == oldTarget) eh.HandlerStart = newTarget;
            if (eh.HandlerEnd == oldTarget) eh.HandlerEnd = newTarget;
            if (eh.FilterStart == oldTarget) eh.FilterStart = newTarget;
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

    static int ReplaceGameObjectSetActive(MethodDefinition method, MethodReference helper)
    {
        int count = 0;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if ((ins.OpCode == OpCodes.Callvirt || ins.OpCode == OpCodes.Call) && mr != null &&
                mr.DeclaringType.FullName == "UnityEngine.GameObject" && mr.Name == "SetActive" && mr.Parameters.Count == 1)
            {
                ins.OpCode = OpCodes.Call;
                ins.Operand = helper;
                count++;
            }
        }
        return count;
    }

    // ------------------------------------------------------------ Install

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null) { errors.Add("VitaBossScriptCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITABOSSSCRIPT: ApplicationCore.Awake -> Install()");
        return 1;
    }

    // ------------------------------------------------------------ 1. LightFlash + FrameCallbackHub

    static int PatchLightFlash(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_LightFlash");

        TypeDefinition hub = module.GetType("FrameCallbackHub");
        TypeDefinition runner = hub == null ? null : hub.NestedTypes.FirstOrDefault(n => n.Name == "Runner");
        MethodDefinition runnerUpd = runner == null ? null : runner.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (runnerUpd == null)
        {
            errors.Add("VitaBossScriptCuts: FrameCallbackHub/Runner.Update not found");
        }
        else if (!HasCallTo(runnerUpd, "BeginHubUpdate"))
        {
            Instruction first = runnerUpd.Body.Instructions[0];
            Prepend(runnerUpd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Call, MakeCompat(compat, "BeginHubUpdate", module.TypeSystem.Void)));
            sites++;
        }

        TypeDefinition t = module.GetType("LightFlash");
        if (t == null) { errors.Add("VitaBossScriptCuts: LightFlash not found"); return sites; }
        MethodDefinition hubUpd = t.Methods.FirstOrDefault(m => m.Name == "HubUpdate" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = t.Fields.FirstOrDefault(f => f.Name == "lightRenderer");
        FieldDefinition fStarted = t.Fields.FirstOrDefault(f => f.Name == "started");
        FieldDefinition fDelayTimer = t.Fields.FirstOrDefault(f => f.Name == "delayTimer");
        FieldDefinition fTimer = t.Fields.FirstOrDefault(f => f.Name == "timer");
        FieldDefinition fOriginAlpha = t.Fields.FirstOrDefault(f => f.Name == "originAlpha");
        FieldDefinition fCurveEnd = t.Fields.FirstOrDefault(f => f.Name == "curveEndTime");
        FieldDefinition fCurAlpha = t.Fields.FirstOrDefault(f => f.Name == "currentAlphaScale");
        if (hubUpd == null || fSr == null || fStarted == null || fDelayTimer == null || fTimer == null ||
            fOriginAlpha == null || fCurveEnd == null || fCurAlpha == null)
        {
            errors.Add("VitaBossScriptCuts: LightFlash missing expected members");
            return sites;
        }
        if (!HasCallTo(hubUpd, "HandleLightFlashHubUpdate"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubLightFlashCache", module.TypeSystem.Object);
            MethodReference fn = MakeCompat(compat, "HandleLightFlashHubUpdate", module.TypeSystem.Void,
                t,
                fSr.FieldType,
                module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Single),
                new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single,
                module.TypeSystem.Single,
                new ByReferenceType(module.TypeSystem.Single),
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = hubUpd.Body.Instructions[0];
            Prepend(hubUpd,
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
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: LightFlash + FrameCallbackHub (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 2. FocusItem

    static int PatchFocusItem(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("FocusItem");
        if (t == null) { errors.Add("VitaBossScriptCuts: FocusItem not found"); return 0; }
        MethodDefinition setAlpha = t.Methods.FirstOrDefault(m => m.Name == "SetAlpha" && !m.HasParameters && m.HasBody);
        MethodDefinition setArrow = t.Methods.FirstOrDefault(m => m.Name == "SetDistanceWarningArrowAngle" && !m.HasParameters && m.HasBody);
        MethodDefinition warnInput = t.Methods.FirstOrDefault(m => m.Name == "HandleDistanceWarningInput" && !m.HasParameters && m.HasBody);
        FieldDefinition fIcon = t.Fields.FirstOrDefault(f => f.Name == "icon");
        FieldDefinition fThrottle = t.Fields.FirstOrDefault(f => f.Name == "focusBarThrottle");
        FieldDefinition fAlpha = t.Fields.FirstOrDefault(f => f.Name == "alpha");
        FieldDefinition fIconOrig = t.Fields.FirstOrDefault(f => f.Name == "iconOriginAlpha");
        FieldDefinition fCountOrig = t.Fields.FirstOrDefault(f => f.Name == "countIconOriginAlpha");
        FieldDefinition fPlayer = t.Fields.FirstOrDefault(f => f.Name == "mPlayer");
        FieldDefinition fPivot = t.Fields.FirstOrDefault(f => f.Name == "distanceWarningArrowPivot");
        FieldDefinition fDisplay = t.Fields.FirstOrDefault(f => f.Name == "distanceWarningDisplay");
        FieldDefinition fArcAnim = t.Fields.FirstOrDefault(f => f.Name == "distanceWarningArcAnimator");
        if (setAlpha == null || setArrow == null || warnInput == null ||
            fIcon == null || fThrottle == null || fAlpha == null || fIconOrig == null || fCountOrig == null ||
            fPlayer == null || fPivot == null || fDisplay == null || fArcAnim == null)
        {
            errors.Add("VitaBossScriptCuts: FocusItem missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubFocusItemCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_FocusItem");
        int sites = 0;

        if (!HasCallTo(setAlpha, "HandleFocusItemSetAlpha"))
        {
            MethodReference fn = MakeCompat(compat, "HandleFocusItemSetAlpha", module.TypeSystem.Void,
                t, fIcon.FieldType, fThrottle.FieldType, new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single, module.TypeSystem.Single);
            Instruction first = setAlpha.Body.Instructions[0];
            Prepend(setAlpha,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIcon),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fThrottle),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fAlpha),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIconOrig),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCountOrig),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(setArrow, "HandleFocusItemDistanceArrow"))
        {
            MethodReference fn = MakeCompat(compat, "HandleFocusItemDistanceArrow", module.TypeSystem.Void,
                t, new ByReferenceType(fPlayer.FieldType), fPivot.FieldType, fDisplay.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = setArrow.Body.Instructions[0];
            Prepend(setArrow,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPlayer),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPivot),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fDisplay),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(warnInput, "ShouldSkipFocusDistanceInput"))
        {
            MethodReference fn = MakeCompat(compat, "ShouldSkipFocusDistanceInput", module.TypeSystem.Boolean,
                t, new ByReferenceType(fPlayer.FieldType), fArcAnim.FieldType);
            Instruction first = warnInput.Body.Instructions[0];
            Prepend(warnInput,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPlayer),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fArcAnim),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: FocusItem (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 3. TreeRootLine

    static int PatchTreeRootLine(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("TreeRootLine");
        if (t == null) { errors.Add("VitaBossScriptCuts: TreeRootLine not found"); return 0; }
        MethodDefinition late = t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        MethodDefinition onEnable = t.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        FieldDefinition fPartSr = t.Fields.FirstOrDefault(f => f.Name == "partSpriteRenderer");
        if (late == null || onEnable == null || fPartSr == null)
        {
            errors.Add("VitaBossScriptCuts: TreeRootLine missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubTreeRootLineCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_TreeRootLine");
        int sites = 0;

        if (!HasCallTo(late, "HandleTreeRootLineLateUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "HandleTreeRootLineLateUpdate", module.TypeSystem.Boolean,
                t, fPartSr.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = late.Body.Instructions[0];
            Prepend(late,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPartSr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onEnable, "ResetTreeRootLineCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetTreeRootLineCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: TreeRootLine (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 4. EyeMoveController

    static int PatchEyeMove(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("EyeMoveController");
        if (t == null) { errors.Add("VitaBossScriptCuts: EyeMoveController not found"); return 0; }
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fLeft = t.Fields.FirstOrDefault(f => f.Name == "toFarLeftAngle");
        FieldDefinition fRight = t.Fields.FirstOrDefault(f => f.Name == "toFarRightAngle");
        if (upd == null || fLeft == null || fRight == null)
        {
            errors.Add("VitaBossScriptCuts: EyeMoveController missing expected members");
            return 0;
        }
        if (HasCallTo(upd, "HandleEyeMoveUpdate")) return 0;

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubEyeMoveCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_EyeMove");
        MethodReference fn = MakeCompat(compat, "HandleEyeMoveUpdate", module.TypeSystem.Void,
            t, module.TypeSystem.Single, module.TypeSystem.Single, new ByReferenceType(module.TypeSystem.Object));

        ExpandShortBranches(upd.Body);
        var insList = upd.Body.Instructions;
        // Insert AFTER VitaLowCuts.ParkCosmetic prologue (ldarg.0; call ParkCosmetic; brfalse anchor; ret) if present.
        Instruction anchor = insList[0];
        for (int i = 0; i + 3 < insList.Count; i++)
        {
            var mr = insList[i + 1].Operand as MethodReference;
            if (insList[i].OpCode == OpCodes.Ldarg_0 &&
                insList[i + 1].OpCode == OpCodes.Call && mr != null && mr.Name == "ParkCosmetic" &&
                (insList[i + 2].OpCode == OpCodes.Brfalse || insList[i + 2].OpCode == OpCodes.Brfalse_S) &&
                insList[i + 3].OpCode == OpCodes.Ret)
            {
                anchor = insList[i + 4];
                break;
            }
        }

        ILProcessor il = upd.Body.GetILProcessor();
        Instruction guard = il.Create(OpCodes.Ldsfld, flag);
        Instruction brSkip = il.Create(OpCodes.Brfalse, anchor);
        il.InsertBefore(anchor, guard);
        il.InsertBefore(anchor, brSkip);
        il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldfld, fLeft));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldfld, fRight));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(anchor, il.Create(OpCodes.Ldflda, cacheField));
        il.InsertBefore(anchor, il.Create(OpCodes.Call, fn));
        il.InsertBefore(anchor, il.Create(OpCodes.Ret));
        RedirectBranches(upd.Body, anchor, guard, brSkip);

        log.Add("VITABOSSSCRIPT: EyeMoveController.Update -> HandleEyeMoveUpdate");
        return 1;
    }

    // ------------------------------------------------------------ 5. ParallaxObject

    static int PatchParallax(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ParallaxObject");
        MethodDefinition late = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaBossScriptCuts: ParallaxObject.LateUpdate not found"); return 0; }
        if (HasCallTo(late, "HandleParallaxLateUpdate")) return 0;

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubParallaxCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_Parallax");
        MethodReference fn = MakeCompat(compat, "HandleParallaxLateUpdate", module.TypeSystem.Void,
            t, new ByReferenceType(module.TypeSystem.Object));
        Instruction first = late.Body.Instructions[0];
        Prepend(late,
            Instruction.Create(OpCodes.Ldsfld, flag),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITABOSSSCRIPT: ParallaxObject.LateUpdate -> HandleParallaxLateUpdate");
        return 1;
    }

    // ------------------------------------------------------------ 7. PlayerUI

    static int PatchPlayerUI(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("PlayerUI");
        if (t == null) { errors.Add("VitaBossScriptCuts: PlayerUI not found"); return 0; }
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        MethodDefinition hpBar = t.Methods.FirstOrDefault(m => m.Name == "setHPBarWithAttrMaxHP" && !m.HasParameters && m.HasBody);
        FieldDefinition fCalc = t.Fields.FirstOrDefault(f => f.Name == "CalcMultipleValue");
        if (upd == null || hpBar == null || fCalc == null)
        {
            errors.Add("VitaBossScriptCuts: PlayerUI missing expected members");
            return 0;
        }

        int sites = 0;
        if (!HasCallTo(upd, "SetActivePlayerUI"))
        {
            TypeReference goRef = FindTypeRef(module, "UnityEngine", "GameObject");
            MethodReference helper = MakeCompat(compat, "SetActivePlayerUI", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
            int n = ReplaceGameObjectSetActive(upd, helper);
            if (n != 1) errors.Add("VitaBossScriptCuts: expected 1 SetActive in PlayerUI.Update, found " + n);
            else sites += n;
        }

        if (!HasCallTo(hpBar, "ShouldSkipPlayerUIHPBar"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubPlayerUICache", module.TypeSystem.Object);
            FieldReference flag = MakeCompatBool(module, compat, "s_PlayerUI");
            MethodReference fn = MakeCompat(compat, "ShouldSkipPlayerUIHPBar", module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Single), new ByReferenceType(module.TypeSystem.Object));
            Instruction first = hpBar.Body.Instructions[0];
            Prepend(hpBar,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCalc),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: PlayerUI (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 8. Combustion_Debuff

    static int PatchCombustion(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("Combustion_Debuff");
        if (t == null) { errors.Add("VitaBossScriptCuts: Combustion_Debuff not found"); return 0; }
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        MethodDefinition clear = t.Methods.FirstOrDefault(m => m.Name == "Clear" && !m.HasParameters && m.HasBody);
        FieldDefinition fFx = t.Fields.FirstOrDefault(f => f.Name == "screenFX");
        if (upd == null || clear == null || fFx == null)
        {
            errors.Add("VitaBossScriptCuts: Combustion_Debuff missing expected members");
            return 0;
        }

        TypeReference goRef = FindTypeRef(module, "UnityEngine", "GameObject");
        MethodReference setActiveHelper = MakeCompat(compat, "SetActiveCombustion", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
        int sites = 0;

        if (!HasCallTo(upd, "SetActiveCombustion"))
        {
            int n = ReplaceGameObjectSetActive(upd, setActiveHelper);
            if (n != 4) errors.Add("VitaBossScriptCuts: expected 4 SetActive in Combustion_Debuff.Update, found " + n);
            else sites += n;
        }

        if (!HasCallTo(clear, "SetActiveCombustion"))
        {
            int n = ReplaceGameObjectSetActive(clear, setActiveHelper);
            if (n != 2) errors.Add("VitaBossScriptCuts: expected 2 SetActive in Combustion_Debuff.Clear, found " + n);
            else sites += n;
        }

        if (!HasCallTo(upd, "SyncCombustionScreenFX"))
        {
            var insList = upd.Body.Instructions;
            Instruction fxStart = null;
            Instruction afterFx = null;
            for (int i = 0; i + 3 < insList.Count; i++)
            {
                var fr = insList[i + 1].Operand as FieldReference;
                var m1 = insList[i + 2].Operand as MethodReference;
                var m2 = insList[i + 3].Operand as MethodReference;
                if (fxStart == null && insList[i].OpCode == OpCodes.Ldarg_0 &&
                    insList[i + 1].OpCode == OpCodes.Ldfld && fr != null && fr.Name == "screenFX" &&
                    m1 != null && m1.Name == "get_transform" &&
                    m2 != null && m2.DeclaringType.FullName == "UnityEngine.Camera" && m2.Name == "get_main")
                {
                    fxStart = insList[i];
                }
                var mr = insList[i].Operand as MethodReference;
                if (fxStart != null && (insList[i].OpCode == OpCodes.Callvirt || insList[i].OpCode == OpCodes.Call) &&
                    mr != null && mr.DeclaringType.FullName == "UnityEngine.Transform" && mr.Name == "set_localScale")
                {
                    afterFx = insList[i].Next;
                    break;
                }
            }
            if (fxStart == null || afterFx == null)
            {
                errors.Add("VitaBossScriptCuts: Combustion_Debuff.Update screenFX sync block not found");
            }
            else
            {
                ExpandShortBranches(upd.Body);
                FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubCombustionCache", module.TypeSystem.Object);
                FieldReference flag = MakeCompatBool(module, compat, "s_Combustion");
                MethodReference fn = MakeCompat(compat, "SyncCombustionScreenFX", module.TypeSystem.Void,
                    fFx.FieldType, new ByReferenceType(module.TypeSystem.Object));
                ILProcessor il = upd.Body.GetILProcessor();
                Instruction guard = il.Create(OpCodes.Ldsfld, flag);
                Instruction brSkip = il.Create(OpCodes.Brfalse, fxStart);
                il.InsertBefore(fxStart, guard);
                il.InsertBefore(fxStart, brSkip);
                il.InsertBefore(fxStart, il.Create(OpCodes.Ldarg_0));
                il.InsertBefore(fxStart, il.Create(OpCodes.Ldfld, fFx));
                il.InsertBefore(fxStart, il.Create(OpCodes.Ldarg_0));
                il.InsertBefore(fxStart, il.Create(OpCodes.Ldflda, cacheField));
                il.InsertBefore(fxStart, il.Create(OpCodes.Call, fn));
                il.InsertBefore(fxStart, il.Create(OpCodes.Br, afterFx));
                RedirectBranches(upd.Body, fxStart, guard, brSkip);
                sites++;
            }
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: Combustion_Debuff (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 9. TextAutoSetRectSize

    static int PatchTextAutoSize(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("TextAutoSetRectSize");
        MethodDefinition late = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaBossScriptCuts: TextAutoSetRectSize.LateUpdate not found"); return 0; }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubTextSizeCache", module.TypeSystem.Object);
        FieldReference flag = MakeCompatBool(module, compat, "s_TextSize");
        int sites = 0;

        if (!HasCallTo(late, "HandleTextAutoSizeLateUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "HandleTextAutoSizeLateUpdate", module.TypeSystem.Void,
                t, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = late.Body.Instructions[0];
            Prepend(late,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        MethodDefinition onEnable = EnsureEnableMethod(module, t, "OnEnable");
        if (!HasCallTo(onEnable, "ResetTextAutoSizeCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetTextAutoSizeCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onEnable.Body.Instructions[0];
            Prepend(onEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: TextAutoSetRectSize (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 10. Misc (RenderTextureResizeWithScreen, ChangeAllInOneValue, ShootAction)

    static int PatchMisc(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_Misc");

        // 10a. RenderTextureResizeWithScreen
        TypeDefinition rtType = module.GetType("RenderTextureResizeWithScreen");
        if (rtType == null)
        {
            errors.Add("VitaBossScriptCuts: RenderTextureResizeWithScreen not found");
        }
        else
        {
            MethodDefinition upd = rtType.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            MethodDefinition onEn = rtType.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
            MethodDefinition getIgnore = rtType.Methods.FirstOrDefault(m => m.Name == "get_EffectiveIgnoreGraphicQuality" && !m.HasParameters && m.HasBody);
            FieldDefinition fScale = rtType.Fields.FirstOrDefault(f => f.Name == "cachedRenderScale");
            FieldDefinition fHasScale = rtType.Fields.FirstOrDefault(f => f.Name == "hasCachedRenderScale");
            if (upd == null || onEn == null || getIgnore == null || fScale == null || fHasScale == null)
            {
                errors.Add("VitaBossScriptCuts: RenderTextureResizeWithScreen missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(rtType, "_rubRtResizeCache", module.TypeSystem.Object);
                if (!HasCallTo(upd, "ShouldSkipRenderTextureResizeUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "ShouldSkipRenderTextureResizeUpdate", module.TypeSystem.Boolean,
                        rtType, module.TypeSystem.Boolean,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = upd.Body.Instructions[0];
                    Prepend(upd,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, getIgnore),
                        Instruction.Create(OpCodes.Ldsflda, fScale),
                        Instruction.Create(OpCodes.Ldsflda, fHasScale),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                if (!HasCallTo(onEn, "ResetRtResizeCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetRtResizeCache", module.TypeSystem.Void, module.TypeSystem.Object);
                    Instruction first = onEn.Body.Instructions[0];
                    Prepend(onEn,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                        Instruction.Create(OpCodes.Call, reset));
                    sites++;
                }
            }
        }

        // 10b. ChangeAllInOneValue
        TypeDefinition caType = module.GetType("ChangeAllInOneValue");
        MethodDefinition caUpd = caType == null ? null : caType.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fPriMat = caType == null ? null : caType.Fields.FirstOrDefault(f => f.Name == "priMat");
        if (caUpd == null || fPriMat == null)
        {
            errors.Add("VitaBossScriptCuts: ChangeAllInOneValue missing expected members");
        }
        else if (!HasCallTo(caUpd, "HandleChangeAllInOneUpdate"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(caType, "_rubChangeAllCache", module.TypeSystem.Object);
            MethodReference fn = MakeCompat(compat, "HandleChangeAllInOneUpdate", module.TypeSystem.Void,
                caType, fPriMat.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = caUpd.Body.Instructions[0];
            Prepend(caUpd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPriMat),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 10c. ShootAction.Update SetActive guards
        TypeDefinition saType = module.GetType("ShootAction");
        MethodDefinition saUpd = saType == null ? null : saType.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (saUpd == null)
        {
            errors.Add("VitaBossScriptCuts: ShootAction.Update not found");
        }
        else if (!HasCallTo(saUpd, "SetActiveMisc"))
        {
            TypeReference goRef = FindTypeRef(module, "UnityEngine", "GameObject");
            MethodReference helper = MakeCompat(compat, "SetActiveMisc", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
            int n = ReplaceGameObjectSetActive(saUpd, helper);
            if (n != 7) errors.Add("VitaBossScriptCuts: expected 7 SetActive in ShootAction.Update, found " + n);
            else sites += n;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: Misc (RenderTextureResizeWithScreen/ChangeAllInOneValue/ShootAction) (" + sites + ")");
        return sites;
    }
}
