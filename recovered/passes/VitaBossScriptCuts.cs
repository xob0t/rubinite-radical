// PS Vita boss-scene hot-script IL optimization pass for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Every cut is guarded by a RubCompat.VitaBossScriptCuts static bool (all false on PC by default; on by default on PS Vita),
// idempotent, zero-reflection, and behavior-identical.
//
// Runs on Assembly-CSharp.dll:
//   - Install: ApplicationCore.Awake
//   - LightFlash: FrameCallbackHub/Runner.Update + LightFlash.HubUpdate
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
    const string CompatType = "RubCompat.VitaBossScriptCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaBossScriptCuts: unexpected module " + module.Name);
            return 0;
        }

        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaBossScriptCuts");

        int sites = 0;
        sites += PassHelpers.PatchApplicationCoreInstall(module, compat, "VitaBossScriptCuts", "VITABOSSSCRIPT: ApplicationCore.Awake -> Install()", log, errors);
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

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static FieldDefinition EnsureNonSerializedField(TypeDefinition type, string name, TypeReference fieldType) { return PassHelpers.EnsureNonSerializedField(type, name, fieldType, false); }

    // ------------------------------------------------------------ 1. LightFlash + FrameCallbackHub

    static int PatchLightFlash(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_LightFlash");

        TypeDefinition hub = module.GetType("FrameCallbackHub");
        TypeDefinition runner = hub == null ? null : hub.NestedTypes.FirstOrDefault(n => n.Name == "Runner");
        MethodDefinition runnerUpd = PassHelpers.FindMethod(runner, "Update");
        if (runnerUpd == null)
        {
            errors.Add("VitaBossScriptCuts: FrameCallbackHub/Runner.Update not found");
        }
        else if (!HasCallTo(runnerUpd, "BeginHubUpdate"))
        {
            PassHelpers.PrependIfFlag(runnerUpd, flag,
                Instruction.Create(OpCodes.Call, PassHelpers.MakeCompatMethod(compat, "BeginHubUpdate", module.TypeSystem.Void)));
            sites++;
        }

        TypeDefinition t = module.GetType("LightFlash");
        if (t == null) { errors.Add("VitaBossScriptCuts: LightFlash not found"); return sites; }
        MethodDefinition hubUpd = PassHelpers.FindMethod(t, "HubUpdate");
        FieldDefinition fSr = PassHelpers.FindField(t, "lightRenderer");
        FieldDefinition fStarted = PassHelpers.FindField(t, "started");
        FieldDefinition fDelayTimer = PassHelpers.FindField(t, "delayTimer");
        FieldDefinition fTimer = PassHelpers.FindField(t, "timer");
        FieldDefinition fOriginAlpha = PassHelpers.FindField(t, "originAlpha");
        FieldDefinition fCurveEnd = PassHelpers.FindField(t, "curveEndTime");
        FieldDefinition fCurAlpha = PassHelpers.FindField(t, "currentAlphaScale");
        if (hubUpd == null || fSr == null || fStarted == null || fDelayTimer == null || fTimer == null ||
            fOriginAlpha == null || fCurveEnd == null || fCurAlpha == null)
        {
            errors.Add("VitaBossScriptCuts: LightFlash missing expected members");
            return sites;
        }
        if (!HasCallTo(hubUpd, "HandleLightFlashHubUpdate"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubLightFlashCache", module.TypeSystem.Object);
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleLightFlashHubUpdate", module.TypeSystem.Void,
                t,
                fSr.FieldType,
                module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Single),
                new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single,
                module.TypeSystem.Single,
                new ByReferenceType(module.TypeSystem.Single),
                new ByReferenceType(module.TypeSystem.Object));
            PassHelpers.PrependIfFlag(hubUpd, flag,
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
        MethodDefinition setAlpha = PassHelpers.FindMethod(t, "SetAlpha");
        MethodDefinition setArrow = PassHelpers.FindMethod(t, "SetDistanceWarningArrowAngle");
        MethodDefinition warnInput = PassHelpers.FindMethod(t, "HandleDistanceWarningInput");
        FieldDefinition fIcon = PassHelpers.FindField(t, "icon");
        FieldDefinition fThrottle = PassHelpers.FindField(t, "focusBarThrottle");
        FieldDefinition fAlpha = PassHelpers.FindField(t, "alpha");
        FieldDefinition fIconOrig = PassHelpers.FindField(t, "iconOriginAlpha");
        FieldDefinition fCountOrig = PassHelpers.FindField(t, "countIconOriginAlpha");
        FieldDefinition fPlayer = PassHelpers.FindField(t, "mPlayer");
        FieldDefinition fPivot = PassHelpers.FindField(t, "distanceWarningArrowPivot");
        FieldDefinition fDisplay = PassHelpers.FindField(t, "distanceWarningDisplay");
        FieldDefinition fArcAnim = PassHelpers.FindField(t, "distanceWarningArcAnimator");
        if (setAlpha == null || setArrow == null || warnInput == null ||
            fIcon == null || fThrottle == null || fAlpha == null || fIconOrig == null || fCountOrig == null ||
            fPlayer == null || fPivot == null || fDisplay == null || fArcAnim == null)
        {
            errors.Add("VitaBossScriptCuts: FocusItem missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubFocusItemCache", module.TypeSystem.Object);
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_FocusItem");
        int sites = 0;

        if (!HasCallTo(setAlpha, "HandleFocusItemSetAlpha"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleFocusItemSetAlpha", module.TypeSystem.Void,
                t, fIcon.FieldType, fThrottle.FieldType, new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single, module.TypeSystem.Single, new ByReferenceType(module.TypeSystem.Object));
            PassHelpers.PrependIfFlag(setAlpha, flag,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIcon),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fThrottle),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fAlpha),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIconOrig),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCountOrig),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(setArrow, "HandleFocusItemDistanceArrow"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleFocusItemDistanceArrow", module.TypeSystem.Void,
                t, new ByReferenceType(fPlayer.FieldType), fPivot.FieldType, fDisplay.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            PassHelpers.PrependIfFlag(setArrow, flag,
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
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "ShouldSkipFocusDistanceInput", module.TypeSystem.Boolean,
                t, new ByReferenceType(fPlayer.FieldType), fArcAnim.FieldType);
            Instruction first = warnInput.Body.Instructions[0];
            PassHelpers.Prepend(warnInput,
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

        MethodDefinition transComplete = PassHelpers.FindMethod(t, "HandleTransitionAnimationComplete");
        MethodDefinition getIconCtrl = t.Methods.FirstOrDefault(m => m.Name == "get_iconAnimatorController" && !m.HasParameters);
        if (transComplete == null || getIconCtrl == null)
        {
            errors.Add("VitaBossScriptCuts: FocusItem.HandleTransitionAnimationComplete or get_iconAnimatorController not found");
        }
        else if (!HasCallTo(transComplete, "IsFocusIconTransitionState"))
        {
            MethodReference getCurAnim = transComplete.Body.Instructions
                .Select(i => i.Operand as MethodReference)
                .FirstOrDefault(mr => mr != null && mr.Name == "get_currentAnimation");
            if (getCurAnim == null)
            {
                errors.Add("VitaBossScriptCuts: FocusItem.HandleTransitionAnimationComplete missing get_currentAnimation call");
            }
            else
            {
                MethodReference isTrans = PassHelpers.MakeCompatMethod(compat, "IsFocusIconTransitionState", module.TypeSystem.Boolean, module.TypeSystem.Int32);
                Instruction first = transComplete.Body.Instructions[0];
                PassHelpers.Prepend(transComplete,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Call, getIconCtrl),
                    Instruction.Create(OpCodes.Callvirt, getCurAnim),
                    Instruction.Create(OpCodes.Call, isTrans),
                    Instruction.Create(OpCodes.Brtrue, first),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        // ImageColorSetter.LateUpdate: write Image.color only when RGBA differs from current color.
        TypeDefinition icsType = module.GetType("ImageColorSetter");
        MethodDefinition icsLate = PassHelpers.FindMethod(icsType, "LateUpdate");
        FieldDefinition fIcsImage = icsType == null ? null : PassHelpers.FindField(icsType, "image");
        if (icsLate == null || fIcsImage == null)
        {
            errors.Add("VitaBossScriptCuts: ImageColorSetter.LateUpdate or image field not found");
        }
        else if (!HasCallTo(icsLate, "HandleImageColorSetterLateUpdate"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleImageColorSetterLateUpdate", module.TypeSystem.Void,
                icsType, fIcsImage.FieldType);
            PassHelpers.PrependIfFlag(icsLate, flag,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIcsImage),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: FocusItem/ImageColorSetter (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 3. TreeRootLine

    static int PatchTreeRootLine(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("TreeRootLine");
        if (t == null) { errors.Add("VitaBossScriptCuts: TreeRootLine not found"); return 0; }
        MethodDefinition late = PassHelpers.FindMethod(t, "LateUpdate");
        MethodDefinition onEnable = PassHelpers.FindMethod(t, "OnEnable");
        FieldDefinition fPartSr = PassHelpers.FindField(t, "partSpriteRenderer");
        if (late == null || onEnable == null || fPartSr == null)
        {
            errors.Add("VitaBossScriptCuts: TreeRootLine missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubTreeRootLineCache", module.TypeSystem.Object);
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_TreeRootLine");
        int sites = 0;

        if (!HasCallTo(late, "HandleTreeRootLineLateUpdate"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleTreeRootLineLateUpdate", module.TypeSystem.Boolean,
                t, fPartSr.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = late.Body.Instructions[0];
            PassHelpers.Prepend(late,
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

        sites += PassHelpers.PrependCacheReset(module, onEnable, compat, flag, cacheField, "ResetTreeRootLineCache");

        if (sites > 0) log.Add("VITABOSSSCRIPT: TreeRootLine (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 4. EyeMoveController

    static int PatchEyeMove(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("EyeMoveController");
        if (t == null) { errors.Add("VitaBossScriptCuts: EyeMoveController not found"); return 0; }
        MethodDefinition upd = PassHelpers.FindMethod(t, "Update");
        FieldDefinition fLeft = PassHelpers.FindField(t, "toFarLeftAngle");
        FieldDefinition fRight = PassHelpers.FindField(t, "toFarRightAngle");
        if (upd == null || fLeft == null || fRight == null)
        {
            errors.Add("VitaBossScriptCuts: EyeMoveController missing expected members");
            return 0;
        }
        if (HasCallTo(upd, "HandleEyeMoveUpdate")) return 0;

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubEyeMoveCache", module.TypeSystem.Object);
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_EyeMove");
        MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleEyeMoveUpdate", module.TypeSystem.Void,
            t, module.TypeSystem.Single, module.TypeSystem.Single, new ByReferenceType(module.TypeSystem.Object));

        PassHelpers.ExpandShortBranches(upd.Body);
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
        PassHelpers.RedirectBranches(upd.Body, anchor, guard, brSkip);

        log.Add("VITABOSSSCRIPT: EyeMoveController.Update -> HandleEyeMoveUpdate");
        return 1;
    }

    // ------------------------------------------------------------ 5. ParallaxObject

    static int PatchParallax(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ParallaxObject");
        MethodDefinition late = PassHelpers.FindMethod(t, "LateUpdate");
        if (late == null) { errors.Add("VitaBossScriptCuts: ParallaxObject.LateUpdate not found"); return 0; }
        if (HasCallTo(late, "HandleParallaxLateUpdate")) return 0;

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubParallaxCache", module.TypeSystem.Object);
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_Parallax");
        MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleParallaxLateUpdate", module.TypeSystem.Void,
            t, new ByReferenceType(module.TypeSystem.Object));
        PassHelpers.PrependIfFlag(late, flag,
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
        MethodDefinition upd = PassHelpers.FindMethod(t, "Update");
        MethodDefinition hpBar = PassHelpers.FindMethod(t, "setHPBarWithAttrMaxHP");
        FieldDefinition fCalc = PassHelpers.FindField(t, "CalcMultipleValue");
        if (upd == null || hpBar == null || fCalc == null)
        {
            errors.Add("VitaBossScriptCuts: PlayerUI missing expected members");
            return 0;
        }

        int sites = 0;
        if (!HasCallTo(upd, "SetActivePlayerUI"))
        {
            TypeReference goRef = PassHelpers.FindTypeRef(module, "UnityEngine", "GameObject");
            MethodReference helper = PassHelpers.MakeCompatMethod(compat, "SetActivePlayerUI", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
            int n = PassHelpers.ReplaceGameObjectSetActive(upd, helper);
            if (n != 1) errors.Add("VitaBossScriptCuts: expected 1 SetActive in PlayerUI.Update, found " + n);
            else sites += n;
        }

        if (!HasCallTo(hpBar, "ShouldSkipPlayerUIHPBar"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubPlayerUICache", module.TypeSystem.Object);
            FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_PlayerUI");
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "ShouldSkipPlayerUIHPBar", module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Single), new ByReferenceType(module.TypeSystem.Object));
            Instruction first = hpBar.Body.Instructions[0];
            PassHelpers.Prepend(hpBar,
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
        MethodDefinition upd = PassHelpers.FindMethod(t, "Update");
        MethodDefinition clear = PassHelpers.FindMethod(t, "Clear");
        FieldDefinition fFx = PassHelpers.FindField(t, "screenFX");
        if (upd == null || clear == null || fFx == null)
        {
            errors.Add("VitaBossScriptCuts: Combustion_Debuff missing expected members");
            return 0;
        }

        TypeReference goRef = PassHelpers.FindTypeRef(module, "UnityEngine", "GameObject");
        MethodReference setActiveHelper = PassHelpers.MakeCompatMethod(compat, "SetActiveCombustion", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
        int sites = 0;

        if (!HasCallTo(upd, "SetActiveCombustion"))
        {
            int n = PassHelpers.ReplaceGameObjectSetActive(upd, setActiveHelper);
            if (n != 4) errors.Add("VitaBossScriptCuts: expected 4 SetActive in Combustion_Debuff.Update, found " + n);
            else sites += n;
        }

        if (!HasCallTo(clear, "SetActiveCombustion"))
        {
            int n = PassHelpers.ReplaceGameObjectSetActive(clear, setActiveHelper);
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
                PassHelpers.ExpandShortBranches(upd.Body);
                FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubCombustionCache", module.TypeSystem.Object);
                FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_Combustion");
                MethodReference fn = PassHelpers.MakeCompatMethod(compat, "SyncCombustionScreenFX", module.TypeSystem.Void,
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
                PassHelpers.RedirectBranches(upd.Body, fxStart, guard, brSkip);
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
        MethodDefinition late = PassHelpers.FindMethod(t, "LateUpdate");
        if (late == null) { errors.Add("VitaBossScriptCuts: TextAutoSetRectSize.LateUpdate not found"); return 0; }

        FieldDefinition cacheField = EnsureNonSerializedField(t, "_rubTextSizeCache", module.TypeSystem.Object);
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_TextSize");
        int sites = 0;

        if (!HasCallTo(late, "HandleTextAutoSizeLateUpdate"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleTextAutoSizeLateUpdate", module.TypeSystem.Void,
                t, new ByReferenceType(module.TypeSystem.Object));
            PassHelpers.PrependIfFlag(late, flag,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        MethodDefinition onEnable = PassHelpers.EnsureLifecycleMethod(module, t, "OnEnable");
        sites += PassHelpers.PrependCacheReset(module, onEnable, compat, flag, cacheField, "ResetTextAutoSizeCache");

        if (sites > 0) log.Add("VITABOSSSCRIPT: TextAutoSetRectSize (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 10. Misc (RenderTextureResizeWithScreen, ChangeAllInOneValue, ShootAction)

    static int PatchMisc(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = PassHelpers.MakeCompatBool(module, compat, "s_Misc");

        // 10a. RenderTextureResizeWithScreen
        TypeDefinition rtType = module.GetType("RenderTextureResizeWithScreen");
        if (rtType == null)
        {
            errors.Add("VitaBossScriptCuts: RenderTextureResizeWithScreen not found");
        }
        else
        {
            MethodDefinition upd = PassHelpers.FindMethod(rtType, "Update");
            MethodDefinition onEn = PassHelpers.FindMethod(rtType, "OnEnable");
            MethodDefinition getIgnore = PassHelpers.FindMethod(rtType, "get_EffectiveIgnoreGraphicQuality");
            FieldDefinition fScale = PassHelpers.FindField(rtType, "cachedRenderScale");
            FieldDefinition fHasScale = PassHelpers.FindField(rtType, "hasCachedRenderScale");
            if (upd == null || onEn == null || getIgnore == null || fScale == null || fHasScale == null)
            {
                errors.Add("VitaBossScriptCuts: RenderTextureResizeWithScreen missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(rtType, "_rubRtResizeCache", module.TypeSystem.Object);
                if (!HasCallTo(upd, "ShouldSkipRenderTextureResizeUpdate"))
                {
                    MethodReference fn = PassHelpers.MakeCompatMethod(compat, "ShouldSkipRenderTextureResizeUpdate", module.TypeSystem.Boolean,
                        rtType, module.TypeSystem.Boolean,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = upd.Body.Instructions[0];
                    PassHelpers.Prepend(upd,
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
                sites += PassHelpers.PrependCacheReset(module, onEn, compat, flag, cacheField, "ResetRtResizeCache");
            }
        }

        // 10b. ChangeAllInOneValue
        TypeDefinition caType = module.GetType("ChangeAllInOneValue");
        MethodDefinition caUpd = PassHelpers.FindMethod(caType, "Update");
        FieldDefinition fPriMat = caType == null ? null : PassHelpers.FindField(caType, "priMat");
        if (caUpd == null || fPriMat == null)
        {
            errors.Add("VitaBossScriptCuts: ChangeAllInOneValue missing expected members");
        }
        else if (!HasCallTo(caUpd, "HandleChangeAllInOneUpdate"))
        {
            FieldDefinition cacheField = EnsureNonSerializedField(caType, "_rubChangeAllCache", module.TypeSystem.Object);
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleChangeAllInOneUpdate", module.TypeSystem.Void,
                caType, fPriMat.FieldType, new ByReferenceType(module.TypeSystem.Object));
            PassHelpers.PrependIfFlag(caUpd, flag,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPriMat),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // 10c. ShootAction.Update SetActive guards
        TypeDefinition saType = module.GetType("ShootAction");
        MethodDefinition saUpd = PassHelpers.FindMethod(saType, "Update");
        if (saUpd == null)
        {
            errors.Add("VitaBossScriptCuts: ShootAction.Update not found");
        }
        else if (!HasCallTo(saUpd, "SetActiveMisc"))
        {
            TypeReference goRef = PassHelpers.FindTypeRef(module, "UnityEngine", "GameObject");
            MethodReference helper = PassHelpers.MakeCompatMethod(compat, "SetActiveMisc", module.TypeSystem.Void, goRef, module.TypeSystem.Boolean);
            int n = PassHelpers.ReplaceGameObjectSetActive(saUpd, helper);
            if (n != 7) errors.Add("VitaBossScriptCuts: expected 7 SetActive in ShootAction.Update, found " + n);
            else sites += n;
        }

        // 10d. GhostCore.LateUpdate write-on-change alpha
        TypeDefinition gcType = module.GetType("GhostCore");
        MethodDefinition gcLate = PassHelpers.FindMethod(gcType, "LateUpdate");
        FieldDefinition fGcCurAlpha = gcType == null ? null : PassHelpers.FindField(gcType, "mCurrentAlpha");
        FieldDefinition fGcTargetAlpha = gcType == null ? null : PassHelpers.FindField(gcType, "targetAlpha");
        FieldDefinition fGcSpeed = gcType == null ? null : PassHelpers.FindField(gcType, "alphaChangeSpeed");
        FieldDefinition fGcSrs = gcType == null ? null : PassHelpers.FindField(gcType, "prototypeSpriteRenderers");
        FieldDefinition fGcOrigA = gcType == null ? null : PassHelpers.FindField(gcType, "prototypeSpriteRenderersOriginAlpha");
        if (gcType == null || gcLate == null || fGcCurAlpha == null || fGcTargetAlpha == null ||
            fGcSpeed == null || fGcSrs == null || fGcOrigA == null)
        {
            errors.Add("VitaBossScriptCuts: GhostCore missing expected members");
        }
        else if (!HasCallTo(gcLate, "HandleGhostCoreLateUpdate"))
        {
            MethodReference fn = PassHelpers.MakeCompatMethod(compat, "HandleGhostCoreLateUpdate", module.TypeSystem.Void,
                gcType,
                new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single,
                module.TypeSystem.Single,
                fGcSrs.FieldType,
                fGcOrigA.FieldType);
            PassHelpers.PrependIfFlag(gcLate, flag,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fGcCurAlpha),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fGcTargetAlpha),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fGcSpeed),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fGcSrs),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fGcOrigA),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITABOSSSCRIPT: Misc (RenderTextureResizeWithScreen/ChangeAllInOneValue/ShootAction/GhostCore) (" + sites + ")");
        return sites;
    }
}
