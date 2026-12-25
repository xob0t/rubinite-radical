"""End-to-end Cecil pass tests for recovered/passes/{Platform,RubiniteFixes,FmodRedirect,TextAnimatorEffects,VideoRedirect}.cs.

Compiles all three passes with C# 5 (-langversion:5 -warnaserror+) against Mono.Cecil 0.10.0-beta6 and, when the
Steam install and Mono.Cecil are present, executes them on copies of the real Rubinite build 27284952 assemblies:
  - Platform + RubiniteFixes on Assembly-CSharp.dll
  - RubiniteFixes on UniTask.dll and PugTool.dll
  - FmodRedirect on FMODUnity.dll
  - TextAnimatorEffects on Febucci.TextAnimator.Runtime.dll
  - VideoRedirect on Assembly-CSharp.dll and Assembly-CSharp-firstpass.dll
Verifies zero errors, expected site counts, clean round-trip PE write/read, and zero forbidden references/ImplMaps.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PASSES = REPO / "recovered" / "passes"
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "recovered" / "tests"))
import locate  # noqa: E402
from _helpers import find_cecil, find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class PassTestDriver
{
    static ModuleDefinition ReadMod(string path, string searchDir)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(searchDir);
        return ModuleDefinition.ReadModule(path, new ReaderParameters {
            AssemblyResolver = resolver,
            ReadingMode = ReadingMode.Immediate,
            InMemory = true,
        });
    }

    static int RunPass(string name, ModuleDefinition mod, Func<ModuleDefinition, List<string>, List<string>, int> fn)
    {
        var log = new List<string>();
        var errors = new List<string>();
        int sites = fn(mod, log, errors);
        Console.WriteLine("PASS " + name + ": " + sites + " sites, " + errors.Count + " errors");
        if (name == "Platform")
        {
            // The kept PPv2 drivers skip their work while the replacement is off: six guards.
            int guards = log.Count(l => l.StartsWith("PLATFORM guard PPv2 "));
            if (guards != 6) throw new Exception("Expected 6 PPv2 driver guards, got " + guards);
            int coalesced = log.Count(l => l.StartsWith("PLATFORM save-coalesce "));
            if (coalesced != 4) throw new Exception("Expected 4 DataSaver save-coalesce sites, got " + coalesced);
            int saveOpt = log.Count(l => l.StartsWith("PLATFORM save-opt "));
            if (saveOpt != 11) throw new Exception("Expected 11 DataSaver save-opt sites, got " + saveOpt);
        }
        foreach (string e in errors) Console.WriteLine("  ERROR: " + e);
        if (errors.Count > 0) throw new Exception(name + " failed with " + errors.Count + " errors");
        return sites;
    }

    // Calls left to these members of UnityEngine.Video.VideoPlayer / VideoClip.
    static int VideoCalls(ModuleDefinition mod, params string[] names)
    {
        return mod.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody).SelectMany(m => m.Body.Instructions)
            .Count(i => (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) && i.Operand is MethodReference &&
                        names.Contains(((MethodReference)i.Operand).Name) &&
                        ((MethodReference)i.Operand).DeclaringType.Namespace == "UnityEngine.Video");
    }

    static int Main(string[] args)
    {
        string managed = args[0];
        string outDir = args[1];

        // 1. Assembly-CSharp: Platform + RubiniteFixes
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "Assembly-CSharp.dll"), managed);
            int pSites = RunPass("Platform", mod, Platform.Run);
            int fSites = RunPass("RubiniteFixes(Assembly-CSharp)", mod, RubiniteFixes.Run);
            if (pSites < 20) throw new Exception("Platform site count too low: " + pSites);
            if (fSites != 19) throw new Exception("Expected 19 RubiniteFixes sites on Assembly-CSharp, got " + fSites);
            // VideoRedirect: the Intro's and the tutorial window's VideoPlayer calls go to RubVideo.
            int vSites = RunPass("VideoRedirect(Assembly-CSharp)", mod, VideoRedirect.Run);
            if (vSites != 8) throw new Exception("Expected 8 VideoRedirect sites on Assembly-CSharp, got " + vSites);
            int viSites = RunPass("VitaInput(Assembly-CSharp)", mod, VitaInput.Run);
            if (viSites != 5) throw new Exception("Expected 5 VitaInput sites on Assembly-CSharp, got " + viSites);
            int vsSites = RunPass("VitaSwitchCuts(Assembly-CSharp)", mod, VitaSwitchCuts.Run);
            if (vsSites != 19) throw new Exception("Expected 19 VitaSwitchCuts sites on Assembly-CSharp, got " + vsSites);
            int scSites = RunPass("VitaScriptCuts(Assembly-CSharp)", mod, VitaScriptCuts.Run);
            if (scSites < 13) throw new Exception("Expected >= 13 VitaScriptCuts sites on Assembly-CSharp, got " + scSites);
            int vrSites = RunPass("VitaRenderCuts(Assembly-CSharp)", mod, VitaRenderCuts.Run);
            if (vrSites != 1) throw new Exception("Expected 1 VitaRenderCuts site on Assembly-CSharp, got " + vrSites);
            int vlSites = RunPass("VitaLowCuts(Assembly-CSharp)", mod, VitaLowCuts.Run);
            if (vlSites != 50) throw new Exception("Expected 50 VitaLowCuts sites on Assembly-CSharp, got " + vlSites);
            int vqSites = RunPass("VitaQuality(Assembly-CSharp)", mod, VitaQuality.Run);
            if (vqSites != 9) throw new Exception("Expected 9 VitaQuality sites on Assembly-CSharp, got " + vqSites);
            if (RunPass("VitaQuality(Assembly-CSharp, again)", mod, VitaQuality.Run) != 0)
                throw new Exception("VitaQuality(Assembly-CSharp) not idempotent");
            int vfaSites = RunPass("VitaFontAtlases(Assembly-CSharp)", mod, VitaFontAtlases.Run);
            if (vfaSites != 1) throw new Exception("Expected 1 VitaFontAtlases site on Assembly-CSharp, got " + vfaSites);
            if (RunPass("VitaFontAtlases(Assembly-CSharp, again)", mod, VitaFontAtlases.Run) != 0)
                throw new Exception("VitaFontAtlases(Assembly-CSharp) not idempotent");
            int vscSites = RunPass("VitaStaticCosmetics(Assembly-CSharp)", mod, VitaStaticCosmetics.Run);
            if (vscSites != 3) throw new Exception("Expected 3 VitaStaticCosmetics sites on Assembly-CSharp, got " + vscSites);
            if (RunPass("VitaStaticCosmetics(Assembly-CSharp, again)", mod, VitaStaticCosmetics.Run) != 0)
                throw new Exception("VitaStaticCosmetics(Assembly-CSharp) not idempotent");
            // Verify PC zero-overhead guard: every VitaStaticCosmetics patch checks s_*On BEFORE evaluating args.
            {
                Action<MethodDefinition, string, string> checkGuarded = (meth, fieldName, callName) =>
                {
                    var ins = meth.Body.Instructions;
                    int fldIdx = -1, callIdx = -1;
                    for (int idx = 0; idx < ins.Count; idx++)
                    {
                        var fr = ins[idx].Operand as FieldReference;
                        if (fldIdx < 0 && ins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == fieldName)
                            fldIdx = idx;
                        var mr = ins[idx].Operand as MethodReference;
                        if (callIdx < 0 && ins[idx].OpCode == OpCodes.Call && mr != null && mr.Name == callName)
                            callIdx = idx;
                    }
                    if (fldIdx < 0 || callIdx < 0 || fldIdx >= callIdx ||
                        ins[fldIdx + 1].OpCode != OpCodes.Brfalse)
                        throw new Exception(meth.FullName + " must guard " + callName + " with ldsfld " + fieldName + " + brfalse before args");
                };
                TypeDefinition be = mod.GetType("BrokenExplosion");
                checkGuarded(be.Methods.Single(m => m.Name == "Start" && !m.HasParameters), "s_BrokenOn", "OnBrokenStart");
                checkGuarded(be.Methods.Single(m => m.Name == "Broken" && m.Parameters.Count == 1), "s_BrokenOn", "OnBrokenCommitted");
            }
            int vhSites = RunPass("VitaHotScriptCuts(Assembly-CSharp)", mod, VitaHotScriptCuts.Run);
            if (vhSites != 44) throw new Exception("Expected 44 VitaHotScriptCuts sites on Assembly-CSharp, got " + vhSites);
            if (RunPass("VitaHotScriptCuts(Assembly-CSharp, again)", mod, VitaHotScriptCuts.Run) != 0)
                throw new Exception("VitaHotScriptCuts(Assembly-CSharp) not idempotent");
            // Verify PC zero-overhead guards on new PlagueRoot/PoisonWater/Projectile/MoveOnWaterFX patches.
            {
                Action<string, string, string> checkPrefixGuard = (tname, mname, flagName) =>
                {
                    MethodDefinition mm = mod.GetType(tname).Methods.Single(m => m.Name == mname && m.HasBody);
                    var ins = mm.Body.Instructions;
                    var fr = ins[0].Operand as FieldReference;
                    if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != flagName ||
                        ins[1].OpCode != OpCodes.Brfalse)
                        throw new Exception(tname + "." + mname + " must start with ldsfld " + flagName + " + brfalse guard");
                };
                checkPrefixGuard("PlagueRootBodyManager", "UpdateBodies", "s_PlagueFlip");
                checkPrefixGuard("PlagueRootBody", "FixedUpdate", "s_PlagueFlip");
                checkPrefixGuard("PlagueRootBody", "Update", "s_PlagueFlip");
                checkPrefixGuard("PlagueRootBody", "LateUpdate", "s_PlagueFlip");
                checkPrefixGuard("PlagueRootBody", "SetAnimatorDirection", "s_PlagueFlip");
                checkPrefixGuard("PoisonWaterLifecycle", "Update", "s_MaskThrottle");
                // MoveOnWaterFX.Update must run ParkCosmetic BEFORE s_PlagueFlip, with ParkCosmetic's brfalse targeting s_PlagueFlip.
                MethodDefinition mwfUpd = mod.GetType("MoveOnWaterFX").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var mins = mwfUpd.Body.Instructions;
                int parkIdx = -1, brIdx = -1, flagIdx = -1;
                for (int idx = 0; idx < mins.Count; idx++)
                {
                    var mr = mins[idx].Operand as MethodReference;
                    if (parkIdx < 0 && mr != null && mr.Name == "ParkCosmetic") { parkIdx = idx; brIdx = idx + 1; }
                    var fr = mins[idx].Operand as FieldReference;
                    if (flagIdx < 0 && mins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_PlagueFlip") flagIdx = idx;
                }
                if (parkIdx < 0 || flagIdx < 0 || parkIdx >= flagIdx || mins[brIdx].Operand != mins[flagIdx])
                    throw new Exception("MoveOnWaterFX.Update must branch from ParkCosmetic directly into s_PlagueFlip guard");
                // ProjectileCore.Update must guard IsProjectileFarFromPlayer with s_GamePlayCore.
                MethodDefinition projUpd = mod.GetType("ProjectileCore").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var pins = projUpd.Body.Instructions;
                int pFlagIdx = -1, pCallIdx = -1;
                for (int idx = 0; idx < pins.Count; idx++)
                {
                    var fr = pins[idx].Operand as FieldReference;
                    if (pFlagIdx < 0 && pins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_GamePlayCore") pFlagIdx = idx;
                    var mr = pins[idx].Operand as MethodReference;
                    if (pCallIdx < 0 && mr != null && mr.Name == "IsProjectileFarFromPlayer") pCallIdx = idx;
                }
                if (pFlagIdx < 0 || pCallIdx < 0 || pFlagIdx >= pCallIdx || pins[pFlagIdx + 1].OpCode != OpCodes.Brfalse)
                    throw new Exception("ProjectileCore.Update must guard IsProjectileFarFromPlayer with ldsfld s_GamePlayCore + brfalse");
            }
            // Verify PC zero-overhead guard on every Mirror patch (ldsfld s_Mirror + brfalse before args),
            // and verify Mirror.LateUpdate sets initCameraRender = true BEFORE calling RenderCameraToSprite
            // so a capture exception cannot trigger an infinite per-frame retry loop.
            {
                TypeDefinition mir = mod.GetType("Mirror");
                foreach (string mname in new[] { "OnEnable", "LateUpdate", "RenderCameraToSprite", "SetAnimatorDirection" })
                {
                    MethodDefinition mm = mir.Methods.Single(m => m.Name == mname && !m.HasParameters);
                    var ins = mm.Body.Instructions;
                    var fr = ins[0].Operand as FieldReference;
                    if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != "s_Mirror" ||
                        ins[1].OpCode != OpCodes.Brfalse)
                        throw new Exception("Mirror." + mname + " must start with ldsfld s_Mirror + brfalse fast-path guard");
                }
                MethodDefinition late = mir.Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                var lins = late.Body.Instructions;
                int setInitIdx = -1, callRenderIdx = -1;
                for (int idx = 0; idx < lins.Count; idx++)
                {
                    var fr = lins[idx].Operand as FieldReference;
                    if (setInitIdx < 0 && lins[idx].OpCode == OpCodes.Stfld && fr != null && fr.Name == "initCameraRender")
                        setInitIdx = idx;
                    var mr = lins[idx].Operand as MethodReference;
                    if (callRenderIdx < 0 && (lins[idx].OpCode == OpCodes.Call || lins[idx].OpCode == OpCodes.Callvirt) &&
                        mr != null && mr.Name == "RenderCameraToSprite")
                        callRenderIdx = idx;
                }
                if (setInitIdx < 0 || callRenderIdx < 0 || setInitIdx >= callRenderIdx)
                    throw new Exception("Mirror.LateUpdate must set initCameraRender = true before calling RenderCameraToSprite");

                TypeDefinition mpa = mod.GetType("MaterialPropertyAnimator");
                foreach (string mname in new[] { "ApplyProperties", "OnEnable", "OnDisable", "OnDestroy" })
                {
                    MethodDefinition mm = mpa.Methods.Single(m => m.Name == mname && !m.HasParameters);
                    var ins = mm.Body.Instructions;
                    var fr = ins[0].Operand as FieldReference;
                    if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != "s_MaterialPropAnim" ||
                        ins[1].OpCode != OpCodes.Brfalse)
                        throw new Exception("MaterialPropertyAnimator." + mname + " must start with ldsfld s_MaterialPropAnim + brfalse fast-path guard");
                }
                MethodDefinition mpaApply = mpa.Methods.Single(m => m.Name == "ApplyProperties" && !m.HasParameters);
                int callApplyIdx = -1;
                for (int ii = 0; ii < mpaApply.Body.Instructions.Count; ii++)
                {
                    var mr = mpaApply.Body.Instructions[ii].Operand as MethodReference;
                    if (mr != null && mr.Name == "HandleMaterialPropertyAnimatorApply") { callApplyIdx = ii; break; }
                }
                if (callApplyIdx < 0 || mpaApply.Body.Instructions[callApplyIdx + 1].OpCode != OpCodes.Brfalse ||
                    mpaApply.Body.Instructions[callApplyIdx + 2].OpCode != OpCodes.Ret)
                    throw new Exception("MaterialPropertyAnimator.ApplyProperties must fall through to original body when HandleMaterialPropertyAnimatorApply returns false");

                TypeDefinition sos = mod.GetType("SortOrderSetter");
                MethodDefinition sosEn = sos.Methods.Single(m => m.Name == "OnEnable" && !m.HasParameters);
                var sosIns = sosEn.Body.Instructions;
                var sosFr = sosIns[0].Operand as FieldReference;
                if (sosIns[0].OpCode != OpCodes.Ldsfld || sosFr == null || sosFr.Name != "s_SortOrder" ||
                    sosIns[1].OpCode != OpCodes.Brfalse)
                    throw new Exception("SortOrderSetter.OnEnable must start with ldsfld s_SortOrder + brfalse fast-path guard");
            }
            int vbSites = RunPass("VitaBossScriptCuts(Assembly-CSharp)", mod, VitaBossScriptCuts.Run);
            if (vbSites != 34) throw new Exception("Expected 34 VitaBossScriptCuts sites on Assembly-CSharp, got " + vbSites);
            int vaSites = RunPass("VitaArenaScriptCuts(Assembly-CSharp)", mod, VitaArenaScriptCuts.Run);
            if (vaSites != 61) throw new Exception("Expected 61 VitaArenaScriptCuts sites on Assembly-CSharp, got " + vaSites);
            // Verify InteractItem and all 5 concrete subclasses inject NotifyInteractItemAwake() into Awake().
            foreach (string itName in new[] { "InteractItem", "Campfire", "DialogueItem", "LockItem", "MemoryAreaEntrance", "TreasureChest" })
            {
                TypeDefinition it = mod.GetType(itName);
                MethodDefinition itAwake = it == null ? null : it.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters);
                if (itAwake == null || !itAwake.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "NotifyInteractItemAwake"))
                    throw new Exception(itName + ".Awake missing VitaArenaScriptCuts.NotifyInteractItemAwake call");
            }
            // Verify EyeMoveController.Update still runs VitaLowCuts.ParkCosmetic BEFORE VitaBossScriptCuts.s_EyeMove,
            // and ParkCosmetic's brfalse jumps to s_EyeMove (not over it).
            {
                MethodDefinition eyeUpd = mod.GetType("EyeMoveController").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var ins = eyeUpd.Body.Instructions;
                int parkIdx = -1, brIdx = -1, flagIdx = -1;
                for (int idx = 0; idx < ins.Count; idx++)
                {
                    var mr = ins[idx].Operand as MethodReference;
                    if (parkIdx < 0 && mr != null && mr.Name == "ParkCosmetic") { parkIdx = idx; brIdx = idx + 1; }
                    var fr = ins[idx].Operand as FieldReference;
                    if (flagIdx < 0 && ins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_EyeMove") flagIdx = idx;
                }
                if (parkIdx < 0 || flagIdx < 0 || parkIdx >= flagIdx || ins[brIdx].Operand != ins[flagIdx])
                    throw new Exception("EyeMoveController.Update must branch from ParkCosmetic directly into s_EyeMove guard");
            }
            int leftVideo = VideoCalls(mod, "Play", "get_isPlaying", "get_clip", "set_clip", "get_length");
            if (leftVideo != 0) throw new Exception("VideoRedirect left " + leftVideo + " VideoPlayer/VideoClip calls it implements");
            // VitaPerf: Install(1) + RouteFixedStep(2) + ScaleStepCounters(8, HighSpeedTrigger exempted) + FixPerfectDodgeWindow(8) + FixTreeRootPokeTunneling(1) + HoldFrameRate(4) + SkipReloadSameSceneUnload(1) = 25 sites, idempotent.
            int vpSites = RunPass("VitaPerf(Assembly-CSharp)", mod, VitaPerf.Run);
            if (vpSites != 25) throw new Exception("Expected 25 VitaPerf sites on Assembly-CSharp, got " + vpSites);
            // Verify TreeRoot poke sweep bridge and ColliderTrigger poll helper were injected cleanly.
            {
                TypeDefinition tr = mod.GetType("TreeRoot");
                TypeDefinition ct = mod.GetType("ColliderTrigger");
                if (tr == null || tr.Methods.SingleOrDefault(m => m.Name == "_RubAdvancePointC") == null)
                    throw new Exception("TreeRoot._RubAdvancePointC bridge missing after VitaPerf");
                if (ct == null || ct.Methods.SingleOrDefault(m => m.Name == "_RubPollUpdate") == null)
                    throw new Exception("ColliderTrigger._RubPollUpdate helper missing after VitaPerf");
                TypeDefinition acIter = tr.NestedTypes.Single(t => t.Name.IndexOf("<AttackCoroutine>", StringComparison.Ordinal) >= 0);
                MethodDefinition acMove = acIter.Methods.Single(m => m.Name == "MoveNext");
                int advCalls = acMove.Body.Instructions.Count(i =>
                    i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                    ((MethodReference)i.Operand).DeclaringType.FullName == "TreeRoot" &&
                    ((MethodReference)i.Operand).Name == "_RubAdvancePointC");
                if (advCalls != 1)
                    throw new Exception("Expected 1 TreeRoot._RubAdvancePointC call in AttackCoroutine.MoveNext, got " + advCalls);
            }
            // HighSpeedTrigger.FixedUpdate MUST NOT scale frameCounter by StepTicks() (spawn-frame guard frameCounter <= 1).
            {
                MethodDefinition hstFix = mod.GetType("HighSpeedTrigger").Methods.Single(m => m.Name == "FixedUpdate" && !m.HasParameters);
                if (hstFix.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "StepTicks"))
                    throw new Exception("HighSpeedTrigger.FixedUpdate must NOT scale frameCounter by VitaPerf.StepTicks()");
            }
            int vpAgain = RunPass("VitaPerf(Assembly-CSharp, again)", mod, VitaPerf.Run);
            if (vpAgain != 0) throw new Exception("VitaPerf(Assembly-CSharp) not idempotent: " + vpAgain);
            string outPath = Path.Combine(outDir, "Assembly-CSharp.dll");
            mod.Write(outPath);

            // Re-read written PE and verify forbidden refs & P/Invokes are completely gone.
            ModuleDefinition check = ReadMod(outPath, managed);
            string[] forbidden = {
                "Newtonsoft.Json", "com.rlabrecque.steamworks.net", "Mixpanel",
                "DiscordWebhook", "Coffee.UIParticle"
            };
            foreach (string asm in forbidden)
            {
                if (check.AssemblyReferences.Any(a => string.Equals(a.Name, asm, StringComparison.OrdinalIgnoreCase)))
                    throw new Exception("Written Assembly-CSharp still has AssemblyReference " + asm);
            }
            var pinvokes = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasPInvokeInfo).ToList();
            if (pinvokes.Count > 0)
                throw new Exception("Written Assembly-CSharp still has P/Invokes: " + string.Join(", ", pinvokes.Select(m => m.FullName)));
            var prompts = check.GetType("ControlIconSetting").Methods.Single(m => m.Name == "GetDataForJoystickController");
            var prefix = prompts.Body.Instructions.Take(6).ToArray();
            var expected = new[] { OpCodes.Ldarg_1, OpCodes.Call, OpCodes.Dup, OpCodes.Brfalse, OpCodes.Ret, OpCodes.Pop };
            if (!prefix.Select(i => i.OpCode).SequenceEqual(expected) || prefix[3].Operand != prefix[5] ||
                ((MethodReference)prefix[1].Operand).FullName != "ControlIconData RubCompat.VitaPadGlyphs::Resolve(System.String)")
                throw new Exception("Vita glyphs must return the match or fall through to the original lookup on null");
            {
                MethodDefinition setSp = check.GetType("ControllerIcon").Methods.Single(m => m.Name == "SetSprite" && !m.HasParameters);
                var ins = setSp.Body.Instructions;
                int setIdx = -1;
                for (int idx = 0; idx < ins.Count; idx++)
                {
                    var mr = ins[idx].Operand as MethodReference;
                    if (mr != null && mr.Name == "set_sprite" && mr.DeclaringType.FullName == "UnityEngine.UI.Image")
                    {
                        setIdx = idx;
                        break;
                    }
                }
                int pivotIdx = -1;
                for (int i = setIdx + 1; i < ins.Count; i++)
                {
                    var mr = ins[i].Operand as MethodReference;
                    if (mr != null && mr.Name == "set_pivot" && mr.DeclaringType.FullName == "UnityEngine.RectTransform") { pivotIdx = i; break; }
                }
                if (setIdx < 0 || pivotIdx < 0 || pivotIdx + 1 >= ins.Count ||
                    ins[setIdx + 1].OpCode != OpCodes.Ldarg_0 ||
                    ins[setIdx + 2].OpCode != OpCodes.Ldfld ||
                    ((FieldReference)ins[setIdx + 2].Operand).Name != "targetImage" ||
                    ins[setIdx + 3].OpCode != OpCodes.Call ||
                    ((MethodReference)ins[setIdx + 3].Operand).FullName != "System.Boolean RubCompat.VitaPadGlyphs::ApplyImageLayout(UnityEngine.UI.Image)" ||
                    ins[setIdx + 4].OpCode != OpCodes.Brtrue ||
                    ins[setIdx + 4].Operand != ins[pivotIdx + 1])
                    throw new Exception("ControllerIcon.SetSprite must call VitaPadGlyphs.ApplyImageLayout(targetImage) after Image.set_sprite and branch past set_pivot on true");
            }
            if (RunPass("BindDummyShadow again", check, RubiniteFixes.BindDummyShadow) != 0)
                throw new Exception("BindDummyShadow must be idempotent");
            if (RunPass("HookTimelineFmodDirectors again", check, RubiniteFixes.HookTimelineFmodDirectors) != 0)
                throw new Exception("HookTimelineFmodDirectors must be idempotent");
            if (RunPass("FixUSpriteAtlasRect again", check, RubiniteFixes.FixUSpriteAtlasRect) != 0)
                throw new Exception("FixUSpriteAtlasRect must be idempotent");
            if (RunPass("FixGameOverCameraSync again", check, RubiniteFixes.FixGameOverCameraSync) != 0)
                throw new Exception("FixGameOverCameraSync must be idempotent");
            // CameraSizeSetFromMain.LateUpdate must run unconditional GameOverCameraSync.TrySyncGameOver BEFORE
            // VitaArenaScriptCuts.s_CameraSync, with TrySyncGameOver's brfalse landing directly on ldsfld s_CameraSync.
            {
                MethodDefinition csmLate = check.GetType("CameraSizeSetFromMain").Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                var ins = csmLate.Body.Instructions;
                int syncCallIdx = -1, flagIdx = -1, vitaCallIdx = -1;
                for (int idx = 0; idx < ins.Count; idx++)
                {
                    var mr = ins[idx].Operand as MethodReference;
                    if (syncCallIdx < 0 && ins[idx].OpCode == OpCodes.Call && mr != null &&
                        mr.DeclaringType.FullName == "RubCompat.GameOverCameraSync" && mr.Name == "TrySyncGameOver")
                        syncCallIdx = idx;
                    var fr = ins[idx].Operand as FieldReference;
                    if (flagIdx < 0 && ins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_CameraSync")
                        flagIdx = idx;
                    if (vitaCallIdx < 0 && ins[idx].OpCode == OpCodes.Call && mr != null &&
                        mr.DeclaringType.FullName == "RubCompat.VitaArenaScriptCuts" && mr.Name == "HandleCameraSizeSetLateUpdate")
                        vitaCallIdx = idx;
                }
                if (syncCallIdx < 0 || flagIdx < 0 || vitaCallIdx < 0 || syncCallIdx >= flagIdx || flagIdx >= vitaCallIdx ||
                    ins[syncCallIdx + 1].OpCode != OpCodes.Brfalse ||
                    ins[syncCallIdx + 1].Operand != ins[flagIdx] ||
                    ins[syncCallIdx + 2].OpCode != OpCodes.Ret ||
                    ins[flagIdx + 1].OpCode != OpCodes.Brfalse)
                    throw new Exception("CameraSizeSetFromMain.LateUpdate must run TrySyncGameOver unconditionally before s_CameraSync -> HandleCameraSizeSetLateUpdate");
            }
            {
                TypeDefinition usp = check.GetType("USprite");
                MethodDefinition updVert = usp.Methods.Single(m => m.Name == "UpdateVertex" && !m.HasParameters);
                MethodDefinition updMesh = usp.Methods.Single(m => m.Name == "UpdateMeshAndUV" && !m.HasParameters);
                if (!updVert.Body.Instructions.Any(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                        ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.USpriteAtlasFix" &&
                        ((MethodReference)i.Operand).Name == "UpdateVertex"))
                    throw new Exception("USprite.UpdateVertex missing USpriteAtlasFix.UpdateVertex call");
                if (!updMesh.Body.Instructions.Any(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                        ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.USpriteAtlasFix" &&
                        ((MethodReference)i.Operand).Name == "UpdateMeshAndUV"))
                    throw new Exception("USprite.UpdateMeshAndUV missing USpriteAtlasFix.UpdateMeshAndUV call");
                if (updMesh.Body.Instructions.Any(i => i.Operand is MethodReference &&
                        ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.Sprite" &&
                        ((MethodReference)i.Operand).Name == "get_rect"))
                    throw new Exception("USprite.UpdateMeshAndUV must no longer read Sprite.rect directly");
            }
            {
                TypeDefinition csc = check.GetType("CutSceneController");
                MethodDefinition cscAwake = csc.Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                if (!cscAwake.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "RegisterDirector"))
                    throw new Exception("CutSceneController.Awake missing TimelineFmod.RegisterDirector call");
                MethodDefinition cscStart = csc.Methods.Single(m => m.Name == "StartCutScene" && !m.HasParameters);
                if (!cscStart.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "PrepareCutScene"))
                    throw new Exception("CutSceneController.StartCutScene missing TimelineFmod.PrepareCutScene call");
                int playRedirects = csc.Methods.Where(m => m.HasBody).SelectMany(m => m.Body.Instructions)
                    .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "PlayDirector");
                if (playRedirects != 2)
                    throw new Exception("Expected 2 TimelineFmod.PlayDirector redirects in CutSceneController, got " + playRedirects);
            }
            foreach (var name in new[] { "DummyPlayer", "DummyPlayerWithoutAnimator", "DummyPlayerWithoutTimeline" })
            {
                var awake = check.GetType(name).Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                var code = awake.Body.Instructions;
                if (code[0].OpCode != OpCodes.Ldarg_0 || code[1].OpCode != OpCodes.Call ||
                    ((MethodReference)code[1].Operand).FullName != "System.Void RubCompat.RubFixes::BindDummyShadow(IDummyPlayer)")
                    throw new Exception("Missing shadow binding in " + name);
            }
            if (RunPass("VitaInput(Assembly-CSharp, again)", check, VitaInput.Run) != 0)
                throw new Exception("VitaInput on Assembly-CSharp must be idempotent");
            if (RunPass("VitaSwitchCuts(Assembly-CSharp, again)", check, VitaSwitchCuts.Run) != 0)
                throw new Exception("VitaSwitchCuts on Assembly-CSharp must be idempotent");
            {
                TypeDefinition fireFx = check.GetType("FireFXController");
                MethodDefinition fireOnEnable = fireFx.Methods.Single(m => m.Name == "OnEnable" && !m.HasParameters);
                if (!fireOnEnable.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireOnEnable"))
                    throw new Exception("FireFXController.OnEnable missing VitaSwitchCuts.FireOnEnable call");
                MethodDefinition fireUpdate = fireFx.Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                if (!fireUpdate.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireShouldSkipUpdate"))
                    throw new Exception("FireFXController.Update missing VitaSwitchCuts.FireShouldSkipUpdate call");
                MethodDefinition fireSetFloat = fireFx.Methods.Single(m => m.Name == "SetFloat" && m.Parameters.Count == 2);
                if (!fireSetFloat.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireSetFloat"))
                    throw new Exception("FireFXController.SetFloat missing VitaSwitchCuts.FireSetFloat call");
                MethodDefinition fireGetFloat = fireFx.Methods.Single(m => m.Name == "GetFloat" && m.Parameters.Count == 1);
                if (!fireGetFloat.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireGetFloat"))
                    throw new Exception("FireFXController.GetFloat missing VitaSwitchCuts.FireGetFloat call");
                MethodDefinition fireLate = fireFx.Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                if (!fireLate.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireLateUpdate"))
                    throw new Exception("FireFXController.LateUpdate missing VitaSwitchCuts.FireLateUpdate call");
                TypeDefinition seedFx = check.GetType("SetFireFXSeed");
                MethodDefinition seedStart = seedFx.Methods.Single(m => m.Name == "Start" && !m.HasParameters);
                if (!seedStart.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FireSetSeedStart"))
                    throw new Exception("SetFireFXSeed.Start missing VitaSwitchCuts.FireSetSeedStart call");
                TypeDefinition focusItem = check.GetType("FocusItem");
                MethodDefinition focusTrans = focusItem.Methods.Single(m => m.Name == "HandleTransitionAnimationComplete" && !m.HasParameters);
                if (!focusTrans.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "IsFocusIconTransitionState"))
                    throw new Exception("FocusItem.HandleTransitionAnimationComplete missing IsFocusIconTransitionState guard");
                TypeDefinition sortPart = check.GetType("SortOrderSetterParticle");
                MethodDefinition sortPartSet = sortPart.Methods.Single(m => m.Name == "Set" && !m.HasParameters);
                if (!sortPartSet.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "HandleSortOrderSetterParticleSet"))
                    throw new Exception("SortOrderSetterParticle.Set missing HandleSortOrderSetterParticleSet call");

                // Universal Object.Instantiate guardrails & world-space Canvas sleep invariants:
                // 1. ZERO raw UnityEngine.Object.Instantiate calls remain in Assembly-CSharp; all 46 go through VitaLowCuts.Instantiate.
                int rawInst = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                    .SelectMany(m => m.Body.Instructions)
                    .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                                ((MethodReference)i.Operand).Name == "Instantiate" &&
                                ((MethodReference)i.Operand).DeclaringType != null &&
                                ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.Object");
                if (rawInst != 0)
                    throw new Exception("Expected 0 raw UnityEngine.Object.Instantiate calls left in Assembly-CSharp, got " + rawInst);
                int wrappedInst = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                    .SelectMany(m => m.Body.Instructions)
                    .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                                ((MethodReference)i.Operand).Name == "Instantiate" &&
                                ((MethodReference)i.Operand).DeclaringType != null &&
                                ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.VitaLowCuts");
                if (wrappedInst != 46)
                    throw new Exception("Expected 46 VitaLowCuts.Instantiate calls in Assembly-CSharp, got " + wrappedInst);
                foreach (var targetSpec in new[] {
                    new[] { "SpawnerByDistance", "Spawn" },
                    new[] { "SpawnOnEnable", "OnEnable" },
                    new[] { "FXManager", "SpawnFX" },
                    new[] { "ObjectPooler", "Init" },
                    new[] { "ObjectPooler", "SpawnFromPool" },
                })
                {
                    TypeDefinition td = check.GetType(targetSpec[0]);
                    int hits = td.Methods.Where(m => m.Name == targetSpec[1] && m.HasBody)
                        .SelectMany(m => m.Body.Instructions)
                        .Count(i => i.Operand is MethodReference &&
                                    ((MethodReference)i.Operand).Name == "Instantiate" &&
                                    ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.VitaLowCuts");
                    if (hits < 1)
                        throw new Exception(targetSpec[0] + "." + targetSpec[1] + " missing VitaLowCuts.Instantiate redirect");
                }
                // 1b. ImageColorSetter.LateUpdate guarded by s_FocusItem; BossUI.Update guarded by s_PlayerHud.
                MethodDefinition icsLate = check.GetType("ImageColorSetter").Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                var icsFr = icsLate.Body.Instructions[0].Operand as FieldReference;
                if (icsLate.Body.Instructions[0].OpCode != OpCodes.Ldsfld || icsFr == null || icsFr.Name != "s_FocusItem" ||
                    icsLate.Body.Instructions[1].OpCode != OpCodes.Brfalse ||
                    !icsLate.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "HandleImageColorSetterLateUpdate"))
                    throw new Exception("ImageColorSetter.LateUpdate missing s_FocusItem-guarded HandleImageColorSetterLateUpdate");
                MethodDefinition buiUpd = check.GetType("BossUI").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var buiFr = buiUpd.Body.Instructions[0].Operand as FieldReference;
                if (buiUpd.Body.Instructions[0].OpCode != OpCodes.Ldsfld || buiFr == null || buiFr.Name != "s_PlayerHud" ||
                    buiUpd.Body.Instructions[1].OpCode != OpCodes.Brfalse ||
                    !buiUpd.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "TryBossUiHpUpdate"))
                    throw new Exception("BossUI.Update missing s_PlayerHud-guarded TryBossUiHpUpdate");
                // 2. AttackTrigger.Awake -> RegisterAttackTrigger, PoisonTrigger.Awake -> RegisterPoisonTrigger, EnemyHurtTrigger.Awake -> TrackEnemyHurtTrigger.
                MethodDefinition atkAwake = check.GetType("AttackTrigger").Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                if (!atkAwake.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "RegisterAttackTrigger"))
                    throw new Exception("AttackTrigger.Awake missing VitaArenaScriptCuts.RegisterAttackTrigger call");
                MethodDefinition poiAwake = check.GetType("PoisonTrigger").Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                if (!poiAwake.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "RegisterPoisonTrigger"))
                    throw new Exception("PoisonTrigger.Awake missing VitaArenaScriptCuts.RegisterPoisonTrigger call");
                MethodDefinition ehtAwake = check.GetType("EnemyHurtTrigger").Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                if (!ehtAwake.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "TrackEnemyHurtTrigger"))
                    throw new Exception("EnemyHurtTrigger.Awake missing VitaArenaScriptCuts.TrackEnemyHurtTrigger call");
                // 2b. EllipseParticleCountControl.SetEmission -> s_Active-guarded ScaleEllipseEmission.
                MethodDefinition epccSet = check.GetType("EllipseParticleCountControl").Methods.Single(m => m.Name == "SetEmission" && m.Parameters.Count == 1);
                {
                    var ins = epccSet.Body.Instructions;
                    int fldIdx = -1, callIdx = -1;
                    for (int idx = 0; idx < ins.Count; idx++)
                    {
                        var fr = ins[idx].Operand as FieldReference;
                        if (fldIdx < 0 && ins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_Active") fldIdx = idx;
                        var mr = ins[idx].Operand as MethodReference;
                        if (callIdx < 0 && ins[idx].OpCode == OpCodes.Call && mr != null && mr.Name == "ScaleEllipseEmission") callIdx = idx;
                    }
                    if (fldIdx < 0 || callIdx < 0 || fldIdx >= callIdx || ins[fldIdx + 1].OpCode != OpCodes.Brfalse)
                        throw new Exception("EllipseParticleCountControl.SetEmission must guard ScaleEllipseEmission with ldsfld s_Active + brfalse");
                }
                // 2c. USprite + SetUSpriteByAnotherSpriteRenderer zero-overhead s_USprite fast-path guards.
                TypeDefinition uspCheck = check.GetType("USprite");
                foreach (string mname in new[] { "set_sprite", "UpdateVertex", "UpdateMeshAndUV", "UpdateVertexColor", "LateUpdate" })
                {
                    MethodDefinition mm = uspCheck.Methods.Single(m => m.Name == mname);
                    var ins = mm.Body.Instructions;
                    var fr = ins[0].Operand as FieldReference;
                    if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != "s_USprite" || ins[1].OpCode != OpCodes.Brfalse)
                        throw new Exception("USprite." + mname + " must start with ldsfld s_USprite + brfalse fast-path guard");
                }
                {
                    MethodDefinition subLate = check.GetType("SetUSpriteByAnotherSpriteRenderer").Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                    var ins = subLate.Body.Instructions;
                    var fr = ins[0].Operand as FieldReference;
                    if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != "s_USprite" || ins[1].OpCode != OpCodes.Brfalse)
                        throw new Exception("SetUSpriteByAnotherSpriteRenderer.LateUpdate must start with ldsfld s_USprite + brfalse fast-path guard");
                }
                // 3. PooledObjectReturnByTime.Update -> HandlePooledReturnByTimeUpdate (guarded by s_AnimCtrl).
                MethodDefinition prtUpd = check.GetType("PooledObjectReturnByTime").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var prtFr = prtUpd.Body.Instructions[0].Operand as FieldReference;
                if (prtUpd.Body.Instructions[0].OpCode != OpCodes.Ldsfld || prtFr == null || prtFr.Name != "s_AnimCtrl" ||
                    prtUpd.Body.Instructions[1].OpCode != OpCodes.Brfalse ||
                    !prtUpd.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "HandlePooledReturnByTimeUpdate"))
                    throw new Exception("PooledObjectReturnByTime.Update missing s_AnimCtrl-guarded HandlePooledReturnByTimeUpdate");
                // 4. GhostCore.LateUpdate -> HandleGhostCoreLateUpdate (guarded by s_Misc).
                MethodDefinition gcLate = check.GetType("GhostCore").Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                var gcFr = gcLate.Body.Instructions[0].Operand as FieldReference;
                if (gcLate.Body.Instructions[0].OpCode != OpCodes.Ldsfld || gcFr == null || gcFr.Name != "s_Misc" ||
                    gcLate.Body.Instructions[1].OpCode != OpCodes.Brfalse ||
                    !gcLate.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "HandleGhostCoreLateUpdate"))
                    throw new Exception("GhostCore.LateUpdate missing s_Misc-guarded HandleGhostCoreLateUpdate");
            }
            {
                TypeDefinition goe = check.GetType("GameOverEffect");
                MethodDefinition goeApply = goe.Methods.Single(m => m.Name == "ApplySingleRender" && !m.HasParameters);
                MethodDefinition goeKeep = goe.Methods.Single(m => m.Name == "KeepSingleRender" && !m.HasParameters);
                MethodDefinition goeRestore = goe.Methods.Single(m => m.Name == "RestoreSingleRender" && !m.HasParameters);
                if (!goeApply.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "GameOverApplySingleRender"))
                    throw new Exception("GameOverEffect.ApplySingleRender missing VitaSwitchCuts.GameOverApplySingleRender call");
                if (!goeKeep.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "GameOverKeepSingleRender"))
                    throw new Exception("GameOverEffect.KeepSingleRender missing VitaSwitchCuts.GameOverKeepSingleRender call");
                if (!goeRestore.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "GameOverRestoreSingleRender"))
                    throw new Exception("GameOverEffect.RestoreSingleRender missing VitaSwitchCuts.GameOverRestoreSingleRender call");
                TypeDefinition ds = check.GetType("DataSaver");
                MethodDefinition dsSaveGame = ds.Methods.Single(m => m.Name == "SaveGameData" && m.Parameters.Count == 1);
                if (!dsSaveGame.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "SaveGameDataFiles"))
                    throw new Exception("DataSaver.SaveGameData(string) missing RubSaveHooks.SaveGameDataFiles call");
                if (!dsSaveGame.Body.Instructions.Any(i => i.Operand is FieldReference && ((FieldReference)i.Operand).Name == "savingDisplay") ||
                    !dsSaveGame.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "Display"))
                    throw new Exception("DataSaver.SaveGameData(string) must preserve savingDisplay.Display()");
                if (!dsSaveGame.Body.Instructions.Any(i => i.OpCode == OpCodes.Newobj && i.Operand is MethodReference && ((MethodReference)i.Operand).DeclaringType.Name == "GameData"))
                    throw new Exception("DataSaver.SaveGameData(string) must preserve null-gameData fallback creation");
                if (!dsSaveGame.Body.Instructions.Any(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference && ((FieldReference)i.Operand).Name == "playtime") ||
                    !dsSaveGame.Body.Instructions.Any(i => i.OpCode == OpCodes.Stfld && i.Operand is FieldReference && ((FieldReference)i.Operand).Name == "gameStartTime"))
                    throw new Exception("DataSaver.SaveGameData(string) must preserve playtime and gameStartTime updates");
                if (dsSaveGame.Body.Instructions.Any(i => i.Operand is MethodReference && (((MethodReference)i.Operand).Name == "WriteEncrypted" || ((MethodReference)i.Operand).Name == "SaveFlag")))
                    throw new Exception("DataSaver.SaveGameData(string) should not keep redundant WriteEncrypted/SaveFlag calls");
                if (dsSaveGame.Body.ExceptionHandlers.Count != 1 || dsSaveGame.Body.ExceptionHandlers[0].TryStart != dsSaveGame.Body.Instructions[0])
                    throw new Exception("DataSaver.SaveGameData(string) try/catch must still span from IL_0000");
                MethodDefinition dsSaveFlag = ds.Methods.Single(m => m.Name == "SaveFlag" && m.Parameters.Count == 1);
                if (!dsSaveFlag.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "SaveFlag"))
                    throw new Exception("DataSaver.SaveFlag(string) missing RubSaveHooks.SaveFlag call");
                MethodDefinition dsRead = ds.Methods.Single(m => m.Name == "IO_ReadFile" && m.Parameters.Count == 1);
                if (!dsRead.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FlushPath"))
                    throw new Exception("DataSaver.IO_ReadFile missing RubSaveCrypto.FlushPath call");
                MethodDefinition dsDirExists = ds.Methods.Single(m => m.Name == "IO_DirExists" && m.Parameters.Count == 1);
                if (!dsDirExists.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FlushUnder"))
                    throw new Exception("DataSaver.IO_DirExists missing RubSaveCrypto.FlushUnder call");
                MethodDefinition appQuit = check.GetType("ApplicationCore").Methods.Single(m => m.Name == "QuitGame" && !m.HasParameters);
                if (!appQuit.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FlushAll"))
                    throw new Exception("ApplicationCore.QuitGame missing RubSaveCrypto.FlushAll call");
            }
            if (RunPass("VitaScriptCuts(Assembly-CSharp, again)", check, VitaScriptCuts.Run) != 0)
                throw new Exception("VitaScriptCuts on Assembly-CSharp must be idempotent");
            {
                MethodDefinition buiAwake = check.GetType("BossUI").Methods.Single(m => m.Name == "Awake" && !m.HasParameters);
                var ins = buiAwake.Body.Instructions;
                int stAnimatorIdx = -1;
                int keepCalls = 0;
                for (int idx = 0; idx < ins.Count; idx++)
                {
                    var fr = ins[idx].Operand as FieldReference;
                    if (stAnimatorIdx < 0 && ins[idx].OpCode == OpCodes.Stfld && fr != null && fr.Name == "animator")
                        stAnimatorIdx = idx;
                    var mr = ins[idx].Operand as MethodReference;
                    if (ins[idx].OpCode == OpCodes.Call && mr != null &&
                        mr.DeclaringType.FullName == "RubCompat.VitaScriptCuts" &&
                        mr.Name == "KeepBossUiAnimatorState")
                        keepCalls++;
                }
                if (stAnimatorIdx < 0)
                    throw new Exception("BossUI.Awake missing stfld animator");
                var rets = ins.Where(i => i.OpCode == OpCodes.Ret).ToList();
                if (rets.Count == 0 || keepCalls != rets.Count)
                    throw new Exception("BossUI.Awake expected KeepBossUiAnimatorState before every Ret (rets=" + rets.Count + ", calls=" + keepCalls + ")");
                foreach (Instruction ret in rets)
                {
                    int rIdx = ins.IndexOf(ret);
                    if (rIdx < 3 || rIdx - 3 <= stAnimatorIdx)
                        throw new Exception("BossUI.Awake KeepBossUiAnimatorState must run after stfld animator");
                    var ldFld = ins[rIdx - 2].Operand as FieldReference;
                    var callMr = ins[rIdx - 1].Operand as MethodReference;
                    if (ins[rIdx - 3].OpCode != OpCodes.Ldarg_0 ||
                        ins[rIdx - 2].OpCode != OpCodes.Ldfld || ldFld == null || ldFld.Name != "animator" ||
                        ins[rIdx - 1].OpCode != OpCodes.Call || callMr == null ||
                        callMr.FullName != "System.Void RubCompat.VitaScriptCuts::KeepBossUiAnimatorState(UnityEngine.Animator)")
                        throw new Exception("BossUI.Awake Ret must be preceded by ldarg.0; ldfld animator; call KeepBossUiAnimatorState");
                    if (ins.Any(i => ReferenceEquals(i.Operand, ret)))
                        throw new Exception("BossUI.Awake still has a branch targeting Ret directly, bypassing KeepBossUiAnimatorState");
                }
            }
            if (RunPass("VitaRenderCuts(Assembly-CSharp, again)", check, VitaRenderCuts.Run) != 0)
                throw new Exception("VitaRenderCuts on Assembly-CSharp must be idempotent");
            if (RunPass("VitaLowCuts(Assembly-CSharp, again)", check, VitaLowCuts.Run) != 0)
                throw new Exception("VitaLowCuts on Assembly-CSharp must be idempotent");
            if (RunPass("VitaQuality(Assembly-CSharp, again)", check, VitaQuality.Run) != 0)
                throw new Exception("VitaQuality on Assembly-CSharp must be idempotent");
            if (RunPass("VitaHotScriptCuts(Assembly-CSharp, again)", check, VitaHotScriptCuts.Run) != 0)
                throw new Exception("VitaHotScriptCuts on Assembly-CSharp must be idempotent");
            if (RunPass("VitaBossScriptCuts(Assembly-CSharp, again)", check, VitaBossScriptCuts.Run) != 0)
                throw new Exception("VitaBossScriptCuts on Assembly-CSharp must be idempotent");
            if (RunPass("VitaArenaScriptCuts(Assembly-CSharp, again)", check, VitaArenaScriptCuts.Run) != 0)
                throw new Exception("VitaArenaScriptCuts on Assembly-CSharp must be idempotent");
            if (RunPass("VitaPerf(Assembly-CSharp, again)", check, VitaPerf.Run) != 0)
                throw new Exception("VitaPerf on Assembly-CSharp must be idempotent");
            MethodDefinition appUpd = check.GetType("ApplicationCore").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
            if (!appUpd.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "OnInputSampled"))
                throw new Exception("ApplicationCore.Update missing VitaPerf.OnInputSampled call");
            MethodDefinition gpUpd = check.GetType("GamePlayCore").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
            if (!gpUpd.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "OnPlayerSelectorFinished"))
                throw new Exception("GamePlayCore.Update missing VitaPerf.OnPlayerSelectorFinished call");
            MethodDefinition pInit = check.GetType("PlayerCore").Methods.Single(m => m.Name == "Init" && !m.HasParameters);
            if (!pInit.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "OnPlayerReset"))
                throw new Exception("PlayerCore.Init missing VitaPerf.OnPlayerReset call");
            MethodDefinition dashEnter = check.GetType("DashAction").Methods.Single(m => m.Name == "Enter" && !m.HasParameters);
            if (!dashEnter.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "OnDashEnter"))
                throw new Exception("DashAction.Enter missing VitaPerf.OnDashEnter call");
            TypeDefinition pdIter = check.GetType("PlayerCore").NestedTypes.Single(t => t.Name.Contains("<CheckHurtPerfectDodgeTime>"));
            MethodDefinition pdMoveNext = pdIter.Methods.Single(m => m.Name == "MoveNext");
            foreach (string helper in new[] { "BeginPerfectDodgeCheck", "PerfectDashInWindow", "AdvancePerfectDodgeCheck", "FinalPerfectDodgeCheck" })
            {
                if (!pdMoveNext.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == helper))
                    throw new Exception("CheckHurtPerfectDodgeTime.MoveNext missing VitaPerf." + helper + " call");
            }
            TypeDefinition reloadIter = check.GetType("LevelLoader").NestedTypes.Single(t => t.Name.Contains("<ReloadSameScene>"));
            MethodDefinition reloadMoveNext = reloadIter.Methods.Single(m => m.Name == "MoveNext");
            foreach (string helper in new[] { "SkipReloadSameSceneUnload", "EmptyEnumerator" })
            {
                if (!reloadMoveNext.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == helper))
                    throw new Exception("LevelLoader.<ReloadSameScene>.MoveNext missing VitaPerf." + helper + " call");
            }
            TypeDefinition switchIter = check.GetType("LevelLoader").NestedTypes.Single(t => t.Name.Contains("<SwitchToOtherScene>"));
            MethodDefinition switchMoveNext = switchIter.Methods.Single(m => m.Name == "MoveNext");
            if (switchMoveNext.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "SkipReloadSameSceneUnload"))
                throw new Exception("LevelLoader.<SwitchToOtherScene>.MoveNext must NOT skip UnloadUnusedAssets");
        }

        // 2. UniTask: RubiniteFixes (TrimUniTaskRecursion = 6 + TrimUniTaskWhenAll = 82) + VitaPerf (SkipIdleUniTaskRunners = 1)
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "UniTask.dll"), managed);
            int sites = RunPass("RubiniteFixes(UniTask)", mod, RubiniteFixes.Run);
            if (sites != 88) throw new Exception("Expected 88 sites on UniTask, got " + sites);
            var vitaLog = new List<string>();
            var vitaErr = new List<string>();
            VitaInput.Run(mod, vitaLog, vitaErr);
            if (vitaErr.Count == 0)
                throw new Exception("VitaInput must report an error on a module lacking InputManager and ApplicationCore");
            int vpSites = RunPass("VitaPerf(UniTask)", mod, VitaPerf.Run);
            if (vpSites != 1) throw new Exception("Expected 1 VitaPerf site on UniTask, got " + vpSites);
            int vpAgain = RunPass("VitaPerf(UniTask, again)", mod, VitaPerf.Run);
            if (vpAgain != 0) throw new Exception("VitaPerf(UniTask) not idempotent: " + vpAgain);
            mod.Write(Path.Combine(outDir, "UniTask.dll"));
        }

        // 3. PugTool: RubiniteFixes (ElideMainThreadLocks) + VitaLowCuts (universal Object.Instantiate redirect = 1)
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "PugTool.dll"), managed);
            int sites = RunPass("RubiniteFixes(PugTool)", mod, RubiniteFixes.Run);
            if (sites < 6) throw new Exception("Expected >= 6 lock elisions on PugTool, got " + sites);
            int vlPtSites = RunPass("VitaLowCuts(PugTool)", mod, VitaLowCuts.Run);
            if (vlPtSites != 1) throw new Exception("Expected 1 VitaLowCuts site on PugTool, got " + vlPtSites);
            string ptOut = Path.Combine(outDir, "PugTool.dll");
            mod.Write(ptOut);
            ModuleDefinition ptCheck = ReadMod(ptOut, managed);
            if (RunPass("VitaLowCuts(PugTool, again)", ptCheck, VitaLowCuts.Run) != 0)
                throw new Exception("VitaLowCuts on PugTool must be idempotent");
            int rawPtInst = ptCheck.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                .SelectMany(m => m.Body.Instructions)
                .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                            ((MethodReference)i.Operand).Name == "Instantiate" &&
                            ((MethodReference)i.Operand).DeclaringType != null &&
                            ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.Object");
            if (rawPtInst != 0) throw new Exception("Expected 0 raw Object.Instantiate calls left in PugTool, got " + rawPtInst);
        }

        // 3b. Unity.TextMeshPro: VitaFontAtlases lookup guards (6 sites, idempotent, zero-overhead s_HasHidden guard)
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "Unity.TextMeshPro.dll"), managed);
            int sites = RunPass("VitaFontAtlases(Unity.TextMeshPro)", mod, VitaFontAtlases.Run);
            if (sites != 6) throw new Exception("Expected 6 VitaFontAtlases sites on Unity.TextMeshPro, got " + sites);
            string outPath = Path.Combine(outDir, "Unity.TextMeshPro.dll");
            mod.Write(outPath);

            ModuleDefinition check = ReadMod(outPath, managed);
            if (RunPass("VitaFontAtlases(Unity.TextMeshPro, again)", check, VitaFontAtlases.Run) != 0)
                throw new Exception("VitaFontAtlases(Unity.TextMeshPro) not idempotent");
            MethodDefinition getChar = check.GetType("TMPro.TMP_FontAssetUtilities").Methods
                .Single(m => m.Name == "GetCharacterFromFontAsset" && m.Parameters.Count == 6);
            var ins = getChar.Body.Instructions;
            var fr = ins[0].Operand as FieldReference;
            if (ins[0].OpCode != OpCodes.Ldsfld || fr == null || fr.Name != "s_HasHidden" || ins[1].OpCode != OpCodes.Brfalse)
                throw new Exception("GetCharacterFromFontAsset must start with ldsfld s_HasHidden + brfalse fast-path guard");
            MethodDefinition searchList = check.GetType("TMPro.TMP_FontUtilities").Methods
                .Single(m => m.Name == "SearchForCharacter" && m.Parameters.Count == 3 &&
                             m.Parameters[0].ParameterType.FullName.StartsWith("System.Collections.Generic.List`1", StringComparison.Ordinal));
            bool clearsSearched = searchList.Body.Instructions.Any(i => i.OpCode == OpCodes.Ldsfld && i.Operand is FieldReference &&
                                                                        ((FieldReference)i.Operand).Name == "k_searchedFontAssets") &&
                                  searchList.Body.Instructions.Any(i => i.OpCode == OpCodes.Callvirt && i.Operand is MethodReference &&
                                                                        ((MethodReference)i.Operand).Name == "Clear");
            if (!clearsSearched)
                throw new Exception("SearchForCharacter(List,3) retry must clear k_searchedFontAssets before branching back");
        }

        // 4. Cinemachine: RubiniteFixes (StripCinemachineOptional: remove Unity.Postprocessing.Runtime + Unity.2D.PixelPerfect)
        //    + VitaSwitchCuts (CinemachineCullingMask on 5 Camera.get_cullingMask sites) + VitaArenaScriptCuts
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "Cinemachine.dll"), managed);
            int sites = RunPass("RubiniteFixes(Cinemachine)", mod, RubiniteFixes.Run);
            if (sites < 2) throw new Exception("Expected >= 2 optional-package strip sites on Cinemachine, got " + sites);
            int vsCmSites = RunPass("VitaSwitchCuts(Cinemachine)", mod, VitaSwitchCuts.Run);
            if (vsCmSites != 5) throw new Exception("Expected 5 VitaSwitchCuts sites on Cinemachine, got " + vsCmSites);
            int vaCmSites = RunPass("VitaArenaScriptCuts(Cinemachine)", mod, VitaArenaScriptCuts.Run);
            if (vaCmSites < 14) throw new Exception("Expected >= 14 VitaArenaScriptCuts sites on Cinemachine, got " + vaCmSites);
            string outPath = Path.Combine(outDir, "Cinemachine.dll");
            mod.Write(outPath);

            ModuleDefinition check = ReadMod(outPath, managed);
            if (RunPass("VitaSwitchCuts(Cinemachine, again)", check, VitaSwitchCuts.Run) != 0)
                throw new Exception("VitaSwitchCuts on Cinemachine must be idempotent");
            if (RunPass("VitaArenaScriptCuts(Cinemachine, again)", check, VitaArenaScriptCuts.Run) != 0)
                throw new Exception("VitaArenaScriptCuts on Cinemachine must be idempotent");
            int cmMaskCalls = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                .SelectMany(m => m.Body.Instructions)
                .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                            ((MethodReference)i.Operand).Name == "CinemachineCullingMask" &&
                            ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.VitaSwitchCuts");
            if (cmMaskCalls != 5)
                throw new Exception("Expected 5 VitaSwitchCuts.CinemachineCullingMask calls in Cinemachine, got " + cmMaskCalls);
            int rawCmMaskCalls = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                .SelectMany(m => m.Body.Instructions)
                .Count(i => (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) && i.Operand is MethodReference &&
                            ((MethodReference)i.Operand).Name == "get_cullingMask" &&
                            ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.Camera");
            if (rawCmMaskCalls != 0)
                throw new Exception("Expected 0 raw Camera.get_cullingMask calls left in Cinemachine, got " + rawCmMaskCalls);
            foreach (string asm in new[] { "Unity.Postprocessing.Runtime", "Unity.2D.PixelPerfect" })
            {
                if (check.AssemblyReferences.Any(a => string.Equals(a.Name, asm, StringComparison.OrdinalIgnoreCase)))
                    throw new Exception("Written Cinemachine still has AssemblyReference " + asm);
            }

            // CinemachineTimelineShots: ManualUpdate starts with TimelineCameras.BrainUpdate(this), once, and running
            // the pass again adds nothing.
            Func<ModuleDefinition, int> brainCalls = m => m.GetType("Cinemachine.CinemachineBrain").Methods
                .Single(x => x.Name == "ManualUpdate" && !x.HasParameters).Body.Instructions
                .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                            ((MethodReference)i.Operand).Name == "BrainUpdate" &&
                            ((MethodReference)i.Operand).DeclaringType.Name == "TimelineCameras");
            if (brainCalls(check) != 1) throw new Exception("Expected one TimelineCameras.BrainUpdate call, got " + brainCalls(check));
            int again = RunPass("RubiniteFixes(Cinemachine, again)", check, RubiniteFixes.Run);
            if (brainCalls(check) != 1) throw new Exception("A second pass added another BrainUpdate call");
        }

        // 5. FMODUnity: FmodRedirect (124 active + 459 stubbed = 583, 0 remaining fmodstudio P/Invokes)
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "FMODUnity.dll"), managed);
            int sites = RunPass("FmodRedirect(FMODUnity)", mod, FmodRedirect.Run);
            if (sites != 583) throw new Exception("Expected 583 sites on FMODUnity, got " + sites);
            int vhFmSites = RunPass("VitaHotScriptCuts(FMODUnity)", mod, VitaHotScriptCuts.Run);
            if (vhFmSites < 4) throw new Exception("Expected >= 4 VitaHotScriptCuts sites on FMODUnity, got " + vhFmSites);
            string outPath = Path.Combine(outDir, "FMODUnity.dll");
            mod.Write(outPath);

            ModuleDefinition check = ReadMod(outPath, managed);
            if (RunPass("VitaHotScriptCuts(FMODUnity, again)", check, VitaHotScriptCuts.Run) != 0)
                throw new Exception("VitaHotScriptCuts on FMODUnity must be idempotent");
            var pinvokes = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasPInvokeInfo).ToList();
            if (pinvokes.Count > 0)
                throw new Exception("Written FMODUnity still has P/Invokes: " + pinvokes.Count);
        }

        // 5a. Febucci.TextAnimator.Runtime: TextAnimatorEffects registers the 20 tagged effects (8 appearances, 12
        //     behaviors) in PopulateEffectsFromAssembly, which no longer scans assemblies or reads attributes.
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "Febucci.TextAnimator.Runtime.dll"), managed);
            int sites = RunPass("TextAnimatorEffects", mod, TextAnimatorEffects.Run);
            if (sites != 20) throw new Exception("Expected 20 TextAnimator effects, got " + sites);
            string outPath = Path.Combine(outDir, "Febucci.TextAnimator.Runtime.dll");
            mod.Write(outPath);
            ModuleDefinition check = ReadMod(outPath, managed);
            MethodDefinition populate = check.GetType("Febucci.UI.Core.TAnimBuilder").Methods
                .Single(m => m.Name.Contains("PopulateEffectsFromAssembly"));
            Func<string, bool> calls = n => populate.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == n);
            if (calls("GetAssemblyClasses") || populate.Body.Instructions.Any(i => i.Operand is MethodReference &&
                    ((MethodReference)i.Operand).Name.Contains("GetAssemblyClasses")) || calls("GetCustomAttribute"))
                throw new Exception("PopulateEffectsFromAssembly still scans assemblies or reads attributes");
            if (!populate.Body.Instructions.Any(i => i.OpCode == OpCodes.Ldstr && (string)i.Operand == "shake"))
                throw new Exception("PopulateEffectsFromAssembly doesn't register <shake>");
        }

        // 5b. InControl: Platform (strip 16 InControlNative + XInputInterface P/Invokes + CheckPlatformSupport)
        //     + RubiniteFixes (ElideMainThreadLocks on InControl.SingletonMonoBehavior`1)
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "InControl.dll"), managed);
            int sites = RunPass("Platform(InControl)", mod, Platform.Run);
            if (sites < 16) throw new Exception("Expected >= 16 InControl stub sites, got " + sites);
            int fixSites = RunPass("RubiniteFixes(InControl)", mod, RubiniteFixes.Run);
            if (fixSites < 4) throw new Exception("Expected >= 4 lock elisions on InControl, got " + fixSites);
            int vitaSites = RunPass("VitaInput(InControl)", mod, VitaInput.Run);
            if (vitaSites != 4) throw new Exception("Expected 4 VitaInput sites on InControl, got " + vitaSites);
            int scInSites = RunPass("VitaScriptCuts(InControl)", mod, VitaScriptCuts.Run);
            if (scInSites != 1) throw new Exception("Expected 1 VitaScriptCuts site on InControl, got " + scInSites);
            int vhInSites = RunPass("VitaHotScriptCuts(InControl)", mod, VitaHotScriptCuts.Run);
            if (vhInSites != 1) throw new Exception("Expected 1 VitaHotScriptCuts site on InControl, got " + vhInSites);
            string outPath = Path.Combine(outDir, "InControl.dll");
            mod.Write(outPath);

            ModuleDefinition check = ReadMod(outPath, managed);
            var pinvokes = check.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasPInvokeInfo).ToList();
            if (pinvokes.Count > 0)
                throw new Exception("Written InControl still has P/Invokes: " + pinvokes.Count);
            TypeDefinition vitaDev = check.GetType("InControl.RubVitaInputDevice");
            if (vitaDev == null || vitaDev.Methods.Count(m => m.Name == "Setup" || m.Name == "Update") != 2)
                throw new Exception("Written InControl missing RubVitaInputDevice.Setup/Update");
            if (RunPass("VitaInput(InControl, again)", check, VitaInput.Run) != 0)
                throw new Exception("VitaInput on InControl must be idempotent");
            if (RunPass("VitaScriptCuts(InControl, again)", check, VitaScriptCuts.Run) != 0)
                throw new Exception("VitaScriptCuts on InControl must be idempotent");
            if (RunPass("VitaHotScriptCuts(InControl, again)", check, VitaHotScriptCuts.Run) != 0)
                throw new Exception("VitaHotScriptCuts on InControl must be idempotent");
        }

        // 5c. Assembly-CSharp-firstpass: Platform. I2.Loc's HTTP translation jobs are born Failed and
        // report Failed, and TranslationJob_Main reports Failed once its sub-jobs are gone, so neither
        // ForceTranslate's busy-wait nor WaitForTranslations spins on Running forever.
        {
            ModuleDefinition mod = ReadMod(Path.Combine(managed, "Assembly-CSharp-firstpass.dll"), managed);
            RunPass("Platform(firstpass)", mod, Platform.Run);
            int vSites = RunPass("VideoRedirect(firstpass)", mod, VideoRedirect.Run);
            if (vSites != 3) throw new Exception("Expected 3 VideoRedirect sites on firstpass, got " + vSites);
            int scFpSites = RunPass("VitaScriptCuts(firstpass)", mod, VitaScriptCuts.Run);
            if (scFpSites < 2) throw new Exception("Expected >= 2 VitaScriptCuts sites on firstpass, got " + scFpSites);
            int vrFpSites = RunPass("VitaRenderCuts(firstpass)", mod, VitaRenderCuts.Run);
            if (vrFpSites != 4) throw new Exception("Expected 4 VitaRenderCuts sites on firstpass, got " + vrFpSites);
            int vlFpSites = RunPass("VitaLowCuts(firstpass)", mod, VitaLowCuts.Run);
            if (vlFpSites != 5) throw new Exception("Expected 5 VitaLowCuts sites on firstpass, got " + vlFpSites);
            int vscFpSites = RunPass("VitaStaticCosmetics(firstpass)", mod, VitaStaticCosmetics.Run);
            if (vscFpSites != 1) throw new Exception("Expected 1 VitaStaticCosmetics site on firstpass, got " + vscFpSites);
            int vaFpSites = RunPass("VitaArenaScriptCuts(firstpass)", mod, VitaArenaScriptCuts.Run);
            if (vaFpSites != 41) throw new Exception("Expected 41 VitaArenaScriptCuts sites on firstpass, got " + vaFpSites);
            int vcbFpSites = RunPass("VitaChainBones(firstpass)", mod, VitaChainBones.Run);
            if (vcbFpSites != 1) throw new Exception("Expected 1 VitaChainBones site on firstpass, got " + vcbFpSites);
            string fpOut = Path.Combine(outDir, "Assembly-CSharp-firstpass.dll");
            mod.Write(fpOut);
            ModuleDefinition fpCheck = ReadMod(fpOut, managed);
            if (RunPass("VitaScriptCuts(firstpass, again)", fpCheck, VitaScriptCuts.Run) != 0)
                throw new Exception("VitaScriptCuts on firstpass must be idempotent");
            if (RunPass("VitaRenderCuts(firstpass, again)", fpCheck, VitaRenderCuts.Run) != 0)
                throw new Exception("VitaRenderCuts on firstpass must be idempotent");
            if (RunPass("VitaLowCuts(firstpass, again)", fpCheck, VitaLowCuts.Run) != 0)
                throw new Exception("VitaLowCuts on firstpass must be idempotent");
            int rawFpInst = fpCheck.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                .SelectMany(m => m.Body.Instructions)
                .Count(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                            ((MethodReference)i.Operand).Name == "Instantiate" &&
                            ((MethodReference)i.Operand).DeclaringType != null &&
                            ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.Object");
            if (rawFpInst != 0) throw new Exception("Expected 0 raw Object.Instantiate calls left in firstpass, got " + rawFpInst);
            if (RunPass("VitaStaticCosmetics(firstpass, again)", fpCheck, VitaStaticCosmetics.Run) != 0)
                throw new Exception("VitaStaticCosmetics on firstpass must be idempotent");
            if (RunPass("VitaArenaScriptCuts(firstpass, again)", fpCheck, VitaArenaScriptCuts.Run) != 0)
                throw new Exception("VitaArenaScriptCuts on firstpass must be idempotent");
            {
                MethodDefinition bpUpd = fpCheck.GetType("BezierPoint").Methods.Single(m => m.Name == "Update" && !m.HasParameters);
                var bpIns = bpUpd.Body.Instructions;
                var bpFr = bpIns[0].Operand as FieldReference;
                if (bpIns[0].OpCode != OpCodes.Ldsfld || bpFr == null || bpFr.Name != "s_AroundPoint" || bpIns[1].OpCode != OpCodes.Brfalse ||
                    !bpIns.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "HandleBezierPointUpdate"))
                    throw new Exception("BezierPoint.Update must start with ldsfld s_AroundPoint + brfalse and call HandleBezierPointUpdate");
                MethodDefinition bcEns = fpCheck.GetType("BezierCurve").Methods.Single(m => m.Name == "EnsureLengthsCalculated" && !m.HasParameters);
                var bcIns = bcEns.Body.Instructions;
                var bcFr = bcIns[0].Operand as FieldReference;
                if (bcIns[0].OpCode != OpCodes.Ldsfld || bcFr == null || bcFr.Name != "s_AroundPoint" || bcIns[1].OpCode != OpCodes.Brfalse ||
                    !bcIns.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "SyncCurvePointsIfClean"))
                    throw new Exception("BezierCurve.EnsureLengthsCalculated must start with ldsfld s_AroundPoint + brfalse and call SyncCurvePointsIfClean");
            }
            if (RunPass("VitaChainBones(firstpass, again)", fpCheck, VitaChainBones.Run) != 0)
                throw new Exception("VitaChainBones on firstpass must be idempotent");
            {
                MethodDefinition bmLate = fpCheck.GetType("BlendModes.BlendModeEffect").Methods.Single(m => m.Name == "LateUpdate" && !m.HasParameters);
                var ins = bmLate.Body.Instructions;
                int fldIdx = -1, callIdx = -1;
                for (int idx = 0; idx < ins.Count; idx++)
                {
                    var fr = ins[idx].Operand as FieldReference;
                    if (fldIdx < 0 && ins[idx].OpCode == OpCodes.Ldsfld && fr != null && fr.Name == "s_BlendModeOn")
                        fldIdx = idx;
                    var mr = ins[idx].Operand as MethodReference;
                    if (callIdx < 0 && ins[idx].OpCode == OpCodes.Call && mr != null && mr.Name == "AfterBlendModeLateUpdate")
                        callIdx = idx;
                }
                if (fldIdx < 0 || callIdx < 0 || fldIdx >= callIdx || ins[fldIdx + 1].OpCode != OpCodes.Brfalse)
                    throw new Exception("BlendModeEffect.LateUpdate must guard AfterBlendModeLateUpdate with ldsfld s_BlendModeOn + brfalse before args");
            }
            if (VideoCalls(mod, "get_clip", "set_clip", "Play") != 0) throw new Exception("VideoRedirect left firstpass VideoPlayer calls");
            FieldDefinition state = mod.GetType("I2.Loc.TranslationJob").Fields.First(f => f.Name == "mJobState");
            int failed = Convert.ToInt32(state.FieldType.Resolve().Fields.First(f => f.Name == "Failed").Constant);
            Func<Instruction, bool> isFailed = i => i.OpCode == OpCodes.Ldc_I4 && (int)i.Operand == failed;
            foreach (string job in new[] { "POST", "GET", "WEB", "WWW" })
            {
                TypeDefinition t = mod.GetType("I2.Loc.TranslationJob_" + job);
                foreach (MethodDefinition ctor in t.Methods.Where(m => m.IsConstructor && !m.IsStatic))
                    if (!ctor.Body.Instructions.Any(i => i.OpCode == OpCodes.Stfld && ((FieldReference)i.Operand).Name == "mJobState" && isFailed(i.Previous)))
                        throw new Exception(t.Name + " ctor must set mJobState = Failed");
                MethodDefinition gs = t.Methods.FirstOrDefault(m => m.Name == "GetState");
                if (gs != null && !(gs.Body.Instructions.Count == 2 && isFailed(gs.Body.Instructions[0])))
                    throw new Exception(t.Name + ".GetState must return Failed");
            }
            MethodDefinition mainGs = mod.GetType("I2.Loc.TranslationJob_Main").Methods.First(m => m.Name == "GetState");
            if (!mainGs.Body.Instructions.Any(i => isFailed(i) && i.Next != null && i.Next.OpCode == OpCodes.Ret))
                throw new Exception("TranslationJob_Main.GetState must report Failed once its sub-jobs are gone");
            if (!mainGs.Body.Instructions.Any(i => i.OpCode == OpCodes.Newobj))
                throw new Exception("TranslationJob_Main.GetState must keep its real POST -> GET fallback");
        }

        // 6. Verify every RubCompat / RubFmod call emitted into Assembly-CSharp, PugTool, InControl, and FMODUnity
        // binds cleanly against the compiled RubCompat.dll (exact method name + return type + parameter types).
        if (args.Length >= 3 && File.Exists(args[2]))
        {
            string compatDir = Path.GetDirectoryName(args[2]);
            var bindResolver = new DefaultAssemblyResolver();
            bindResolver.AddSearchDirectory(outDir);
            bindResolver.AddSearchDirectory(compatDir);
            bindResolver.AddSearchDirectory(managed);
            var rp = new ReaderParameters { AssemblyResolver = bindResolver, ReadingMode = ReadingMode.Immediate, InMemory = true };

            int checkedCalls = 0;
            int checkedFields = 0;
            foreach (string dllName in new[] { "Assembly-CSharp.dll", "Assembly-CSharp-firstpass.dll", "PugTool.dll", "InControl.dll", "Cinemachine.dll", "FMODUnity.dll", "UniTask.dll" })
            {
                ModuleDefinition m = ModuleDefinition.ReadModule(Path.Combine(outDir, dllName), rp);
                foreach (TypeDefinition t in m.GetTypes())
                    foreach (MethodDefinition meth in t.Methods.Where(x => x.HasBody))
                        foreach (Mono.Cecil.Cil.Instruction ins in meth.Body.Instructions)
                        {
                            var mr = ins.Operand as MethodReference;
                            if (mr != null && mr.DeclaringType != null)
                            {
                                var scope = mr.DeclaringType.Scope as AssemblyNameReference;
                                if (scope != null && string.Equals(scope.Name, "RubCompat", StringComparison.OrdinalIgnoreCase))
                                {
                                    MethodDefinition resolved = mr.Resolve();
                                    if (resolved == null)
                                        throw new Exception("Unresolved RubCompat call in " + dllName + " " + meth.FullName + " -> " + mr.FullName);
                                    checkedCalls++;
                                }
                                continue;
                            }
                            var fr = ins.Operand as FieldReference;
                            if (fr != null && fr.DeclaringType != null)
                            {
                                var scope = fr.DeclaringType.Scope as AssemblyNameReference;
                                if (scope != null && string.Equals(scope.Name, "RubCompat", StringComparison.OrdinalIgnoreCase))
                                {
                                    FieldDefinition resolved = fr.Resolve();
                                    if (resolved == null)
                                        throw new Exception("Unresolved RubCompat field in " + dllName + " " + meth.FullName + " -> " + fr.FullName);
                                    checkedFields++;
                                }
                            }
                        }
            }
            Console.WriteLine("BIND_CHECK_OK: " + checkedCalls + " calls, " + checkedFields + " fields resolved against RubCompat.dll");
            if (checkedCalls < 140)
                throw new Exception("Expected >= 140 RubCompat/RubFmod call sites resolved, got " + checkedCalls);
            if (checkedFields < 21)
                throw new Exception("Expected >= 21 RubCompat field refs resolved, got " + checkedFields);
        }

        Console.WriteLine("PASSES_ALL_OK");
        return 0;
    }
}
"""


