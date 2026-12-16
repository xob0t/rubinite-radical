// Platform pass for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted in structure from xob0t/t2d-radical (MIT, (c) 2026 xob0t) recovered/passes/Platform.cs.
//
// Runs on Assembly-CSharp.dll via Radical's driver (`static int Run(ModuleDefinition, List<string>, List<string>)`):
//  1. Stubs ProtonQuitCrashFix (all methods + 6 kernel32.dll P/Invokes -> no-ops, removes kernel32 ImplMap).
//  2. Stubs com.rlabrecque.steamworks.net (SteamManager, SteamInputChecker, SteamBranch, DataSaver.IsRunningOnSteamDeck,
//     LeaderboardManager, AchievementManager — routing SteamUserStats.SetAchievement to Radical.Trophy.Unlock via a
//     guarded helper), and removes the Steamworks assembly reference.
//  3. Stubs Mixpanel (MixpanelManager) and removes the Mixpanel assembly reference.
//  4. Stubs DiscordWebhook & BugReporter and removes the DiscordWebhook assembly reference.
//  5. Stubs what the game uses of Unity.Postprocessing.Runtime (PPv2) beyond the port's replacement of it
//     (recovered/postprocessing): the scripts and effects in Pp2Kept keep their PPv2 code, bound to the replacement;
//     every other one is stubbed as before, keeping UnityEngine.Component PPtr fields intact.
//  6. Stubs Coffee.UIParticle calls while keeping UnityEngine.Component PPtr fields intact and removes
//     the Coffee.UIParticle assembly reference.
//  7. Rewires all 15 active Newtonsoft.Json.JsonConvert call sites in DataSaver and ChallengeSave (plus stubbed
//     BugReporter) to RubCompat.RubJson and removes the Newtonsoft.Json assembly reference.
//  8. Rewires SaveCrypto.Encrypt / SaveCrypto.Decrypt to RubCompat.RubSaveCrypto (removing Aes dependency).
//  9. Verifies zero remaining references to any forbidden assembly or kernel32.dll.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class Platform
{
    public const string CompatAssembly = "RubCompat";

    static readonly string[] ForbiddenAssemblies =
    {
        "com.rlabrecque.steamworks.net",
        "Mixpanel",
        "DiscordWebhook",
        "Newtonsoft.Json",
        "Coffee.UIParticle",
    };

    static readonly string[] ForbiddenNative = { "kernel32", "steam_api", "InControlNative", "XInputInterface" };

    // Kept on the port's PPv2 replacement: the effect settings it draws and the scripts that drive them.
    static readonly string[] Pp2Kept =
    {
        "PugPostProcessing.EdgeDetectionRoberts",  // the game over / aiming outline effect's settings
        "PugPostProcessingEdgeValueChange",        // sets its edge colour
        "ScreenFX",                                // the hurt effect: vignette, colour filter and frame
        "AimingEffectGate",                        // the aiming volume's weight (CheckMergeSupported stays stubbed)
        "PostProcessingValueOnInspector",          // animated vignette / colour filter values (the hurt volumes)
        "DistanceVignetteControler",               // Belfry's bridge vignette by distance
        // X-PostProcessing's effect settings and their parameter types: the port draws them (RubCompat/PostFxX.cs),
        // so they keep their PPv2 shape and load; their renderers are still rebased.
        "XPostProcessing.RapidVignetteV2",
        "XPostProcessing.ColorReplace",
        "XPostProcessing.GlitchAnalogNoise",
        "XPostProcessing.GlitchDigitalStripe",
        "XPostProcessing.GlitchImageBlock",
        "XPostProcessing.GlitchImageBlockV4",
        "XPostProcessing.GlitchScanLineJitter",
        "XPostProcessing.GlitchTileJitter",
        "XPostProcessing.DirectionParameter",
        "XPostProcessing.IntervalTypeParameter",
        "XPostProcessing.VignetteTypeParameter",
        "UnityEngine.Rendering.PostProcessing.GradientParameter",
    };

    static bool IsPp2Kept(TypeDefinition t)
    {
        for (TypeDefinition x = t; x != null; x = x.DeclaringType)
            if (Pp2Kept.Contains(x.FullName)) return true;
        return false;
    }

    static readonly string[] Pp2StubWholeTypes =
    {
        "PlagueRootPostProcessSwitch",
        "PostProcessingValue_LensDistortion",
        "PostProcessingXPLValueController",
        "SwitchBloomDisable",
        "SwitchBloomDualKawase",
        "SwitchDofCheapBlur",
        "SwitchPostProcessTempRtKeepAlive",
        "SwitchVolumeDofOff",
        "SwitchAmplifyLutInUber",
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (string.Equals(module.Assembly.Name.Name, "InControl", StringComparison.OrdinalIgnoreCase))
            return StripInControlNative(module, log, errors);
        if (string.Equals(module.Assembly.Name.Name, "Assembly-CSharp-firstpass", StringComparison.OrdinalIgnoreCase))
            return StripFirstpassOnlineServices(module, log, errors);

        int sites = 0;
        sites += StubProtonQuitCrashFix(module, log, errors);
        sites += StubMixpanel(module, log, errors);
        sites += StubBugReporterAndDiscord(module, log, errors);
        sites += StubSteamworks(module, log, errors);
        sites += StubPostProcessing(module, log, errors);
        PruneDeadMetadataFor(module, "Unity.Postprocessing.Runtime", log, IsPp2Kept);
        sites += StubUiParticle(module, log, errors);
        sites += RewireNewtonsoftJson(module, log, errors);
        sites += RewireSaveCrypto(module, log, errors);
        sites += CoalesceDataSaverWrites(module, log, errors);
        sites += OptimizeDataSaver(module, log, errors);

        if (errors.Count > 0) return sites;

        foreach (string asm in ForbiddenAssemblies)
        {
            PruneDeadMetadataFor(module, asm, log);
            List<string> left = FindRemainingRefs(module, asm);
            foreach (string item in left)
                errors.Add("platform: still names " + asm + ": " + item);
        }

        foreach (TypeDefinition type in AllTypes(module.Types))
            foreach (MethodDefinition m in type.Methods)
                if (m.HasPInvokeInfo && m.PInvokeInfo.Module != null &&
                    ForbiddenNative.Any(p => m.PInvokeInfo.Module.Name.StartsWith(p, StringComparison.OrdinalIgnoreCase)))
                    errors.Add("platform: forbidden P/Invoke remains: " + m.FullName + " -> " + m.PInvokeInfo.Module.Name);

        if (errors.Count > 0) return sites;

        foreach (string asm in ForbiddenAssemblies)
        {
            AssemblyNameReference aref = module.AssemblyReferences.FirstOrDefault(
                a => string.Equals(a.Name, asm, StringComparison.OrdinalIgnoreCase));
            if (aref != null)
            {
                module.AssemblyReferences.Remove(aref);
                log.Add("PLATFORM removed assembly reference " + aref.FullName);
            }
        }

        // Remove kernel32.dll module reference if unused.
        foreach (ModuleReference mref in module.ModuleReferences.ToList())
        {
            if (ForbiddenNative.Any(p => mref.Name.StartsWith(p, StringComparison.OrdinalIgnoreCase)))
            {
                module.ModuleReferences.Remove(mref);
                log.Add("PLATFORM removed module reference " + mref.Name);
            }
        }

        return sites;
    }

    // ---------------------------------------------------------------- 1. ProtonQuitCrashFix (P0 safety)

    static int StripFirstpassOnlineServices(ModuleDefinition module, List<string> log, List<string> errors)
    {
        // I2.Loc's online Google Translate jobs pull UnityWebRequest.Post -> WWWForm ->
        // WWWTranscoder.SevenBitClean -> RuntimeHelpers.OffsetToStringData, which dn2cpp strings
        // can't serve. The HTTP jobs are born Failed (with an error message) and report Failed;
        // TranslationJob_Main keeps its real logic, so it falls through POST -> GET, reports
        // Failed, and invokes the caller's callback with the error. Local I2.Loc tables and
        // GoogleTranslation.TitleCase / UppercaseFirst are untouched.
        string[] stubTypes =
        {
            "I2.Loc.TranslationJob_POST",
            "I2.Loc.TranslationJob_GET",
            "I2.Loc.TranslationJob_WEB",
            "I2.Loc.TranslationJob_WWW",
        };
        TypeDefinition jobBase = AllTypes(module.Types).FirstOrDefault(t => t.FullName == "I2.Loc.TranslationJob");
        FieldDefinition jobState = jobBase == null ? null : jobBase.Fields.FirstOrDefault(f => f.Name == "mJobState");
        int failed;
        if (jobState == null || !TryEnumValue(jobState.FieldType, "Failed", out failed))
        {
            errors.Add("platform: I2.Loc.TranslationJob.mJobState / eJobState.Failed not found");
            return 0;
        }
        int sites = 0;
        foreach (string fullName in stubTypes)
        {
            TypeDefinition type = AllTypes(module.Types).FirstOrDefault(t => t.FullName == fullName);
            if (type == null)
            {
                errors.Add("platform: missing " + fullName);
                continue;
            }
            FieldDefinition errorField = type.Fields.FirstOrDefault(f => f.Name == "mErrorMessage" && f.FieldType.MetadataType == MetadataType.String);
            foreach (MethodDefinition m in type.Methods)
            {
                if (!m.HasBody) continue;
                if (m.IsConstructor && !m.IsStatic)
                {
                    MethodReference baseCtor = FindBaseDefaultCtor(module, type);
                    ILProcessor il = ResetBody(m);
                    if (baseCtor != null)
                    {
                        il.Emit(OpCodes.Ldarg_0);
                        il.Emit(OpCodes.Call, baseCtor);
                    }
                    il.Emit(OpCodes.Ldarg_0);
                    il.Emit(OpCodes.Ldc_I4, failed);
                    il.Emit(OpCodes.Stfld, module.ImportReference(jobState));
                    if (errorField != null)
                    {
                        il.Emit(OpCodes.Ldarg_0);
                        il.Emit(OpCodes.Ldstr, "Online translation is not available");
                        il.Emit(OpCodes.Stfld, errorField);
                    }
                    il.Emit(OpCodes.Ret);
                }
                else if (m.Name == "GetState" && m.Parameters.Count == 0)
                {
                    ILProcessor il = ResetBody(m);
                    il.Emit(OpCodes.Ldc_I4, failed);
                    il.Emit(OpCodes.Ret);
                }
                else
                {
                    StubDefaultBody(m, module);
                }
                log.Add("PLATFORM firstpass stub " + m.FullName);
                sites++;
            }
        }
        sites += FinishFailedTranslationMain(module, jobState, failed, errors);
        // Also stub I2.Loc Google Sheets online sync methods (never used offline; pulls WWWForm -> OffsetToStringData).
        var stubMethods = new[]
        {
            new[] { "I2.Loc.LanguageSourceData", "Export_Google_CreateWWWcall" },
            new[] { "I2.Loc.LanguageSourceData", "Import_Google_CreateWWWcall" },
            new[] { "I2.Loc.I2Utils", "SendWebRequest" },
        };
        foreach (string[] pair in stubMethods)
        {
            TypeDefinition type = AllTypes(module.Types).FirstOrDefault(t => t.FullName == pair[0]);
            if (type == null) continue;
            foreach (MethodDefinition m in type.Methods)
            {
                if (m.Name != pair[1] || !m.HasBody) continue;
                StubDefaultBody(m, module);
                log.Add("PLATFORM firstpass stub " + m.FullName);
                sites++;
            }
        }
        foreach (TypeDefinition type in AllTypes(module.Types))
        {
            if (type.FullName.Contains("I2.Loc.LanguageSourceData/<Import_Google_Coroutine>"))
            {
                foreach (MethodDefinition m in type.Methods)
                {
                    if (m.Name == "MoveNext" && m.HasBody)
                    {
                        StubDefaultBody(m, module);
                        log.Add("PLATFORM firstpass stub " + m.FullName);
                        sites++;
                    }
                }
            }
        }
        return sites;
    }

    // I2's TranslationJob_Main.GetState invokes the callback when its last HTTP job fails, but
    // leaves its own state Running, so GoogleTranslation.ForceTranslate would spin forever (the
    // shipped game does the same offline). Once every sub-job is gone, report Failed instead.
    static int FinishFailedTranslationMain(ModuleDefinition module, FieldDefinition jobState, int failed, List<string> errors)
    {
        TypeDefinition main = AllTypes(module.Types).FirstOrDefault(t => t.FullName == "I2.Loc.TranslationJob_Main");
        MethodDefinition getState = main == null ? null : main.Methods.FirstOrDefault(m => m.Name == "GetState" && m.HasBody);
        string[] subJobs = { "mWeb", "mPost", "mGet" };
        FieldDefinition[] fields = main == null ? new FieldDefinition[0]
            : subJobs.Select(n => main.Fields.FirstOrDefault(f => f.Name == n)).ToArray();
        if (getState == null || fields.Any(f => f == null))
        {
            errors.Add("platform: I2.Loc.TranslationJob_Main.GetState or its sub-job fields not found");
            return 0;
        }
        ILProcessor il = getState.Body.GetILProcessor();
        int patched = 0;
        foreach (Instruction ret in getState.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList())
        {
            Instruction prev = ret.Previous;
            if (prev == null || prev.OpCode != OpCodes.Ldfld || ((FieldReference)prev.Operand).Name != jobState.Name)
                continue;
            // stack: state. Running (0) with no sub-job left -> Failed; anything else unchanged.
            var done = Instruction.Create(OpCodes.Ret);
            var running = Instruction.Create(OpCodes.Ldc_I4_0);
            var seq = new List<Instruction>
            {
                Instruction.Create(OpCodes.Dup),
                Instruction.Create(OpCodes.Brtrue, done),
                Instruction.Create(OpCodes.Pop),
            };
            foreach (FieldDefinition f in fields)
            {
                seq.Add(Instruction.Create(OpCodes.Ldarg_0));
                seq.Add(Instruction.Create(OpCodes.Ldfld, f));
                seq.Add(Instruction.Create(OpCodes.Brtrue, running));
            }
            seq.Add(Instruction.Create(OpCodes.Ldc_I4, failed));
            seq.Add(Instruction.Create(OpCodes.Ret));
            seq.Add(running);
            seq.Add(Instruction.Create(OpCodes.Ret));
            foreach (Instruction i in seq)
            {
                il.InsertBefore(ret, i);
            }
            il.Replace(ret, done);
            patched++;
        }
        if (patched != 1)
            errors.Add("platform: expected one `return mJobState` in TranslationJob_Main.GetState, patched " + patched);
        getState.Body.MaxStackSize = Math.Max(getState.Body.MaxStackSize, 2);
        return patched;
    }

    static bool TryEnumValue(TypeReference enumType, string name, out int value)
    {
        value = 0;
        TypeDefinition td = enumType.Resolve();
        FieldDefinition f = td != null && td.IsEnum ? td.Fields.FirstOrDefault(x => x.IsStatic && x.Name == name) : null;
        if (f == null || f.Constant == null) return false;
        value = Convert.ToInt32(f.Constant);
        return true;
    }

    static MethodReference FindBaseDefaultCtor(ModuleDefinition module, TypeDefinition type)
    {
        TypeReference bt = type.BaseType;
        if (bt == null) return null;
        TypeDefinition btd = bt.Resolve();
        if (btd != null)
        {
            MethodDefinition ctor = btd.Methods.FirstOrDefault(x => x.IsConstructor && !x.IsStatic && x.Parameters.Count == 0);
            if (ctor != null) return module.ImportReference(ctor);
        }
        return null;
    }

    static int StripInControlNative(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        foreach (TypeDefinition type in AllTypes(module.Types))
        {
            foreach (MethodDefinition m in type.Methods)
            {
                bool isForbiddenPInvoke = m.HasPInvokeInfo && m.PInvokeInfo.Module != null &&
                    (m.PInvokeInfo.Module.Name.StartsWith("InControlNative", StringComparison.OrdinalIgnoreCase) ||
                     m.PInvokeInfo.Module.Name.StartsWith("XInputInterface", StringComparison.OrdinalIgnoreCase));
                bool isNativeManagerMethod = !m.IsConstructor &&
                    (type.FullName == "InControl.NativeInputDeviceManager" ||
                     type.FullName == "InControl.XInputDeviceManager");
                if (!isForbiddenPInvoke && !isNativeManagerMethod) continue;

                if (m.HasPInvokeInfo)
                {
                    m.PInvokeInfo = null;
                    m.Attributes &= ~MethodAttributes.PInvokeImpl;
                    m.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
                }
                if (m.MethodReturnType.HasMarshalInfo) m.MethodReturnType.MarshalInfo = null;
                foreach (ParameterDefinition p in m.Parameters)
                    if (p.HasMarshalInfo) p.MarshalInfo = null;
                StubDefaultBody(m, module);
                log.Add("PLATFORM incontrol stub " + m.FullName);
                sites++;
            }
        }
        for (int i = module.ModuleReferences.Count - 1; i >= 0; i--)
        {
            string modName = module.ModuleReferences[i].Name;
            if (modName.StartsWith("InControlNative", StringComparison.OrdinalIgnoreCase) ||
                modName.StartsWith("XInputInterface", StringComparison.OrdinalIgnoreCase))
            {
                log.Add("PLATFORM removed module reference " + modName);
                module.ModuleReferences.RemoveAt(i);
            }
        }
        foreach (TypeDefinition type in AllTypes(module.Types))
            foreach (MethodDefinition m in type.Methods)
                if (m.HasPInvokeInfo && m.PInvokeInfo.Module != null &&
                    ForbiddenNative.Any(p => m.PInvokeInfo.Module.Name.StartsWith(p, StringComparison.OrdinalIgnoreCase)))
                    errors.Add("platform: forbidden P/Invoke remains: " + m.FullName + " -> " + m.PInvokeInfo.Module.Name);
        if (sites < 16)
            errors.Add("platform: expected >= 16 InControl native stubs, got " + sites);
        return sites;
    }

    static int StubProtonQuitCrashFix(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition type = module.GetType("ProtonQuitCrashFix");
        if (type == null)
        {
            errors.Add("platform: ProtonQuitCrashFix not found");
            return 0;
        }
        int count = 0;
        foreach (MethodDefinition m in AllTypes(new[] { type }).SelectMany(t => t.Methods))
        {
            if (m.HasPInvokeInfo)
            {
                m.PInvokeInfo = null;
                m.Attributes &= ~MethodAttributes.PInvokeImpl;
                m.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
            }
            if (!m.IsConstructor)
            {
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
        }
        return count;
    }

    // ---------------------------------------------------------------- 2. Mixpanel

    static int StubMixpanel(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition type = module.GetType("MixpanelManager");
        if (type == null)
        {
            errors.Add("platform: MixpanelManager not found");
            return 0;
        }
        int count = 0;
        foreach (MethodDefinition m in type.Methods.ToList())
        {
            if (m.IsConstructor && !m.IsStatic)
            {
                EmitEmptyObjectCtor(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
            else if (NamesAssembly(m.ReturnType, "Mixpanel") || m.Parameters.Any(p => NamesAssembly(p.ParameterType, "Mixpanel")))
            {
                type.Methods.Remove(m);
                log.Add("PLATFORM remove " + m.FullName);
                count++;
            }
            else if (m.HasBody)
            {
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
        }
        foreach (FieldDefinition f in type.Fields.Where(f => NamesAssembly(f.FieldType, "Mixpanel")).ToList())
        {
            type.Fields.Remove(f);
            log.Add("PLATFORM remove field " + f.FullName);
            count++;
        }
        foreach (TypeDefinition nested in type.NestedTypes.ToList())
        {
            if (TypeNamesAssembly(nested, "Mixpanel"))
            {
                type.NestedTypes.Remove(nested);
                log.Add("PLATFORM remove nested " + nested.FullName);
                count++;
            }
        }
        return count;
    }

    // ---------------------------------------------------------------- 3. DiscordWebhook & BugReporter

    static int StubBugReporterAndDiscord(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition type = module.GetType("BugReporter");
        if (type == null)
        {
            errors.Add("platform: BugReporter not found");
            return 0;
        }
        int count = 0;
        foreach (MethodDefinition m in type.Methods.ToList())
        {
            if (m.Name == "SendReport" || m.Name == "BuildFlagSnapshot")
            {
                // Remove AsyncStateMachineAttribute referencing the DiscordWebhook state machine.
                for (int i = m.CustomAttributes.Count - 1; i >= 0; i--)
                    if (m.CustomAttributes[i].AttributeType.Name == "AsyncStateMachineAttribute")
                        m.CustomAttributes.RemoveAt(i);
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
            else if (NamesAssembly(m.ReturnType, "DiscordWebhook") || m.Parameters.Any(p => NamesAssembly(p.ParameterType, "DiscordWebhook")))
            {
                type.Methods.Remove(m);
                log.Add("PLATFORM remove " + m.FullName);
                count++;
            }
        }
        foreach (TypeDefinition nested in type.NestedTypes.ToList())
        {
            if (TypeNamesAssembly(nested, "DiscordWebhook") || nested.Name.Contains("SendReport"))
            {
                type.NestedTypes.Remove(nested);
                log.Add("PLATFORM remove nested " + nested.FullName);
                count++;
            }
        }
        return count;
    }

    // ---------------------------------------------------------------- 4. Steamworks + Radical.Trophy hook

    static int StubSteamworks(ModuleDefinition module, List<string> log, List<string> errors)
    {
        const string Steam = "com.rlabrecque.steamworks.net";
        int count = 0;

        // 4a. SteamManager: stub every non-constructor method, remove SteamAPIWarningMessageHook_t field & attribute.
        TypeDefinition sm = module.GetType("SteamManager");
        if (sm == null) { errors.Add("platform: SteamManager not found"); return 0; }
        foreach (MethodDefinition m in AllTypes(new[] { sm }).SelectMany(t => t.Methods))
        {
            RemoveCustomAttributesNaming(m, Steam);
            if (m.HasBody && !m.IsConstructor)
            {
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
        }
        foreach (FieldDefinition f in sm.Fields.Where(f => NamesAssembly(f.FieldType, Steam)).ToList())
        {
            sm.Fields.Remove(f);
            log.Add("PLATFORM remove field " + f.FullName);
            count++;
        }

        // 4b. SteamInputChecker: stub Start and CheckType.
        TypeDefinition sic = module.GetType("SteamInputChecker");
        if (sic != null)
        {
            foreach (MethodDefinition m in sic.Methods.Where(m => m.HasBody && !m.IsConstructor))
            {
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
        }

        // 4c. SteamBranch.GetCurrentBranchName: replace SteamApps.GetCurrentBetaName(out string, int) -> false.
        TypeDefinition sb = module.GetType("SteamBranch");
        if (sb != null)
        {
            MethodDefinition getBranch = sb.Methods.FirstOrDefault(m => m.Name == "GetCurrentBranchName" && m.HasBody);
            if (getBranch != null)
            {
                int replaced = ReplaceCallsInMethod(getBranch, Steam, module, log, false);
                count += replaced;
            }
        }

        // 4d. DataSaver.IsRunningOnSteamDeck: replace SteamUtils.IsSteamRunningOnSteamDeck() -> false.
        TypeDefinition ds = module.GetType("DataSaver");
        if (ds != null)
        {
            MethodDefinition isDeck = ds.Methods.FirstOrDefault(m => m.Name == "IsRunningOnSteamDeck" && m.HasBody);
            if (isDeck != null)
                count += ReplaceCallsInMethod(isDeck, Steam, module, log, false);
        }

        // 4e. AchievementManager + TitleMenu: route SteamUserStats.SetAchievement to RubCompat.RubTrophies.Unlock
        // (bypassing the stubbed SteamManager.Initialized guard), hook RegisterAllAchievements for save-load catch-up,
        // and gate TitleMenu.ReissueSteamAchievementsAcrossAllSaves on RubCompat.RubTrophies.Available().
        TypeDefinition am = module.GetType("AchievementManager");
        if (am == null) { errors.Add("platform: AchievementManager not found"); return count; }
        TypeDefinition achDataType = module.GetType("AchievementData");
        if (achDataType == null) { errors.Add("platform: AchievementData not found"); return count; }

        TypeReference rubTrophies = FindOrMakeCompatType(module, "RubTrophies");
        var trophyUnlock = new MethodReference("Unlock", module.TypeSystem.Boolean, rubTrophies) { HasThis = false };
        trophyUnlock.Parameters.Add(new ParameterDefinition(module.TypeSystem.String));
        var trophyAvailable = new MethodReference("Available", module.TypeSystem.Boolean, rubTrophies) { HasThis = false };
        var trophySync = new MethodReference("SyncAchievement", module.TypeSystem.Void, rubTrophies) { HasThis = false };
        trophySync.Parameters.Add(new ParameterDefinition(achDataType));

        int unlockGuardPatched = 0;
        int setAchievementPatched = 0;
        int registerSyncPatched = 0;
        foreach (MethodDefinition m in am.Methods.Where(m => m.HasBody))
        {
            if (m.Name == "TestSteamAchievement" || m.Name == "TestReset")
            {
                StubDefaultBody(m, module);
                log.Add("PLATFORM stub " + m.FullName);
                count++;
            }
            else if (m.Name == "UnlockAchievement")
            {
                ExpandShortBranches(m.Body);
                foreach (Instruction ins in m.Body.Instructions.ToArray())
                {
                    var callee = ins.Operand as MethodReference;
                    if (callee == null) continue;
                    if (callee.DeclaringType != null && callee.DeclaringType.Name == "SteamManager" && callee.Name == "get_Initialized")
                    {
                        // Gate on RubTrophies.Available() instead of SteamManager.Initialized so Vita trophies
                        // (and PC runs with RADICAL_TROPHIES_TEST=1) fire while normal PC runs stay untouched.
                        ins.OpCode = OpCodes.Call;
                        ins.Operand = trophyAvailable;
                        log.Add("PLATFORM trophy gate " + m.FullName + ": SteamManager.get_Initialized -> RubTrophies.Available");
                        unlockGuardPatched++;
                        count++;
                    }
                    else if (NamesAssembly(callee, Steam))
                    {
                        if (callee.Name == "SetAchievement")
                        {
                            ins.OpCode = OpCodes.Call;
                            ins.Operand = trophyUnlock;
                            log.Add("PLATFORM trophy route " + m.FullName + ": SteamUserStats.SetAchievement -> RubTrophies.Unlock");
                            setAchievementPatched++;
                            count++;
                        }
                        else
                        {
                            ReplaceCallWithDefault(m.Body, ins, callee, module);
                            log.Add("PLATFORM default " + m.FullName + ": " + callee.FullName);
                            count++;
                        }
                    }
                }
            }
            else if (m.Name == "RegisterAllAchievements")
            {
                count += ReplaceCallsInMethod(m, Steam, module, log, false);
                ExpandShortBranches(m.Body);
                ILProcessor il = m.Body.GetILProcessor();
                foreach (Instruction ins in m.Body.Instructions.ToArray())
                {
                    var callee = ins.Operand as MethodReference;
                    if (callee != null && callee.Name == "RegisterAchievement" &&
                        callee.DeclaringType != null && callee.DeclaringType.Name == "AchievementManager")
                    {
                        // Stack before `call RegisterAchievement(data)` is [this, data].
                        // Duplicate `data` and call RubTrophies.SyncAchievement(data) right before registering.
                        il.InsertBefore(ins, il.Create(OpCodes.Dup));
                        il.InsertBefore(ins, il.Create(OpCodes.Call, trophySync));
                        m.Body.MaxStackSize = Math.Max(m.Body.MaxStackSize, 4);
                        log.Add("PLATFORM trophy sync " + m.FullName + " -> RubTrophies.SyncAchievement");
                        registerSyncPatched++;
                        count++;
                    }
                }
            }
            else
            {
                count += ReplaceCallsInMethod(m, Steam, module, log, false);
            }
        }
        if (unlockGuardPatched != 1)
            errors.Add("platform: expected 1 SteamManager.get_Initialized guard in AchievementManager.UnlockAchievement, patched " + unlockGuardPatched);
        if (setAchievementPatched != 1)
            errors.Add("platform: expected 1 SteamUserStats.SetAchievement call in AchievementManager.UnlockAchievement, patched " + setAchievementPatched);
        if (registerSyncPatched != 1)
            errors.Add("platform: expected 1 RegisterAchievement call in AchievementManager.RegisterAllAchievements, patched " + registerSyncPatched);

        // 4e2. TitleMenu.ReissueSteamAchievementsAcrossAllSaves: gate on RubTrophies.Available() instead of
        // SteamManager.Initialized so existing saves catch up missed Vita trophies on boot without adding
        // disk I/O to PC runs where trophies are inactive.
        TypeDefinition tm = module.GetType("TitleMenu");
        MethodDefinition reissue = tm == null ? null : tm.Methods.FirstOrDefault(
            m => m.Name == "ReissueSteamAchievementsAcrossAllSaves" && m.HasBody);
        if (reissue == null)
        {
            errors.Add("platform: TitleMenu.ReissueSteamAchievementsAcrossAllSaves not found");
        }
        else
        {
            int reissuePatched = 0;
            ExpandShortBranches(reissue.Body);
            foreach (Instruction ins in reissue.Body.Instructions.ToArray())
            {
                var callee = ins.Operand as MethodReference;
                if (callee != null && callee.DeclaringType != null &&
                    callee.DeclaringType.Name == "SteamManager" && callee.Name == "get_Initialized")
                {
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = trophyAvailable;
                    log.Add("PLATFORM trophy reissue " + reissue.FullName + ": SteamManager.get_Initialized -> RubTrophies.Available");
                    reissuePatched++;
                    count++;
                }
            }
            if (reissuePatched != 1)
                errors.Add("platform: expected 1 SteamManager.get_Initialized call in TitleMenu.ReissueSteamAchievementsAcrossAllSaves, patched " + reissuePatched);
        }

        // 4f. LeaderboardManager: stub Steam methods, strip CallResult<T> ctor stores, remove Steam fields/methods.
        TypeDefinition lb = module.GetType("LeaderboardManager");
        if (lb != null)
        {
            foreach (MethodDefinition m in lb.Methods.ToList())
            {
                if (m.IsConstructor && !m.IsStatic)
                {
                    // Remove only CallResult<T> field initializations; keep rankDatas/localRankDatas/selfIndex init.
                    StripCtorStoresNaming(m, Steam, log);
                    count++;
                }
                else if (NamesAssembly(m.ReturnType, Steam) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, Steam)))
                {
                    lb.Methods.Remove(m);
                    log.Add("PLATFORM remove " + m.FullName);
                    count++;
                }
                else if (m.Name == "GetUserName")
                {
                    ILProcessor il = ResetBody(m);
                    il.Emit(OpCodes.Ldstr, "Player");
                    il.Emit(OpCodes.Ret);
                    log.Add("PLATFORM stub " + m.FullName + " -> \"Player\"");
                    count++;
                }
                else if (m.HasBody && MethodBodyNamesAssembly(m, Steam))
                {
                    StubDefaultBody(m, module);
                    log.Add("PLATFORM stub " + m.FullName);
                    count++;
                }
            }
            foreach (FieldDefinition f in lb.Fields.Where(f => NamesAssembly(f.FieldType, Steam)).ToList())
            {
                lb.Fields.Remove(f);
                log.Add("PLATFORM remove field " + f.FullName);
                count++;
            }
        }

        return count;
    }

    // ---------------------------------------------------------------- 5. Unity.Postprocessing.Runtime (PPv2)

    static int StubPostProcessing(ModuleDefinition module, List<string> log, List<string> errors)
    {
        const string Pp2 = "Unity.Postprocessing.Runtime";
        int count = 0;

        TypeReference unityComponent = FindUnityComponentRef(module);

        // 5a. Stub dedicated PPv2 controller MonoBehaviours completely (preserving their class & serialized PPtr fields).
        foreach (string typeName in Pp2StubWholeTypes)
        {
            TypeDefinition t = module.GetType(typeName);
            if (t == null) continue;
            foreach (MethodDefinition m in AllTypes(new[] { t }).SelectMany(x => x.Methods).ToList())
            {
                if (m.IsConstructor && !m.IsStatic)
                {
                    StripCtorStoresNaming(m, Pp2, log);
                    count++;
                }
                else if (NamesAssembly(m.ReturnType, Pp2) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, Pp2)))
                {
                    m.DeclaringType.Methods.Remove(m);
                    count++;
                }
                else if (m.HasBody && MethodBodyNamesAssembly(m, Pp2))
                {
                    StubDefaultBody(m, module);
                    log.Add("PLATFORM stub PPv2 " + m.FullName);
                    count++;
                }
            }
            RewriteOrDropFields(t, Pp2, unityComponent, log);
        }

        // 5b. AimingEffectGate: keep amplifyColorCamera & maskCamera logic; strip postVolume.weight & CheckMergeSupported.
        TypeDefinition aeg = module.GetType("AimingEffectGate");
        if (aeg != null)
        {
            MethodDefinition check = aeg.Methods.FirstOrDefault(m => m.Name == "CheckMergeSupported" && m.HasBody);
            if (check != null)
            {
                StubDefaultBody(check, module);
                log.Add("PLATFORM stub PPv2 " + check.FullName);
                count++;
            }
            // Its volume weight and camera switches run on the replacement.
        }

        // 5c. The kept PPv2 drivers do nothing of PPv2's while the replacement is off (PostFxEffects.enabled false, the
        // default on the PS Vita): their Start skips the settings lookup, which leaves the settings references null so
        // their Update / LateUpdate checks skip the writes; the methods that write without checking return early. Their
        // other work (ScreenFX's frame fade, the SetZPosToCamera follow) stays.
        count += GuardPp2(module, "ScreenFX", "Start", false, log, errors);
        count += GuardPp2(module, "ScreenFX", "AdjustValueToEffect", true, log, errors);
        count += GuardPp2(module, "PostProcessingValueOnInspector", "Start", false, log, errors);
        count += GuardPp2(module, "PugPostProcessingEdgeValueChange", "Start", false, log, errors, "edgeEnabled");
        count += GuardPp2(module, "PugPostProcessingEdgeValueChange", "Update", false, log, errors, "edgeEnabled");
        count += GuardPp2(module, "DistanceVignetteControler", "Start", false, log, errors);

        // 5d. ScreenFX runs on the replacement (Pp2Kept).

        // 5e. Rebase custom PPv2 effect/renderer/parameter types whose base type is in Unity.Postprocessing.Runtime
        // onto System.Object, stub their methods/ctors, and remove their PPv2 fields/attributes so any MonoBehaviour
        // field pointing at e.g. XPostProcessing.GlitchTileJitter stays type-valid with zero PPv2 dependency.
        foreach (TypeDefinition t in AllTypes(module.Types).ToList())
        {
            if (t.BaseType == null || !NamesAssembly(t.BaseType, Pp2) || IsPp2Kept(t)) continue;
            t.BaseType = module.TypeSystem.Object;
            RemoveCustomAttributesNaming(t, Pp2);
            foreach (MethodDefinition m in t.Methods.ToList())
            {
                RemoveCustomAttributesNaming(m, Pp2);
                if (m.IsConstructor && !m.IsStatic)
                {
                    EmitEmptyObjectCtor(m, module);
                }
                else if (NamesAssembly(m.ReturnType, Pp2) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, Pp2)))
                {
                    t.Methods.Remove(m);
                }
                else if (m.HasBody)
                {
                    StubDefaultBody(m, module);
                }
            }
            foreach (FieldDefinition f in t.Fields.Where(f => NamesAssembly(f.FieldType, Pp2)).ToList())
                t.Fields.Remove(f);
            log.Add("PLATFORM rebase PPv2 type " + t.FullName + " -> System.Object");
            count++;
        }

        // 5f. Catch any remaining PPv2 utility methods (e.g. XPostProcessingUtility), outside the kept types.
        foreach (TypeDefinition t in AllTypes(module.Types).ToList())
        {
            if (IsPp2Kept(t)) continue;
            foreach (MethodDefinition m in t.Methods.ToList())
            {
                if (NamesAssembly(m.ReturnType, Pp2) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, Pp2)))
                {
                    t.Methods.Remove(m);
                    log.Add("PLATFORM remove PPv2 method " + m.FullName);
                    count++;
                }
                else if (m.HasBody && MethodBodyNamesAssembly(m, Pp2))
                {
                    StubDefaultBody(m, module);
                    log.Add("PLATFORM stub PPv2 " + m.FullName);
                    count++;
                }
            }
            RewriteOrDropFields(t, Pp2, unityComponent, log);
        }

        return count;
    }


    // Guards a kept PPv2 driver method on the replacement's switch: `if (!PostFxEffects.<fieldName>) return;` at its start,
    // or (fromFirstRef) just before its first instruction that names Unity.Postprocessing.Runtime, so what comes
    // before still runs. Void methods only.
    static int GuardPp2(ModuleDefinition module, string typeName, string methodName, bool fromFirstRef, List<string> log,
                        List<string> errors, string fieldName = "enabled")
    {
        const string Pp2 = "Unity.Postprocessing.Runtime";
        TypeDefinition t = module.GetType(typeName);
        if (t == null) return 0;
        MethodDefinition m = t.Methods.FirstOrDefault(x => x.Name == methodName && x.HasBody);
        if (m == null || m.ReturnType.FullName != "System.Void")
        {
            errors.Add("platform: GuardPp2 " + typeName + "." + methodName + " not found or not void");
            return 0;
        }
        AssemblyNameReference pp = module.AssemblyReferences.FirstOrDefault(
            r => string.Equals(r.Name, Pp2, StringComparison.OrdinalIgnoreCase));
        if (pp == null)
        {
            errors.Add("platform: GuardPp2: Assembly-CSharp doesn't reference " + Pp2);
            return 0;
        }
        var effects = new TypeReference("UnityEngine.Rendering.PostProcessing", "PostFxEffects", module, pp);
        var enabled = new FieldReference(fieldName, module.TypeSystem.Boolean, effects);
        Instruction at = m.Body.Instructions[0];
        if (fromFirstRef)
        {
            at = m.Body.Instructions.FirstOrDefault(i => InstructionNamesAssembly(i, Pp2));
            if (at == null)
            {
                errors.Add("platform: GuardPp2 " + typeName + "." + methodName + " names no PPv2 member");
                return 0;
            }
            // The statement starts at the `this` its field load takes: guard before it, with nothing on the stack.
            if (at.Previous != null && at.Previous.OpCode == OpCodes.Ldarg_0 &&
                (at.OpCode == OpCodes.Ldfld || at.OpCode == OpCodes.Ldflda))
                at = at.Previous;
        }
        Instruction ret = m.Body.Instructions.Last(i => i.OpCode == OpCodes.Ret);
        ExpandShortBranches(m.Body);
        ILProcessor il = m.Body.GetILProcessor();
        Instruction load = il.Create(OpCodes.Ldsfld, enabled);
        il.InsertBefore(at, load);
        il.InsertBefore(at, il.Create(OpCodes.Brfalse, ret));
        // Branches that targeted the guarded instruction now pass through the guard too.
        foreach (Instruction i in m.Body.Instructions)
            if (i.Operand == at && i != load) i.Operand = load;
        if (m.Body.HasExceptionHandlers)
            foreach (ExceptionHandler h in m.Body.ExceptionHandlers)
            {
                if (h.TryStart == at) h.TryStart = load;
                if (h.HandlerStart == at) h.HandlerStart = load;
            }
        log.Add("PLATFORM guard PPv2 " + m.FullName + (fromFirstRef ? " (from its first PPv2 reference)" : ""));
        return 1;
    }

    static bool InstructionNamesAssembly(Instruction i, string assembly)
    {
        var fr = i.Operand as FieldReference;
        if (fr != null) return NamesAssembly(fr.DeclaringType, assembly) || NamesAssembly(fr.FieldType, assembly);
        var mr = i.Operand as MethodReference;
        if (mr != null) return NamesAssembly(mr.DeclaringType, assembly) || NamesAssembly(mr.ReturnType, assembly);
        var tr = i.Operand as TypeReference;
        return tr != null && NamesAssembly(tr, assembly);
    }

    // ---------------------------------------------------------------- 6. Coffee.UIParticle

    static int StubUiParticle(ModuleDefinition module, List<string> log, List<string> errors)
    {
        const string UiP = "Coffee.UIParticle";
        int count = 0;
        TypeReference unityComponent = FindUnityComponentRef(module);

        // ItemCollectMenu::Enter calls particleAttractor.AddParticleSystem(ParticleSystem) twice -> pop args.
        // SkillTreeFrame::OnDisable only accesses particleFX.gameObject (on UnityEngine.Component!) so retyping
        // the serialized fields to UnityEngine.Component preserves both PPtr deserialization and SetActive(false).
        foreach (TypeDefinition t in AllTypes(module.Types))
        {
            foreach (MethodDefinition m in t.Methods.Where(m => m.HasBody))
            {
                if (MethodBodyNamesAssembly(m, UiP))
                {
                    count += ReplaceCallsInMethod(m, UiP, module, log, true);
                }
            }
            count += RewriteOrDropFields(t, UiP, unityComponent, log);
        }
        return count;
    }

    // ---------------------------------------------------------------- 7. Newtonsoft.Json -> RubCompat.RubJson

    static int RewireNewtonsoftJson(ModuleDefinition module, List<string> log, List<string> errors)
    {
        const string JsonAsm = "Newtonsoft.Json";
        int sites = 0;

        TypeReference rubJson = FindOrMakeCompatType(module, "RubJson");
        TypeReference strT = module.TypeSystem.String;
        TypeReference objT = module.TypeSystem.Object;
        TypeReference intT = module.TypeSystem.Int32;

        var serializeObj2 = new MethodReference("SerializeObject", strT, rubJson) { HasThis = false };
        serializeObj2.Parameters.Add(new ParameterDefinition(objT));
        serializeObj2.Parameters.Add(new ParameterDefinition(intT));

        var serializeObj1 = new MethodReference("SerializeObject", strT, rubJson) { HasThis = false };
        serializeObj1.Parameters.Add(new ParameterDefinition(objT));

        var deserMap = new Dictionary<string, string>(StringComparer.Ordinal)
        {
            { "GameData", "DeserializeGameData" },
            { "SettingData", "DeserializeSettingData" },
            { "DataSaver/FlagsBundle", "DeserializeFlagsBundle" },
            { "GameFlagBase`1/Data<System.Boolean>", "DeserializeBoolFlagData" },
            { "GameFlagBase`1/Data<System.Int32>", "DeserializeIntFlagData" },
            { "GameFlagBase`1/Data<System.Single>", "DeserializeFloatFlagData" },
            { "GameFlagBase`1/Data<System.String>", "DeserializeStringFlagData" },
        };

        foreach (TypeDefinition type in AllTypes(module.Types))
        {
            foreach (MethodDefinition method in type.Methods.Where(m => m.HasBody))
            {
                foreach (Instruction ins in method.Body.Instructions)
                {
                    var callee = ins.Operand as MethodReference;
                    if (callee == null || !NamesAssembly(callee, JsonAsm)) continue;

                    if (callee.DeclaringType.FullName == "Newtonsoft.Json.JsonConvert" && callee.Name == "SerializeObject")
                    {
                        if (callee.Parameters.Count == 2)
                        {
                            ins.Operand = serializeObj2;
                            log.Add("PLATFORM json " + method.FullName + " -> RubJson.SerializeObject(object, int)");
                            sites++;
                        }
                        else if (callee.Parameters.Count == 1)
                        {
                            ins.Operand = serializeObj1;
                            log.Add("PLATFORM json " + method.FullName + " -> RubJson.SerializeObject(object)");
                            sites++;
                        }
                        else
                        {
                            errors.Add("platform json: unsupported SerializeObject overload in " + method.FullName + ": " + callee.FullName);
                        }
                    }
                    else if (callee.DeclaringType.FullName == "Newtonsoft.Json.JsonConvert" && callee.Name == "DeserializeObject")
                    {
                        var gim = callee as GenericInstanceMethod;
                        if (gim == null || gim.GenericArguments.Count != 1 || callee.Parameters.Count != 1)
                        {
                            errors.Add("platform json: unsupported DeserializeObject in " + method.FullName + ": " + callee.FullName);
                            continue;
                        }
                        TypeReference targetType = gim.GenericArguments[0];
                        string helperName;
                        if (!deserMap.TryGetValue(targetType.FullName, out helperName))
                        {
                            errors.Add("platform json: unmapped DTO " + targetType.FullName + " in " + method.FullName);
                            continue;
                        }
                        var deserRef = new MethodReference(helperName, targetType, rubJson) { HasThis = false };
                        deserRef.Parameters.Add(new ParameterDefinition(strT));
                        ins.Operand = deserRef;
                        log.Add("PLATFORM json " + method.FullName + " -> RubJson." + helperName + "(string)");
                        sites++;
                    }
                    else
                    {
                        errors.Add("platform json: unexpected Newtonsoft.Json call in " + method.FullName + ": " + callee.FullName);
                    }
                }
            }
        }

        if (sites < 15)
            errors.Add("platform json: expected at least 15 Newtonsoft.Json sites in DataSaver/ChallengeSave, found " + sites);

        return sites;
    }

    // ---------------------------------------------------------------- 8. SaveCrypto -> RubCompat.RubSaveCrypto

    static int RewireSaveCrypto(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition sc = module.GetType("SaveCrypto");
        if (sc == null)
        {
            errors.Add("platform: SaveCrypto not found");
            return 0;
        }
        TypeReference rubCrypto = FindOrMakeCompatType(module, "RubSaveCrypto");
        TypeReference strT = module.TypeSystem.String;
        int sites = 0;

        foreach (string name in new[] { "Encrypt", "Decrypt" })
        {
            MethodDefinition m = sc.Methods.FirstOrDefault(x => x.Name == name && x.Parameters.Count == 1 && x.HasBody);
            if (m == null)
            {
                errors.Add("platform crypto: SaveCrypto::" + name + "(string) not found");
                continue;
            }
            var target = new MethodReference(name, strT, rubCrypto) { HasThis = false };
            target.Parameters.Add(new ParameterDefinition(strT));
            ILProcessor il = ResetBody(m);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Call, target);
            il.Emit(OpCodes.Ret);
            log.Add("PLATFORM crypto " + m.FullName + " -> RubSaveCrypto." + name);
            sites++;
        }
        return sites;
    }

    // ---------------------------------------------------------------- 8b. DataSaver per-path write coalescing

    static int CoalesceDataSaverWrites(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition ds = module.GetType("DataSaver");
        if (ds == null)
        {
            errors.Add("platform save-coalesce: DataSaver not found");
            return 0;
        }
        MethodDefinition writeEnc = ds.Methods.FirstOrDefault(x => x.Name == "WriteEncrypted" && x.Parameters.Count == 2 && x.HasBody);
        MethodDefinition atomicWrite = ds.Methods.FirstOrDefault(x => x.Name == "AtomicWriteAllText" && x.Parameters.Count == 2 && x.HasBody);
        MethodDefinition invPath = ds.Methods.FirstOrDefault(x => x.Name == "InvalidateFlagsBundleCache" && x.Parameters.Count == 1 && x.HasBody);
        MethodDefinition invUnder = ds.Methods.FirstOrDefault(x => x.Name == "InvalidateFlagsBundleCacheUnder" && x.Parameters.Count == 1 && x.HasBody);
        if (writeEnc == null || atomicWrite == null || invPath == null || invUnder == null)
        {
            errors.Add("platform save-coalesce: expected DataSaver write/invalidation methods not found");
            return 0;
        }

        TypeReference rubCrypto = FindOrMakeCompatType(module, "RubSaveCrypto");
        TypeReference strT = module.TypeSystem.String;
        TypeReference boolT = module.TypeSystem.Boolean;
        TypeReference voidT = module.TypeSystem.Void;

        var trySkipEnc = new MethodReference("TrySkipEncryptedWrite", boolT, rubCrypto) { HasThis = false };
        trySkipEnc.Parameters.Add(new ParameterDefinition(strT));
        trySkipEnc.Parameters.Add(new ParameterDefinition(strT));

        var writeEncNoSkip = new MethodReference("WriteEncryptedNoSkip", voidT, rubCrypto) { HasThis = false };
        writeEncNoSkip.Parameters.Add(new ParameterDefinition(strT));
        writeEncNoSkip.Parameters.Add(new ParameterDefinition(strT));

        var trySkipRaw = new MethodReference("TrySkipRawWrite", boolT, rubCrypto) { HasThis = false };
        trySkipRaw.Parameters.Add(new ParameterDefinition(strT));
        trySkipRaw.Parameters.Add(new ParameterDefinition(strT));

        var writeRawNoSkip = new MethodReference("WriteRawNoSkip", voidT, rubCrypto) { HasThis = false };
        writeRawNoSkip.Parameters.Add(new ParameterDefinition(strT));
        writeRawNoSkip.Parameters.Add(new ParameterDefinition(strT));

        var invalidatePath = new MethodReference("InvalidatePath", voidT, rubCrypto) { HasThis = false };
        invalidatePath.Parameters.Add(new ParameterDefinition(strT));

        var invalidateUnder = new MethodReference("InvalidateUnder", voidT, rubCrypto) { HasThis = false };
        invalidateUnder.Parameters.Add(new ParameterDefinition(strT));

        // 1. WriteEncrypted(path, content): skip if identical plaintext is already on disk/queued;
        // otherwise invalidate bundle cache on main thread and hand off to RubSaveCrypto (sync on PC, async on Vita).
        {
            ILProcessor il = ResetBody(writeEnc);
            Instruction doWrite = il.Create(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Call, trySkipEnc);
            il.Emit(OpCodes.Brfalse, doWrite);
            il.Emit(OpCodes.Ret);
            il.Append(doWrite);
            il.Emit(OpCodes.Call, invPath);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Call, writeEncNoSkip);
            il.Emit(OpCodes.Ret);
            log.Add("PLATFORM save-coalesce " + writeEnc.FullName);
        }

        // 2. AtomicWriteAllText(path, content): skip identical unencrypted writes;
        // otherwise invalidate bundle cache on main thread and hand off to RubSaveCrypto.WriteRawNoSkip.
        {
            ILProcessor il = ResetBody(atomicWrite);
            Instruction doWrite = il.Create(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Call, trySkipRaw);
            il.Emit(OpCodes.Brfalse, doWrite);
            il.Emit(OpCodes.Ret);
            il.Append(doWrite);
            il.Emit(OpCodes.Call, invPath);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Call, writeRawNoSkip);
            il.Emit(OpCodes.Ret);
            log.Add("PLATFORM save-coalesce " + atomicWrite.FullName);
        }

        // 3. InvalidateFlagsBundleCache(path) -> also invalidate write coalescer entry for path.
        {
            ExpandShortBranches(invPath.Body);
            ILProcessor il = invPath.Body.GetILProcessor();
            Instruction first = invPath.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, invalidatePath));
            log.Add("PLATFORM save-coalesce " + invPath.FullName);
        }

        // 4. InvalidateFlagsBundleCacheUnder(prefix) -> also invalidate write coalescer entries under prefix.
        {
            ExpandShortBranches(invUnder.Body);
            ILProcessor il = invUnder.Body.GetILProcessor();
            Instruction first = invUnder.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, invalidateUnder));
            log.Add("PLATFORM save-coalesce " + invUnder.FullName);
        }

        return 4;
    }

    // ---------------------------------------------------------------- 8c. Systemic save optimization & Vita async flush guards

    static int OptimizeDataSaver(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition ds = module.GetType("DataSaver");
        TypeDefinition core = module.GetType("ApplicationCore");
        TypeDefinition gpc = module.GetType("GamePlayCore");
        TypeDefinition gdType = module.GetType("GameData");
        if (ds == null || core == null || gpc == null || gdType == null)
        {
            errors.Add("platform save-opt: DataSaver, ApplicationCore, GamePlayCore, or GameData not found");
            return 0;
        }

        FieldDefinition cacheField = ds.Fields.FirstOrDefault(f => f.Name == "_flagsBundleCache");
        MethodDefinition saveGameData = ds.Methods.FirstOrDefault(m => m.Name == "SaveGameData" && m.Parameters.Count == 1 && m.HasBody);
        MethodDefinition saveFlag = ds.Methods.FirstOrDefault(m => m.Name == "SaveFlag" && m.Parameters.Count == 1 && m.HasBody);
        MethodDefinition appAwake = core.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        MethodDefinition appQuit = core.Methods.FirstOrDefault(m => m.Name == "QuitGame" && !m.HasParameters && m.HasBody);
        MethodDefinition gpcInst = gpc.Methods.FirstOrDefault(m => m.Name == "get_Instance" && !m.HasParameters);
        FieldDefinition gpcGameData = gpc.Fields.FirstOrDefault(f => f.Name == "gameData");
        if (cacheField == null || saveGameData == null || saveFlag == null || appAwake == null || appQuit == null ||
            gpcInst == null || gpcGameData == null)
        {
            errors.Add("platform save-opt: expected DataSaver/ApplicationCore/GamePlayCore members not found");
            return 0;
        }

        TypeReference rubCrypto = FindOrMakeCompatType(module, "RubSaveCrypto");
        TypeReference rubHooks = FindOrMakeCompatType(module, "RubSaveHooks");
        TypeReference strT = module.TypeSystem.String;
        TypeReference voidT = module.TypeSystem.Void;

        var installRef = new MethodReference("Install", voidT, rubHooks) { HasThis = false };
        var flushAllRef = new MethodReference("FlushAll", voidT, rubCrypto) { HasThis = false };
        var flushPathRef = new MethodReference("FlushPath", voidT, rubCrypto) { HasThis = false };
        flushPathRef.Parameters.Add(new ParameterDefinition(strT));
        var flushUnderRef = new MethodReference("FlushUnder", voidT, rubCrypto) { HasThis = false };
        flushUnderRef.Parameters.Add(new ParameterDefinition(strT));

        var saveFlagRef = new MethodReference("SaveFlag", voidT, rubHooks) { HasThis = false };
        saveFlagRef.Parameters.Add(new ParameterDefinition(strT));
        saveFlagRef.Parameters.Add(new ParameterDefinition(cacheField.FieldType));

        var saveGameDataFilesRef = new MethodReference("SaveGameDataFiles", voidT, rubHooks) { HasThis = false };
        saveGameDataFilesRef.Parameters.Add(new ParameterDefinition(gdType));
        saveGameDataFilesRef.Parameters.Add(new ParameterDefinition(cacheField.FieldType));

        int sites = 0;

        // 1. ApplicationCore.Awake -> RubSaveHooks.Install()
        {
            ExpandShortBranches(appAwake.Body);
            ILProcessor il = appAwake.Body.GetILProcessor();
            il.InsertBefore(appAwake.Body.Instructions[0], il.Create(OpCodes.Call, installRef));
            log.Add("PLATFORM save-opt " + appAwake.FullName + " -> RubSaveHooks.Install");
            sites++;
        }

        // 2. ApplicationCore.QuitGame -> RubSaveCrypto.FlushAll()
        {
            ExpandShortBranches(appQuit.Body);
            ILProcessor il = appQuit.Body.GetILProcessor();
            il.InsertBefore(appQuit.Body.Instructions[0], il.Create(OpCodes.Call, flushAllRef));
            log.Add("PLATFORM save-opt " + appQuit.FullName + " -> RubSaveCrypto.FlushAll");
            sites++;
        }

        // 3. DataSaver.SaveFlag(folderPath) -> RubSaveHooks.SaveFlag(folderPath, _flagsBundleCache)
        {
            ILProcessor il = ResetBody(saveFlag);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldsfld, cacheField);
            il.Emit(OpCodes.Call, saveFlagRef);
            il.Emit(OpCodes.Ret);
            log.Add("PLATFORM save-opt " + saveFlag.FullName + " -> RubSaveHooks.SaveFlag");
            sites++;
        }

        // 4. DataSaver.SaveGameData(caller): keep the try-prologue (savingDisplay.Display(), null-gameData
        //    fallback, and playtime/gameStartTime update) intact and replace ONLY the file-write tail after
        //    `stfld GamePlayCore::gameStartTime` with single-pass RubSaveHooks.SaveGameDataFiles.
        {
            ExceptionHandler eh = saveGameData.Body.ExceptionHandlers
                .FirstOrDefault(h => h.HandlerType == ExceptionHandlerType.Catch);
            if (eh == null || eh.TryStart == null || eh.TryEnd == null || eh.HandlerEnd == null)
            {
                errors.Add("platform save-opt: DataSaver.SaveGameData(string) missing expected try/catch handler");
            }
            else
            {
                ExpandShortBranches(saveGameData.Body);
                ILProcessor il = saveGameData.Body.GetILProcessor();
                Instruction afterTry = eh.TryEnd;
                Instruction leaveTarget = eh.HandlerEnd;

                // Locate the unique `stfld GamePlayCore::gameStartTime` inside [TryStart .. TryEnd).
                var startTimeStores = new List<Instruction>();
                for (Instruction cur = eh.TryStart; cur != null && cur != afterTry; cur = cur.Next)
                {
                    var fr = cur.Operand as FieldReference;
                    if (cur.OpCode == OpCodes.Stfld && fr != null && fr.Name == "gameStartTime" &&
                        fr.DeclaringType != null && fr.DeclaringType.FullName == "GamePlayCore")
                        startTimeStores.Add(cur);
                }
                if (startTimeStores.Count != 1 || startTimeStores[0].Next == null || startTimeStores[0].Next == afterTry)
                {
                    errors.Add("platform save-opt: expected 1 GamePlayCore.gameStartTime store inside SaveGameData try block, found " + startTimeStores.Count);
                }
                else
                {
                    Instruction cutStart = startTimeStores[0].Next;
                    var oldTail = new List<Instruction>();
                    for (Instruction cur = cutStart; cur != null && cur != afterTry; cur = cur.Next)
                        oldTail.Add(cur);

                    Instruction firstNew = il.Create(OpCodes.Call, gpcInst);
                    il.InsertBefore(afterTry, firstNew);
                    il.InsertBefore(afterTry, il.Create(OpCodes.Ldfld, gpcGameData));
                    il.InsertBefore(afterTry, il.Create(OpCodes.Ldsfld, cacheField));
                    il.InsertBefore(afterTry, il.Create(OpCodes.Call, saveGameDataFilesRef));
                    il.InsertBefore(afterTry, il.Create(OpCodes.Leave, leaveTarget));

                    // Redirect any branch targeting cutStart to firstNew; fail closed if any branch targets deeper inside oldTail.
                    var innerRemoved = new HashSet<Instruction>(oldTail.Skip(1));
                    bool badBranch = false;
                    foreach (Instruction ins in saveGameData.Body.Instructions)
                    {
                        if (oldTail.Contains(ins)) continue;
                        var t = ins.Operand as Instruction;
                        if (t == cutStart) ins.Operand = firstNew;
                        else if (t != null && innerRemoved.Contains(t)) badBranch = true;
                        var ts = ins.Operand as Instruction[];
                        if (ts != null)
                        {
                            for (int k = 0; k < ts.Length; k++)
                            {
                                if (ts[k] == cutStart) ts[k] = firstNew;
                                else if (innerRemoved.Contains(ts[k])) badBranch = true;
                            }
                        }
                    }
                    if (badBranch)
                    {
                        errors.Add("platform save-opt: unexpected branch into SaveGameData write tail");
                    }
                    else
                    {
                        foreach (Instruction rm in oldTail)
                            il.Remove(rm);
                        log.Add("PLATFORM save-opt " + saveGameData.FullName + " -> RubSaveHooks.SaveGameDataFiles");
                        sites++;
                    }
                }
            }
        }

        // 5. Flush async writes before any DataSaver IO read / stat / delete / direct write.
        string[] pathFlushMethods = { "IO_ReadFile", "IO_FileExists", "IO_DeleteFile", "IO_WriteFile" };
        foreach (string name in pathFlushMethods)
        {
            MethodDefinition m = ds.Methods.FirstOrDefault(x => x.Name == name && x.Parameters.Count >= 1 && x.HasBody);
            if (m == null)
            {
                errors.Add("platform save-opt: DataSaver." + name + " not found");
                continue;
            }
            ExpandShortBranches(m.Body);
            ILProcessor il = m.Body.GetILProcessor();
            Instruction first = m.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, flushPathRef));
            log.Add("PLATFORM save-opt " + m.FullName + " -> RubSaveCrypto.FlushPath");
            sites++;
        }

        string[] underFlushMethods = { "IO_DirExists", "IO_DeleteDir", "IO_GetDirectories" };
        foreach (string name in underFlushMethods)
        {
            MethodDefinition m = ds.Methods.FirstOrDefault(x => x.Name == name && x.Parameters.Count >= 1 && x.HasBody);
            if (m == null)
            {
                errors.Add("platform save-opt: DataSaver." + name + " not found");
                continue;
            }
            ExpandShortBranches(m.Body);
            ILProcessor il = m.Body.GetILProcessor();
            Instruction first = m.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, flushUnderRef));
            log.Add("PLATFORM save-opt " + m.FullName + " -> RubSaveCrypto.FlushUnder");
            sites++;
        }

        return sites;
    }

    // ---------------------------------------------------------------- IL helpers

    static TypeReference FindOrMakeCompatType(ModuleDefinition module, string typeName)
    {
        TypeDefinition local = module.GetType(CompatAssembly + "." + typeName);
        if (local != null) return local;
        AssemblyNameReference scope = module.AssemblyReferences.FirstOrDefault(
            a => string.Equals(a.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (scope == null)
        {
            scope = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(scope);
        }
        return new TypeReference(CompatAssembly, typeName, module, scope);
    }

    static TypeReference FindUnityComponentRef(ModuleDefinition module)
    {
        TypeReference existing = module.GetTypeReferences().FirstOrDefault(t => t.FullName == "UnityEngine.Component");
        if (existing != null) return existing;
        AssemblyNameReference core = module.AssemblyReferences.FirstOrDefault(a => a.Name == "UnityEngine.CoreModule")
            ?? module.AssemblyReferences.First(a => a.Name == "UnityEngine");
        return new TypeReference("UnityEngine", "Component", module, core);
    }

    static ILProcessor ResetBody(MethodDefinition m)
    {
        m.Body = new MethodBody(m);
        return m.Body.GetILProcessor();
    }

    static void EmitEmptyObjectCtor(MethodDefinition ctor, ModuleDefinition module)
    {
        ILProcessor il = ResetBody(ctor);
        var objCtor = new MethodReference(".ctor", module.TypeSystem.Void, module.TypeSystem.Object) { HasThis = true };
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Call, objCtor);
        il.Emit(OpCodes.Ret);
    }

    static void StubDefaultBody(MethodDefinition method, ModuleDefinition module)
    {
        ILProcessor il = ResetBody(method);
        foreach (ParameterDefinition p in method.Parameters)
        {
            if (!p.IsOut || !p.ParameterType.IsByReference) continue;
            TypeReference elem = ((ByReferenceType)p.ParameterType).ElementType;
            il.Emit(OpCodes.Ldarg, p);
            if (elem.IsValueType) il.Emit(OpCodes.Initobj, elem);
            else
            {
                il.Emit(OpCodes.Ldnull);
                il.Emit(OpCodes.Stind_Ref);
            }
        }
        TypeReference ret = method.ReturnType;
        if (ret.MetadataType != MetadataType.Void)
        {
            EmitDefaultValue(il, method.Body, ret);
        }
        il.Emit(OpCodes.Ret);
    }

    static void EmitDefaultValue(ILProcessor il, MethodBody body, TypeReference type)
    {
        switch (type.MetadataType)
        {
            case MetadataType.Boolean:
            case MetadataType.Char:
            case MetadataType.SByte:
            case MetadataType.Byte:
            case MetadataType.Int16:
            case MetadataType.UInt16:
            case MetadataType.Int32:
            case MetadataType.UInt32:
                il.Emit(OpCodes.Ldc_I4_0);
                return;
            case MetadataType.Int64:
            case MetadataType.UInt64:
                il.Emit(OpCodes.Ldc_I4_0);
                il.Emit(OpCodes.Conv_I8);
                return;
            case MetadataType.Single:
                il.Emit(OpCodes.Ldc_R4, 0f);
                return;
            case MetadataType.Double:
                il.Emit(OpCodes.Ldc_R8, 0.0);
                return;
            case MetadataType.IntPtr:
            case MetadataType.UIntPtr:
                il.Emit(OpCodes.Ldc_I4_0);
                il.Emit(OpCodes.Conv_I);
                return;
        }
        if (type.IsValueType || type.IsGenericParameter)
        {
            body.InitLocals = true;
            var tmp = new VariableDefinition(type);
            body.Variables.Add(tmp);
            il.Emit(OpCodes.Ldloca, tmp);
            il.Emit(OpCodes.Initobj, type);
            il.Emit(OpCodes.Ldloc, tmp);
        }
        else
        {
            il.Emit(OpCodes.Ldnull);
        }
    }

    static int ReplaceCallsInMethod(MethodDefinition method, string assembly, ModuleDefinition module, List<string> log, bool allowInstance)
    {
        int count = 0;
        ExpandShortBranches(method.Body);
        foreach (Instruction ins in method.Body.Instructions.ToArray())
        {
            var callee = ins.Operand as MethodReference;
            if (callee == null || !NamesAssembly(callee, assembly)) continue;
            if (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt) continue;
            if (callee.HasThis && !allowInstance) continue;
            ReplaceCallWithDefault(method.Body, ins, callee, module);
            log.Add("PLATFORM default " + method.FullName + ": " + callee.FullName);
            count++;
        }
        return count;
    }

    static void ReplaceCallWithDefault(MethodBody body, Instruction call, MethodReference callee, ModuleDefinition module)
    {
        ILProcessor il = body.GetILProcessor();
        int pops = callee.Parameters.Count + (callee.HasThis ? 1 : 0);
        // Zero any out/byref params before popping? For out params, callers typically init or ignore on false return;
        // simple stack-balanced pop + push default matches Platform.cs pattern.
        Instruction anchor = call;
        if (pops == 0)
        {
            if (callee.ReturnType.MetadataType == MetadataType.Void)
            {
                call.OpCode = OpCodes.Nop;
                call.Operand = null;
            }
            else
            {
                // Emit default in place.
                call.OpCode = OpCodes.Nop;
                call.Operand = null;
                InsertDefaultAfter(il, body, call, callee.ReturnType);
            }
            return;
        }
        call.OpCode = OpCodes.Pop;
        call.Operand = null;
        for (int i = 1; i < pops; i++)
        {
            Instruction p = il.Create(OpCodes.Pop);
            il.InsertAfter(anchor, p);
            anchor = p;
        }
        if (callee.ReturnType.MetadataType != MetadataType.Void)
            InsertDefaultAfter(il, body, anchor, callee.ReturnType);
    }

    static void InsertDefaultAfter(ILProcessor il, MethodBody body, Instruction anchor, TypeReference type)
    {
        var tmp = new List<Instruction>();
        switch (type.MetadataType)
        {
            case MetadataType.Boolean:
            case MetadataType.Char:
            case MetadataType.SByte:
            case MetadataType.Byte:
            case MetadataType.Int16:
            case MetadataType.UInt16:
            case MetadataType.Int32:
            case MetadataType.UInt32:
                tmp.Add(il.Create(OpCodes.Ldc_I4_0));
                break;
            case MetadataType.Int64:
            case MetadataType.UInt64:
                tmp.Add(il.Create(OpCodes.Ldc_I4_0));
                tmp.Add(il.Create(OpCodes.Conv_I8));
                break;
            case MetadataType.Single:
                tmp.Add(il.Create(OpCodes.Ldc_R4, 0f));
                break;
            case MetadataType.Double:
                tmp.Add(il.Create(OpCodes.Ldc_R8, 0.0));
                break;
            default:
                if (type.IsValueType || type.IsGenericParameter)
                {
                    body.InitLocals = true;
                    var v = new VariableDefinition(type);
                    body.Variables.Add(v);
                    tmp.Add(il.Create(OpCodes.Ldloca, v));
                    tmp.Add(il.Create(OpCodes.Initobj, type));
                    tmp.Add(il.Create(OpCodes.Ldloc, v));
                }
                else tmp.Add(il.Create(OpCodes.Ldnull));
                break;
        }
        Instruction cur = anchor;
        foreach (Instruction x in tmp) { il.InsertAfter(cur, x); cur = x; }
    }

    static void StripCtorStoresNaming(MethodDefinition ctor, string assembly, List<string> log)
    {
        ExpandShortBranches(ctor.Body);
        IList<Instruction> all = ctor.Body.Instructions;
        ILProcessor il = ctor.Body.GetILProcessor();
        for (int i = all.Count - 1; i >= 0; i--)
        {
            if (all[i].OpCode != OpCodes.Stfld && all[i].OpCode != OpCodes.Stsfld) continue;
            var fref = all[i].Operand as FieldReference;
            if (fref == null || !NamesAssembly(fref.FieldType, assembly)) continue;
            // Walk back over newobj (+ args if any, e.g. ldnull for CallResult ctor) + optional ldarg.0
            int start = i - 1;
            if (start >= 0 && all[start].OpCode == OpCodes.Newobj)
            {
                var c = (MethodReference)all[start].Operand;
                start -= c.Parameters.Count;
            }
            if (all[i].OpCode == OpCodes.Stfld && start > 0 && all[start - 1].OpCode == OpCodes.Ldarg_0) start--;
            if (start < 0) continue;
            for (int k = i; k >= start; k--) il.Remove(all[k]);
            log.Add("PLATFORM strip ctor store " + ctor.FullName + " -> " + fref.Name);
            i = start;
        }
    }

    static int StripFieldWritesNaming(MethodDefinition method, string assembly, List<string> log)
    {
        int count = 0;
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        foreach (Instruction ins in method.Body.Instructions.ToArray())
        {
            if (ins.OpCode != OpCodes.Stfld) continue;
            var fref = ins.Operand as FieldReference;
            if (fref == null || !NamesAssembly(fref.DeclaringType, assembly)) continue;
            // Stack has [instance, value] -> pop; pop
            ins.OpCode = OpCodes.Pop;
            ins.Operand = null;
            il.InsertAfter(ins, il.Create(OpCodes.Pop));
            log.Add("PLATFORM strip field write " + method.FullName + ": " + fref.FullName);
            count++;
        }
        return count;
    }

    static void ReplaceFieldLoadsWithNull(MethodDefinition method, string assembly, List<string> log)
    {
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        foreach (Instruction ins in method.Body.Instructions.ToArray())
        {
            if (ins.OpCode != OpCodes.Ldfld) continue;
            var fref = ins.Operand as FieldReference;
            if (fref == null || !NamesAssembly(fref.FieldType, assembly)) continue;
            // Stack has [instance] -> pop; ldnull
            ins.OpCode = OpCodes.Pop;
            ins.Operand = null;
            il.InsertAfter(ins, il.Create(OpCodes.Ldnull));
            log.Add("PLATFORM null field load " + method.FullName + ": " + fref.Name);
        }
    }

    static void TruncateBeforeFirstAssemblyRef(MethodDefinition method, string assembly, List<string> log)
    {
        ExpandShortBranches(method.Body);
        IList<Instruction> all = method.Body.Instructions;
        int cut = -1;
        for (int i = 0; i < all.Count; i++)
        {
            var mr = all[i].Operand as MemberReference;
            if (mr != null && NamesAssembly(mr, assembly))
            {
                cut = i;
                if (cut > 0 && all[cut - 1].OpCode == OpCodes.Ldarg_0) cut--;
                break;
            }
        }
        if (cut < 0) return;
        ILProcessor il = method.Body.GetILProcessor();
        Instruction ret = il.Create(OpCodes.Ret);
        // Redirect any branches targeting cut..end to ret.
        var removed = new HashSet<Instruction>();
        for (int i = cut; i < all.Count; i++) removed.Add(all[i]);
        for (int i = 0; i < cut; i++)
        {
            var t = all[i].Operand as Instruction;
            if (t != null && removed.Contains(t)) all[i].Operand = ret;
            var ts = all[i].Operand as Instruction[];
            if (ts != null) for (int k = 0; k < ts.Length; k++) if (removed.Contains(ts[k])) ts[k] = ret;
        }
        while (all.Count > cut) il.Remove(all[all.Count - 1]);
        il.Append(ret);
        log.Add("PLATFORM truncate PPv2 tail in " + method.FullName);
    }

    static int RewriteOrDropFields(TypeDefinition type, string assembly, TypeReference unityComponent, List<string> log)
    {
        int count = 0;
        foreach (FieldDefinition f in type.Fields.ToList())
        {
            if (!NamesAssembly(f.FieldType, assembly)) continue;
            bool isSerialized = f.IsPublic || f.CustomAttributes.Any(a => a.AttributeType.Name == "SerializeField");
            // Keep serialized component fields as UnityEngine.Component so Unity PPtr deserialization stays valid.
            if (isSerialized && !f.FieldType.IsGenericInstance && !(f.FieldType is ArrayType))
            {
                f.FieldType = unityComponent;
                log.Add("PLATFORM retype serialized field " + f.FullName + " -> UnityEngine.Component");
                count++;
            }
            else if (!IsFieldUsed(type.Module, f))
            {
                type.Fields.Remove(f);
                log.Add("PLATFORM remove unused field " + f.FullName);
                count++;
            }
            else
            {
                f.FieldType = type.Module.TypeSystem.Object;
                log.Add("PLATFORM retype field " + f.FullName + " -> System.Object");
                count++;
            }
        }
        return count;
    }

    static void PruneDeadMetadataFor(ModuleDefinition module, string assembly, List<string> log)
    {
        PruneDeadMetadataFor(module, assembly, log, null);
    }

    // `keep`: types left alone (their metadata may be read by other assemblies, e.g. serialized fields).
    static void PruneDeadMetadataFor(ModuleDefinition module, string assembly, List<string> log, Func<TypeDefinition, bool> keep)
    {
        var usedFields = new HashSet<FieldDefinition>();
        var usedMethods = new HashSet<MethodDefinition>();
        foreach (TypeDefinition type in AllTypes(module.Types))
            foreach (MethodDefinition m in type.Methods.Where(x => x.HasBody))
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var fr = ins.Operand as FieldReference;
                    if (fr != null) { FieldDefinition fd = SafeResolve(fr); if (fd != null) usedFields.Add(fd); }
                    var mr = ins.Operand as MethodReference;
                    if (mr != null)
                    {
                        MethodReference elem = mr is GenericInstanceMethod ? ((GenericInstanceMethod)mr).ElementMethod : mr;
                        MethodDefinition md = SafeResolve(elem);
                        if (md != null) usedMethods.Add(md);
                    }
                }

        foreach (TypeDefinition type in AllTypes(module.Types).ToList())
        {
            if (keep != null && keep(type)) continue;
            RemoveCustomAttributesNaming(type, assembly);
            foreach (FieldDefinition f in type.Fields.ToList())
            {
                RemoveCustomAttributesNaming(f, assembly);
                if (NamesAssembly(f.FieldType, assembly) && !usedFields.Contains(f))
                {
                    type.Fields.Remove(f);
                    log.Add("PLATFORM prune field " + f.FullName);
                }
            }
            foreach (PropertyDefinition p in type.Properties.ToList())
            {
                RemoveCustomAttributesNaming(p, assembly);
                if (NamesAssembly(p.PropertyType, assembly))
                    type.Properties.Remove(p);
            }
            foreach (MethodDefinition m in type.Methods.ToList())
            {
                RemoveCustomAttributesNaming(m, assembly);
                if ((NamesAssembly(m.ReturnType, assembly) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, assembly))) && !usedMethods.Contains(m))
                {
                    type.Methods.Remove(m);
                    log.Add("PLATFORM prune method " + m.FullName);
                    continue;
                }
                if (!m.HasBody) continue;
                var usedLocals = new HashSet<VariableDefinition>();
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var v = ins.Operand as VariableDefinition;
                    if (v != null) usedLocals.Add(v);
                }
                foreach (VariableDefinition v in m.Body.Variables)
                    if (NamesAssembly(v.VariableType, assembly) && !usedLocals.Contains(v))
                        v.VariableType = module.TypeSystem.Object;
            }
        }
    }

    static bool IsFieldUsed(ModuleDefinition module, FieldDefinition field)
    {
        foreach (TypeDefinition t in AllTypes(module.Types))
            foreach (MethodDefinition m in t.Methods.Where(x => x.HasBody))
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var fr = ins.Operand as FieldReference;
                    if (fr != null && fr.Name == field.Name && fr.DeclaringType.FullName == field.DeclaringType.FullName)
                        return true;
                }
        return false;
    }

    static FieldDefinition SafeResolve(FieldReference f)
    {
        try { return f.Resolve(); } catch { return null; }
    }

    static MethodDefinition SafeResolve(MethodReference m)
    {
        try { return m.Resolve(); } catch { return null; }
    }

    static void RemoveCustomAttributesNaming(ICustomAttributeProvider provider, string assembly)
    {
        if (provider == null || !provider.HasCustomAttributes) return;
        for (int i = provider.CustomAttributes.Count - 1; i >= 0; i--)
        {
            if (AttributeNamesAssembly(provider.CustomAttributes[i], assembly))
                provider.CustomAttributes.RemoveAt(i);
        }
    }

    static bool AttributeNamesAssembly(CustomAttribute a, string assembly)
    {
        if (NamesAssembly(a.AttributeType, assembly) || NamesAssembly((MemberReference)a.Constructor, assembly)) return true;
        if (!a.HasConstructorArguments && !a.HasFields && !a.HasProperties) return false;
        foreach (CustomAttributeArgument arg in a.ConstructorArguments)
            if (ArgNamesAssembly(arg, assembly, 0)) return true;
        foreach (CustomAttributeNamedArgument f in a.Fields)
            if (ArgNamesAssembly(f.Argument, assembly, 0)) return true;
        foreach (CustomAttributeNamedArgument p in a.Properties)
            if (ArgNamesAssembly(p.Argument, assembly, 0)) return true;
        return false;
    }

    static bool ArgNamesAssembly(CustomAttributeArgument arg, string assembly, int depth)
    {
        if (depth > 16) return false;
        if (NamesAssembly(arg.Type, assembly)) return true;
        var tr = arg.Value as TypeReference;
        if (tr != null) return NamesAssembly(tr, assembly);
        if (arg.Value is CustomAttributeArgument) return ArgNamesAssembly((CustomAttributeArgument)arg.Value, assembly, depth + 1);
        var arr = arg.Value as CustomAttributeArgument[];
        if (arr != null) foreach (CustomAttributeArgument e in arr) if (ArgNamesAssembly(e, assembly, depth + 1)) return true;
        return false;
    }

    static bool MethodBodyNamesAssembly(MethodDefinition method, string assembly)
    {
        if (!method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MemberReference;
            if (mr != null && NamesAssembly(mr, assembly)) return true;
        }
        return false;
    }

    static bool TypeNamesAssembly(TypeDefinition type, string assembly)
    {
        if (type.BaseType != null && NamesAssembly(type.BaseType, assembly)) return true;
        foreach (FieldDefinition f in type.Fields) if (NamesAssembly(f.FieldType, assembly)) return true;
        foreach (MethodDefinition m in type.Methods)
        {
            if (NamesAssembly(m.ReturnType, assembly) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, assembly))) return true;
            if (MethodBodyNamesAssembly(m, assembly)) return true;
        }
        return false;
    }

    static List<string> FindRemainingRefs(ModuleDefinition module, string assembly)
    {
        var found = new List<string>();
        foreach (TypeDefinition t in AllTypes(module.Types))
        {
            if (t.BaseType != null && NamesAssembly(t.BaseType, assembly)) found.Add("base " + t.FullName + " : " + t.BaseType.FullName);
            foreach (FieldDefinition f in t.Fields)
                if (NamesAssembly(f.FieldType, assembly)) found.Add("field " + f.FullName + " : " + f.FieldType.FullName);
            foreach (MethodDefinition m in t.Methods)
            {
                if (NamesAssembly(m.ReturnType, assembly) || m.Parameters.Any(p => NamesAssembly(p.ParameterType, assembly)))
                    found.Add("sig " + m.FullName);
                if (!m.HasBody) continue;
                foreach (VariableDefinition v in m.Body.Variables)
                    if (NamesAssembly(v.VariableType, assembly)) found.Add("local " + m.FullName + " V" + v.Index + " : " + v.VariableType.FullName);
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var mr = ins.Operand as MemberReference;
                    if (mr != null && NamesAssembly(mr, assembly))
                        found.Add("il " + m.FullName + " -> " + mr.FullName);
                }
            }
        }
        return found;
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

    static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
    {
        foreach (TypeDefinition t in types)
        {
            yield return t;
            foreach (TypeDefinition n in AllTypes(t.NestedTypes)) yield return n;
        }
    }

    static bool NamesAssembly(TypeReference type, string assembly, int depth = 0)
    {
        if (type == null || depth > 24) return false;
        var generic = type as GenericInstanceType;
        if (generic != null && generic.GenericArguments.Any(a => NamesAssembly(a, assembly, depth + 1))) return true;
        var mod = type as IModifierType;
        if (mod != null && NamesAssembly(mod.ModifierType, assembly, depth + 1)) return true;
        var spec = type as TypeSpecification;
        if (spec != null) return NamesAssembly(spec.ElementType, assembly, depth + 1);
        if (type.IsGenericParameter) return false;
        while (type.DeclaringType != null) type = type.DeclaringType;
        var scope = type.Scope as AssemblyNameReference;
        return scope != null && string.Equals(scope.Name, assembly, StringComparison.OrdinalIgnoreCase);
    }

    static bool NamesAssembly(MemberReference member, string assembly)
    {
        var type = member as TypeReference;
        if (type != null) return NamesAssembly(type, assembly);
        if (NamesAssembly(member.DeclaringType, assembly)) return true;
        var field = member as FieldReference;
        if (field != null) return NamesAssembly(field.FieldType, assembly);
        var method = member as MethodReference;
        if (method == null) return false;
        var gim = method as GenericInstanceMethod;
        if (gim != null && gim.GenericArguments.Any(a => NamesAssembly(a, assembly))) return true;
        MethodReference elem = gim != null ? gim.ElementMethod : method;
        return NamesAssembly(elem.ReturnType, assembly) || elem.Parameters.Any(p => NamesAssembly(p.ParameterType, assembly));
    }
}
