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

    // Fixed-step counted fields (1 tick = 0.016 s in the game's 62.5 Hz FixedUpdate).
    // HighSpeedTrigger.frameCounter is intentionally excluded: its `frameCounter <= 1` check counts
    // FixedUpdate invocations to guard the spawn frame before backward-sweeping, not wall-clock ticks.
    static readonly string[][] StepCounterFields =
    {
        new[] { "DashAction", "FixedUpdate", "perfectDashFrameCount" },
        new[] { "AimingAction", "FixedUpdate", "aimingExitFrameCount" },
        new[] { "AimingAction", "FixedUpdate", "aimingEnterFrameCount" },
        new[] { "BeastThrowRock", "FixedUpdate", "hitPlayerFrame" },
        new[] { "GrabProjectile", "FixedUpdate", "checkingFrame" },
        new[] { "PerfectDodgeAction", "FixedProcess", "frameCounter" },
        new[] { "MoveStepSoundTrigger", "FixedUpdate", "counter" },
    };

    // WaitForFixedUpdate coroutine counters (same 0.016 s step assumption).
    // PlayerCore.CheckHurtPerfectDodgeTime is handled by FixPerfectDodgeWindow.
    static readonly string[][] StepCounterIterators =
    {
        new[] { "GrabAttackCollider", "checkGrab" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        sites += InstallVitaPerf(module, log, errors);
        sites += RouteFixedStep(module, log, errors);
        sites += ScaleStepCounters(module, log, errors);
        sites += FixPerfectDodgeWindow(module, log, errors);
        sites += FixTreeRootPokeTunneling(module, log, errors);
        sites += HoldFrameRate(module, log, errors);
        sites += SkipReloadSameSceneUnload(module, log, errors);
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
        var install = new MethodReference("Install", module.TypeSystem.Void, PassHelpers.FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        PassHelpers.ExpandShortBranches(awake.Body);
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
        var helper = new MethodReference("FixedStep", module.TypeSystem.Single, PassHelpers.FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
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

    // Scales the game's 8 fixed-step counters (7 fields + 1 WaitForFixedUpdate coroutine loop) by
    // RubCompat.VitaPerf.StepTicks() so perfect-dodge, dash, aiming, grab, and footstep windows keep
    // the same real-time cadence when fixedDeltaTime is widened above 0.016 s.
    static int ScaleStepCounters(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("DashAction") == null) return 0;
        var ticks = new MethodReference("StepTicks", module.TypeSystem.Int32, PassHelpers.FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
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
    //
    // Hooks:
    //   1. ApplicationCore.Update: after ConditionTimer.Update() -> VitaPerf.OnInputSampled()
    //   2. GamePlayCore.Update:    after player.Process()        -> VitaPerf.OnPlayerSelectorFinished(player)
    //   3. PlayerCore.Init:        after isPerfectDodgeChecking  -> VitaPerf.OnPlayerReset(this)
    //   4. DashAction.Enter:       after perfectDashFrameCount=0 -> VitaPerf.OnDashEnter(this.player)
    //   5-8. PlayerCore.<CheckHurtPerfectDodgeTime>*.MoveNext:
    //        BeginPerfectDodgeCheck, PerfectDashInWindow, AdvancePerfectDodgeCheck, FinalPerfectDodgeCheck.
    static int FixPerfectDodgeWindow(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition appCore = module.GetType("ApplicationCore");
        TypeDefinition gpCore = module.GetType("GamePlayCore");
        TypeDefinition dash = module.GetType("DashAction");
        TypeDefinition player = module.GetType("PlayerCore");
        if (dash == null || player == null) return 0;

        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaPerf");
        int sites = 0;

        // 1. ApplicationCore.Update: append VitaPerf.OnInputSampled() right after ConditionTimer.Update().
        if (appCore == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: ApplicationCore not found");
        }
        else
        {
            MethodDefinition appUpdate = appCore.Methods.SingleOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            if (appUpdate == null)
            {
                errors.Add("VitaPerf.FixPerfectDodgeWindow: ApplicationCore.Update not found");
            }
            else if (HasCompatCall(appUpdate, "OnInputSampled"))
            {
                log.Add("VITAPERF FixPerfectDodgeWindow: ApplicationCore.Update already patched");
            }
            else
            {
                Instruction[] condUpdates = appUpdate.Body.Instructions.Where(i =>
                    (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
                    i.Operand is MethodReference &&
                    ((MethodReference)i.Operand).DeclaringType.FullName == "ConditionTimer" &&
                    ((MethodReference)i.Operand).Name == "Update" &&
                    !((MethodReference)i.Operand).HasParameters).ToArray();
                if (condUpdates.Length != 1)
                {
                    errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 ConditionTimer.Update() in ApplicationCore.Update, found " + condUpdates.Length);
                }
                else
                {
                    var onInputSampled = new MethodReference("OnInputSampled", module.TypeSystem.Void, compat) { HasThis = false };
                    PassHelpers.ExpandShortBranches(appUpdate.Body);
                    ILProcessor il = appUpdate.Body.GetILProcessor();
                    il.InsertAfter(condUpdates[0], il.Create(OpCodes.Call, onInputSampled));
                    sites += 1;
                    log.Add("VITAPERF FixPerfectDodgeWindow: ApplicationCore.Update (1 site)");
                }
            }
        }

        // 2. GamePlayCore.Update: append VitaPerf.OnPlayerSelectorFinished(this.player) right after player.Process().
        if (gpCore == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: GamePlayCore not found");
        }
        else
        {
            MethodDefinition gpUpdate = gpCore.Methods.SingleOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            if (gpUpdate == null)
            {
                errors.Add("VitaPerf.FixPerfectDodgeWindow: GamePlayCore.Update not found");
            }
            else if (HasCompatCall(gpUpdate, "OnPlayerSelectorFinished"))
            {
                log.Add("VITAPERF FixPerfectDodgeWindow: GamePlayCore.Update already patched");
            }
            else
            {
                var gpIns = gpUpdate.Body.Instructions;
                Instruction processCall = null;
                FieldReference gpPlayerField = null;
                int hits = 0;
                for (int i = 2; i < gpIns.Count; i++)
                {
                    var fr = gpIns[i - 1].Operand as FieldReference;
                    var mr = gpIns[i].Operand as MethodReference;
                    if (gpIns[i - 2].OpCode == OpCodes.Ldarg_0 &&
                        gpIns[i - 1].OpCode == OpCodes.Ldfld && fr != null &&
                        fr.DeclaringType.FullName == "GamePlayCore" && fr.FieldType.FullName == "PlayerCore" &&
                        (gpIns[i].OpCode == OpCodes.Call || gpIns[i].OpCode == OpCodes.Callvirt) && mr != null &&
                        mr.DeclaringType.FullName == "PlayerCore" && mr.Name == "Process" && !mr.HasParameters)
                    {
                        gpPlayerField = fr;
                        processCall = gpIns[i];
                        hits++;
                    }
                }
                if (hits != 1 || gpPlayerField == null)
                {
                    errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 this.player.Process() in GamePlayCore.Update, found " + hits);
                }
                else
                {
                    var onSel = new MethodReference("OnPlayerSelectorFinished", module.TypeSystem.Void, compat) { HasThis = false };
                    onSel.Parameters.Add(new ParameterDefinition(player));
                    PassHelpers.ExpandShortBranches(gpUpdate.Body);
                    ILProcessor il = gpUpdate.Body.GetILProcessor();
                    Instruction g1 = il.Create(OpCodes.Ldarg_0);
                    Instruction g2 = il.Create(OpCodes.Ldfld, gpPlayerField);
                    Instruction g3 = il.Create(OpCodes.Call, onSel);
                    il.InsertAfter(processCall, g1);
                    il.InsertAfter(g1, g2);
                    il.InsertAfter(g2, g3);
                    sites += 1;
                    log.Add("VITAPERF FixPerfectDodgeWindow: GamePlayCore.Update (1 site)");
                }
            }
        }

        // 3. PlayerCore.Init: append VitaPerf.OnPlayerReset(this) after clearing isPerfectDodgeChecking.
        MethodDefinition playerInit = player.Methods.SingleOrDefault(m => m.Name == "Init" && !m.HasParameters && m.HasBody);
        if (playerInit == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: PlayerCore.Init not found");
        }
        else if (HasCompatCall(playerInit, "OnPlayerReset"))
        {
            log.Add("VITAPERF FixPerfectDodgeWindow: PlayerCore.Init already patched");
        }
        else
        {
            Instruction[] checkingStores = playerInit.Body.Instructions.Where(i =>
                i.OpCode == OpCodes.Stfld && i.Operand is FieldReference &&
                ((FieldReference)i.Operand).DeclaringType.FullName == "PlayerCore" &&
                ((FieldReference)i.Operand).Name == "isPerfectDodgeChecking" &&
                ((FieldReference)i.Operand).FieldType.FullName == "System.Boolean").ToArray();
            if (checkingStores.Length != 1)
            {
                errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 isPerfectDodgeChecking store in PlayerCore.Init, found " + checkingStores.Length);
            }
            else
            {
                var onReset = new MethodReference("OnPlayerReset", module.TypeSystem.Void, compat) { HasThis = false };
                onReset.Parameters.Add(new ParameterDefinition(player));
                PassHelpers.ExpandShortBranches(playerInit.Body);
                ILProcessor il = playerInit.Body.GetILProcessor();
                Instruction r1 = il.Create(OpCodes.Ldarg_0);
                Instruction r2 = il.Create(OpCodes.Call, onReset);
                il.InsertAfter(checkingStores[0], r1);
                il.InsertAfter(r1, r2);
                sites += 1;
                log.Add("VITAPERF FixPerfectDodgeWindow: PlayerCore.Init (1 site)");
            }
        }

        // 4. DashAction.Enter: append VitaPerf.OnDashEnter(this.player) right after `player.perfectDashFrameCount = 0`.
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
            var eIns = enter.Body.Instructions;
            Instruction countStore = null;
            FieldReference actionPlayerField = null;
            int hits = 0;
            for (int i = 3; i < eIns.Count; i++)
            {
                var pField = eIns[i - 2].Operand as FieldReference;
                var cField = eIns[i].Operand as FieldReference;
                if (eIns[i - 3].OpCode == OpCodes.Ldarg_0 &&
                    eIns[i - 2].OpCode == OpCodes.Ldfld && pField != null &&
                    pField.FieldType.FullName == "PlayerCore" &&
                    eIns[i - 1].OpCode == OpCodes.Ldc_I4_0 &&
                    eIns[i].OpCode == OpCodes.Stfld && cField != null &&
                    cField.DeclaringType.FullName == "PlayerCore" &&
                    cField.Name == "perfectDashFrameCount" &&
                    cField.FieldType.FullName == "System.Int32")
                {
                    actionPlayerField = pField;
                    countStore = eIns[i];
                    hits++;
                }
            }
            if (hits != 1 || actionPlayerField == null)
            {
                errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 this.player.perfectDashFrameCount = 0 in DashAction.Enter, found " + hits);
            }
            else
            {
                var onDashEnter = new MethodReference("OnDashEnter", module.TypeSystem.Void, compat) { HasThis = false };
                onDashEnter.Parameters.Add(new ParameterDefinition(player));
                PassHelpers.ExpandShortBranches(enter.Body);
                ILProcessor il = enter.Body.GetILProcessor();
                Instruction d1 = il.Create(OpCodes.Ldarg_0);
                Instruction d2 = il.Create(OpCodes.Ldfld, actionPlayerField);
                Instruction d3 = il.Create(OpCodes.Call, onDashEnter);
                il.InsertAfter(countStore, d1);
                il.InsertAfter(d1, d2);
                il.InsertAfter(d2, d3);
                sites += 1;
                log.Add("VITAPERF FixPerfectDodgeWindow: DashAction.Enter (1 site)");
            }
        }

        // 5-8. PlayerCore.<CheckHurtPerfectDodgeTime>*.MoveNext: validate local binding & field types strictly,
        //      then patch init, window check, counter step, and loop-exit final check while preserving WaitForFixedUpdate().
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

        PassHelpers.ExpandShortBranches(moveNext.Body);
        var ins = moveNext.Body.Instructions;

        // Resolve and validate the local holding `this.<>4__this` (must be typed PlayerCore).
        VariableDefinition playerLocal = null;
        int playerLocalHits = 0;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var thisFld = ins[i + 1].Operand as FieldReference;
            VariableDefinition stored = GetStoredLocal(ins[i + 2], moveNext.Body);
            if (ins[i].OpCode == OpCodes.Ldarg_0 &&
                ins[i + 1].OpCode == OpCodes.Ldfld && thisFld != null &&
                thisFld.DeclaringType.FullName == iter.FullName &&
                thisFld.FieldType.FullName == "PlayerCore" &&
                stored != null && stored.VariableType.FullName == "PlayerCore")
            {
                playerLocal = stored;
                playerLocalHits++;
            }
        }
        if (playerLocalHits != 1 || playerLocal == null)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: expected 1 PlayerCore local bound from iterator <>4__this, found " + playerLocalHits);
            return sites;
        }

        Instruction initZero = null;
        Instruction windowBranch = null;
        Instruction stepInc = null;
        Instruction stepAdd = null;
        Instruction loopExit = null;
        FieldReference attrField = null;
        FieldReference hurtWindowField = null;
        FieldReference successField = null;
        FieldReference counterField = null;

        int initHits = 0, windowHits = 0, stepHits = 0, exitHits = 0;

        for (int i = 0; i < ins.Count; i++)
        {
            // Window check: player.perfectDashFrameCount < player.Attr.perfectDashFrameInDashStart + player.Attr.perfectDodgeFrameInHurtStart
            // Followed immediately by `ldarg.0; ldc.i4.1; stfld <successField>`.
            if (i + 5 < ins.Count &&
                ins[i].OpCode == OpCodes.Ldfld && ins[i].Operand is FieldReference &&
                ((FieldReference)ins[i].Operand).DeclaringType.FullName == "PlayerAttr" &&
                ((FieldReference)ins[i].Operand).Name == "perfectDodgeFrameInHurtStart" &&
                ((FieldReference)ins[i].Operand).FieldType.FullName == "System.Int32" &&
                ins[i + 1].OpCode == OpCodes.Add && ins[i + 2].OpCode == OpCodes.Bge)
            {
                hurtWindowField = (FieldReference)ins[i].Operand;
                windowBranch = ins[i + 2];
                if (i >= 1 && ins[i - 1].OpCode == OpCodes.Ldfld && ins[i - 1].Operand is FieldReference &&
                    ((FieldReference)ins[i - 1].Operand).DeclaringType.FullName == "PlayerCore" &&
                    ((FieldReference)ins[i - 1].Operand).FieldType.FullName == "PlayerAttr")
                {
                    attrField = (FieldReference)ins[i - 1].Operand;
                }
                if (ins[i + 3].OpCode == OpCodes.Ldarg_0 && ins[i + 4].OpCode == OpCodes.Ldc_I4_1 &&
                    ins[i + 5].OpCode == OpCodes.Stfld && ins[i + 5].Operand is FieldReference)
                {
                    var sf = (FieldReference)ins[i + 5].Operand;
                    if (sf.DeclaringType.FullName == iter.FullName && sf.FieldType.FullName == "System.Boolean")
                        successField = sf;
                }
                windowHits++;
            }

            // Loop counter init: `ldarg.0; ldc.i4.0; stfld <int32 counterField>; br ...`
            if (i + 3 < ins.Count &&
                ins[i].OpCode == OpCodes.Ldarg_0 && ins[i + 1].OpCode == OpCodes.Ldc_I4_0 &&
                ins[i + 2].OpCode == OpCodes.Stfld && ins[i + 2].Operand is FieldReference &&
                ins[i + 3].OpCode == OpCodes.Br)
            {
                var cf = (FieldReference)ins[i + 2].Operand;
                if (cf.DeclaringType.FullName == iter.FullName && cf.FieldType.FullName == "System.Int32")
                {
                    counterField = cf;
                    initZero = ins[i + 1];
                    initHits++;
                }
            }

            // Loop exit: `ldloc <playerLocal>; ldc.i4.0; stfld PlayerCore::isPerfectDodgeChecking`
            if (i + 2 < ins.Count &&
                IsLoadLocal(ins[i], moveNext.Body, playerLocal) &&
                ins[i + 1].OpCode == OpCodes.Ldc_I4_0 &&
                ins[i + 2].OpCode == OpCodes.Stfld && ins[i + 2].Operand is FieldReference)
            {
                var chk = (FieldReference)ins[i + 2].Operand;
                if (chk.DeclaringType.FullName == "PlayerCore" &&
                    chk.Name == "isPerfectDodgeChecking" &&
                    chk.FieldType.FullName == "System.Boolean")
                {
                    loopExit = ins[i];
                    exitHits++;
                }
            }
        }

        // Cross-check the counter increment uses the exact validated counterField.
        if (counterField != null)
        {
            for (int i = 0; i + 2 < ins.Count; i++)
            {
                var sf = ins[i + 2].Operand as FieldReference;
                if (ins[i].OpCode == OpCodes.Ldc_I4_1 &&
                    ins[i + 1].OpCode == OpCodes.Add &&
                    ins[i + 2].OpCode == OpCodes.Stfld && sf != null &&
                    sf.DeclaringType.FullName == counterField.DeclaringType.FullName &&
                    sf.Name == counterField.Name &&
                    sf.FieldType.FullName == "System.Int32")
                {
                    stepInc = ins[i];
                    stepAdd = ins[i + 1];
                    stepHits++;
                }
            }
        }

        // Cross-check the loop condition compares the exact validated counterField against hurtWindowField,
        // and that successField is also read after loopExit.
        bool counterCompared = false;
        bool successRead = false;
        for (int i = 0; i + 4 < ins.Count; i++)
        {
            var f0 = ins[i].Operand as FieldReference;
            var f3 = ins[i + 3].Operand as FieldReference;
            if (counterField != null && hurtWindowField != null &&
                ins[i].OpCode == OpCodes.Ldfld && f0 != null &&
                f0.DeclaringType.FullName == counterField.DeclaringType.FullName &&
                f0.Name == counterField.Name &&
                ins[i + 3].OpCode == OpCodes.Ldfld && f3 != null &&
                f3.DeclaringType.FullName == hurtWindowField.DeclaringType.FullName &&
                f3.Name == hurtWindowField.Name &&
                ins[i + 4].OpCode == OpCodes.Bge)
            {
                counterCompared = true;
            }
            if (successField != null && ins[i].OpCode == OpCodes.Ldfld && f0 != null &&
                f0.DeclaringType.FullName == successField.DeclaringType.FullName &&
                f0.Name == successField.Name &&
                ins[i + 1].OpCode == OpCodes.And)
            {
                successRead = true;
            }
        }

        if (initHits != 1 || windowHits != 1 || stepHits != 1 || exitHits != 1 ||
            attrField == null || hurtWindowField == null || successField == null || counterField == null ||
            !counterCompared || !successRead)
        {
            errors.Add("VitaPerf.FixPerfectDodgeWindow: unexpected IL shape in CheckHurtPerfectDodgeTime.MoveNext " +
                "(init=" + initHits + " window=" + windowHits + " step=" + stepHits + " exit=" + exitHits +
                " cmp=" + counterCompared + " read=" + successRead + ")");
            return sites;
        }

        var beginCheck = new MethodReference("BeginPerfectDodgeCheck", module.TypeSystem.Int32, compat) { HasThis = false };
        beginCheck.Parameters.Add(new ParameterDefinition(player));
        var inWindow = new MethodReference("PerfectDashInWindow", module.TypeSystem.Boolean, compat) { HasThis = false };
        inWindow.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        inWindow.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        inWindow.Parameters.Add(new ParameterDefinition(player));
        var advanceCheck = new MethodReference("AdvancePerfectDodgeCheck", module.TypeSystem.Int32, compat) { HasThis = false };
        advanceCheck.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        advanceCheck.Parameters.Add(new ParameterDefinition(player));
        advanceCheck.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        var finalCheck = new MethodReference("FinalPerfectDodgeCheck", module.TypeSystem.Boolean, compat) { HasThis = false };
        finalCheck.Parameters.Add(new ParameterDefinition(player));
        finalCheck.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));

        ILProcessor mnIl = moveNext.Body.GetILProcessor();

        // Site 5: `i = 0` -> `i = VitaPerf.BeginPerfectDodgeCheck(player)`
        initZero.OpCode = OpCodes.Ldloc;
        initZero.Operand = playerLocal;
        mnIl.InsertAfter(initZero, mnIl.Create(OpCodes.Call, beginCheck));

        // Site 6: `bge <yield>` -> `ldloc player; call VitaPerf.PerfectDashInWindow(count, windowSteps, player); brfalse <yield>`
        var yieldTarget = (Instruction)windowBranch.Operand;
        windowBranch.OpCode = OpCodes.Ldloc;
        windowBranch.Operand = playerLocal;
        Instruction w1 = mnIl.Create(OpCodes.Call, inWindow);
        Instruction w2 = mnIl.Create(OpCodes.Brfalse, yieldTarget);
        mnIl.InsertAfter(windowBranch, w1);
        mnIl.InsertAfter(w1, w2);

        // Site 7: `ldc.i4.1; add` -> `ldloc player; ldloc player; ldfld Attr; ldfld perfectDodgeFrameInHurtStart; call AdvancePerfectDodgeCheck; nop`
        stepInc.OpCode = OpCodes.Ldloc;
        stepInc.Operand = playerLocal;
        Instruction s1 = mnIl.Create(OpCodes.Ldloc, playerLocal);
        Instruction s2 = mnIl.Create(OpCodes.Ldfld, attrField);
        Instruction s3 = mnIl.Create(OpCodes.Ldfld, hurtWindowField);
        Instruction s4 = mnIl.Create(OpCodes.Call, advanceCheck);
        mnIl.InsertAfter(stepInc, s1);
        mnIl.InsertAfter(s1, s2);
        mnIl.InsertAfter(s2, s3);
        mnIl.InsertAfter(s3, s4);
        stepAdd.OpCode = OpCodes.Nop;
        stepAdd.Operand = null;

        // Site 8: at loop exit (before `player.isPerfectDodgeChecking = false`), run FinalPerfectDodgeCheck
        // against any DashAction.Enter() accepted by the normal selector and clear the pending hurt state.
        // Mutating `loopExit` in place keeps every branch targeting it landing on the final check.
        loopExit.OpCode = OpCodes.Ldarg_0;
        loopExit.Operand = null;
        Instruction fc1 = mnIl.Create(OpCodes.Ldloc, playerLocal);
        Instruction fc2 = mnIl.Create(OpCodes.Ldarg_0);
        Instruction fc3 = mnIl.Create(OpCodes.Ldfld, successField);
        Instruction fc4 = mnIl.Create(OpCodes.Call, finalCheck);
        Instruction fc5 = mnIl.Create(OpCodes.Stfld, successField);
        Instruction fc6 = mnIl.Create(OpCodes.Ldloc, playerLocal);
        mnIl.InsertAfter(loopExit, fc1);
        mnIl.InsertAfter(fc1, fc2);
        mnIl.InsertAfter(fc2, fc3);
        mnIl.InsertAfter(fc3, fc4);
        mnIl.InsertAfter(fc4, fc5);
        mnIl.InsertAfter(fc5, fc6);

        sites += 4;
        log.Add("VITAPERF FixPerfectDodgeWindow: PlayerCore.CheckHurtPerfectDodgeTime (4 sites)");
        return sites;
    }

    // Prevents TreeRoot's high-speed poking branches (pokingSpeed = 150 u/s in WaitForFixedUpdate) from
    // tunneling past Ruby's FootCollider_ForHurt under VitaPerf's widened fixed step or autoSyncTransforms=false.
    // Routes pointC.position = nextPos in TreeRoot.<AttackCoroutine>.MoveNext through TreeRoot._RubAdvancePointC,
    // which delegates the sub-step sweep policy to RubCompat.VitaPerf (OFF on PC default, ON on Vita / widened step)
    // and polls ColliderTrigger.Update via ColliderTrigger._RubPollUpdate.
    static int FixTreeRootPokeTunneling(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition treeRoot = module.GetType("TreeRoot");
        TypeDefinition colTrig = module.GetType("ColliderTrigger");
        if (treeRoot == null || colTrig == null) return 0;

        TypeDefinition iter = treeRoot.NestedTypes.SingleOrDefault(
            t => t.Name.IndexOf("<AttackCoroutine>", StringComparison.Ordinal) >= 0);
        MethodDefinition moveNext = iter == null ? null : iter.Methods.SingleOrDefault(
            m => m.Name == "MoveNext" && !m.HasParameters && m.HasBody);
        if (moveNext == null)
        {
            errors.Add("VitaPerf.FixTreeRootPokeTunneling: TreeRoot.<AttackCoroutine>.MoveNext not found");
            return 0;
        }
        if (moveNext.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType != null &&
            ((MethodReference)i.Operand).DeclaringType.FullName == "TreeRoot" &&
            ((MethodReference)i.Operand).Name == "_RubAdvancePointC"))
        {
            log.Add("VITAPERF FixTreeRootPokeTunneling: TreeRoot.<AttackCoroutine>.MoveNext already patched");
            return 0;
        }

        MethodDefinition colTrigUpdate = colTrig.Methods.SingleOrDefault(
            m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        if (colTrigUpdate == null)
        {
            errors.Add("VitaPerf.FixTreeRootPokeTunneling: ColliderTrigger.Update not found");
            return 0;
        }

        PassHelpers.ExpandShortBranches(moveNext.Body);
        var ins = moveNext.Body.Instructions;

        // 1. Validate local holding `this.<>4__this` (TreeRoot).
        VariableDefinition rootLocal = null;
        int rootLocalHits = 0;
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var thisFld = ins[i + 1].Operand as FieldReference;
            VariableDefinition stored = GetStoredLocal(ins[i + 2], moveNext.Body);
            if (ins[i].OpCode == OpCodes.Ldarg_0 &&
                ins[i + 1].OpCode == OpCodes.Ldfld && thisFld != null &&
                thisFld.DeclaringType.FullName == iter.FullName &&
                thisFld.FieldType.FullName == "TreeRoot" &&
                stored != null && stored.VariableType.FullName == "TreeRoot")
            {
                rootLocal = stored;
                rootLocalHits++;
            }
        }
        if (rootLocalHits != 1 || rootLocal == null)
        {
            errors.Add("VitaPerf.FixTreeRootPokeTunneling: expected 1 TreeRoot local bound from <>4__this, found " + rootLocalHits);
            return 0;
        }

        // 2. Locate the iterator's Vector3 targetC field (`<targerC>5__5` in shipped IL).
        FieldDefinition[] targetCFields = iter.Fields.Where(f =>
            f.FieldType.FullName == "UnityEngine.Vector3" &&
            (f.Name.IndexOf("targerC", StringComparison.OrdinalIgnoreCase) >= 0 ||
             f.Name.IndexOf("targetC", StringComparison.OrdinalIgnoreCase) >= 0)).ToArray();
        if (targetCFields.Length != 1)
        {
            errors.Add("VitaPerf.FixTreeRootPokeTunneling: expected 1 targetC Vector3 field on " + iter.FullName + ", found " + targetCFields.Length);
            return 0;
        }
        FieldDefinition targetCField = targetCFields[0];

        // 3. Locate the unique forward poke step:
        //    pointC.position = pointC.position + Time.fixedDeltaTime * pokingSpeed * direction
        Instruction setPosCall = null;
        TypeReference transformType = null;
        TypeReference vector3Type = null;
        int pokeHits = 0;
        for (int i = 0; i + 11 < ins.Count; i++)
        {
            var fPointC = ins[i].Operand as FieldReference;
            var mGetPos = ins[i + 2].Operand as MethodReference;
            var mFixedDt = ins[i + 3].Operand as MethodReference;
            var fSpeed = ins[i + 5].Operand as FieldReference;
            var mAdd = ins[i + 10].Operand as MethodReference;
            var mSetPos = ins[i + 11].Operand as MethodReference;

            if (ins[i].OpCode == OpCodes.Ldfld && fPointC != null &&
                fPointC.DeclaringType.FullName == "TreeRoot" && fPointC.Name == "pointC" &&
                ins[i + 1].OpCode == OpCodes.Dup &&
                (ins[i + 2].OpCode == OpCodes.Callvirt || ins[i + 2].OpCode == OpCodes.Call) && mGetPos != null &&
                mGetPos.DeclaringType.FullName == "UnityEngine.Transform" && mGetPos.Name == "get_position" &&
                ins[i + 3].OpCode == OpCodes.Call && mFixedDt != null &&
                mFixedDt.DeclaringType.FullName == "UnityEngine.Time" && mFixedDt.Name == "get_fixedDeltaTime" &&
                IsLoadLocal(ins[i + 4], moveNext.Body, rootLocal) &&
                ins[i + 5].OpCode == OpCodes.Ldfld && fSpeed != null &&
                fSpeed.DeclaringType.FullName == "TreeRoot" && fSpeed.Name == "pokingSpeed" &&
                ins[i + 6].OpCode == OpCodes.Mul &&
                ins[i + 10].OpCode == OpCodes.Call && mAdd != null &&
                mAdd.DeclaringType.FullName == "UnityEngine.Vector3" && mAdd.Name == "op_Addition" &&
                (ins[i + 11].OpCode == OpCodes.Callvirt || ins[i + 11].OpCode == OpCodes.Call) && mSetPos != null &&
                mSetPos.DeclaringType.FullName == "UnityEngine.Transform" && mSetPos.Name == "set_position")
            {
                setPosCall = ins[i + 11];
                transformType = fPointC.FieldType;
                vector3Type = targetCField.FieldType;
                pokeHits++;
            }
        }
        if (pokeHits != 1 || setPosCall == null || transformType == null || vector3Type == null)
        {
            errors.Add("VitaPerf.FixTreeRootPokeTunneling: expected 1 forward poke pointC.set_position site, found " + pokeHits);
            return 0;
        }

        // 4. Add internal static ColliderTrigger._RubPollUpdate(ColliderTrigger ct) to invoke private Update().
        MethodDefinition pollMethod = colTrig.Methods.SingleOrDefault(m => m.Name == "_RubPollUpdate");
        if (pollMethod == null)
        {
            pollMethod = new MethodDefinition(
                "_RubPollUpdate",
                MethodAttributes.Assembly | MethodAttributes.Static | MethodAttributes.HideBySig,
                module.TypeSystem.Void);
            pollMethod.Parameters.Add(new ParameterDefinition("ct", ParameterAttributes.None, colTrig));
            ILProcessor pil = pollMethod.Body.GetILProcessor();
            Instruction pRet = pil.Create(OpCodes.Ret);
            pil.Append(pil.Create(OpCodes.Ldarg_0));
            pil.Append(pil.Create(OpCodes.Brfalse, pRet));
            pil.Append(pil.Create(OpCodes.Ldarg_0));
            pil.Append(pil.Create(OpCodes.Call, colTrigUpdate));
            pil.Append(pRet);
            colTrig.Methods.Add(pollMethod);
        }

        // 5. Add internal static TreeRoot._RubAdvancePointC(Transform pointC, Vector3 nextPos, TreeRoot root, Vector3 targetC).
        MethodDefinition bridge = treeRoot.Methods.SingleOrDefault(m => m.Name == "_RubAdvancePointC");
        if (bridge == null)
        {
            TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaPerf");
            var vec3ByRef = new ByReferenceType(vector3Type);
            var ctByRef = new ByReferenceType(colTrig);

            var beginFn = new MethodReference("BeginTreeRootPokeSweep", module.TypeSystem.Int32, compat) { HasThis = false };
            beginFn.Parameters.Add(new ParameterDefinition(transformType));
            beginFn.Parameters.Add(new ParameterDefinition(vector3Type));
            beginFn.Parameters.Add(new ParameterDefinition(treeRoot));
            beginFn.Parameters.Add(new ParameterDefinition(vector3Type));
            beginFn.Parameters.Add(new ParameterDefinition(vec3ByRef));
            beginFn.Parameters.Add(new ParameterDefinition(vec3ByRef));
            beginFn.Parameters.Add(new ParameterDefinition(ctByRef));

            var stepFn = new MethodReference("StepTreeRootPoke", module.TypeSystem.Boolean, compat) { HasThis = false };
            stepFn.Parameters.Add(new ParameterDefinition(transformType));
            stepFn.Parameters.Add(new ParameterDefinition(treeRoot));
            stepFn.Parameters.Add(new ParameterDefinition(colTrig));
            stepFn.Parameters.Add(new ParameterDefinition(vector3Type));
            stepFn.Parameters.Add(new ParameterDefinition(vector3Type));
            stepFn.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
            stepFn.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));

            var endFn = new MethodReference("EndTreeRootPokeSweep", module.TypeSystem.Void, compat) { HasThis = false };
            endFn.Parameters.Add(new ParameterDefinition(transformType));
            endFn.Parameters.Add(new ParameterDefinition(vector3Type));

            bridge = new MethodDefinition(
                "_RubAdvancePointC",
                MethodAttributes.Assembly | MethodAttributes.Static | MethodAttributes.HideBySig,
                module.TypeSystem.Void);
            bridge.Parameters.Add(new ParameterDefinition("pointC", ParameterAttributes.None, transformType));
            bridge.Parameters.Add(new ParameterDefinition("nextPos", ParameterAttributes.None, vector3Type));
            bridge.Parameters.Add(new ParameterDefinition("root", ParameterAttributes.None, treeRoot));
            bridge.Parameters.Add(new ParameterDefinition("targetC", ParameterAttributes.None, vector3Type));
            bridge.Body.InitLocals = true;

            var vStart = new VariableDefinition(vector3Type);
            var vEnd = new VariableDefinition(vector3Type);
            var vCt = new VariableDefinition(colTrig);
            var vSteps = new VariableDefinition(module.TypeSystem.Int32);
            var vK = new VariableDefinition(module.TypeSystem.Int32);
            bridge.Body.Variables.Add(vStart);
            bridge.Body.Variables.Add(vEnd);
            bridge.Body.Variables.Add(vCt);
            bridge.Body.Variables.Add(vSteps);
            bridge.Body.Variables.Add(vK);

            ILProcessor bil = bridge.Body.GetILProcessor();
            Instruction lblLoop = bil.Create(OpCodes.Ldloc, vK);
            Instruction lblFinish = bil.Create(OpCodes.Ldarg_0);
            Instruction lblDone = bil.Create(OpCodes.Ret);

            // steps = VitaPerf.BeginTreeRootPokeSweep(pointC, nextPos, root, targetC, out startPos, out sweepEnd, out ct)
            bil.Append(bil.Create(OpCodes.Ldarg_0));
            bil.Append(bil.Create(OpCodes.Ldarg_1));
            bil.Append(bil.Create(OpCodes.Ldarg_2));
            bil.Append(bil.Create(OpCodes.Ldarg_3));
            bil.Append(bil.Create(OpCodes.Ldloca, vStart));
            bil.Append(bil.Create(OpCodes.Ldloca, vEnd));
            bil.Append(bil.Create(OpCodes.Ldloca, vCt));
            bil.Append(bil.Create(OpCodes.Call, beginFn));
            bil.Append(bil.Create(OpCodes.Stloc, vSteps));
            bil.Append(bil.Create(OpCodes.Ldloc, vSteps));
            bil.Append(bil.Create(OpCodes.Ldc_I4_0));
            bil.Append(bil.Create(OpCodes.Ble, lblDone));

            // for (int k = 1; k <= steps; k++)
            bil.Append(bil.Create(OpCodes.Ldc_I4_1));
            bil.Append(bil.Create(OpCodes.Stloc, vK));

            bil.Append(lblLoop);
            bil.Append(bil.Create(OpCodes.Ldloc, vSteps));
            bil.Append(bil.Create(OpCodes.Bgt, lblFinish));

            // if (!VitaPerf.StepTreeRootPoke(pointC, root, ct, startPos, sweepEnd, k, steps)) break;
            bil.Append(bil.Create(OpCodes.Ldarg_0));
            bil.Append(bil.Create(OpCodes.Ldarg_2));
            bil.Append(bil.Create(OpCodes.Ldloc, vCt));
            bil.Append(bil.Create(OpCodes.Ldloc, vStart));
            bil.Append(bil.Create(OpCodes.Ldloc, vEnd));
            bil.Append(bil.Create(OpCodes.Ldloc, vK));
            bil.Append(bil.Create(OpCodes.Ldloc, vSteps));
            bil.Append(bil.Create(OpCodes.Call, stepFn));
            bil.Append(bil.Create(OpCodes.Brfalse, lblFinish));

            // ColliderTrigger._RubPollUpdate(ct);
            bil.Append(bil.Create(OpCodes.Ldloc, vCt));
            bil.Append(bil.Create(OpCodes.Call, pollMethod));

            // k++;
            bil.Append(bil.Create(OpCodes.Ldloc, vK));
            bil.Append(bil.Create(OpCodes.Ldc_I4_1));
            bil.Append(bil.Create(OpCodes.Add));
            bil.Append(bil.Create(OpCodes.Stloc, vK));
            bil.Append(bil.Create(OpCodes.Br, lblLoop));

            // VitaPerf.EndTreeRootPokeSweep(pointC, nextPos);
            bil.Append(lblFinish);
            bil.Append(bil.Create(OpCodes.Ldarg_1));
            bil.Append(bil.Create(OpCodes.Call, endFn));
            bil.Append(lblDone);

            treeRoot.Methods.Add(bridge);
        }

        // 6. Replace `pointC.set_position(nextPos)` with `TreeRoot._RubAdvancePointC(pointC, nextPos, root, this.<targerC>)`.
        ILProcessor mnIl = moveNext.Body.GetILProcessor();
        setPosCall.OpCode = OpCodes.Ldloc;
        setPosCall.Operand = rootLocal;
        Instruction t1 = mnIl.Create(OpCodes.Ldarg_0);
        Instruction t2 = mnIl.Create(OpCodes.Ldfld, targetCField);
        Instruction t3 = mnIl.Create(OpCodes.Call, bridge);
        mnIl.InsertAfter(setPosCall, t1);
        mnIl.InsertAfter(t1, t2);
        mnIl.InsertAfter(t2, t3);

        log.Add("VITAPERF FixTreeRootPokeTunneling: TreeRoot.<AttackCoroutine>.MoveNext (1 site)");
        return 1;
    }

    static VariableDefinition GetStoredLocal(Instruction ins, MethodBody body)
    {
        if (ins.OpCode == OpCodes.Stloc_0) return body.Variables.Count > 0 ? body.Variables[0] : null;
        if (ins.OpCode == OpCodes.Stloc_1) return body.Variables.Count > 1 ? body.Variables[1] : null;
        if (ins.OpCode == OpCodes.Stloc_2) return body.Variables.Count > 2 ? body.Variables[2] : null;
        if (ins.OpCode == OpCodes.Stloc_3) return body.Variables.Count > 3 ? body.Variables[3] : null;
        if (ins.OpCode == OpCodes.Stloc || ins.OpCode == OpCodes.Stloc_S) return ins.Operand as VariableDefinition;
        return null;
    }

    static bool IsLoadLocal(Instruction ins, MethodBody body, VariableDefinition target)
    {
        if (target == null) return false;
        if (ins.OpCode == OpCodes.Ldloc_0) return target.Index == 0;
        if (ins.OpCode == OpCodes.Ldloc_1) return target.Index == 1;
        if (ins.OpCode == OpCodes.Ldloc_2) return target.Index == 2;
        if (ins.OpCode == OpCodes.Ldloc_3) return target.Index == 3;
        if (ins.OpCode == OpCodes.Ldloc || ins.OpCode == OpCodes.Ldloc_S) return ins.Operand == target;
        return false;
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
        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaPerf");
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

    // LevelLoader.ReloadSameScene calls LoadScene(sceneName, LoadSceneMode.Single) — where Radical already runs
    // synchronous unload_unused_assets("LoadScene(Single)") — then InitObjectPool(sceneName) for the exact same
    // scene, yields one frame, and calls Resources.UnloadUnusedAssets() a second time (~1.2s on Vita freeing
    // nothing). Guard that call in <ReloadSameScene>::MoveNext with VitaPerf.SkipReloadSameSceneUnload() so Vita
    // substitutes a zero-alloc completed enumerator while PC stays byte-identical and SwitchToOtherScene is untouched.
    static int SkipReloadSameSceneUnload(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition loader = module.GetType("LevelLoader");
        if (loader == null) return 0;
        TypeDefinition iter = loader.NestedTypes.SingleOrDefault(
            t => t.Name.IndexOf("<ReloadSameScene>", StringComparison.Ordinal) >= 0);
        MethodDefinition moveNext = iter == null ? null : iter.Methods.SingleOrDefault(
            m => m.Name == "MoveNext" && !m.HasParameters && m.HasBody);
        if (moveNext == null)
        {
            errors.Add("VitaPerf.SkipReloadSameSceneUnload: LevelLoader.<ReloadSameScene>.MoveNext not found");
            return 0;
        }
        if (HasCompatCall(moveNext, "SkipReloadSameSceneUnload"))
        {
            log.Add("VITAPERF SkipReloadSameSceneUnload: LevelLoader.<ReloadSameScene>.MoveNext already patched");
            return 0;
        }
        Instruction[] calls = moveNext.Body.Instructions.Where(i =>
            (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.FullName == "LevelLoader" &&
            ((MethodReference)i.Operand).Name == "UnloadUnusedAssets" &&
            !((MethodReference)i.Operand).HasParameters).ToArray();
        if (calls.Length != 1)
        {
            errors.Add("VitaPerf.SkipReloadSameSceneUnload: expected 1 LevelLoader.UnloadUnusedAssets() call in <ReloadSameScene>.MoveNext, found " + calls.Length);
            return 0;
        }
        Instruction origCall = calls[0];
        Instruction afterCall = origCall.Next;
        if (afterCall == null)
        {
            errors.Add("VitaPerf.SkipReloadSameSceneUnload: unexpected end of method after UnloadUnusedAssets()");
            return 0;
        }
        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaPerf");
        var skipCheck = new MethodReference("SkipReloadSameSceneUnload", module.TypeSystem.Boolean, compat) { HasThis = false };
        var emptyEnum = new MethodReference("EmptyEnumerator", ((MethodReference)origCall.Operand).ReturnType, compat) { HasThis = false };
        PassHelpers.ExpandShortBranches(moveNext.Body);
        ILProcessor il = moveNext.Body.GetILProcessor();
        il.InsertBefore(origCall, il.Create(OpCodes.Call, skipCheck));
        il.InsertBefore(origCall, il.Create(OpCodes.Brfalse, origCall));
        il.InsertBefore(origCall, il.Create(OpCodes.Pop));
        il.InsertBefore(origCall, il.Create(OpCodes.Call, emptyEnum));
        il.InsertBefore(origCall, il.Create(OpCodes.Br, afterCall));
        log.Add("VITAPERF SkipReloadSameSceneUnload: LevelLoader.<ReloadSameScene>.MoveNext (1 site)");
        return 1;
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

        var skipHelper = new MethodReference("SkipIdleUniTask", module.TypeSystem.Boolean, PassHelpers.FindOrMakeCompatType(module, "VitaPerf")) { HasThis = false };
        PassHelpers.ExpandShortBranches(runCore.Body);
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

}
