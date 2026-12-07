// Vita graphics quality defaults, PC-only menu cleanup, and RenderTexture size scaling IL passes
// for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Menus.cs (VitaSettingsMenu)
//   - tools/downgrade/rewriter/Perf.cs  (SwitchRenderTextureSizes / MaskScale)
//
// Applied to Assembly-CSharp.dll:
//   - ApplicationCore.Awake:               prepends RubCompat.VitaQuality.Install()
//   - GraphicData.SetDefault:              routes default GraphicQuality to VitaQuality.DefaultGraphicQuality() (Low on Vita, High on PC)
//   - DataSaver.GetGraphicQuality:         honors optional RUBINITE_GRAPHIC_QUALITY / A/B override without mutating saves
//   - DataSaver.GetFrameRateMode:          returns FrameRateMode.VSync (60 fps) on Vita when PC settings are hidden
//   - GraphSettingPaper.Enter:             hides Full Screen / Resolution / Frame Rate rows on Vita and re-lays out Quality + Talismans
//   - SettingMenu.Init:                    hides Keyboard/Mouse tab on Vita
//   - RenderTextureResizeWithScreen.ApplySize: routes GetExtraScale through VitaQuality.MaskScale(scale, rt)
//
// Zero reflection: all fields are loaded directly in IL and passed typed to RubCompat.VitaQuality,
// so --dn2cpp-trim-reflection cannot break any hook. Every behaviour defaults to Vita-only
// (Radical.Runtime.Target() == "vita") and no-ops on PC unless overridden by environment variables.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaQuality
{
    public const string CompatAssembly = "RubCompat";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        sites += InstallHook(module, log, errors);
        sites += RouteDefaultGraphicQuality(module, log, errors);
        sites += RouteGetGraphicQuality(module, log, errors);
        sites += RouteVitaSettingsMenu(module, log, errors);
        sites += RouteRenderTextureMaskScale(module, log, errors);
        return sites;
    }

    static int InstallHook(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) return 0;
        MethodDefinition awake = core.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("VitaQuality.Install: ApplicationCore.Awake not found");
            return 0;
        }
        if (CallsCompat(awake, "VitaQuality", "Install"))
        {
            log.Add("VITAQUALITY Install: ApplicationCore.Awake already hooked");
            return 0;
        }
        var install = new MethodReference("Install", module.TypeSystem.Void, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
        ExpandShortBranches(awake.Body);
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("VITAQUALITY Install: prepended VitaQuality.Install() to ApplicationCore.Awake");
        return 1;
    }

    // Replaces `ldc.i4.0` before `newobj Nullable<GraphicQuality>(!0); stfld GraphicData::graphicQuality`
    // in GraphicData.SetDefault with `call RubCompat.VitaQuality::DefaultGraphicQuality()`.
    static int RouteDefaultGraphicQuality(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition gd = module.GetType("GraphicData");
        if (gd == null) return 0;
        MethodDefinition setDef = gd.Methods.SingleOrDefault(m => m.Name == "SetDefault" && !m.HasParameters && m.HasBody);
        if (setDef == null)
        {
            errors.Add("VitaQuality.DefaultGraphicQuality: GraphicData.SetDefault not found");
            return 0;
        }
        if (CallsCompat(setDef, "VitaQuality", "DefaultGraphicQuality"))
        {
            log.Add("VITAQUALITY DefaultGraphicQuality: GraphicData.SetDefault already routed");
            return 0;
        }
        var helper = new MethodReference("DefaultGraphicQuality", module.TypeSystem.Int32, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
        var ins = setDef.Body.Instructions;
        int n = 0;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var ctor = ins[i + 1].Operand as MethodReference;
            var stfld = ins[i + 2].Operand as FieldReference;
            if (ins[i].OpCode == OpCodes.Ldc_I4_0 &&
                ins[i + 1].OpCode == OpCodes.Newobj && ctor != null &&
                ctor.DeclaringType.FullName.IndexOf("GraphicQuality", StringComparison.Ordinal) >= 0 &&
                ins[i + 2].OpCode == OpCodes.Stfld && stfld != null && stfld.Name == "graphicQuality")
            {
                ins[i].OpCode = OpCodes.Call;
                ins[i].Operand = helper;
                n++;
            }
        }
        if (n != 1)
        {
            errors.Add("VitaQuality.DefaultGraphicQuality: expected 1 GraphicQuality default site in GraphicData.SetDefault, found " + n);
            return 0;
        }
        log.Add("VITAQUALITY DefaultGraphicQuality: GraphicData.SetDefault (1 site)");
        return 1;
    }

    // Prepends `int ov = VitaQuality.OverrideGraphicQuality(); if (ov >= 0) return (GraphicQuality)ov;`
    // to DataSaver.GetGraphicQuality(). Returns -1 when no env/A-B override is active so the player's
    // saved GraphicQuality (and in-menu changes) stay in full effect.
    static int RouteGetGraphicQuality(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition saver = module.GetType("DataSaver");
        if (saver == null) return 0;
        MethodDefinition get = saver.Methods.SingleOrDefault(m => m.Name == "GetGraphicQuality" && !m.HasParameters && m.HasBody);
        if (get == null)
        {
            errors.Add("VitaQuality.GetGraphicQuality: DataSaver.GetGraphicQuality not found");
            return 0;
        }
        if (CallsCompat(get, "VitaQuality", "OverrideGraphicQuality"))
        {
            log.Add("VITAQUALITY GetGraphicQuality: DataSaver.GetGraphicQuality already routed");
            return 0;
        }
        var helper = new MethodReference("OverrideGraphicQuality", module.TypeSystem.Int32, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
        ExpandShortBranches(get.Body);
        ILProcessor il = get.Body.GetILProcessor();
        Instruction first = get.Body.Instructions[0];
        Instruction pop = il.Create(OpCodes.Pop);
        il.InsertBefore(first, il.Create(OpCodes.Call, helper));
        il.InsertBefore(first, il.Create(OpCodes.Dup));
        il.InsertBefore(first, il.Create(OpCodes.Ldc_I4_0));
        il.InsertBefore(first, il.Create(OpCodes.Blt, pop));
        il.InsertBefore(first, il.Create(OpCodes.Ret));
        il.InsertBefore(first, pop);
        log.Add("VITAQUALITY GetGraphicQuality: DataSaver.GetGraphicQuality (1 site)");
        return 1;
    }

    // Adapts rubinite-vita's VitaSettingsMenu without reflection:
    //   - GraphSettingPaper.Enter -> VitaQuality.GraphicsPage(fullScreen, resolution, frameRate, quality, talismans, selectMat)
    //   - SettingMenu.Init        -> VitaQuality.SettingTabs(settingPapers, controlSetting_Keyboard, TagImages)
    //   - DataSaver.GetFrameRateMode -> if (VitaQuality.VSyncOnly()) return FrameRateMode.VSync;
    static int RouteVitaSettingsMenu(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition graphics = module.GetType("GraphSettingPaper");
        TypeDefinition menu = module.GetType("SettingMenu");
        TypeDefinition saver = module.GetType("DataSaver");
        if (graphics == null || menu == null || saver == null) return 0;

        int sites = 0;

        // 1. GraphSettingPaper.Enter
        MethodDefinition enter = graphics.Methods.SingleOrDefault(m => m.Name == "Enter" && !m.HasParameters && m.HasBody);
        if (enter == null)
        {
            errors.Add("VitaQuality.SettingsMenu: GraphSettingPaper.Enter not found");
        }
        else if (CallsCompat(enter, "VitaQuality", "GraphicsPage"))
        {
            log.Add("VITAQUALITY SettingsMenu: GraphSettingPaper.Enter already hooked");
        }
        else
        {
            FieldDefinition fFull = graphics.Fields.SingleOrDefault(f => f.Name == "fullScreenButton");
            FieldDefinition fRes = graphics.Fields.SingleOrDefault(f => f.Name == "resolutionButton");
            FieldDefinition fFps = graphics.Fields.SingleOrDefault(f => f.Name == "frameRateButton");
            FieldDefinition fQual = graphics.Fields.SingleOrDefault(f => f.Name == "graphicQualityButton");
            FieldDefinition fTal = graphics.Fields.SingleOrDefault(f => f.Name == "showTalismanIconButton");
            FieldDefinition fMat = graphics.Fields.SingleOrDefault(f => f.Name == "selectMat");
            if (fFull == null || fRes == null || fFps == null || fQual == null || fTal == null || fMat == null)
            {
                errors.Add("VitaQuality.SettingsMenu: GraphSettingPaper missing expected UI button/material fields");
            }
            else
            {
                var helper = new MethodReference("GraphicsPage", module.TypeSystem.Void, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
                helper.Parameters.Add(new ParameterDefinition(fFull.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fRes.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fFps.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fQual.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fTal.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fMat.FieldType));
                sites += InsertBeforeRets(enter, il => new[] {
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fFull),
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fRes),
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fFps),
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fQual),
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fTal),
                    il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fMat),
                    il.Create(OpCodes.Call, helper),
                });
            }
        }

        // 2. SettingMenu.Init
        MethodDefinition init = menu.Methods.SingleOrDefault(m => m.Name == "Init" && !m.HasParameters && m.HasBody);
        if (init == null)
        {
            errors.Add("VitaQuality.SettingsMenu: SettingMenu.Init not found");
        }
        else if (CallsCompat(init, "VitaQuality", "SettingTabs"))
        {
            log.Add("VITAQUALITY SettingsMenu: SettingMenu.Init already hooked");
        }
        else
        {
            FieldDefinition fPapers = menu.Fields.SingleOrDefault(f => f.Name == "settingPapers");
            FieldDefinition fKb = menu.Fields.SingleOrDefault(f => f.Name == "controlSetting_Keyboard");
            FieldDefinition fTags = menu.Fields.SingleOrDefault(f => f.Name == "TagImages");
            TypeDefinition paperBase = module.GetType("SettingPaperBase");
            FieldDefinition fPaperBtn = paperBase == null ? null : paperBase.Fields.SingleOrDefault(f => f.Name == "paperButton");
            if (fPapers == null || fKb == null || fTags == null || fPaperBtn == null)
            {
                errors.Add("VitaQuality.SettingsMenu: SettingMenu/SettingPaperBase missing expected tab fields");
            }
            else
            {
                // Pass (SettingPaperBase[] papers, SettingPaperBase keyboard, Button keyboardTab, Image[] tags)
                var helper = new MethodReference("SettingTabs", module.TypeSystem.Void, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
                helper.Parameters.Add(new ParameterDefinition(fPapers.FieldType));
                helper.Parameters.Add(new ParameterDefinition(paperBase));
                helper.Parameters.Add(new ParameterDefinition(fPaperBtn.FieldType));
                helper.Parameters.Add(new ParameterDefinition(fTags.FieldType));
                sites += InsertBeforeRets(init, il =>
                {
                    Instruction loadNull = il.Create(OpCodes.Ldnull);
                    Instruction afterBtn = il.Create(OpCodes.Ldarg_0);
                    return new[] {
                        il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fPapers),
                        il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fKb),
                        il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fKb),
                        il.Create(OpCodes.Brfalse, loadNull),
                        il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, fKb),
                        il.Create(OpCodes.Ldfld, fPaperBtn),
                        il.Create(OpCodes.Br, afterBtn),
                        loadNull,
                        afterBtn, il.Create(OpCodes.Ldfld, fTags),
                        il.Create(OpCodes.Call, helper),
                    };
                });
            }
        }

        // 3. DataSaver.GetFrameRateMode
        MethodDefinition getFps = saver.Methods.SingleOrDefault(m => m.Name == "GetFrameRateMode" && !m.HasParameters && m.HasBody);
        if (getFps == null)
        {
            errors.Add("VitaQuality.SettingsMenu: DataSaver.GetFrameRateMode not found");
        }
        else if (CallsCompat(getFps, "VitaQuality", "VSyncOnly"))
        {
            log.Add("VITAQUALITY SettingsMenu: DataSaver.GetFrameRateMode already routed");
        }
        else
        {
            var vsyncOnly = new MethodReference("VSyncOnly", module.TypeSystem.Boolean, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
            ExpandShortBranches(getFps.Body);
            ILProcessor il = getFps.Body.GetILProcessor();
            Instruction first = getFps.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Call, vsyncOnly));
            il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
            il.InsertBefore(first, il.Create(OpCodes.Ldc_I4_0)); // FrameRateMode.VSync (60 fps)
            il.InsertBefore(first, il.Create(OpCodes.Ret));
            sites++;
        }

        // 4. DataSaver.ApplyResolution: on fixed-screen PS Vita (960x544), skip PC Screen.SetResolution(1920, 1080)
        // calls so Screen.width/height never jump to 1920x1080 and inflate RenderTextures to 4x native pixels.
        MethodDefinition applyRes = saver.Methods.SingleOrDefault(m => m.Name == "ApplyResolution" && m.Parameters.Count == 3 && m.HasBody);
        if (applyRes == null)
        {
            errors.Add("VitaQuality.SettingsMenu: DataSaver.ApplyResolution(int,int,bool) not found");
        }
        else if (CallsCompat(applyRes, "VitaQuality", "VSyncOnly"))
        {
            log.Add("VITAQUALITY SettingsMenu: DataSaver.ApplyResolution already guarded");
        }
        else
        {
            var vsyncOnly = new MethodReference("VSyncOnly", module.TypeSystem.Boolean, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
            ExpandShortBranches(applyRes.Body);
            ILProcessor il = applyRes.Body.GetILProcessor();
            Instruction first = applyRes.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Call, vsyncOnly));
            il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
            il.InsertBefore(first, il.Create(OpCodes.Ret));
            sites++;
        }

        log.Add("VITAQUALITY SettingsMenu: " + sites + " sites");
        return sites;
    }

    // Routes RenderTextureResizeWithScreen.ApplySize's GetExtraScale result through
    // RubCompat.VitaQuality.MaskScale(scale, this.rt) so mask RTs stay at <= 0.5x screen on Vita.
    static int RouteRenderTextureMaskScale(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition resizer = module.GetType("RenderTextureResizeWithScreen");
        if (resizer == null) return 0;
        MethodDefinition apply = resizer.Methods.SingleOrDefault(m => m.Name == "ApplySize" && !m.HasParameters && m.HasBody);
        FieldDefinition rt = resizer.Fields.SingleOrDefault(f => f.Name == "rt");
        if (apply == null || rt == null)
        {
            errors.Add("VitaQuality.MaskScale: RenderTextureResizeWithScreen.ApplySize or rt field not found");
            return 0;
        }
        if (CallsCompat(apply, "VitaQuality", "MaskScale"))
        {
            log.Add("VITAQUALITY MaskScale: RenderTextureResizeWithScreen.ApplySize already routed");
            return 0;
        }
        var helper = new MethodReference("MaskScale", module.TypeSystem.Single, FindOrMakeCompatType(module, "VitaQuality")) { HasThis = false };
        helper.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));
        helper.Parameters.Add(new ParameterDefinition(rt.FieldType));

        ExpandShortBranches(apply.Body);
        ILProcessor il = apply.Body.GetILProcessor();
        int n = 0;
        foreach (Instruction call in apply.Body.Instructions.ToList())
        {
            var mr = call.Operand as MethodReference;
            if (call.OpCode != OpCodes.Call || mr == null || mr.Name != "GetExtraScale") continue;
            Instruction ld0 = il.Create(OpCodes.Ldarg_0);
            Instruction ldf = il.Create(OpCodes.Ldfld, rt);
            Instruction invoke = il.Create(OpCodes.Call, helper);
            il.InsertAfter(call, ld0);
            il.InsertAfter(ld0, ldf);
            il.InsertAfter(ldf, invoke);
            n++;
        }
        if (n != 1)
        {
            errors.Add("VitaQuality.MaskScale: expected 1 GetExtraScale call in RenderTextureResizeWithScreen.ApplySize, found " + n);
            return 0;
        }
        log.Add("VITAQUALITY MaskScale: RenderTextureResizeWithScreen.ApplySize (1 site)");
        return 1;
    }

    static bool CallsCompat(MethodDefinition method, string typeName, string methodName)
    {
        foreach (Instruction i in method.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == methodName && mr.DeclaringType.Name == typeName)
                return true;
        }
        return false;
    }

    static int InsertBeforeRets(MethodDefinition method, Func<ILProcessor, Instruction[]> make)
    {
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        var rets = method.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList();
        int n = 0;
        foreach (Instruction ret in rets)
        {
            Instruction[] added = make(il);
            if (added.Length == 0) continue;
            // Redirect any branch targeting `ret` to the first inserted instruction.
            foreach (Instruction ins in method.Body.Instructions)
            {
                if (ReferenceEquals(ins.Operand, ret))
                    ins.Operand = added[0];
                else if (ins.Operand is Instruction[])
                {
                    var arr = (Instruction[])ins.Operand;
                    for (int k = 0; k < arr.Length; k++)
                        if (ReferenceEquals(arr[k], ret)) arr[k] = added[0];
                }
            }
            foreach (Instruction a in added)
                il.InsertBefore(ret, a);
            n++;
        }
        return n;
    }

    static TypeReference FindOrMakeCompatType(ModuleDefinition module, string typeName)
    {
        AssemblyNameReference compatRef = null;
        foreach (AssemblyNameReference r in module.AssemblyReferences)
        {
            if (r.Name == CompatAssembly) { compatRef = r; break; }
        }
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        return new TypeReference("RubCompat", typeName, module, compatRef);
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
            else if (i.OpCode == OpCodes.Bge_Un_S) i.OpCode = OpCodes.Bge_Un;
            else if (i.OpCode == OpCodes.Bgt_S) i.OpCode = OpCodes.Bgt;
            else if (i.OpCode == OpCodes.Bgt_Un_S) i.OpCode = OpCodes.Bgt_Un;
            else if (i.OpCode == OpCodes.Ble_S) i.OpCode = OpCodes.Ble;
            else if (i.OpCode == OpCodes.Ble_Un_S) i.OpCode = OpCodes.Ble_Un;
            else if (i.OpCode == OpCodes.Blt_S) i.OpCode = OpCodes.Blt;
            else if (i.OpCode == OpCodes.Blt_Un_S) i.OpCode = OpCodes.Blt_Un;
            else if (i.OpCode == OpCodes.Bne_Un_S) i.OpCode = OpCodes.Bne_Un;
            else if (i.OpCode == OpCodes.Leave_S) i.OpCode = OpCodes.Leave;
        }
    }
}