class CecilPassesTest(unittest.TestCase):
    def test_compile_and_run_on_rubinite_assemblies(self):
        csc = find_csc()
        cecil = find_cecil(locate)
        if csc is None or cecil is None:
            self.skipTest("csc.exe or Mono.Cecil.dll not available")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            driver = tmp_path / "PassTestDriver.cs"
            exe = tmp_path / "PassTestDriver.exe"
            driver.write_text(DRIVER_CS, encoding="utf-8")
            shutil.copy2(cecil, tmp_path / "Mono.Cecil.dll")

            compile_cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/r:{cecil}",
                f"/out:{exe}",
            ] + [str(f) for f in sorted(PASSES.glob("*.cs"))] + [str(driver)]
            res = subprocess.run(compile_cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            managed_src = locate.default_game() / "Rubinite_Data" / "Managed"
            if not (managed_src / "Assembly-CSharp.dll").is_file():
                return  # compiled cleanly; Steam install absent so skip runtime pass check

            # Stage ONLY the Managed DLLs pinned in recovered/game-pack.json so missing pre-strip refs fail here
            # just as they would in Radical's recover -> repair stage.
            import json
            manifest = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
            managed_prefix = manifest["game"]["managed_dir"].rstrip("/") + "/"
            managed = tmp_path / "staged_managed"
            managed.mkdir()
            for rel in manifest["game"]["builds"][0]["files"]:
                if rel.startswith(managed_prefix):
                    name = rel[len(managed_prefix):]
                    shutil.copy2(managed_src / name, managed / name)

            # The port's Post Processing v2 replacement, which RubCompat and the kept PPv2 scripts bind to.
            pp_dir = tmp_path / "pp"
            pp_dir.mkdir()
            pp_dll = pp_dir / "Unity.Postprocessing.Runtime.dll"
            pp_cmd = [str(csc), "/nologo", "/nostdlib+", "/noconfig", "/target:library", "/langversion:5", "/optimize+",
                      "/warnaserror+", f"/r:{managed / 'mscorlib.dll'}", f"/r:{managed / 'netstandard.dll'}",
                      f"/r:{managed / 'System.dll'}", f"/r:{managed / 'UnityEngine.CoreModule.dll'}",
                      f"/r:{managed / 'UnityEngine.PhysicsModule.dll'}",
                      f"/out:{pp_dll}"]
            pp_cmd += [str(f) for f in sorted((REPO / "recovered" / "postprocessing").glob("*.cs"))]
            pres = subprocess.run(pp_cmd, capture_output=True, text=True)
            self.assertEqual(pres.returncode, 0, f"Unity.Postprocessing.Runtime csc failed:\n{pres.stdout}\n{pres.stderr}")

            compat_dir = REPO / "recovered" / "compat"
            compat_dll = tmp_path / "RubCompat.dll"
            compat_cmd = [
                str(csc),
                "/nologo",
                "/nostdlib+",
                "/noconfig",
                "/target:library",
                "/langversion:5",
                "/unsafe+",
                "/optimize+",
                "/warnaserror+",
                f"/out:{compat_dll}",
            ]
            # Same references as the game pack's RubCompat assembly; the post-processing runtime is the one built above.
            pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
            rub_compat = next(a for a in pack["assemblies"] if a.get("name") == "RubCompat")
            for ref in rub_compat["replacement"]["references"]:
                compat_cmd.append(f"/r:{pp_dll}" if ref == "Unity.Postprocessing.Runtime.dll" else f"/r:{managed / ref}")
            # Same sources as the game pack's RubCompat assembly ("compat/*.cs"), so a new compat file can't be left out.
            compat_cmd += [str(f) for f in sorted(compat_dir.glob("*.cs"))]
            cres = subprocess.run(compat_cmd, capture_output=True, text=True)
            self.assertEqual(cres.returncode, 0, f"RubCompat.dll csc failed:\n{cres.stdout}\n{cres.stderr}")

            out_dir = tmp_path / "out"
            out_dir.mkdir()
            run = subprocess.run([str(exe), str(managed), str(out_dir), str(compat_dll)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"PassTestDriver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("BIND_CHECK_OK", run.stdout)
            self.assertIn("PASSES_ALL_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
