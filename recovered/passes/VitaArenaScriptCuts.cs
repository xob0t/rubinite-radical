// PS Vita arena hot-script IL optimization pass for Rubinite on Radical (C# 5 + Mono.Cecil 0.10.0-beta6).
// Every cut is guarded by a RubCompat.VitaArenaScriptCuts static bool (all false on PC by default; on by default on PS Vita),
// idempotent, zero-reflection, and strictly behavior-identical.
//
// Dispatches automatically by module:
//   - Assembly-CSharp.dll:
//       Install (ApplicationCore.Awake),
//       ColliderTrigger (Update/OnEnable + NestlingLava Awake/SetStart/SetEnd + CombustionTrigger Awake),
//       AroundPoint (Update/OnEnable) + AroundGroup (LateUpdate),
//       AnimatorController`1 (Process loop hoist) + BasicEnemyCore (Flip) + ShellCore (CheckFilp/OnEnable),
//       CameraSync (GameOverEffect, GameWinEffect, SliceScreenCore, CameraSizeSetFromMain, CameraConfinerPostClamp),
//       PlayerHud (PlayerTransform, BossUI, Arrow, AimingAction),
//       InteractAction (Update + InteractItem.Awake),
//       CanvasIdleDisabler (LateUpdate/OnDisable)
//   - Assembly-CSharp-firstpass.dll:
//       BezierCurve (GetPointAt per-frame snapshot),
//       _2dxFX_Liquid (Update/OnEnable PropertyToID + write-on-change)
//   - Cinemachine.dll:
//       Application.get_isPlaying -> FastIsPlaying,
//       CinemachineBrain.PushStateToUnityCamera constant lens write-on-change

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaArenaScriptCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaArenaScriptCuts";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isFirstpass = module.GetType("BezierCurve") != null;
        bool isCinemachine = module.GetType("Cinemachine.CinemachineBrain") != null;
        if (!isMain && !isFirstpass && !isCinemachine)
        {
            errors.Add("VitaArenaScriptCuts: unexpected module " + module.Name);
            return 0;
        }

        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaArenaScriptCuts");

        int sites = 0;
        if (isMain)
        {
            sites += PassHelpers.PatchApplicationCoreInstall(module, compat, "VitaArenaScriptCuts", "VITAARENASCRIPT: ApplicationCore.Awake -> Install()", log, errors);
            sites += PatchColliderTrigger(module, compat, log, errors);
            sites += PatchAroundPointAndGroup(module, compat, log, errors);
            sites += PatchAnimCtrlAndEnemies(module, compat, log, errors);
            sites += PatchCameraSync(module, compat, log, errors);
            sites += PatchPlayerHud(module, compat, log, errors);
            sites += PatchInteract(module, compat, log, errors);
            sites += PatchCanvasIdle(module, compat, log, errors);
            sites += PatchMainPropIdCache(module, compat, log, errors);
            sites += PatchUSprite(module, compat, log, errors);
        }
        if (isFirstpass)
        {
            sites += PatchBezierCurve(module, compat, log, errors);
            sites += PatchLiquidFx(module, compat, log, errors);
            sites += PatchFirstpassPropIdCache(module, compat, log, errors);
        }
        if (isCinemachine)
        {
            sites += PatchCinemachine(module, compat, log, errors);
        }
        return sites;
    }

    // ------------------------------------------------------------ helpers

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static MethodReference MakeCompat(TypeReference compat, string name, TypeReference ret, params TypeReference[] ptypes) { return PassHelpers.MakeCompatMethod(compat, name, ret, ptypes); }
    static FieldReference MakeCompatBool(ModuleDefinition module, TypeReference compat, string name) { return PassHelpers.MakeCompatBool(module, compat, name); }
    static FieldDefinition EnsureNonSerializedField(TypeDefinition type, string name, TypeReference fieldType, bool internalAccess) { return PassHelpers.EnsureNonSerializedField(type, name, fieldType, internalAccess); }
    static MethodDefinition EnsureLifecycleMethod(ModuleDefinition module, TypeDefinition type, string name) { return PassHelpers.EnsureLifecycleMethod(module, type, name); }
    static void ExpandShortBranches(MethodBody body) { PassHelpers.ExpandShortBranches(body); }
    static void Prepend(MethodDefinition method, params Instruction[] ins) { PassHelpers.Prepend(method, ins); }
    static void InsertBeforeAllRets(MethodDefinition method, Func<Instruction[]> makeIns) { PassHelpers.InsertBeforeRets(method, makeIns); }
    static void RedirectBranches(MethodBody body, Instruction oldTarget, Instruction newTarget, Instruction skipInstruction) { PassHelpers.RedirectBranches(body, oldTarget, newTarget, skipInstruction); }
    static TypeReference FindTypeRef(ModuleDefinition module, string ns, string name) { return PassHelpers.FindTypeRef(module, ns, name); }

    // ------------------------------------------------------------ 1. ColliderTrigger + NestlingLava + CombustionTrigger

    static int PatchColliderTrigger(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition trigType = module.GetType("ColliderTrigger");
        TypeDefinition baseType = module.GetType("IColliderTrigger");
        TypeDefinition lavaType = module.GetType("NestlingLava");
        TypeDefinition combType = module.GetType("CombustionTrigger");
        if (trigType == null || baseType == null || lavaType == null || combType == null)
        {
            errors.Add("VitaArenaScriptCuts: ColliderTrigger/IColliderTrigger/NestlingLava/CombustionTrigger missing");
            return 0;
        }

        FieldDefinition fOnTrigger = baseType.Fields.FirstOrDefault(f => f.Name == "OnTrigger");
        FieldDefinition fCollider = baseType.Fields.FirstOrDefault(f => f.Name == "mCollider");
        FieldDefinition fResult = trigType.Fields.FirstOrDefault(f => f.Name == "result");
        MethodDefinition trigUpd = trigType.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        MethodDefinition trigEnable = trigType.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);

        FieldDefinition fLavaTrig = lavaType.Fields.FirstOrDefault(f => f.Name == "attackTrigger");
        FieldDefinition fLavaAnim = lavaType.Fields.FirstOrDefault(f => f.Name == "animator");
        MethodDefinition lavaAwake = lavaType.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        MethodDefinition lavaStart = lavaType.Methods.FirstOrDefault(m => m.Name == "SetStart" && !m.HasParameters && m.HasBody);
        MethodDefinition lavaEnd = lavaType.Methods.FirstOrDefault(m => m.Name == "SetEnd" && !m.HasParameters && m.HasBody);

        FieldDefinition fCombTrig = combType.Fields.FirstOrDefault(f => f.Name == "colliderTrigger");
        MethodDefinition combAwake = combType.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);

        if (fOnTrigger == null || fCollider == null || fResult == null || trigUpd == null || trigEnable == null ||
            fLavaTrig == null || fLavaAnim == null || lavaAwake == null || lavaStart == null || lavaEnd == null ||
            fCombTrig == null || combAwake == null)
        {
            errors.Add("VitaArenaScriptCuts: ColliderTrigger cut missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(trigType, "_rubTrigCache", module.TypeSystem.Object, true);
        FieldReference flag = MakeCompatBool(module, compat, "s_ColliderTrigger");
        int sites = 0;

        // ColliderTrigger.Update
        if (!HasCallTo(trigUpd, "ShouldSkipColliderTrigger"))
        {
            MethodReference fn = MakeCompat(compat, "ShouldSkipColliderTrigger", module.TypeSystem.Boolean,
                trigType, fOnTrigger.FieldType, fCollider.FieldType, fResult.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = trigUpd.Body.Instructions[0];
            Prepend(trigUpd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCollider),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fResult),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // ColliderTrigger.OnEnable
        if (!HasCallTo(trigEnable, "InvalidateTriggerCache"))
        {
            MethodReference inv = MakeCompat(compat, "InvalidateTriggerCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = trigEnable.Body.Instructions[0];
            Prepend(trigEnable,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, inv));
            sites++;
        }

        // NestlingLava.Awake: capture prev OnTrigger before body, register after body
        if (!HasCallTo(lavaAwake, "RegisterLavaTrigger"))
        {
            ExpandShortBranches(lavaAwake.Body);
            lavaAwake.Body.InitLocals = true;
            var prevLocal = new VariableDefinition(fOnTrigger.FieldType);
            lavaAwake.Body.Variables.Add(prevLocal);
            Instruction origFirst = lavaAwake.Body.Instructions[0];
            Instruction skipPre = origFirst;
            ILProcessor il = lavaAwake.Body.GetILProcessor();
            // if (s_ColliderTrigger && attackTrigger != null) prevLocal = attackTrigger.OnTrigger;
            Instruction[] pre = new[] {
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, skipPre),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                Instruction.Create(OpCodes.Brfalse, skipPre),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                Instruction.Create(OpCodes.Stloc, prevLocal),
            };
            for (int i = 0; i < pre.Length; i++) il.InsertBefore(origFirst, pre[i]);

            MethodReference reg = MakeCompat(compat, "RegisterLavaTrigger", module.TypeSystem.Void,
                lavaType, trigType, fOnTrigger.FieldType, fOnTrigger.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            InsertBeforeAllRets(lavaAwake, () =>
            {
                Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                return new[] {
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Ldloc, prevLocal),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, reg),
                    nopEnd,
                };
            });
            sites++;
        }

        // NestlingLava.SetStart & SetEnd: invalidate cached bounds after animator is ensured
        MethodReference invLava = MakeCompat(compat, "InvalidateLavaTrigger", module.TypeSystem.Void,
            trigType, fLavaAnim.FieldType, new ByReferenceType(module.TypeSystem.Object));
        foreach (MethodDefinition m in new[] { lavaStart, lavaEnd })
        {
            if (HasCallTo(m, "InvalidateLavaTrigger")) continue;
            InsertBeforeAllRets(m, () =>
            {
                Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                return new[] {
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaAnim),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLavaTrig),
                    Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, invLava),
                    nopEnd,
                };
            });
            sites++;
        }

        // CombustionTrigger.Awake: capture prev OnTrigger before body, register after body
        if (!HasCallTo(combAwake, "RegisterCombustionTrigger"))
        {
            ExpandShortBranches(combAwake.Body);
            combAwake.Body.InitLocals = true;
            var prevLocal = new VariableDefinition(fOnTrigger.FieldType);
            combAwake.Body.Variables.Add(prevLocal);
            Instruction origFirst = combAwake.Body.Instructions[0];
            ILProcessor il = combAwake.Body.GetILProcessor();
            Instruction[] pre = new[] {
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, origFirst),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fCombTrig),
                Instruction.Create(OpCodes.Brfalse, origFirst),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fCombTrig),
                Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                Instruction.Create(OpCodes.Stloc, prevLocal),
            };
            for (int i = 0; i < pre.Length; i++) il.InsertBefore(origFirst, pre[i]);

            MethodReference reg = MakeCompat(compat, "RegisterCombustionTrigger", module.TypeSystem.Void,
                combType, trigType, fOnTrigger.FieldType, fOnTrigger.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            InsertBeforeAllRets(combAwake, () =>
            {
                Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                return new[] {
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, fCombTrig),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCombTrig),
                    Instruction.Create(OpCodes.Ldloc, prevLocal),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCombTrig),
                    Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCombTrig),
                    Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, reg),
                    nopEnd,
                };
            });
            sites++;
        }

        // AttackTrigger.Awake: capture prev OnTrigger right after mColliderTrigger is resolved, then register before ret
        TypeDefinition atkType = module.GetType("AttackTrigger");
        FieldDefinition fAtkTrig = atkType == null ? null : atkType.Fields.FirstOrDefault(f => f.Name == "mColliderTrigger");
        MethodDefinition atkAwake = atkType == null ? null : atkType.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (atkType == null || fAtkTrig == null || atkAwake == null)
        {
            errors.Add("VitaArenaScriptCuts: AttackTrigger.Awake or mColliderTrigger missing");
        }
        else if (!HasCallTo(atkAwake, "RegisterAttackTrigger"))
        {
            ExpandShortBranches(atkAwake.Body);
            Instruction stTrig = atkAwake.Body.Instructions.FirstOrDefault(i =>
                i.OpCode == OpCodes.Stfld && i.Operand is FieldReference &&
                ((FieldReference)i.Operand).Name == "mColliderTrigger");
            if (stTrig == null || stTrig.Next == null)
            {
                errors.Add("VitaArenaScriptCuts: AttackTrigger.Awake missing stfld mColliderTrigger");
            }
            else
            {
                atkAwake.Body.InitLocals = true;
                var ctLocal = new VariableDefinition(trigType);
                var prevLocal = new VariableDefinition(fOnTrigger.FieldType);
                atkAwake.Body.Variables.Add(ctLocal);
                atkAwake.Body.Variables.Add(prevLocal);

                Instruction afterSt = stTrig.Next;
                ILProcessor il = atkAwake.Body.GetILProcessor();
                Instruction[] pre = new[] {
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, afterSt),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, fAtkTrig),
                    Instruction.Create(OpCodes.Isinst, trigType),
                    Instruction.Create(OpCodes.Stloc, ctLocal),
                    Instruction.Create(OpCodes.Ldloc, ctLocal),
                    Instruction.Create(OpCodes.Brfalse, afterSt),
                    Instruction.Create(OpCodes.Ldloc, ctLocal),
                    Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                    Instruction.Create(OpCodes.Stloc, prevLocal),
                };
                for (int i = 0; i < pre.Length; i++) il.InsertBefore(afterSt, pre[i]);

                MethodReference reg = MakeCompat(compat, "RegisterAttackTrigger", module.TypeSystem.Void,
                    atkType, trigType, fOnTrigger.FieldType, fOnTrigger.FieldType,
                    new ByReferenceType(module.TypeSystem.Object));
                InsertBeforeAllRets(atkAwake, () =>
                {
                    Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                    return new[] {
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, nopEnd),
                        Instruction.Create(OpCodes.Ldloc, ctLocal),
                        Instruction.Create(OpCodes.Brfalse, nopEnd),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldloc, ctLocal),
                        Instruction.Create(OpCodes.Ldloc, prevLocal),
                        Instruction.Create(OpCodes.Ldloc, ctLocal),
                        Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                        Instruction.Create(OpCodes.Ldloc, ctLocal),
                        Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, reg),
                        nopEnd,
                    };
                });
                sites++;
            }
        }

        // PoisonTrigger.Awake: capture prev OnTrigger before body, register after body
        TypeDefinition poisonType = module.GetType("PoisonTrigger");
        FieldDefinition fPoisonTrig = poisonType == null ? null : poisonType.Fields.FirstOrDefault(f => f.Name == "colliderTrigger");
        MethodDefinition poisonAwake = poisonType == null ? null : poisonType.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (poisonType == null || fPoisonTrig == null || poisonAwake == null)
        {
            errors.Add("VitaArenaScriptCuts: PoisonTrigger.Awake or colliderTrigger missing");
        }
        else if (!HasCallTo(poisonAwake, "RegisterPoisonTrigger"))
        {
            ExpandShortBranches(poisonAwake.Body);
            poisonAwake.Body.InitLocals = true;
            var prevLocal = new VariableDefinition(fOnTrigger.FieldType);
            poisonAwake.Body.Variables.Add(prevLocal);
            Instruction origFirst = poisonAwake.Body.Instructions[0];
            ILProcessor il = poisonAwake.Body.GetILProcessor();
            Instruction[] pre = new[] {
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, origFirst),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                Instruction.Create(OpCodes.Brfalse, origFirst),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                Instruction.Create(OpCodes.Stloc, prevLocal),
            };
            for (int i = 0; i < pre.Length; i++) il.InsertBefore(origFirst, pre[i]);

            MethodReference reg = MakeCompat(compat, "RegisterPoisonTrigger", module.TypeSystem.Void,
                poisonType, trigType, fOnTrigger.FieldType, fOnTrigger.FieldType,
                new ByReferenceType(module.TypeSystem.Object));
            InsertBeforeAllRets(poisonAwake, () =>
            {
                Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                return new[] {
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                    Instruction.Create(OpCodes.Brfalse, nopEnd),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                    Instruction.Create(OpCodes.Ldloc, prevLocal),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                    Instruction.Create(OpCodes.Ldfld, fOnTrigger),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPoisonTrig),
                    Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, reg),
                    nopEnd,
                };
            });
            sites++;
        }

        // EnemyHurtTrigger.Awake & OnEnable: track dynamically spawned and pooled/reactivated enemies
        // (e.g., Ghost_Puppet Variant(Clone) and pooled enemies re-enabled mid-frame).
        TypeDefinition ehtType = module.GetType("EnemyHurtTrigger");
        MethodDefinition ehtAwake = ehtType == null ? null : ehtType.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (ehtType == null || ehtAwake == null)
        {
            errors.Add("VitaArenaScriptCuts: EnemyHurtTrigger.Awake missing");
        }
        else
        {
            MethodReference trackHurt = MakeCompat(compat, "TrackEnemyHurtTrigger", module.TypeSystem.Void, ehtType);
            if (!HasCallTo(ehtAwake, "TrackEnemyHurtTrigger"))
            {
                InsertBeforeAllRets(ehtAwake, () =>
                {
                    Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                    return new[] {
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, nopEnd),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Call, trackHurt),
                        nopEnd,
                    };
                });
                sites++;
            }
            MethodDefinition ehtOnEnable = ehtType.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters);
            if (ehtOnEnable == null)
            {
                ehtOnEnable = new MethodDefinition(
                    "OnEnable",
                    MethodAttributes.Private | MethodAttributes.HideBySig,
                    module.TypeSystem.Void);
                ILProcessor il = ehtOnEnable.Body.GetILProcessor();
                Instruction ret = Instruction.Create(OpCodes.Ret);
                il.Append(Instruction.Create(OpCodes.Ldsfld, flag));
                il.Append(Instruction.Create(OpCodes.Brfalse, ret));
                il.Append(Instruction.Create(OpCodes.Ldarg_0));
                il.Append(Instruction.Create(OpCodes.Call, trackHurt));
                il.Append(ret);
                ehtType.Methods.Add(ehtOnEnable);
                sites++;
            }
            else if (!HasCallTo(ehtOnEnable, "TrackEnemyHurtTrigger"))
            {
                InsertBeforeAllRets(ehtOnEnable, () =>
                {
                    Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                    return new[] {
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, nopEnd),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Call, trackHurt),
                        nopEnd,
                    };
                });
                sites++;
            }
        }

        // TriggerableItem & subclasses Awake: track dynamically spawned interactables on any layer
        // (e.g., NoisyItem / PoisonPustule / TriggerableCollider spawned after initial scene scan).
        TypeDefinition tiBase = module.GetType("TriggerableItem");
        if (tiBase == null)
        {
            errors.Add("VitaArenaScriptCuts: TriggerableItem missing");
        }
        else
        {
            MethodReference trackTi = MakeCompat(compat, "TrackTriggerableItem", module.TypeSystem.Void, tiBase);
            int tiSites = 0;
            MethodDefinition tiBaseAwake = tiBase.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters);
            if (tiBaseAwake == null)
            {
                tiBaseAwake = new MethodDefinition(
                    "Awake",
                    MethodAttributes.Family | MethodAttributes.HideBySig,
                    module.TypeSystem.Void);
                ILProcessor il = tiBaseAwake.Body.GetILProcessor();
                Instruction ret = Instruction.Create(OpCodes.Ret);
                il.Append(Instruction.Create(OpCodes.Ldsfld, flag));
                il.Append(Instruction.Create(OpCodes.Brfalse, ret));
                il.Append(Instruction.Create(OpCodes.Ldarg_0));
                il.Append(Instruction.Create(OpCodes.Call, trackTi));
                il.Append(ret);
                tiBase.Methods.Add(tiBaseAwake);
                tiSites++;
            }
            for (int i = 0; i < module.Types.Count; i++)
            {
                TypeDefinition td = module.Types[i];
                if (td == tiBase || !DerivesFromTypeName(td, "TriggerableItem")) continue;
                MethodDefinition subAwake = td.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
                if (subAwake == null || HasCallTo(subAwake, "TrackTriggerableItem")) continue;
                InsertBeforeAllRets(subAwake, () =>
                {
                    Instruction nopEnd = Instruction.Create(OpCodes.Nop);
                    return new[] {
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, nopEnd),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Call, trackTi),
                        nopEnd,
                    };
                });
                tiSites++;
            }
            if (tiSites > 0 && tiSites != 6)
                errors.Add("VitaArenaScriptCuts: expected 6 TriggerableItem Awake hooks, got " + tiSites);
            sites += tiSites;
        }

        // PooledObjectReturnByTime.Update: hoist Time.deltaTime / Time.unscaledDeltaTime once per frame
        TypeDefinition prtType = module.GetType("PooledObjectReturnByTime");
        MethodDefinition prtUpd = prtType == null ? null : prtType.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fPrtTimer = prtType == null ? null : prtType.Fields.FirstOrDefault(f => f.Name == "timer");
        FieldDefinition fPrtTime = prtType == null ? null : prtType.Fields.FirstOrDefault(f => f.Name == "time");
        FieldDefinition fPrtUnscaled = prtType == null ? null : prtType.Fields.FirstOrDefault(f => f.Name == "unScaleTime");
        FieldDefinition fPrtBossDead = prtType == null ? null : prtType.Fields.FirstOrDefault(f => f.Name == "returnWhenBossIsDead");
        if (prtType == null || prtUpd == null || fPrtTimer == null || fPrtTime == null || fPrtUnscaled == null || fPrtBossDead == null)
        {
            errors.Add("VitaArenaScriptCuts: PooledObjectReturnByTime missing expected members");
        }
        else if (!HasCallTo(prtUpd, "HandlePooledReturnByTimeUpdate"))
        {
            FieldReference animFlag = MakeCompatBool(module, compat, "s_AnimCtrl");
            MethodReference fn = MakeCompat(compat, "HandlePooledReturnByTimeUpdate", module.TypeSystem.Void,
                prtType,
                new ByReferenceType(module.TypeSystem.Single),
                module.TypeSystem.Single,
                module.TypeSystem.Boolean,
                module.TypeSystem.Boolean);
            Instruction first = prtUpd.Body.Instructions[0];
            Prepend(prtUpd,
                Instruction.Create(OpCodes.Ldsfld, animFlag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrtTimer),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPrtTime),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPrtUnscaled),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPrtBossDead),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: ColliderTrigger + NestlingLava + CombustionTrigger + AttackTrigger + PoisonTrigger + PooledObjectReturnByTime (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 2. AroundPoint + AroundGroup

    static int PatchAroundPointAndGroup(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_AroundPoint");

        TypeDefinition ap = module.GetType("AroundPoint");
        if (ap == null) { errors.Add("VitaArenaScriptCuts: AroundPoint not found"); }
        else
        {
            MethodDefinition upd = ap.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            FieldDefinition fMax = ap.Fields.FirstOrDefault(f => f.Name == "maxSpeed");
            FieldDefinition fAdd = ap.Fields.FirstOrDefault(f => f.Name == "addSpeed");
            FieldDefinition fCur = ap.Fields.FirstOrDefault(f => f.Name == "currentSpeed");
            if (upd == null || fMax == null || fAdd == null || fCur == null)
            {
                errors.Add("VitaArenaScriptCuts: AroundPoint missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(ap, "_rubAroundPointCache", module.TypeSystem.Object, false);
                if (!HasCallTo(upd, "HandleAroundPointUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleAroundPointUpdate", module.TypeSystem.Void,
                        ap, module.TypeSystem.Single, module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = upd.Body.Instructions[0];
                    Prepend(upd,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fMax),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAdd),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCur),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                MethodDefinition onEn = EnsureLifecycleMethod(module, ap, "OnEnable");
                if (!HasCallTo(onEn, "ResetAroundPointCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetAroundPointCache", module.TypeSystem.Void, module.TypeSystem.Object);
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

        TypeDefinition ag = module.GetType("AroundGroup");
        if (ag == null) { errors.Add("VitaArenaScriptCuts: AroundGroup not found"); }
        else
        {
            MethodDefinition late = ag.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            FieldDefinition fPos = ag.Fields.FirstOrDefault(f => f.Name == "shapePositions");
            FieldDefinition fHan = ag.Fields.FirstOrDefault(f => f.Name == "shapeHandles");
            FieldDefinition fScale = ag.Fields.FirstOrDefault(f => f.Name == "shapeScale");
            if (late == null || fPos == null || fHan == null || fScale == null)
            {
                errors.Add("VitaArenaScriptCuts: AroundGroup missing expected members");
            }
            else if (!HasCallTo(late, "HandleAroundGroupLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(ag, "_rubAroundGroupCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleAroundGroupLateUpdate", module.TypeSystem.Void,
                    ag,
                    new ByReferenceType(fPos.FieldType),
                    new ByReferenceType(fHan.FieldType),
                    new ByReferenceType(fScale.FieldType),
                    new ByReferenceType(module.TypeSystem.Object));
                Instruction first = late.Body.Instructions[0];
                Prepend(late,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPos),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fHan),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fScale),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: AroundPoint + AroundGroup (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 3. AnimatorController`1.Process + BasicEnemyCore.Flip + ShellCore.CheckFilp

    static int PatchAnimCtrlAndEnemies(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_AnimCtrl");

        // AnimatorController`1.Process: hoist Time.time, animator.speed, animator.updateMode, dt outside loop
        TypeDefinition ac = module.GetType("AnimatorController`1");
        if (ac == null) { errors.Add("VitaArenaScriptCuts: AnimatorController`1 not found"); }
        else
        {
            MethodDefinition proc = ac.Methods.FirstOrDefault(m => m.Name == "Process" && !m.HasParameters && m.HasBody);
            FieldDefinition fAnim = ac.Fields.FirstOrDefault(f => f.Name == "animator");
            FieldDefinition fDetails = ac.Fields.FirstOrDefault(f => f.Name == "animationDetails");
            FieldDefinition fBase = ac.Fields.FirstOrDefault(f => f.Name == "baseSpeed");
            FieldDefinition fOnly = ac.Fields.FirstOrDefault(f => f.Name == "speedChangeOnlyDurateCurrentAnimation");
            MethodDefinition mGetStart = ac.Methods.FirstOrDefault(m => m.Name == "get_speedChangeStartTime" && !m.HasParameters);
            MethodDefinition mGetDur = ac.Methods.FirstOrDefault(m => m.Name == "get_speedChangeDuration" && !m.HasParameters);
            if (proc == null || fAnim == null || fDetails == null || fBase == null || fOnly == null || mGetStart == null || mGetDur == null)
            {
                errors.Add("VitaArenaScriptCuts: AnimatorController`1 missing expected members");
            }
            else if (!HasCallTo(proc, "ComputeAnimCtrlStep"))
            {
                // Extract the exact generic List<AnimationDetail<T>> get_Item / get_Count / timer field refs from existing body.
                MethodReference mGetItem = null;
                MethodReference mGetCount = null;
                FieldReference fTimer = null;
                FieldReference fDetailsRef = null;
                FieldReference fAnimRef = null;
                FieldReference fBaseRef = null;
                FieldReference fOnlyRef = null;
                MethodReference mGetStartRef = null;
                MethodReference mGetDurRef = null;
                foreach (Instruction ins in proc.Body.Instructions)
                {
                    var mr = ins.Operand as MethodReference;
                    var fr = ins.Operand as FieldReference;
                    if (mr != null)
                    {
                        if (mr.Name == "get_Item" && mGetItem == null) mGetItem = mr;
                        else if (mr.Name == "get_Count" && mGetCount == null) mGetCount = mr;
                        else if (mr.Name == "get_speedChangeStartTime" && mGetStartRef == null) mGetStartRef = mr;
                        else if (mr.Name == "get_speedChangeDuration" && mGetDurRef == null) mGetDurRef = mr;
                    }
                    if (fr != null)
                    {
                        if (fr.Name == "timer" && fTimer == null) fTimer = fr;
                        else if (fr.Name == "animationDetails" && fDetailsRef == null) fDetailsRef = fr;
                        else if (fr.Name == "animator" && fAnimRef == null) fAnimRef = fr;
                        else if (fr.Name == "baseSpeed" && fBaseRef == null) fBaseRef = fr;
                        else if (fr.Name == "speedChangeOnlyDurateCurrentAnimation" && fOnlyRef == null) fOnlyRef = fr;
                    }
                }
                if (mGetItem == null || mGetCount == null || fTimer == null || fDetailsRef == null ||
                    fAnimRef == null || fBaseRef == null || fOnlyRef == null || mGetStartRef == null || mGetDurRef == null)
                {
                    errors.Add("VitaArenaScriptCuts: AnimatorController`1.Process missing expected IL references");
                }
                else
                {
                    ExpandShortBranches(proc.Body);
                    proc.Body.InitLocals = true;
                    var vStep = new VariableDefinition(module.TypeSystem.Single);
                    var vList = new VariableDefinition(fDetailsRef.FieldType);
                    var vCount = new VariableDefinition(module.TypeSystem.Int32);
                    var vIdx = new VariableDefinition(module.TypeSystem.Int32);
                    proc.Body.Variables.Add(vStep);
                    proc.Body.Variables.Add(vList);
                    proc.Body.Variables.Add(vCount);
                    proc.Body.Variables.Add(vIdx);

                    MethodReference fnStep = MakeCompat(compat, "ComputeAnimCtrlStep", module.TypeSystem.Single,
                        fAnim.FieldType, module.TypeSystem.Single, module.TypeSystem.Single,
                        module.TypeSystem.Boolean, module.TypeSystem.Single);

                    Instruction origFirst = proc.Body.Instructions[0];
                    Instruction loopCond = Instruction.Create(OpCodes.Ldloc, vIdx);
                    Instruction loopBody = Instruction.Create(OpCodes.Ldloc, vList);
                    Instruction doneRet = Instruction.Create(OpCodes.Ret);

                    Instruction[] fast = new[] {
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, origFirst),
                        // step = ComputeAnimCtrlStep(animator, speedChangeStartTime, speedChangeDuration, speedChangeOnlyDurateCurrentAnimation, baseSpeed)
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAnimRef),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, mGetStartRef),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, mGetDurRef),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOnlyRef),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fBaseRef),
                        Instruction.Create(OpCodes.Call, fnStep),
                        Instruction.Create(OpCodes.Stloc, vStep),
                        // list = animationDetails; count = list.Count; i = 0;
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fDetailsRef),
                        Instruction.Create(OpCodes.Stloc, vList),
                        Instruction.Create(OpCodes.Ldloc, vList),
                        Instruction.Create(OpCodes.Callvirt, mGetCount),
                        Instruction.Create(OpCodes.Stloc, vCount),
                        Instruction.Create(OpCodes.Ldc_I4_0),
                        Instruction.Create(OpCodes.Stloc, vIdx),
                        Instruction.Create(OpCodes.Br, loopCond),
                        // body: d = list[i]; d.timer = d.timer + step; i++;
                        loopBody,
                        Instruction.Create(OpCodes.Ldloc, vIdx),
                        Instruction.Create(OpCodes.Callvirt, mGetItem),
                        Instruction.Create(OpCodes.Dup),
                        Instruction.Create(OpCodes.Ldfld, fTimer),
                        Instruction.Create(OpCodes.Ldloc, vStep),
                        Instruction.Create(OpCodes.Add),
                        Instruction.Create(OpCodes.Stfld, fTimer),
                        Instruction.Create(OpCodes.Ldloc, vIdx),
                        Instruction.Create(OpCodes.Ldc_I4_1),
                        Instruction.Create(OpCodes.Add),
                        Instruction.Create(OpCodes.Stloc, vIdx),
                        // cond: i < count
                        loopCond,
                        Instruction.Create(OpCodes.Ldloc, vCount),
                        Instruction.Create(OpCodes.Blt, loopBody),
                        doneRet,
                    };
                    ILProcessor il = proc.Body.GetILProcessor();
                    for (int i = 0; i < fast.Length; i++) il.InsertBefore(origFirst, fast[i]);
                    sites++;
                }
            }
        }

        // BasicEnemyCore.Flip() (0-arg)
        TypeDefinition bec = module.GetType("BasicEnemyCore");
        if (bec == null) { errors.Add("VitaArenaScriptCuts: BasicEnemyCore not found"); }
        else
        {
            MethodDefinition flip = bec.Methods.FirstOrDefault(m => m.Name == "Flip" && !m.HasParameters && m.HasBody);
            if (flip == null) { errors.Add("VitaArenaScriptCuts: BasicEnemyCore.Flip() not found"); }
            else if (!HasCallTo(flip, "HandleBasicEnemyFlip"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(bec, "_rubEnemyFlipCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleBasicEnemyFlip", module.TypeSystem.Void,
                    bec, new ByReferenceType(module.TypeSystem.Object));
                Instruction first = flip.Body.Instructions[0];
                Prepend(flip,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        // ShellCore.CheckFilp() + OnEnable
        TypeDefinition sc = module.GetType("ShellCore");
        if (sc == null) { errors.Add("VitaArenaScriptCuts: ShellCore not found"); }
        else
        {
            MethodDefinition cf = sc.Methods.FirstOrDefault(m => m.Name == "CheckFilp" && !m.HasParameters && m.HasBody);
            if (cf == null) { errors.Add("VitaArenaScriptCuts: ShellCore.CheckFilp not found"); }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(sc, "_rubShellFlipCache", module.TypeSystem.Object, false);
                if (!HasCallTo(cf, "HandleShellCheckFlip"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleShellCheckFlip", module.TypeSystem.Void,
                        sc, new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = cf.Body.Instructions[0];
                    Prepend(cf,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                MethodDefinition onEn = EnsureLifecycleMethod(module, sc, "OnEnable");
                if (!HasCallTo(onEn, "ResetShellFlipCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetShellFlipCache", module.TypeSystem.Void, module.TypeSystem.Object);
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

        if (sites > 0) log.Add("VITAARENASCRIPT: AnimatorController`1 + BasicEnemyCore + ShellCore (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 4. CameraSync

    static int PatchCameraSync(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_CameraSync");

        // GameOverEffect.LateUpdate (keep KeepSingleRender() call first!)
        TypeDefinition goe = module.GetType("GameOverEffect");
        if (goe == null) { errors.Add("VitaArenaScriptCuts: GameOverEffect not found"); }
        else
        {
            MethodDefinition late = goe.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            MethodDefinition keep = goe.Methods.FirstOrDefault(m => m.Name == "KeepSingleRender" && !m.HasParameters);
            if (late == null || keep == null) { errors.Add("VitaArenaScriptCuts: GameOverEffect missing LateUpdate/KeepSingleRender"); }
            else if (!HasCallTo(late, "HandleGameOverLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(goe, "_rubGameOverCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleGameOverLateUpdate", module.TypeSystem.Void,
                    goe, new ByReferenceType(module.TypeSystem.Object));
                Instruction first = late.Body.Instructions[0];
                Prepend(late,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Call, keep),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        // GameWinEffect.LateUpdate
        TypeDefinition gwe = module.GetType("GameWinEffect");
        if (gwe == null) { errors.Add("VitaArenaScriptCuts: GameWinEffect not found"); }
        else
        {
            MethodDefinition late = gwe.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            if (late == null) { errors.Add("VitaArenaScriptCuts: GameWinEffect.LateUpdate not found"); }
            else if (!HasCallTo(late, "HandleGameWinLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(gwe, "_rubGameWinCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleGameWinLateUpdate", module.TypeSystem.Void,
                    gwe, new ByReferenceType(module.TypeSystem.Object));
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
        }

        // SliceScreenCore.LateUpdate
        TypeDefinition ssc = module.GetType("SliceScreenCore");
        if (ssc == null) { errors.Add("VitaArenaScriptCuts: SliceScreenCore not found"); }
        else
        {
            MethodDefinition late = ssc.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            if (late == null) { errors.Add("VitaArenaScriptCuts: SliceScreenCore.LateUpdate not found"); }
            else if (!HasCallTo(late, "HandleSliceScreenLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(ssc, "_rubSliceScreenCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleSliceScreenLateUpdate", module.TypeSystem.Void,
                    ssc, new ByReferenceType(module.TypeSystem.Object));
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
        }

        // CameraSizeSetFromMain.LateUpdate
        TypeDefinition csm = module.GetType("CameraSizeSetFromMain");
        if (csm == null) { errors.Add("VitaArenaScriptCuts: CameraSizeSetFromMain not found"); }
        else
        {
            MethodDefinition late = csm.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            FieldDefinition fCam = csm.Fields.FirstOrDefault(f => f.Name == "camera");
            if (late == null || fCam == null) { errors.Add("VitaArenaScriptCuts: CameraSizeSetFromMain missing LateUpdate/camera"); }
            else if (!HasCallTo(late, "HandleCameraSizeSetLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(csm, "_rubCamSizeCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleCameraSizeSetLateUpdate", module.TypeSystem.Void,
                    csm, new ByReferenceType(fCam.FieldType), new ByReferenceType(module.TypeSystem.Object));
                // Preserve unconditional RubCompat.GameOverCameraSync.TrySyncGameOver prefix (runs before s_CameraSync on both PC and Vita).
                Instruction anchor = late.Body.Instructions[0];
                var insList = late.Body.Instructions;
                for (int i = 0; i + 2 < insList.Count; i++)
                {
                    var mr = insList[i].Operand as MethodReference;
                    if (insList[i].OpCode == OpCodes.Call && mr != null &&
                        mr.DeclaringType != null && mr.DeclaringType.FullName == "RubCompat.GameOverCameraSync" &&
                        mr.Name == "TrySyncGameOver" &&
                        (insList[i + 1].OpCode == OpCodes.Brfalse || insList[i + 1].OpCode == OpCodes.Brfalse_S) &&
                        insList[i + 1].Operand is Instruction)
                    {
                        anchor = (Instruction)insList[i + 1].Operand;
                        break;
                    }
                }
                ExpandShortBranches(late.Body);
                ILProcessor il = late.Body.GetILProcessor();
                Instruction flagIns = Instruction.Create(OpCodes.Ldsfld, flag);
                Instruction[] fast = new[] {
                    flagIns,
                    Instruction.Create(OpCodes.Brfalse, anchor),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCam),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret),
                };
                for (int i = 0; i < fast.Length; i++) il.InsertBefore(anchor, fast[i]);
                RedirectBranches(late.Body, anchor, flagIns, fast[1]);
                sites++;
            }
        }

        // CameraConfinerPostClamp.RefreshCacheFromActiveVCam + ClearCache
        TypeDefinition ccpc = module.GetType("CameraConfinerPostClamp");
        if (ccpc == null) { errors.Add("VitaArenaScriptCuts: CameraConfinerPostClamp not found"); }
        else
        {
            MethodDefinition refresh = ccpc.Methods.FirstOrDefault(m => m.Name == "RefreshCacheFromActiveVCam" && !m.HasParameters && m.HasBody);
            MethodDefinition clear = ccpc.Methods.FirstOrDefault(m => m.Name == "ClearCache" && !m.HasParameters && m.HasBody);
            FieldDefinition fBrain = ccpc.Fields.FirstOrDefault(f => f.Name == "cinemachineBrain");
            FieldDefinition fConf = ccpc.Fields.FirstOrDefault(f => f.Name == "cachedConfiner");
            FieldDefinition fShape = ccpc.Fields.FirstOrDefault(f => f.Name == "cachedBoundingShape");
            FieldDefinition fDis = ccpc.Fields.FirstOrDefault(f => f.Name == "disabledConfiners");
            if (refresh == null || clear == null || fBrain == null || fConf == null || fShape == null || fDis == null)
            {
                errors.Add("VitaArenaScriptCuts: CameraConfinerPostClamp missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(ccpc, "_rubConfinerCache", module.TypeSystem.Object, false);
                if (!HasCallTo(refresh, "TrySkipConfinerRefresh"))
                {
                    MethodReference fn = MakeCompat(compat, "TrySkipConfinerRefresh", module.TypeSystem.Boolean,
                        fBrain.FieldType, fConf.FieldType, fShape.FieldType, fDis.FieldType,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = refresh.Body.Instructions[0];
                    Prepend(refresh,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fBrain),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fConf),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fShape),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fDis),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                if (!HasCallTo(clear, "ResetConfinerCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetConfinerCache", module.TypeSystem.Void, module.TypeSystem.Object);
                    Instruction first = clear.Body.Instructions[0];
                    Prepend(clear,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                        Instruction.Create(OpCodes.Call, reset));
                    sites++;
                }
            }
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: CameraSync (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 5. PlayerHud

    static int PatchPlayerHud(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_PlayerHud");

        // PlayerTransform.LateUpdate + OnEnable
        TypeDefinition pt = module.GetType("PlayerTransform");
        if (pt == null) { errors.Add("VitaArenaScriptCuts: PlayerTransform not found"); }
        else
        {
            MethodDefinition late = pt.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            FieldDefinition fOrigPos = pt.Fields.FirstOrDefault(f => f.Name == "originPos");
            FieldDefinition fOrigScale = pt.Fields.FirstOrDefault(f => f.Name == "originScale");
            if (late == null || fOrigPos == null || fOrigScale == null)
            {
                errors.Add("VitaArenaScriptCuts: PlayerTransform missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(pt, "_rubPlayerTrCache", module.TypeSystem.Object, false);
                if (!HasCallTo(late, "HandlePlayerTransformLateUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "HandlePlayerTransformLateUpdate", module.TypeSystem.Void,
                        pt, fOrigPos.FieldType, fOrigScale.FieldType,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = late.Body.Instructions[0];
                    Prepend(late,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigPos),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigScale),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                MethodDefinition onEn = EnsureLifecycleMethod(module, pt, "OnEnable");
                if (!HasCallTo(onEn, "ResetPlayerTransformCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetPlayerTransformCache", module.TypeSystem.Void, module.TypeSystem.Object);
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

        // BossUI.Update: fast-path HP bar update, jumping directly to `if (this.animator)` tail
        TypeDefinition bui = module.GetType("BossUI");
        if (bui == null) { errors.Add("VitaArenaScriptCuts: BossUI not found"); }
        else
        {
            MethodDefinition upd = bui.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            FieldDefinition fAlwaysHide = bui.Fields.FirstOrDefault(f => f.Name == "alwaysHide");
            FieldDefinition fSpeed = bui.Fields.FirstOrDefault(f => f.Name == "speed");
            FieldDefinition fAddSpeed = bui.Fields.FirstOrDefault(f => f.Name == "addSpeed");
            FieldDefinition fLastVal = bui.Fields.FirstOrDefault(f => f.Name == "lastValue");
            FieldDefinition fAfterVal = bui.Fields.FirstOrDefault(f => f.Name == "afterValue");
            FieldDefinition fIndex = bui.Fields.FirstOrDefault(f => f.Name == "index");
            FieldDefinition fAnim = bui.Fields.FirstOrDefault(f => f.Name == "animator");
            FieldDefinition fAlpha = bui.Fields.FirstOrDefault(f => f.Name == "alpha");
            FieldDefinition fHideSpeed = bui.Fields.FirstOrDefault(f => f.Name == "hideSpeed");
            if (upd == null || fAlwaysHide == null || fSpeed == null || fAddSpeed == null ||
                fLastVal == null || fAfterVal == null || fIndex == null || fAnim == null ||
                fAlpha == null || fHideSpeed == null)
            {
                errors.Add("VitaArenaScriptCuts: BossUI missing expected members");
            }
            else if (!HasCallTo(upd, "TryBossUiHpUpdate"))
            {
                // Locate the `ldarg.0; ldfld BossUI::animator` instruction starting the animator tail.
                Instruction animTail = null;
                var insList = upd.Body.Instructions;
                for (int i = 0; i + 1 < insList.Count; i++)
                {
                    if (insList[i].OpCode == OpCodes.Ldarg_0 &&
                        insList[i + 1].OpCode == OpCodes.Ldfld &&
                        insList[i + 1].Operand is FieldReference &&
                        ((FieldReference)insList[i + 1].Operand).Name == "animator")
                    {
                        animTail = insList[i];
                        break;
                    }
                }
                if (animTail == null)
                {
                    errors.Add("VitaArenaScriptCuts: BossUI.Update animator tail not found");
                }
                else
                {
                    FieldDefinition canvasCache = EnsureNonSerializedField(bui, "_rubBossUiCanvasCache", module.TypeSystem.Object, false);
                    MethodReference fn = MakeCompat(compat, "TryBossUiHpUpdate", module.TypeSystem.Boolean,
                        bui,
                        module.TypeSystem.Boolean,
                        new ByReferenceType(module.TypeSystem.Single),
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Single),
                        module.TypeSystem.Int32,
                        fAnim.FieldType,
                        module.TypeSystem.Single,
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = upd.Body.Instructions[0];
                    Prepend(upd,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAlwaysHide),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSpeed),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAddSpeed),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fLastVal),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fAfterVal),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIndex),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAnim),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fAlpha),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fHideSpeed),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, canvasCache),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Brtrue, animTail));
                    sites++;
                }
            }
        }

        // Arrow.Update + OnEnable
        TypeDefinition arr = module.GetType("Arrow");
        if (arr == null) { errors.Add("VitaArenaScriptCuts: Arrow not found"); }
        else
        {
            MethodDefinition upd = arr.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
            if (upd == null) { errors.Add("VitaArenaScriptCuts: Arrow.Update not found"); }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(arr, "_rubArrowCache", module.TypeSystem.Object, false);
                if (!HasCallTo(upd, "HandleArrowUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleArrowUpdate", module.TypeSystem.Void,
                        arr, new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = upd.Body.Instructions[0];
                    Prepend(upd,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
                MethodDefinition onEn = EnsureLifecycleMethod(module, arr, "OnEnable");
                if (!HasCallTo(onEn, "ResetArrowCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetArrowCache", module.TypeSystem.Void, module.TypeSystem.Object);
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

        // AimingAction.LateUpdate + OnEnable
        TypeDefinition aim = module.GetType("AimingAction");
        if (aim == null) { errors.Add("VitaArenaScriptCuts: AimingAction not found"); }
        else
        {
            MethodDefinition late = aim.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            if (late == null) { errors.Add("VitaArenaScriptCuts: AimingAction.LateUpdate not found"); }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(aim, "_rubAimLateCache", module.TypeSystem.Object, false);
                if (!HasCallTo(late, "HandleAimingLateUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleAimingLateUpdate", module.TypeSystem.Void,
                        aim, new ByReferenceType(module.TypeSystem.Object));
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
                MethodDefinition onEn = EnsureLifecycleMethod(module, aim, "OnEnable");
                if (!HasCallTo(onEn, "ResetAimingLateCache"))
                {
                    MethodReference reset = MakeCompat(compat, "ResetAimingLateCache", module.TypeSystem.Void, module.TypeSystem.Object);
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

        if (sites > 0) log.Add("VITAARENASCRIPT: PlayerHud (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 6. InteractAction + InteractItem

    static int PatchInteract(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_Interact");

        TypeDefinition ia = module.GetType("InteractAction");
        TypeDefinition pa = module.GetType("PlayerAction");
        TypeDefinition ii = module.GetType("InteractItem");
        if (ia == null || pa == null || ii == null)
        {
            errors.Add("VitaArenaScriptCuts: InteractAction/PlayerAction/InteractItem not found");
            return 0;
        }

        MethodDefinition upd = ia.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fPlayer = pa.Fields.FirstOrDefault(f => f.Name == "player");
        FieldDefinition fStart = ia.Fields.FirstOrDefault(f => f.Name == "startTime");
        FieldDefinition fSelCol = ia.Fields.FirstOrDefault(f => f.Name == "selectionHitCollider");
        if (upd == null || fPlayer == null || fStart == null || fSelCol == null)
        {
            errors.Add("VitaArenaScriptCuts: InteractAction missing expected members");
            return 0;
        }

        if (!HasCallTo(upd, "HandleInteractUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "HandleInteractUpdate", module.TypeSystem.Boolean,
                ia, fPlayer.FieldType, module.TypeSystem.Single, new ByReferenceType(fSelCol.FieldType));
            Instruction first = upd.Body.Instructions[0];
            Prepend(upd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPlayer),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fStart),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSelCol),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        MethodDefinition iiAwake = EnsureLifecycleMethod(module, ii, "Awake");
        if (!HasCallTo(iiAwake, "NotifyInteractItemAwake"))
        {
            MethodReference notify = MakeCompat(compat, "NotifyInteractItemAwake", module.TypeSystem.Void);
            Instruction first = iiAwake.Body.Instructions[0];
            Prepend(iiAwake,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Call, notify));
            sites++;
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: InteractAction + InteractItem (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 8. CanvasIdleDisabler

    static int PatchCanvasIdle(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition cid = module.GetType("CanvasIdleDisabler");
        if (cid == null) { errors.Add("VitaArenaScriptCuts: CanvasIdleDisabler not found"); return 0; }
        MethodDefinition late = cid.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
        MethodDefinition onDis = cid.Methods.FirstOrDefault(m => m.Name == "OnDisable" && !m.HasParameters && m.HasBody);
        FieldDefinition fCanvas = cid.Fields.FirstOrDefault(f => f.Name == "canvas");
        if (late == null || onDis == null || fCanvas == null)
        {
            errors.Add("VitaArenaScriptCuts: CanvasIdleDisabler missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(cid, "_rubCanvasIdleCache", module.TypeSystem.Object, false);
        FieldReference flag = MakeCompatBool(module, compat, "s_CanvasIdle");
        int sites = 0;

        if (!HasCallTo(late, "HandleCanvasIdleLateUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "HandleCanvasIdleLateUpdate", module.TypeSystem.Void,
                cid, fCanvas.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = late.Body.Instructions[0];
            Prepend(late,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCanvas),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onDis, "ResetCanvasIdleCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetCanvasIdleCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onDis.Body.Instructions[0];
            Prepend(onDis,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: CanvasIdleDisabler (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ Assembly-CSharp-firstpass: BezierCurve + _2dxFX_Liquid

    static int PatchBezierCurve(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition bc = module.GetType("BezierCurve");
        if (bc == null) { errors.Add("VitaArenaScriptCuts: BezierCurve not found"); return 0; }
        MethodDefinition getPt = bc.Methods.FirstOrDefault(m =>
            m.Name == "GetPointAt" && m.Parameters.Count == 1 &&
            m.Parameters[0].ParameterType.FullName == "System.Single" && m.HasBody);
        MethodDefinition ensureLen = bc.Methods.FirstOrDefault(m =>
            m.Name == "EnsureLengthsCalculated" && !m.HasParameters && m.HasBody);
        FieldDefinition fPoints = bc.Fields.FirstOrDefault(f => f.Name == "points");
        FieldDefinition fSegs = bc.Fields.FirstOrDefault(f => f.Name == "_segmentLengths");
        FieldDefinition fLen = bc.Fields.FirstOrDefault(f => f.Name == "_length");
        FieldDefinition fClose = bc.Fields.FirstOrDefault(f => f.Name == "_close");
        FieldDefinition fLock = bc.Fields.FirstOrDefault(f => f.Name == "lockLength");
        if (getPt == null || ensureLen == null || fPoints == null || fSegs == null || fLen == null || fClose == null || fLock == null)
        {
            errors.Add("VitaArenaScriptCuts: BezierCurve missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(bc, "_rubBezierCache", module.TypeSystem.Object, false);
        FieldReference flag = MakeCompatBool(module, compat, "s_AroundPoint");
        int sites = 0;

        if (!HasCallTo(getPt, "TryBezierGetPointAt"))
        {
            TypeReference vec3Type = getPt.ReturnType;
            ExpandShortBranches(getPt.Body);
            getPt.Body.InitLocals = true;
            var outPos = new VariableDefinition(vec3Type);
            getPt.Body.Variables.Add(outPos);

            MethodReference fn = MakeCompat(compat, "TryBezierGetPointAt", module.TypeSystem.Boolean,
                bc,
                module.TypeSystem.Single,
                fPoints.FieldType,
                fSegs.FieldType,
                module.TypeSystem.Single,
                module.TypeSystem.Boolean,
                module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Object),
                new ByReferenceType(vec3Type));

            Instruction first = getPt.Body.Instructions[0];
            Prepend(getPt,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_1),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPoints),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSegs),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLen),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fClose),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLock),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Ldloca, outPos),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldloc, outPos),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        // BezierCurve.EnsureLengthsCalculated: sync parked BezierPoint positions on demand before dirty check.
        if (!HasCallTo(ensureLen, "SyncCurvePointsIfClean"))
        {
            MethodReference syncFn = MakeCompat(compat, "SyncCurvePointsIfClean", module.TypeSystem.Void,
                bc,
                fPoints.FieldType,
                module.TypeSystem.Boolean,
                new ByReferenceType(module.TypeSystem.Object));
            Instruction first = ensureLen.Body.Instructions[0];
            Prepend(ensureLen,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPoints),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLock),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, syncFn));
            sites++;
        }

        // BezierPoint.Update: sync once and park when owned by curve.points (on-demand sync checks moved points).
        TypeDefinition bp = module.GetType("BezierPoint");
        MethodDefinition bpUpd = bp == null ? null : bp.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        FieldDefinition fBpCurve = bp == null ? null : bp.Fields.FirstOrDefault(f => f.Name == "_curve");
        FieldDefinition fBpLastPos = bp == null ? null : bp.Fields.FirstOrDefault(f => f.Name == "lastPosition");
        if (bp == null || bpUpd == null || fBpCurve == null || fBpLastPos == null)
        {
            errors.Add("VitaArenaScriptCuts: BezierPoint.Update/_curve/lastPosition missing");
        }
        else if (!HasCallTo(bpUpd, "HandleBezierPointUpdate"))
        {
            MethodReference bpFn = MakeCompat(compat, "HandleBezierPointUpdate", module.TypeSystem.Void,
                bp,
                fBpCurve.FieldType,
                new ByReferenceType(fBpLastPos.FieldType));
            Instruction first = bpUpd.Body.Instructions[0];
            Prepend(bpUpd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fBpCurve),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fBpLastPos),
                Instruction.Create(OpCodes.Call, bpFn),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: BezierCurve + BezierPoint (" + sites + ")");
        return sites;
    }

    static int PatchLiquidFx(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition liq = module.GetType("_2dxFX_Liquid");
        if (liq == null) { errors.Add("VitaArenaScriptCuts: _2dxFX_Liquid not found"); return 0; }
        MethodDefinition upd = liq.Methods.FirstOrDefault(m => m.Name == "Update" && !m.HasParameters && m.HasBody);
        MethodDefinition onEn = liq.Methods.FirstOrDefault(m => m.Name == "OnEnable" && !m.HasParameters && m.HasBody);
        FieldDefinition fSr = liq.Fields.FirstOrDefault(f => f.Name == "CanvasSpriteRenderer");
        if (upd == null || onEn == null || fSr == null)
        {
            errors.Add("VitaArenaScriptCuts: _2dxFX_Liquid missing expected members");
            return 0;
        }

        FieldDefinition cacheField = EnsureNonSerializedField(liq, "_rubLiquidCache", module.TypeSystem.Object, false);
        FieldReference flag = MakeCompatBool(module, compat, "s_LiquidFx");
        int sites = 0;

        if (!HasCallTo(upd, "TryLiquidFastUpdate"))
        {
            MethodReference fn = MakeCompat(compat, "TryLiquidFastUpdate", module.TypeSystem.Boolean,
                liq, fSr.FieldType, new ByReferenceType(module.TypeSystem.Object));
            Instruction first = upd.Body.Instructions[0];
            Prepend(upd,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSr),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                Instruction.Create(OpCodes.Call, fn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            sites++;
        }

        if (!HasCallTo(onEn, "ResetLiquidCache"))
        {
            MethodReference reset = MakeCompat(compat, "ResetLiquidCache", module.TypeSystem.Void, module.TypeSystem.Object);
            Instruction first = onEn.Body.Instructions[0];
            Prepend(onEn,
                Instruction.Create(OpCodes.Ldsfld, flag),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, cacheField),
                Instruction.Create(OpCodes.Call, reset));
            sites++;
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: _2dxFX_Liquid (" + sites + ")");
        return sites;
    }

    static int RewriteMaterialStringSetters(
        ModuleDefinition module,
        TypeReference compat,
        MethodDefinition method,
        int expectedCount,
        MethodReference fnFloat,
        MethodReference fnTex,
        MethodReference fnVec,
        MethodReference fnMat,
        List<string> errors)
    {
        if (method == null || !method.HasBody) return 0;
        int replaced = 0;
        int already = 0;
        foreach (Instruction ins in method.Body.Instructions)
        {
            if (ins.OpCode != OpCodes.Callvirt && ins.OpCode != OpCodes.Call) continue;
            var mr = ins.Operand as MethodReference;
            if (mr == null || mr.DeclaringType == null) continue;
            if (ins.OpCode == OpCodes.Call &&
                mr.DeclaringType.FullName == CompatType &&
                (mr.Name == "SetMaterialFloatCached" || mr.Name == "SetMaterialTextureCached" ||
                 mr.Name == "SetMaterialVectorCached" || mr.Name == "SetMaterialMatrixCached"))
            {
                already++;
                continue;
            }
            if (mr.DeclaringType.FullName != "UnityEngine.Material") continue;
            if (mr.Parameters.Count != 2 || mr.Parameters[0].ParameterType.FullName != "System.String") continue;
            string p1 = mr.Parameters[1].ParameterType.FullName;
            MethodReference target = null;
            if (mr.Name == "SetFloat" && p1 == "System.Single") target = fnFloat;
            else if (mr.Name == "SetTexture" && p1 == "UnityEngine.Texture") target = fnTex;
            else if (mr.Name == "SetVector" && p1 == "UnityEngine.Vector4") target = fnVec;
            else if (mr.Name == "SetMatrix" && p1 == "UnityEngine.Matrix4x4") target = fnMat;
            if (target == null) continue;
            ins.OpCode = OpCodes.Call;
            ins.Operand = target;
            replaced++;
        }
        if (replaced + already != expectedCount)
        {
            errors.Add("VitaArenaScriptCuts: " + method.DeclaringType.Name + "." + method.Name +
                       " expected " + expectedCount + " Material string setters, got " + (replaced + already));
        }
        return replaced;
    }

    static int PatchFirstpassPropIdCache(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference matType = FindTypeRef(module, "UnityEngine", "Material");
        TypeReference texType = FindTypeRef(module, "UnityEngine", "Texture");
        TypeReference vec4Type = FindTypeRef(module, "UnityEngine", "Vector4");
        TypeReference mat4Type = FindTypeRef(module, "UnityEngine", "Matrix4x4");
        if (matType == null || texType == null || vec4Type == null || mat4Type == null)
        {
            errors.Add("VitaArenaScriptCuts: Material/Texture/Vector4/Matrix4x4 type refs missing in firstpass");
            return 0;
        }
        MethodReference fnFloat = MakeCompat(compat, "SetMaterialFloatCached", module.TypeSystem.Void, matType, module.TypeSystem.String, module.TypeSystem.Single);
        MethodReference fnTex = MakeCompat(compat, "SetMaterialTextureCached", module.TypeSystem.Void, matType, module.TypeSystem.String, texType);
        MethodReference fnVec = MakeCompat(compat, "SetMaterialVectorCached", module.TypeSystem.Void, matType, module.TypeSystem.String, vec4Type);
        MethodReference fnMat = MakeCompat(compat, "SetMaterialMatrixCached", module.TypeSystem.Void, matType, module.TypeSystem.String, mat4Type);

        int sites = 0;
        TypeDefinition ac = module.GetType("AmplifyColorBase");
        if (ac == null)
        {
            errors.Add("VitaArenaScriptCuts: AmplifyColorBase not found");
        }
        else
        {
            MethodDefinition onRender = ac.Methods.FirstOrDefault(m => m.Name == "OnRenderImage" && m.HasBody);
            MethodDefinition updVols = ac.Methods.FirstOrDefault(m => m.Name == "UpdateVolumes" && m.HasBody);
            if (onRender == null || updVols == null)
                errors.Add("VitaArenaScriptCuts: AmplifyColorBase missing OnRenderImage/UpdateVolumes");
            else
            {
                sites += RewriteMaterialStringSetters(module, compat, onRender, 23, fnFloat, fnTex, fnVec, fnMat, errors);
                sites += RewriteMaterialStringSetters(module, compat, updVols, 4, fnFloat, fnTex, fnVec, fnMat, errors);
            }
        }

        TypeDefinition uim = module.GetType("UIMaterialModifier");
        if (uim == null)
        {
            errors.Add("VitaArenaScriptCuts: UIMaterialModifier not found");
        }
        else
        {
            MethodDefinition apply = uim.Methods.FirstOrDefault(m => m.Name == "ApplyMaterialProperties" && m.HasBody);
            if (apply == null)
                errors.Add("VitaArenaScriptCuts: UIMaterialModifier.ApplyMaterialProperties not found");
            else
                sites += RewriteMaterialStringSetters(module, compat, apply, 9, fnFloat, fnTex, fnVec, fnMat, errors);
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: firstpass PropertyToID cache (" + sites + ")");
        return sites;
    }

    static int PatchMainPropIdCache(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference matType = FindTypeRef(module, "UnityEngine", "Material");
        TypeReference texType = FindTypeRef(module, "UnityEngine", "Texture");
        TypeReference vec4Type = FindTypeRef(module, "UnityEngine", "Vector4");
        TypeReference mat4Type = FindTypeRef(module, "UnityEngine", "Matrix4x4");
        if (matType == null || vec4Type == null)
        {
            errors.Add("VitaArenaScriptCuts: Material/Vector4 type refs missing in Assembly-CSharp");
            return 0;
        }
        MethodReference fnFloat = MakeCompat(compat, "SetMaterialFloatCached", module.TypeSystem.Void, matType, module.TypeSystem.String, module.TypeSystem.Single);
        MethodReference fnTex = texType != null ? MakeCompat(compat, "SetMaterialTextureCached", module.TypeSystem.Void, matType, module.TypeSystem.String, texType) : null;
        MethodReference fnVec = MakeCompat(compat, "SetMaterialVectorCached", module.TypeSystem.Void, matType, module.TypeSystem.String, vec4Type);
        MethodReference fnMat = mat4Type != null ? MakeCompat(compat, "SetMaterialMatrixCached", module.TypeSystem.Void, matType, module.TypeSystem.String, mat4Type) : null;

        int sites = 0;
        string[] targetTypes =
        {
            "SetDissolveFX",
            "SetSpriteDetailToMaterial",
            "SetMaterialEmissionAlphaByTarget_forEmissionMat",
            "ShineMaterialAnimation",
        };
        string[] targetMethods =
        {
            "Update",
            "LateUpdate",
            "LateUpdate",
            "Update",
        };
        int[] expectedCounts = { 2, 3, 2, 1 };
        for (int i = 0; i < targetTypes.Length; i++)
        {
            TypeDefinition t = module.GetType(targetTypes[i]);
            MethodDefinition m = t == null ? null : t.Methods.FirstOrDefault(x => x.Name == targetMethods[i] && !x.HasParameters && x.HasBody);
            if (m == null)
            {
                errors.Add("VitaArenaScriptCuts: " + targetTypes[i] + "." + targetMethods[i] + " not found");
                continue;
            }
            sites += RewriteMaterialStringSetters(module, compat, m, expectedCounts[i], fnFloat, fnTex, fnVec, fnMat, errors);
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: main PropertyToID cache (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ 9. USprite & SetUSpriteByAnotherSpriteRenderer

    static int PatchUSprite(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        FieldReference flag = MakeCompatBool(module, compat, "s_USprite");

        TypeDefinition us = module.GetType("USprite");
        if (us == null)
        {
            errors.Add("VitaArenaScriptCuts: USprite not found");
        }
        else
        {
            MethodDefinition setSprite = us.Methods.FirstOrDefault(m => m.Name == "set_sprite" && m.Parameters.Count == 1 && m.HasBody);
            MethodDefinition updVert = us.Methods.FirstOrDefault(m => m.Name == "UpdateVertex" && !m.HasParameters && m.HasBody);
            MethodDefinition updMesh = us.Methods.FirstOrDefault(m => m.Name == "UpdateMeshAndUV" && !m.HasParameters && m.HasBody);
            MethodDefinition updCol = us.Methods.FirstOrDefault(m => m.Name == "UpdateVertexColor" && !m.HasParameters && m.HasBody);
            MethodDefinition late = us.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);

            FieldDefinition fSprite = us.Fields.FirstOrDefault(f => f.Name == "m_Sprite");
            FieldDefinition fPrevSprite = us.Fields.FirstOrDefault(f => f.Name == "__Sprite");
            FieldDefinition fBlock = us.Fields.FirstOrDefault(f => f.Name == "m_Block");
            FieldDefinition fMr = us.Fields.FirstOrDefault(f => f.Name == "m_MeshRenderer");
            FieldDefinition fMf = us.Fields.FirstOrDefault(f => f.Name == "m_MeshFilter");
            FieldDefinition fMat = us.Fields.FirstOrDefault(f => f.Name == "m_Material");
            FieldDefinition fCol = us.Fields.FirstOrDefault(f => f.Name == "m_Color");
            FieldDefinition fPrevCol = us.Fields.FirstOrDefault(f => f.Name == "__color");
            FieldDefinition fSkewX = us.Fields.FirstOrDefault(f => f.Name == "m_skewX");
            FieldDefinition fPrevSkewX = us.Fields.FirstOrDefault(f => f.Name == "__skiewX");
            FieldDefinition fSkewY = us.Fields.FirstOrDefault(f => f.Name == "m_skewY");
            FieldDefinition fPrevSkewY = us.Fields.FirstOrDefault(f => f.Name == "__skewY");
            FieldDefinition fPivot = us.Fields.FirstOrDefault(f => f.Name == "m_Pivot");
            FieldDefinition fPrevPivot = us.Fields.FirstOrDefault(f => f.Name == "__m_Pivot");
            FieldDefinition fRotPersp = us.Fields.FirstOrDefault(f => f.Name == "m_RotatePerspective");
            FieldDefinition fPrevRotPersp = us.Fields.FirstOrDefault(f => f.Name == "__RotatePerspective");
            FieldDefinition fPerspRange = us.Fields.FirstOrDefault(f => f.Name == "m_PerspectiveRange");
            FieldDefinition fPrevPerspRange = us.Fields.FirstOrDefault(f => f.Name == "__PerspectiveRange");
            FieldDefinition fMesh = us.Fields.FirstOrDefault(f => f.Name == "m_Mesh");
            FieldDefinition fVertDirty = us.Fields.FirstOrDefault(f => f.Name == "m_VertexIsDirty");
            FieldDefinition fColDirty = us.Fields.FirstOrDefault(f => f.Name == "m_ColorIsDirty");
            FieldDefinition fRotX = us.Fields.FirstOrDefault(f => f.Name == "m_RotateX");
            FieldDefinition fRotY = us.Fields.FirstOrDefault(f => f.Name == "m_RotateY");

            if (setSprite == null || updVert == null || updMesh == null || updCol == null || late == null ||
                fSprite == null || fPrevSprite == null || fBlock == null || fMr == null || fMf == null ||
                fMat == null || fCol == null || fPrevCol == null || fSkewX == null || fPrevSkewX == null ||
                fSkewY == null || fPrevSkewY == null || fPivot == null || fPrevPivot == null ||
                fRotPersp == null || fPrevRotPersp == null || fPerspRange == null || fPrevPerspRange == null ||
                fMesh == null || fVertDirty == null || fColDirty == null || fRotX == null || fRotY == null)
            {
                errors.Add("VitaArenaScriptCuts: USprite missing expected members");
            }
            else
            {
                FieldDefinition cacheField = EnsureNonSerializedField(us, "_rubUSpriteCache", module.TypeSystem.Object, false);

                if (!HasCallTo(setSprite, "HandleUSpriteSetSprite"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleUSpriteSetSprite", module.TypeSystem.Void,
                        us,
                        fSprite.FieldType,
                        new ByReferenceType(fSprite.FieldType),
                        new ByReferenceType(fPrevSprite.FieldType),
                        new ByReferenceType(fBlock.FieldType),
                        new ByReferenceType(fMr.FieldType),
                        new ByReferenceType(fMf.FieldType),
                        new ByReferenceType(fMesh.FieldType),
                        fPivot.FieldType,
                        module.TypeSystem.Single,
                        module.TypeSystem.Single,
                        module.TypeSystem.Boolean,
                        module.TypeSystem.Single,
                        fCol.FieldType,
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = setSprite.Body.Instructions[0];
                    Prepend(setSprite,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_1),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fBlock),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMr),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMf),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMesh),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPivot),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fRotPersp),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPerspRange),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCol),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fVertDirty),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fColDirty),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }

                if (!HasCallTo(updVert, "HandleUSpriteUpdateVertex"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleUSpriteUpdateVertex", module.TypeSystem.Void,
                        us,
                        fSprite.FieldType,
                        fMesh.FieldType,
                        fPivot.FieldType,
                        module.TypeSystem.Single,
                        module.TypeSystem.Single,
                        module.TypeSystem.Boolean,
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = updVert.Body.Instructions[0];
                    Prepend(updVert,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fMesh),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPivot),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fRotPersp),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPerspRange),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }

                if (!HasCallTo(updMesh, "HandleUSpriteUpdateMeshAndUV"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleUSpriteUpdateMeshAndUV", fMesh.FieldType,
                        us,
                        fSprite.FieldType,
                        fMesh.FieldType,
                        new ByReferenceType(fMf.FieldType),
                        fPivot.FieldType,
                        module.TypeSystem.Single,
                        module.TypeSystem.Single,
                        module.TypeSystem.Boolean,
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = updMesh.Body.Instructions[0];
                    Prepend(updMesh,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0), // receiver for stfld m_Mesh
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fMesh),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMf),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPivot),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fRotPersp),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPerspRange),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Stfld, fMesh),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }

                if (!HasCallTo(updCol, "HandleUSpriteUpdateVertexColor"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleUSpriteUpdateVertexColor", module.TypeSystem.Void,
                        fMesh.FieldType,
                        fCol.FieldType,
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = updCol.Body.Instructions[0];
                    Prepend(updCol,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fMesh),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCol),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }

                if (!HasCallTo(late, "HandleUSpriteLateUpdate"))
                {
                    MethodReference fn = MakeCompat(compat, "HandleUSpriteLateUpdate", module.TypeSystem.Void,
                        us,
                        new ByReferenceType(fSprite.FieldType),
                        new ByReferenceType(fPrevSprite.FieldType),
                        new ByReferenceType(fBlock.FieldType),
                        new ByReferenceType(fMr.FieldType),
                        new ByReferenceType(fMf.FieldType),
                        fMat.FieldType,
                        fCol.FieldType,
                        new ByReferenceType(fPrevCol.FieldType),
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Single),
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(fPivot.FieldType),
                        new ByReferenceType(fPrevPivot.FieldType),
                        module.TypeSystem.Boolean,
                        new ByReferenceType(module.TypeSystem.Boolean),
                        module.TypeSystem.Single,
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(fMesh.FieldType),
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Boolean),
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Single),
                        new ByReferenceType(module.TypeSystem.Object));
                    Instruction first = late.Body.Instructions[0];
                    Prepend(late,
                        Instruction.Create(OpCodes.Ldsfld, flag),
                        Instruction.Create(OpCodes.Brfalse, first),
                        Instruction.Create(OpCodes.Ldarg_0),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevSprite),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fBlock),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMr),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMf),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fMat),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fCol),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevCol),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevSkewX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevSkewY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPivot),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevPivot),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fRotPersp),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevRotPersp),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPerspRange),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPrevPerspRange),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fMesh),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fVertDirty),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fColDirty),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fRotX),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fRotY),
                        Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                        Instruction.Create(OpCodes.Call, fn),
                        Instruction.Create(OpCodes.Ret));
                    sites++;
                }
            }
        }

        TypeDefinition sub = module.GetType("SetUSpriteByAnotherSpriteRenderer");
        if (sub == null)
        {
            errors.Add("VitaArenaScriptCuts: SetUSpriteByAnotherSpriteRenderer not found");
        }
        else
        {
            MethodDefinition late = sub.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters && m.HasBody);
            FieldDefinition fUs = sub.Fields.FirstOrDefault(f => f.Name == "uSprite");
            FieldDefinition fIsPl = sub.Fields.FirstOrDefault(f => f.Name == "isPlayer");
            FieldDefinition fTarget = sub.Fields.FirstOrDefault(f => f.Name == "target");
            FieldDefinition fOrigScale = sub.Fields.FirstOrDefault(f => f.Name == "originScale");
            FieldDefinition fPosTarget = sub.Fields.FirstOrDefault(f => f.Name == "positionTarget");
            FieldDefinition fSkewX = sub.Fields.FirstOrDefault(f => f.Name == "skewX");
            FieldDefinition fOrigW = sub.Fields.FirstOrDefault(f => f.Name == "originWidth");
            if (late == null || fUs == null || fIsPl == null || fTarget == null ||
                fOrigScale == null || fPosTarget == null || fSkewX == null || fOrigW == null)
            {
                errors.Add("VitaArenaScriptCuts: SetUSpriteByAnotherSpriteRenderer missing expected members");
            }
            else if (!HasCallTo(late, "HandleSetUSpriteByAnotherLateUpdate"))
            {
                FieldDefinition cacheField = EnsureNonSerializedField(sub, "_rubSetUSpriteCache", module.TypeSystem.Object, false);
                MethodReference fn = MakeCompat(compat, "HandleSetUSpriteByAnotherLateUpdate", module.TypeSystem.Void,
                    sub,
                    new ByReferenceType(fUs.FieldType),
                    module.TypeSystem.Boolean,
                    new ByReferenceType(fTarget.FieldType),
                    fOrigScale.FieldType,
                    new ByReferenceType(fPosTarget.FieldType),
                    module.TypeSystem.Single,
                    module.TypeSystem.Single,
                    new ByReferenceType(module.TypeSystem.Object));
                Instruction first = late.Body.Instructions[0];
                Prepend(late,
                    Instruction.Create(OpCodes.Ldsfld, flag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fUs),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fIsPl),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fTarget),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigScale),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fPosTarget),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fSkewX),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOrigW),
                    Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
                    Instruction.Create(OpCodes.Call, fn),
                    Instruction.Create(OpCodes.Ret));
                sites++;
            }
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: USprite + SetUSpriteByAnotherSpriteRenderer (" + sites + ")");
        return sites;
    }

    // ------------------------------------------------------------ Cinemachine.dll

    static int PatchCinemachine(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        int sites = 0;
        MethodReference fastPlaying = MakeCompat(compat, "FastIsPlaying", module.TypeSystem.Boolean);

        // 1. Replace Application.get_isPlaying() across Cinemachine.dll
        int playingSites = 0;
        foreach (TypeDefinition t in module.GetTypes())
        {
            foreach (MethodDefinition m in t.Methods)
            {
                if (!m.HasBody) continue;
                foreach (Instruction ins in m.Body.Instructions)
                {
                    var mr = ins.Operand as MethodReference;
                    if (ins.OpCode == OpCodes.Call && mr != null &&
                        mr.Name == "get_isPlaying" && mr.DeclaringType.FullName == "UnityEngine.Application")
                    {
                        ins.Operand = fastPlaying;
                        playingSites++;
                    }
                }
            }
        }
        sites += playingSites;

        // 2. CinemachineBrain.PushStateToUnityCamera constant lens write-on-change
        TypeDefinition brain = module.GetType("Cinemachine.CinemachineBrain");
        if (brain == null)
        {
            errors.Add("VitaArenaScriptCuts: CinemachineBrain not found");
        }
        else
        {
            MethodDefinition push = brain.Methods.FirstOrDefault(m => m.Name == "PushStateToUnityCamera" && m.HasBody);
            if (push == null)
            {
                errors.Add("VitaArenaScriptCuts: CinemachineBrain.PushStateToUnityCamera not found");
            }
            else if (!HasCallTo(push, "SetCmNearClip"))
            {
                TypeReference camType = FindTypeRef(module, "UnityEngine", "Camera");
                TypeReference vec2Type = FindTypeRef(module, "UnityEngine", "Vector2");
                if (camType == null || vec2Type == null)
                {
                    errors.Add("VitaArenaScriptCuts: Camera/Vector2 type ref not found in Cinemachine");
                }
                else
                {
                    MethodReference fnNear = MakeCompat(compat, "SetCmNearClip", module.TypeSystem.Void, camType, module.TypeSystem.Single, brain);
                    MethodReference fnFar = MakeCompat(compat, "SetCmFarClip", module.TypeSystem.Void, camType, module.TypeSystem.Single, brain);
                    MethodReference fnShift = MakeCompat(compat, "SetCmLensShift", module.TypeSystem.Void, camType, vec2Type, brain);
                    MethodReference fnPhys = MakeCompat(compat, "SetCmUsePhysical", module.TypeSystem.Void, camType, module.TypeSystem.Boolean, brain);

                    ExpandShortBranches(push.Body);
                    ILProcessor il = push.Body.GetILProcessor();
                    List<Instruction> list = push.Body.Instructions.ToList();
                    int lensSites = 0;
                    for (int i = 0; i < list.Count; i++)
                    {
                        Instruction ins = list[i];
                        var mr = ins.Operand as MethodReference;
                        if (ins.OpCode != OpCodes.Callvirt || mr == null || mr.DeclaringType.FullName != "UnityEngine.Camera")
                            continue;
                        MethodReference target = null;
                        if (mr.Name == "set_nearClipPlane") target = fnNear;
                        else if (mr.Name == "set_farClipPlane") target = fnFar;
                        else if (mr.Name == "set_lensShift") target = fnShift;
                        else if (mr.Name == "set_usePhysicalProperties") target = fnPhys;
                        if (target == null) continue;

                        il.InsertBefore(ins, Instruction.Create(OpCodes.Ldarg_0));
                        ins.OpCode = OpCodes.Call;
                        ins.Operand = target;
                        lensSites++;
                    }
                    if (lensSites != 4)
                        errors.Add("VitaArenaScriptCuts: PushStateToUnityCamera expected 4 lens sites, got " + lensSites);
                    sites += lensSites;
                }
            }
        }

        if (sites > 0) log.Add("VITAARENASCRIPT: Cinemachine (" + sites + ", isPlaying=" + playingSites + ")");
        return sites;
    }

    static bool DerivesFromTypeName(TypeDefinition td, string baseName)
    {
        TypeReference cur = td != null ? td.BaseType : null;
        int guard = 0;
        while (cur != null && guard++ < 16)
        {
            if (cur.Name == baseName) return true;
            TypeDefinition resolved = cur as TypeDefinition;
            if (resolved == null)
            {
                try { resolved = cur.Resolve(); }
                catch { break; }
            }
            cur = resolved != null ? resolved.BaseType : null;
        }
        return false;
    }
}
