// PS Vita hot-script and idle-animator cuts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf.cs  (RouteSpriteCulling)
//   - tools/downgrade/rewriter/Perf3.cs (ThrottleBlendChecks)
//   - tools/downgrade/rewriter/Perf4.cs (NoKeyboardReads, ThrottleHazardTriggers, LighterFocusItems,
//                                        CachedCanvasGraphic, RouteBurnParticles)
//   - tools/downgrade/rewriter/Perf8.cs (CacheMaskees, SleepIdleLavas, SleepIdleEyes, SleepScrubbedHud, QuietHiddenIcons)
//   - tools/downgrade/rewriter/Perf9.cs (SkipStillBezierPoints, FlipOnlyOnChange)
//
// Dispatches by types present in `module`:
//   - InControl.dll:                 NoKeyboardReads
//   - Assembly-CSharp-firstpass.dll: ThrottleBlendChecks, SkipStillBezierPoints, CacheMaskees
//   - Assembly-CSharp.dll:           Install, RouteSpriteCulling, ThrottleHazardTriggers, LighterFocusItems,
//                                    CachedCanvasGraphic, FlipOnlyOnChange, RouteBurnParticles,
//                                    SleepIdleLavas, SleepIdleEyes, SleepScrubbedHud, QuietHiddenIcons

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaScriptCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaScriptCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isInControl = module.GetType("InControl.UnityKeyboardProvider") != null;
        bool isFirstpass = module.GetType("BlendModes.BlendModeEffect") != null;
        bool isMain = module.GetType("ApplicationCore") != null;
        if (!isInControl && !isFirstpass && !isMain)
        {
            errors.Add("VitaScriptCuts: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaScriptCuts", module, compatRef);

        int sites = 0;
        if (isInControl)
            sites += PatchNoKeyboard(module, compatTypeRef, log, errors);
        if (isFirstpass)
        {
            sites += PatchThrottleBlendChecks(module, compatTypeRef, log, errors);
            sites += PatchSkipStillBezierPoints(module, compatTypeRef, log, errors);
            sites += PatchCacheMaskees(module, compatTypeRef, log, errors);
        }
        if (isMain)
        {
            sites += PatchInstall(module, compatTypeRef, log, errors);
            sites += PatchSpriteCulling(module, compatTypeRef, log, errors);
            sites += PatchHazardTriggers(module, compatTypeRef, log, errors);
            sites += PatchLighterFocusItems(module, compatTypeRef, log, errors);
            sites += PatchCachedCanvasGraphic(module, compatTypeRef, log, errors);
            sites += PatchFlipOnlyOnChange(module, compatTypeRef, log, errors);
            sites += PatchBurnParticles(module, compatTypeRef, log, errors);
            sites += PatchSleepIdleLavas(module, compatTypeRef, log, errors);
            sites += PatchSleepIdleEyes(module, compatTypeRef, log, errors);
            sites += PatchSleepScrubbedHud(module, compatTypeRef, log, errors);
            sites += PatchQuietHiddenIcons(module, compatTypeRef, log, errors);
        }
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

    static void Prepend(MethodDefinition method, params Instruction[] ins)
    {
        ILProcessor il = method.Body.GetILProcessor();
        Instruction first = method.Body.Instructions[0];
        for (int i = 0; i < ins.Length; i++)
            il.InsertBefore(first, ins[i]);
    }

    static TypeReference FindCoreType(ModuleDefinition module, string ns, string name)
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

    static int PatchNoKeyboard(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition p = module.GetType("InControl.UnityKeyboardProvider");
        TypeDefinition km = p == null ? null : p.NestedTypes.FirstOrDefault(n => n.Name == "KeyMapping");
        MethodDefinition get = km == null ? null : km.Methods.FirstOrDefault(m => m.Name == "get_IsPressed" && m.HasBody);
        if (get == null) { errors.Add("VitaScriptCuts: KeyMapping.get_IsPressed not found"); return 0; }
        if (HasCallTo(get, "NoKeyboard")) return 0;
        MethodReference fn = MakeCompat(compat, "NoKeyboard", module.TypeSystem.Boolean);
        Instruction first = get.Body.Instructions[0];
        Prepend(get,
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ldc_I4_0),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASCRIPT: InControl KeyMapping.get_IsPressed -> NoKeyboard");
        return 1;
    }

    static int PatchThrottleBlendChecks(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("BlendModes.BlendModeEffect");
        MethodDefinition late = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaScriptCuts: BlendModeEffect.LateUpdate not found"); return 0; }
        if (HasCallTo(late, "SkipBlendCheck")) return 0;
        TypeReference mb = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        if (mb == null) { errors.Add("VitaScriptCuts: UnityEngine.MonoBehaviour ref not found"); return 0; }
        MethodReference fn = MakeCompat(compat, "SkipBlendCheck", module.TypeSystem.Boolean, mb);
        Instruction first = late.Body.Instructions[0];
        Prepend(late,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASCRIPT: BlendModeEffect.LateUpdate -> SkipBlendCheck");
        return 1;
    }

    static int PatchSkipStillBezierPoints(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("BezierPoint");
        MethodDefinition upd = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition curve = t == null ? null : t.Fields.FirstOrDefault(f => f.Name == "_curve");
        if (upd == null || curve == null) { errors.Add("VitaScriptCuts: BezierPoint.Update/_curve not found"); return 0; }
        if (HasCallTo(upd, "BezierSkip")) return 0;
        MethodReference getTransform = upd.Body.Instructions.Select(i => i.Operand as MethodReference)
            .FirstOrDefault(m => m != null && m.Name == "get_transform");
        MethodReference getDirty = upd.Body.Instructions.Select(i => i.Operand as MethodReference)
            .FirstOrDefault(m => m != null && m.Name == "get_dirty");
        if (getTransform == null || getDirty == null)
        {
            errors.Add("VitaScriptCuts: BezierPoint.Update missing get_transform or get_dirty");
            return 0;
        }
        MethodReference fn = MakeCompat(compat, "BezierSkip", module.TypeSystem.Boolean, getTransform.ReturnType, module.TypeSystem.Boolean);
        Instruction first = upd.Body.Instructions[0];
        Prepend(upd,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, getTransform),
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldfld, curve),
            Instruction.Create(OpCodes.Callvirt, getDirty),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASCRIPT: BezierPoint.Update -> BezierSkip");
        return 1;
    }

    static int PatchCacheMaskees(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ToJ.Mask");
        MethodDefinition upd = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "UpdateMasking" && !m.HasParameters && m.HasBody);
        if (upd == null) { errors.Add("VitaScriptCuts: ToJ.Mask.UpdateMasking not found"); return 0; }
        if (HasCallTo(upd, "MaskCached")) return 0;
        MethodReference fn = MakeCompat(compat, "MaskCached", module.TypeSystem.Boolean, module.TypeSystem.Boolean);
        int n = 0;
        foreach (Instruction ins in upd.Body.Instructions.ToList())
        {
            var fr = ins.Operand as FieldReference;
            if (ins.OpCode == OpCodes.Ldfld && fr != null && fr.Name == "cacheMaskees")
            {
                upd.Body.GetILProcessor().InsertAfter(ins, Instruction.Create(OpCodes.Call, fn));
                n++;
            }
        }
        if (n == 0) errors.Add("VitaScriptCuts: ToJ.Mask.UpdateMasking had no cacheMaskees read");
        else log.Add("VITASCRIPT: ToJ.Mask.UpdateMasking -> MaskCached (" + n + ")");
        return n;
    }

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = core == null ? null : core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null) { errors.Add("VitaScriptCuts: ApplicationCore.Awake not found"); return 0; }
        if (HasCallTo(awake, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompat(compat, "Install", module.TypeSystem.Void)));
        log.Add("VITASCRIPT: ApplicationCore.Awake -> Install()");
        return 1;
    }

    static int PatchSpriteCulling(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("CullSpriteRenddereByCamera");
        MethodDefinition upd = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (upd == null) { errors.Add("VitaScriptCuts: CullSpriteRenddereByCamera.Update not found"); return 0; }
        if (HasCallTo(upd, "UnityCulls")) return 0;
        TypeReference beh = FindCoreType(module, "UnityEngine", "Behaviour");
        if (beh == null) { errors.Add("VitaScriptCuts: UnityEngine.Behaviour ref not found"); return 0; }
        MethodReference fn = MakeCompat(compat, "UnityCulls", module.TypeSystem.Boolean, beh);
        Instruction first = upd.Body.Instructions[0];
        Prepend(upd,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASCRIPT: CullSpriteRenddereByCamera.Update -> UnityCulls");
        return 1;
    }

    static int PatchHazardTriggers(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ColliderTrigger");
        MethodDefinition upd = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (upd == null) { errors.Add("VitaScriptCuts: ColliderTrigger.Update not found"); return 0; }
        if (HasCallTo(upd, "SkipTrigger")) return 0;
        TypeReference mb = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        MethodReference fn = MakeCompat(compat, "SkipTrigger", module.TypeSystem.Boolean, mb);
        Instruction first = upd.Body.Instructions[0];
        Prepend(upd,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITASCRIPT: ColliderTrigger.Update -> SkipTrigger");
        return 1;
    }

    static int PatchLighterFocusItems(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("FocusItem");
        if (t == null) { errors.Add("VitaScriptCuts: FocusItem not found"); return 0; }
        int n = 0;
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (upd != null && !HasCallTo(upd, "FocusWallEvery"))
        {
            MethodReference fn = MakeCompat(compat, "FocusWallEvery", module.TypeSystem.Int32);
            var ins = upd.Body.Instructions;
            for (int i = 0; i + 1 < ins.Count; i++)
            {
                if (ins[i].OpCode == OpCodes.Ldc_I4_1 && ins[i + 1].OpCode == OpCodes.Rem)
                {
                    ins[i].OpCode = OpCodes.Call;
                    ins[i].Operand = fn;
                    n++;
                }
            }
        }
        MethodDefinition arrow = t.Methods.FirstOrDefault(m => m.Name == "SetDistanceWarningArrowAngle" && m.HasBody);
        if (arrow != null && !HasCallTo(arrow, "SetRotationIfChanged"))
        {
            foreach (Instruction ins in arrow.Body.Instructions)
            {
                var mr = ins.Operand as MethodReference;
                if (mr == null || (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt) ||
                    mr.DeclaringType.FullName != "UnityEngine.Transform") continue;
                if (mr.Name == "set_rotation")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "SetRotationIfChanged", module.TypeSystem.Void, mr.DeclaringType, mr.Parameters[0].ParameterType);
                    n++;
                }
                else if (mr.Name == "set_localPosition")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "SetLocalPositionIfChanged", module.TypeSystem.Void, mr.DeclaringType, mr.Parameters[0].ParameterType);
                    n++;
                }
            }
        }
        if (n > 0) log.Add("VITASCRIPT: FocusItem -> FocusWallEvery + arrow write-if-changed (" + n + ")");
        return n;
    }

    static int PatchCachedCanvasGraphic(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("CanvasIdleDisabler");
        MethodDefinition late = t == null ? null : t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        if (late == null) { errors.Add("VitaScriptCuts: CanvasIdleDisabler.LateUpdate not found"); return 0; }
        if (HasCallTo(late, "CanvasGraphic")) return 0;
        int n = 0;
        foreach (Instruction ins in late.Body.Instructions)
        {
            var gm = ins.Operand as GenericInstanceMethod;
            if (gm != null && (ins.OpCode == OpCodes.Call || ins.OpCode == OpCodes.Callvirt) &&
                gm.Name == "GetComponentInChildren" && gm.GenericArguments.Count == 1 &&
                gm.GenericArguments[0].FullName == "UnityEngine.UI.Graphic" && gm.Parameters.Count == 1)
            {
                ins.OpCode = OpCodes.Call;
                ins.Operand = MakeCompat(compat, "CanvasGraphic", gm.GenericArguments[0], gm.DeclaringType, module.TypeSystem.Boolean);
                n++;
            }
        }
        if (n == 0) errors.Add("VitaScriptCuts: CanvasIdleDisabler.LateUpdate had no GetComponentInChildren<Graphic>(bool)");
        else log.Add("VITASCRIPT: CanvasIdleDisabler.LateUpdate -> CanvasGraphic");
        return n;
    }

    static int PatchFlipOnlyOnChange(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("PlagueRootBody");
        if (t == null) { errors.Add("VitaScriptCuts: PlagueRootBody not found"); return 0; }
        int n = 0;
        foreach (MethodDefinition m in t.Methods.Where(x => x.Name == "SetFlip" && x.HasBody))
        {
            if (HasCallTo(m, "SetLocalScaleIfChanged")) continue;
            foreach (Instruction ins in m.Body.Instructions)
            {
                var mr = ins.Operand as MethodReference;
                if (mr != null && ins.OpCode == OpCodes.Callvirt && mr.Name == "set_localScale" &&
                    mr.DeclaringType.FullName == "UnityEngine.Transform")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "SetLocalScaleIfChanged", module.TypeSystem.Void, mr.DeclaringType, mr.Parameters[0].ParameterType);
                    n++;
                }
            }
        }
        if (n > 0) log.Add("VITASCRIPT: PlagueRootBody.SetFlip -> SetLocalScaleIfChanged (" + n + ")");
        return n;
    }

    static int PatchBurnParticles(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("Combustion_Debuff");
        if (t == null) { errors.Add("VitaScriptCuts: Combustion_Debuff not found"); return 0; }
        int n = 0;
        foreach (MethodDefinition m in t.Methods.Where(x => x.HasBody))
        {
            foreach (Instruction ins in m.Body.Instructions)
            {
                var mr = ins.Operand as MethodReference;
                if (mr == null || (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt) ||
                    mr.DeclaringType.FullName != "UnityEngine.ParticleSystem") continue;
                if (mr.Name == "get_isPlaying")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "BurnPlaying", module.TypeSystem.Boolean, mr.DeclaringType);
                    n++;
                }
                else if (mr.Name == "get_particleCount")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "BurnCount", module.TypeSystem.Int32, mr.DeclaringType);
                    n++;
                }
            }
        }
        if (n > 0) log.Add("VITASCRIPT: Combustion_Debuff -> BurnPlaying/BurnCount (" + n + ")");
        return n;
    }

    static int PatchSleepIdleLavas(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("NestlingLava");
        if (t == null) { errors.Add("VitaScriptCuts: NestlingLava not found"); return 0; }
        TypeReference mb = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        int n = 0;
        MethodDefinition awake = t.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake != null && !HasCallTo(awake, "LavaRegister"))
        {
            Prepend(awake, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, MakeCompat(compat, "LavaRegister", module.TypeSystem.Void, mb)));
            n++;
        }
        foreach (string mn in new[] { "SetStart", "SetEnd" })
        {
            MethodDefinition m = t.Methods.FirstOrDefault(x => x.Name == mn && !x.HasParameters && x.HasBody);
            if (m != null && !HasCallTo(m, "LavaWake"))
            {
                Prepend(m, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, MakeCompat(compat, "LavaWake", module.TypeSystem.Void, mb)));
                n++;
            }
        }
        if (n > 0) log.Add("VITASCRIPT: NestlingLava -> LavaRegister/LavaWake (" + n + ")");
        return n;
    }

    static int PatchSleepIdleEyes(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("SmallEye");
        if (t == null) { errors.Add("VitaScriptCuts: SmallEye not found"); return 0; }
        TypeReference mb = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        int n = 0;
        MethodDefinition onEnable = EnsureEnableMethod(module, t, "OnEnable");
        if (!HasCallTo(onEnable, "EyeRegister"))
        {
            Prepend(onEnable, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, MakeCompat(compat, "EyeRegister", module.TypeSystem.Void, mb)));
            n++;
        }
        foreach (string mn in new[] { "Open", "Close" })
        {
            MethodDefinition m = t.Methods.FirstOrDefault(x => x.Name == mn && !x.HasParameters && x.HasBody);
            if (m != null && !HasCallTo(m, "EyeWake"))
            {
                Prepend(m, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, MakeCompat(compat, "EyeWake", module.TypeSystem.Void, mb)));
                n++;
            }
        }
        if (n > 0) log.Add("VITASCRIPT: SmallEye -> EyeRegister/EyeWake (" + n + ")");
        return n;
    }

    static int PatchSleepScrubbedHud(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int n = 0;
        TypeReference compRef = FindCoreType(module, "UnityEngine", "Component");
        TypeDefinition dust = module.GetType("BloodDustDisplayWithAnimator");
        MethodDefinition dustUpd = dust == null ? null : dust.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (dustUpd != null && !HasCallTo(dustUpd, "HudPlay"))
        {
            foreach (Instruction ins in dustUpd.Body.Instructions)
            {
                var mr = ins.Operand as MethodReference;
                if (mr != null && mr.DeclaringType.FullName == "UnityEngine.Animator" && mr.Name == "Play" &&
                    mr.Parameters.Count == 3 && mr.Parameters[0].ParameterType.FullName == "System.String")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = MakeCompat(compat, "HudPlay", module.TypeSystem.Void,
                        mr.DeclaringType, module.TypeSystem.String, module.TypeSystem.Int32, module.TypeSystem.Single);
                    n++;
                }
            }
        }
        foreach (string name in new[] { "BossUI", "PlayerUI" })
        {
            TypeDefinition t = module.GetType(name);
            if (t == null) continue;
            FieldDefinition anim = t.Fields.FirstOrDefault(f => f.Name == "animator" && f.FieldType.FullName == "UnityEngine.Animator");
            MethodDefinition setAlpha = t.Methods.FirstOrDefault(m => m.Name == "SetAlpha" && m.Parameters.Count == 1 &&
                m.Parameters[0].ParameterType.FullName == "System.Single" && m.HasBody);
            if (anim != null && setAlpha != null && !HasCallTo(setAlpha, "HudScrub"))
            {
                MethodReference fn = MakeCompat(compat, "HudScrub", module.TypeSystem.Boolean, compRef, anim.FieldType, module.TypeSystem.Single);
                Instruction first = setAlpha.Body.Instructions[0];
                Prepend(setAlpha,
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, anim),
                    Instruction.Create(OpCodes.Ldarg_1),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ret));
                n++;
            }
            if (name == "BossUI" && anim != null)
            {
                MethodDefinition shake = t.Methods.FirstOrDefault(m => m.Name == "HurtShakeAnimation" && !m.HasParameters && m.HasBody);
                if (shake != null && !HasCallTo(shake, "HudShakeWake"))
                {
                    Prepend(shake,
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldfld, anim),
                        Instruction.Create(OpCodes.Call, MakeCompat(compat, "HudShakeWake", module.TypeSystem.Void, anim.FieldType)));
                    n++;
                }
            }
        }
        if (n > 0) log.Add("VITASCRIPT: BossUI/PlayerUI/BloodDust -> HudScrub/HudPlay/HudShakeWake (" + n + ")");
        return n;
    }

    static int PatchQuietHiddenIcons(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ControllerIcon");
        if (t == null) { errors.Add("VitaScriptCuts: ControllerIcon not found"); return 0; }
        FieldDefinition img = t.Fields.FirstOrDefault(f => f.Name == "targetImage");
        FieldDefinition sr = t.Fields.FirstOrDefault(f => f.Name == "targetSpriteRenderer");
        MethodDefinition set = t.Methods.FirstOrDefault(m => m.Name == "SetSprite" && !m.HasParameters && m.HasBody && !m.IsStatic);
        MethodDefinition upd = t.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody && !m.IsStatic);
        if (img == null || sr == null || set == null || upd == null)
        {
            errors.Add("VitaScriptCuts: ControllerIcon missing expected members");
            return 0;
        }
        TypeReference mb = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        int n = 0;
        if (!HasCallTo(set, "IconSkip"))
        {
            MethodReference skip = MakeCompat(compat, "IconSkip", module.TypeSystem.Boolean, mb, img.FieldType, sr.FieldType);
            Instruction first = set.Body.Instructions[0];
            Prepend(set,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, img),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, sr),
                Instruction.Create(OpCodes.Call, skip),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            n++;
        }
        if (!HasCallTo(upd, "IconDue"))
        {
            MethodReference due = MakeCompat(compat, "IconDue", module.TypeSystem.Boolean, mb, img.FieldType, sr.FieldType);
            Instruction start = upd.Body.Instructions[0];
            Prepend(upd,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, img),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, sr),
                Instruction.Create(OpCodes.Call, due),
                Instruction.Create(OpCodes.Brfalse, start),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, set));
            n++;
        }
        if (n > 0) log.Add("VITASCRIPT: ControllerIcon -> IconSkip/IconDue (" + n + ")");
        return n;
    }
}
