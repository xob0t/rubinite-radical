// Vita game-level performance IL passes for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf.cs (RouteFixedStep, ScaleStepCounters, SkipIdleUniTaskRunners)
//   - tools/downgrade/rewriter/Menus.cs / FrameRate pacing (HoldFrameRate)
//
// Dispatches automatically based on the types present in `module`:
//   - Assembly-CSharp.dll: InstallVitaPerf + RouteFixedStep + ScaleStepCounters + HoldFrameRate
//   - UniTask.dll:         SkipIdleUniTaskRunners
//
// Every pass only routes to RubCompat.VitaPerf (recovered/compat/VitaPerf.cs), which defaults to
// on only on PS Vita (Radical.Runtime.Target() == "vita") and off on PC, with env overrides for A/B testing.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaPerf
{
    public const string CompatAssembly = "RubCompat";

    // Fixed-step counted fields (1 tick = 0.016 s in the game's 62.5 Hz FixedUpdate).
    static readonly string[][] StepCounterFields =
    {
        new[] { "DashAction", "FixedUpdate", "perfectDashFrameCount" },
        new[] { "AimingAction", "FixedUpdate", "aimingExitFrameCount" },
        new[] { "AimingAction", "FixedUpdate", "aimingEnterFrameCount" },
        new[] { "BeastThrowRock", "FixedUpdate", "hitPlayerFrame" },
        new[] { "GrabProjectile", "FixedUpdate", "checkingFrame" },
        new[] { "HighSpeedTrigger", "FixedUpdate", "frameCounter" },
        new[] { "PerfectDodgeAction", "FixedProcess", "frameCounter" },
        new[] { "MoveStepSoundTrigger", "FixedUpdate", "counter" },
    };

    // WaitForFixedUpdate coroutine counters (same 0.016 s step assumption).
    static readonly string[][] StepCounterIterators =
    {
        new[] { "PlayerCore", "CheckHurtPerfectDodgeTime" },
        new[] { "GrabAttackCollider", "checkGrab" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        sites += InstallVitaPerf(module, log, errors);
        sites += RouteFixedStep(module, log, errors);
        sites += ScaleStepCounters(module, log, errors);
        sites += FixPerfectDodgeWindow(module, log, errors);
        sites += HoldFrameRate(module, log, errors);
        sites += SkipIdleUniTaskRunners(module, log, errors);
        return sites;
    }

    // Prepends RubCompat.VitaPerf.Install() to ApplicationCore.Awake (idempotent).
    static int InstallVitaPerf(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) return 0;
        MethodDefinition awake = core.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("VitaPerf.Install: ApplicationCore.Awake not found");
            return 0;
        }
        foreach (Instruction i in awake.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == "Install" && mr.DeclaringType.Name == "VitaPerf")
            {
                log.Add("VITAPERF Install: ApplicationCore.Awake already calls VitaPerf.Install");
                return 0;
            }
        }
        var install = new MethodReference("Install", module.TypeSystem.Void, FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        ExpandShortBranches(awake.Body);
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("VITAPERF Install: prepended VitaPerf.Install() to ApplicationCore.Awake");
        return 1;
    }

    // TimeScaleManager.Update writes Time.fixedDeltaTime = 0.016f (or 0.016f * Time.timeScale) every frame.
    // Replaces the two 0.016f literals with RubCompat.VitaPerf.FixedStep().
    static int RouteFixedStep(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition manager = module.GetType("TimeScaleManager");
        if (manager == null) return 0;
        MethodDefinition update = manager.Methods.SingleOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (update == null)
        {
            errors.Add("VitaPerf.RouteFixedStep: TimeScaleManager.Update not found");
            return 0;
        }
        var helper = new MethodReference("FixedStep", module.TypeSystem.Single, FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        int n = 0;
        foreach (Instruction i in update.Body.Instructions)
        {
            if (i.OpCode == OpCodes.Ldc_R4 && Math.Abs((float)i.Operand - 0.016f) < 1e-6f)
            {
                i.OpCode = OpCodes.Call;
                i.Operand = helper;
                n++;
            }
        }
        if (n == 0)
        {
            bool already = update.Body.Instructions.Any(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "FixedStep");
            if (already)
            {
                log.Add("VITAPERF RouteFixedStep: TimeScaleManager.Update already routed");
                return 0;
            }
            errors.Add("VitaPerf.RouteFixedStep: expected 2 ldc.r4 0.016 sites in TimeScaleManager.Update, found 0");
            return 0;
        }
        if (n != 2)
            errors.Add("VitaPerf.RouteFixedStep: expected 2 ldc.r4 0.016 sites in TimeScaleManager.Update, found " + n);
        log.Add("VITAPERF RouteFixedStep: TimeScaleManager.Update (" + n + " sites)");
        return n;
    }

    // Scales the game's 10 fixed-step counters (8 fields + 2 WaitForFixedUpdate coroutine loops) by
    // RubCompat.VitaPerf.StepTicks() so perfect-dodge, dash, aiming, grab, and footstep windows keep
    // the same real-time cadence when fixedDeltaTime is widened above 0.016 s.
    static int ScaleStepCounters(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("DashAction") == null) return 0;
        var ticks = new MethodReference("StepTicks", module.TypeSystem.Int32, FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        int n = 0;

        foreach (string[] row in StepCounterFields)
        {
            TypeDefinition type = module.GetType(row[0]);
            if (type == null)
            {
                errors.Add("VitaPerf.ScaleStepCounters: type " + row[0] + " not found");
                continue;
            }
            MethodDefinition method = type.Methods.SingleOrDefault(m => m.Name == row[1] && m.HasBody);
            if (method == null)
            {
                errors.Add("VitaPerf.ScaleStepCounters: " + row[0] + "." + row[1] + " not found");
                continue;
            }
            int hit = ReplaceFieldIncrement(method, row[2], ticks);
            if (hit == 0 && AlreadyUsesStepTicks(method, row[2]))
            {
                log.Add("VITAPERF ScaleStepCounters: " + row[0] + "." + row[1] + " (" + row[2] + ") already scaled");
                continue;
            }
            if (hit != 1)
                errors.Add("VitaPerf.ScaleStepCounters: expected 1 increment of " + row[2] + " in " + row[0] + "." + row[1] + ", found " + hit);
            if (row[0] == "MoveStepSoundTrigger")
                WidenMoveStepStartCheck(method);
            n += hit;
        }

        foreach (string[] row in StepCounterIterators)
        {
            TypeDefinition host = module.GetType(row[0]);
            if (host == null)
            {
                errors.Add("VitaPerf.ScaleStepCounters: host type " + row[0] + " not found");
                continue;
            }
            TypeDefinition iter = host.NestedTypes.SingleOrDefault(t => t.Name.IndexOf("<" + row[1] + ">", StringComparison.Ordinal) >= 0);
            MethodDefinition moveNext = iter == null ? null : iter.Methods.SingleOrDefault(m => m.Name == "MoveNext" && m.HasBody);
            if (moveNext == null)
            {
                errors.Add("VitaPerf.ScaleStepCounters: iterator " + row[0] + "." + row[1] + " MoveNext not found");
                continue;
            }
            int hit = ReplaceIteratorIncrement(moveNext, ticks);
            if (hit == 0 && AlreadyUsesStepTicks(moveNext, null))
            {
                log.Add("VITAPERF ScaleStepCounters: " + row[0] + "." + row[1] + " already scaled");
                continue;
            }
            if (hit != 1)
                errors.Add("VitaPerf.ScaleStepCounters: expected 1 counter increment in " + row[0] + "." + row[1] + ", found " + hit);
            n += hit;
        }

        log.Add("VITAPERF ScaleStepCounters: " + n + " sites");
        return n;
    }

    // Replaces fixed-step tick counting in DashAction.Enter / PlayerCore.CheckHurtPerfectDodgeTime with
    // RubCompat.VitaPerf real-time helpers when VitaPerf's widened fixed step or Vita frame rate is active
    // (PC default fixed_step=game stays byte-for-byte behavior-identical to the unpatched game).
    static int FixPerfectDodgeWindow(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition dash = module.GetType("DashAction");
        TypeDefinition player = module.GetType("PlayerCore");
        if (dash == null || player == null) return 0;

        TypeReference compat = FindOrMakeCompatType(module, "VitaPerf");
        int sites = 0;

        // 1. DashAction.Enter: append VitaPerf.OnDashEnter() right after `player.perfectDashFrameCount = 0`.
        MethodDefinition enter = dash.Methods.SingleOrDefault(m => m.Name == "Enter" && !m.HasParameters && m.HasBody);
        if (enter == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: DashAction.Enter not found");
        }
        else if (HasCompatCall(enter, "OnDashEnter"))
        {
            log.Add("VITAPERF FixPerfectDodgeWindow: DashAction.Enter already patched");
        }
        else
        {
            var onDashEnter = new MethodReference("OnDashEnter", module.TypeSystem.Void, compat) { HasThis = false };
            Instruction[] stores = enter.Body.Instructions.Where(i =>
                i.OpCode == OpCodes.Stfld && i.Operand is FieldReference &&
                ((FieldReference)i.Operand).Name == "perfectDashFrameCount").ToArray();
            if (stores.Length != 1)
            {
                errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 perfectDashFrameCount store in DashAction.Enter, found " + stores.Length);
            }
            else
            {
                ExpandShortBranches(enter.Body);
                ILProcessor il = enter.Body.GetILProcessor();
                il.InsertAfter(stores[0], il.Create(OpCodes.Call, onDashEnter));
                sites += 1;
                log.Add("VITAPERF FixPerfectDodgeWindow: DashAction.Enter (1 site)");
            }
        }

        // 2. PlayerCore.<CheckHurtPerfectDodgeTime>d__*.MoveNext: 3 sites routing the check while keeping
        //    WaitForFixedUpdate() and StepTicks() cadence intact so BeHurt frame/phase never shifts.
        TypeDefinition iter = player.NestedTypes.SingleOrDefault(
            t => t.Name.IndexOf("<CheckHurtPerfectDodgeTime>", StringComparison.Ordinal) >= 0);
        MethodDefinition moveNext = iter == null ? null : iter.Methods.SingleOrDefault(m => m.Name == "MoveNext" && m.HasBody);
        if (moveNext == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: PlayerCore.CheckHurtPerfectDodgeTime iterator MoveNext not found");
            return sites;
        }
        if (HasCompatCall(moveNext, "PerfectDashInWindow"))
        {
            log.Add("VITAPERF FixPerfectDodgeWindow: PlayerCore.CheckHurtPerfectDodgeTime already patched");
            return sites;
        }

        ExpandShortBranches(moveNext.Body);
        var ins = moveNext.Body.Instructions;

        Instruction initZero = null;
        Instruction windowBranch = null;
        Instruction loopExit = null;
        FieldReference successField = null;

        int initHits = 0, windowHits = 0, exitHits = 0;

        for (int i = 0; i < ins.Count; i++)
        {
            if (successField == null && ins[i].OpCode == OpCodes.Stfld && ins[i].Operand is FieldReference &&
                ((FieldReference)ins[i].Operand).Name.IndexOf("isPerfectDashSuccess", StringComparison.Ordinal) >= 0)
            {
                successField = (FieldReference)ins[i].Operand;
            }

            if (i + 1 < ins.Count && ins[i].OpCode == OpCodes.Ldc_I4_0 &&
                ins[i + 1].OpCode == OpCodes.Stfld && ins[i + 1].Operand is FieldReference &&
                ((FieldReference)ins[i + 1].Operand).Name.StartsWith("<i>5__", StringComparison.Ordinal))
            {
                initZero = ins[i];
                initHits++;
            }

            if (i + 2 < ins.Count && ins[i].OpCode == OpCodes.Ldfld && ins[i].Operand is FieldReference &&
                ((FieldReference)ins[i].Operand).Name == "perfectDodgeFrameInHurtStart" &&
                ins[i + 1].OpCode == OpCodes.Add && ins[i + 2].OpCode == OpCodes.Bge)
            {
                windowBranch = ins[i + 2];
                windowHits++;
            }

            if (i + 2 < ins.Count && ins[i].OpCode == OpCodes.Ldloc_1 &&
                ins[i + 1].OpCode == OpCodes.Ldc_I4_0 &&
                ins[i + 2].OpCode == OpCodes.Stfld && ins[i + 2].Operand is FieldReference &&
                ((FieldReference)ins[i + 2].Operand).Name == "isPerfectDodgeChecking")
            {
                loopExit = ins[i];
                exitHits++;
            }
        }

        if (initHits != 1 || windowHits != 1 || exitHits != 1 || successField == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: unexpected IL shape in CheckHurtPerfectDodgeTime.MoveNext " +
                "(init=" + initHits + " window=" + windowHits + " exit=" + exitHits + ")");
            return sites;
        }

        var beginCheck = new MethodReference("BeginPerfectDodgeCheck", module.TypeSystem.Int32, compat) { HasThis = false };
        var inWindow = new MethodReference("PerfectDashInWindow", module.TypeSystem.Boolean, compat) { HasThis = false };
        inWindow.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        inWindow.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        inWindow.Parameters.Add(new ParameterDefinition(player));
        var finalCheck = new MethodReference("FinalPerfectDodgeCheck", module.TypeSystem.Boolean, compat) { HasThis = false };
        finalCheck.Parameters.Add(new ParameterDefinition(player));
        finalCheck.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));

        ILProcessor mnIl = moveNext.Body.GetILProcessor();

        // Site 2: `i = 0` -> `i = VitaPerf.BeginPerfectDodgeCheck()`
        initZero.OpCode = OpCodes.Call;
        initZero.Operand = beginCheck;

        // Site 3: `bge <yield>` -> `ldloc.1; call VitaPerf.PerfectDashInWindow(count, windowSteps, player); brfalse <yield>`
        var yieldTarget = (Instruction)windowBranch.Operand;
        windowBranch.OpCode = OpCodes.Ldloc_1;
        windowBranch.Operand = null;
        Instruction w1 = mnIl.Create(OpCodes.Call, inWindow);
        Instruction w2 = mnIl.Create(OpCodes.Brfalse, yieldTarget);
        mnIl.InsertAfter(windowBranch, w1);
        mnIl.InsertAfter(w1, w2);

        // Site 4: at loop exit (before `player.isPerfectDodgeChecking = false`), run one final check so the
        // step that timed out WaitForFixedUpdate catches a Dash pressed within the 48 ms late grace window.
        // Mutating `loopExit` in place keeps every branch targeting it landing on the final check.
        loopExit.OpCode = OpCodes.Ldarg_0;
        loopExit.Operand = null;
        Instruction f1 = mnIl.Create(OpCodes.Ldloc_1);
        Instruction f2 = mnIl.Create(OpCodes.Ldarg_0);
        Instruction f3 = mnIl.Create(OpCodes.Ldfld, successField);
        Instruction f4 = mnIl.Create(OpCodes.Call, finalCheck);
        Instruction f5 = mnIl.Create(OpCodes.Stfld, successField);
        Instruction f6 = mnIl.Create(OpCodes.Ldloc_1);
        mnIl.InsertAfter(loopExit, f1);
        mnIl.InsertAfter(f1, f2);
        mnIl.InsertAfter(f2, f3);
        mnIl.InsertAfter(f3, f4);
        mnIl.InsertAfter(f4, f5);
        mnIl.InsertAfter(f5, f6);

        sites += 3;
        log.Add("VITAPERF FixPerfectDodgeWindow: PlayerCore.CheckHurtPerfectDodgeTime (3 sites)");
        return sites;
    }

    static bool HasCompatCall(MethodDefinition method, string methodName)
    {
        foreach (Instruction i in method.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == methodName &&
                mr.DeclaringType != null && mr.DeclaringType.Name == "VitaPerf")
                return true;
        }
        return false;
    }

    static bool AlreadyUsesStepTicks(MethodDefinition method, string fieldName)
    {
        var ins = method.Body.Instructions;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var mr = ins[i].Operand as MethodReference;
            if (ins[i].OpCode == OpCodes.Call && mr != null && mr.Name == "StepTicks" && ins[i + 1].OpCode == OpCodes.Add)
            {
                if (fieldName == null) return true;
                var fr = ins[i + 2].Operand as FieldReference;
                if (ins[i + 2].OpCode == OpCodes.Stfld && fr != null && fr.Name == fieldName) return true;
            }
        }
        return false;
    }

    static int ReplaceFieldIncrement(MethodDefinition method, string fieldName, MethodReference ticks)
    {
        var ins = method.Body.Instructions;
        int n = 0;
        for (int i = 1; i + 2 < ins.Count; i++)
        {
            var load = ins[i - 1].Operand as FieldReference;
            var store = ins[i + 2].Operand as FieldReference;
            if (ins[i - 1].OpCode == OpCodes.Ldfld && load != null && load.Name == fieldName &&
                ins[i].OpCode == OpCodes.Ldc_I4_1 &&
                ins[i + 1].OpCode == OpCodes.Add &&
                ins[i + 2].OpCode == OpCodes.Stfld && store != null && store.Name == fieldName)
            {
                ins[i].OpCode = OpCodes.Call;
                ins[i].Operand = ticks;
                n++;
            }
        }
        return n;
    }

    static int ReplaceIteratorIncrement(MethodDefinition moveNext, MethodReference ticks)
    {
        var ins = moveNext.Body.Instructions;
        int n = 0;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var store = ins[i + 2].Operand as FieldReference;
            if (ins[i].OpCode == OpCodes.Ldc_I4_1 &&
                ins[i + 1].OpCode == OpCodes.Add &&
                ins[i + 2].OpCode == OpCodes.Stfld && store != null &&
                store.Name.StartsWith("<i>5__", StringComparison.Ordinal))
            {
                ins[i].OpCode = OpCodes.Call;
                ins[i].Operand = ticks;
                n++;
            }
        }
        return n;
    }

    // MoveStepSoundTrigger.FixedUpdate fires the opening footstep on `if (reset && counter == 1)`.
    // When StepTicks() >= 2 (e.g. 1/30 s step), `counter` jumps 0 -> 2 and would skip `== 1`.
    // Widen `counter != 1` (bne.un[.s]) to `counter < 1` (blt[.s]) so `counter >= 1` fires once while `reset` is true.
    static void WidenMoveStepStartCheck(MethodDefinition method)
    {
        var ins = method.Body.Instructions;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var fld = ins[i].Operand as FieldReference;
            if (ins[i].OpCode == OpCodes.Ldfld && fld != null && fld.Name == "counter" &&
                ins[i + 1].OpCode == OpCodes.Ldc_I4_1)
            {
                if (ins[i + 2].OpCode == OpCodes.Bne_Un_S)
                    ins[i + 2].OpCode = OpCodes.Blt_S;
                else if (ins[i + 2].OpCode == OpCodes.Bne_Un)
                    ins[i + 2].OpCode = OpCodes.Blt;
            }
        }
    }

    // DataSaver.ApplyFrameRateMode writes QualitySettings.vSyncCount and Application.targetFrameRate from the PC
    // setting. Routes both through RubCompat.VitaPerf so RUBINITE_FPS=30 (opt-in half-vsync) or 60 (full-vsync)
    // can override it while default "game" mode honors the game's own FrameRateMode (VSync = 60 fps).
    static int HoldFrameRate(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition saver = module.GetType("DataSaver");
        if (saver == null) return 0;
        MethodDefinition apply = saver.Methods.SingleOrDefault(m => m.Name == "ApplyFrameRateMode" && !m.HasParameters && m.HasBody);
        if (apply == null)
        {
            errors.Add("VitaPerf.HoldFrameRate: DataSaver.ApplyFrameRateMode not found");
            return 0;
        }
        TypeReference compat = FindOrMakeCompatType(module, "VitaPerf");
        var setVsync = new MethodReference("SetVSyncCount", module.TypeSystem.Void, compat) { HasThis = false };
        setVsync.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        var setFps = new MethodReference("SetTargetFrameRate", module.TypeSystem.Void, compat) { HasThis = false };
        setFps.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));

        int n = 0;
        foreach (Instruction i in apply.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode != OpCodes.Call || mr == null) continue;
            if (mr.Name == "set_vSyncCount" && mr.DeclaringType.FullName == "UnityEngine.QualitySettings")
            {
                i.Operand = setVsync;
                n++;
            }
            else if (mr.Name == "set_targetFrameRate" && mr.DeclaringType.FullName == "UnityEngine.Application")
            {
                i.Operand = setFps;
                n++;
            }
        }
        if (n == 0)
        {
            bool already = apply.Body.Instructions.Any(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "SetVSyncCount");
            if (already)
            {
                log.Add("VITAPERF HoldFrameRate: DataSaver.ApplyFrameRateMode already routed");
                return 0;
            }
            errors.Add("VitaPerf.HoldFrameRate: expected 4 frame-rate setter sites in DataSaver.ApplyFrameRateMode, found 0");
            return 0;
        }
        if (n != 4)
            errors.Add("VitaPerf.HoldFrameRate: expected 4 frame-rate setter sites in DataSaver.ApplyFrameRateMode, found " + n);
        log.Add("VITAPERF HoldFrameRate: DataSaver.ApplyFrameRateMode (" + n + " sites)");
        return n;
    }

    // UniTask's 14 PlayerLoopRunners each take three Monitor locks per frame in RunCore() even when empty.
    // Prepends: if (RubCompat.VitaPerf.SkipIdleUniTask() && this.tail == 0 && this.waitQueue.Count == 0) return;
    static int SkipIdleUniTaskRunners(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition runner = module.GetType("Cysharp.Threading.Tasks.Internal.PlayerLoopRunner");
        if (runner == null) return 0;
        MethodDefinition runCore = runner.Methods.SingleOrDefault(m => m.Name == "RunCore" && !m.HasParameters && m.HasBody);
        FieldDefinition tail = runner.Fields.SingleOrDefault(f => f.Name == "tail");
        FieldDefinition waitQueue = runner.Fields.SingleOrDefault(f => f.Name == "waitQueue");
        if (runCore == null || tail == null || waitQueue == null)
        {
            errors.Add("VitaPerf.SkipIdleUniTaskRunners: PlayerLoopRunner.RunCore, tail or waitQueue not found");
            return 0;
        }
        foreach (Instruction i in runCore.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == "SkipIdleUniTask")
            {
                log.Add("VITAPERF SkipIdleUniTaskRunners: PlayerLoopRunner.RunCore already patched");
                return 0;
            }
        }
        MethodReference getCount = runCore.Body.Instructions
            .Select(i => i.Operand as MethodReference)
            .FirstOrDefault(m => m != null && m.Name == "get_Count" && m.DeclaringType.Name.StartsWith("MinimumQueue", StringComparison.Ordinal));
        if (getCount == null)
        {
            errors.Add("VitaPerf.SkipIdleUniTaskRunners: MinimumQueue.get_Count reference not found in RunCore");
            return 0;
        }

        var skipHelper = new MethodReference("SkipIdleUniTask", module.TypeSystem.Boolean, FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        ExpandShortBranches(runCore.Body);
        ILProcessor il = runCore.Body.GetILProcessor();
        Instruction first = runCore.Body.Instructions[0];
        Instruction[] prefix =
        {
            il.Create(OpCodes.Call, skipHelper),
            il.Create(OpCodes.Brfalse, first),
            il.Create(OpCodes.Ldarg_0),
            il.Create(OpCodes.Ldfld, tail),
            il.Create(OpCodes.Brtrue, first),
            il.Create(OpCodes.Ldarg_0),
            il.Create(OpCodes.Ldfld, waitQueue),
            il.Create(OpCodes.Callvirt, getCount),
            il.Create(OpCodes.Brtrue, first),
            il.Create(OpCodes.Ret),
        };
        foreach (Instruction ins in prefix)
            il.InsertBefore(first, ins);
        log.Add("VITAPERF SkipIdleUniTaskRunners: PlayerLoopRunner.RunCore (1 site)");
        return 1;
    }

    static TypeReference FindOrMakeCompatType(ModuleDefinition module, string typeName)
    {
        AssemblyNameReference compatRef = module.AssemblyReferences.FirstOrDefault(a =>
            string.Equals(a.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        return new TypeReference("RubCompat", typeName, module, compatRef);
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
}
