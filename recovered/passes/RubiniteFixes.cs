// Rubinite-specific IL bug fixes, UniTask generic trimming, and main-thread lock elision (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/MainMem.cs (TrimUniTaskRecursion, TrimUniTaskWhenAll)
//   - tools/downgrade/rewriter/Locks.cs (ElideMainThreadLocks)
//   - tools/downgrade/rewriter/Bugs.cs (TalkNodeListenerFirst, RouteForceFriction)
//   - tools/downgrade/rewriter/Menus.cs (PlotWalkArrives)
//
// Dispatches automatically based on the types present in `module`:
//   - UniTask.dll:         TrimUniTaskRecursion + TrimUniTaskWhenAll
//   - PugTool.dll /
//     InControl.dll:       ElideMainThreadLocks
//   - Assembly-CSharp.dll: TalkNodeListenerFirst + RouteForceFriction + PlotWalkArrives
//   - Cinemachine.dll:     StripCinemachineOptional + CinemachineTimelineShots

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class RubiniteFixes
{
    public const string CompatAssembly = "RubCompat";

    static readonly string[][] MainThreadLocks =
    {
        new[] { "PugTool.Unity.Singleton.SingletonPrefab`1", "get_Instance" },
        new[] { "PugTool.Unity.Singleton.Singleton`1", "get_Instance" },
        new[] { "PugTool.Unity.Singleton.SingletonMonoBehavior`1", "get_Instance" },
        new[] { "PugTool.Unity.Singleton.SingletonMonoBehavior`1", "get_IsTheSingleton" },
        new[] { "PugTool.Unity.Singleton.SingletonMonoBehavior`1", "get_IsNotTheSingleton" },
        new[] { "PugTool.Unity.Singleton.SingletonMonoBehavior`1", "OnDestroy" },
        new[] { "PugTool.Unity.Singleton.SingletonResource`1", "get_Instance" },
        new[] { "PugTool.Unity.Singleton.SingletonBehaviour`1", "get_Instance" },
        new[] { "InControl.SingletonMonoBehavior`1", "get_Instance" },
        new[] { "InControl.SingletonMonoBehavior`1", "get_IsTheSingleton" },
        new[] { "InControl.SingletonMonoBehavior`1", "get_IsNotTheSingleton" },
        new[] { "InControl.SingletonMonoBehavior`1", "OnDestroy" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        sites += TrimUniTaskRecursion(module, log, errors);
        sites += TrimUniTaskWhenAll(module, log, errors);
        sites += ElideMainThreadLocks(module, log, errors);
        sites += TalkNodeListenerFirst(module, log, errors);
        sites += RouteForceFriction(module, log, errors);
        sites += PlotWalkArrives(module, log, errors);
        sites += StripCinemachineOptional(module, log, errors);
        sites += CinemachineTimelineShots(module, log, errors);
        sites += InstallPostFx(module, log, errors);
        sites += InstallCompat(module, "RubVideo", log, errors);
        sites += InstallCompat(module, "TimelineFmod", log, errors);
        sites += AttackSwingSound(module, log, errors);
        sites += SkipWarmSaveMenu(module, log, errors);
        return sites;
    }

    // Prepends RubCompat.<type>.Install() to ApplicationCore.Awake (RubVideo: the VideoPlayer stand-in's stills table
    // and driver, recovered/compat/RubVideo.cs).
    public static int InstallCompat(ModuleDefinition module, string typeName, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) return 0;
        MethodDefinition awake = core.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("InstallCompat: ApplicationCore.Awake not found");
            return 0;
        }
        foreach (Instruction i in awake.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == "Install" && mr.DeclaringType.Name == typeName)
            {
                log.Add("FIXES InstallCompat: ApplicationCore.Awake already calls " + typeName + ".Install");
                return 0;
            }
        }
        var install = new MethodReference("Install", module.TypeSystem.Void, FindOrMakeCompatType(module, typeName)) { HasThis = false };
        ExpandShortBranches(awake.Body);
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("FIXES InstallCompat: " + typeName + ".Install() prepended to ApplicationCore.Awake");
        return 1;
    }

    // Prepends RubCompat.PostFx.Install() to ApplicationCore.Awake: the post-processing replacement's platform switch
    // and the game's own effects (recovered/compat/PostFx.cs), set before the first camera draws.
    public static int InstallPostFx(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) return 0;
        MethodDefinition awake = core.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("InstallPostFx: ApplicationCore.Awake not found");
            return 0;
        }
        var head = awake.Body.Instructions;
        if (head.Count >= 1 && head[0].OpCode == OpCodes.Call && head[0].Operand is MethodReference &&
            ((MethodReference)head[0].Operand).Name == "Install" &&
            ((MethodReference)head[0].Operand).DeclaringType.Name == "PostFx")
        {
            log.Add("FIXES InstallPostFx: ApplicationCore.Awake already calls PostFx.Install");
            return 0;
        }
        TypeReference postFx = FindOrMakeCompatType(module, "PostFx");
        var install = new MethodReference("Install", module.TypeSystem.Void, postFx) { HasThis = false };
        ExpandShortBranches(awake.Body);
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("FIXES InstallPostFx: prepended PostFx.Install() to ApplicationCore.Awake");
        return 1;
    }

    // Prepends RubCompat.TimelineCameras.BrainUpdate(this) to CinemachineBrain.ManualUpdate: Radical doesn't run
    // the CinemachineTrack's mixer playable, so the brain takes the playing timelines' shots as its camera override
    // itself, just before it picks its camera.
    public static int CinemachineTimelineShots(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition brain = module.GetType("Cinemachine.CinemachineBrain");
        if (brain == null) return 0;
        MethodDefinition update = brain.Methods.SingleOrDefault(m => m.Name == "ManualUpdate" && !m.HasParameters && m.HasBody);
        if (update == null)
        {
            errors.Add("CinemachineTimelineShots: CinemachineBrain.ManualUpdate not found");
            return 0;
        }
        // Already there (the pass ran on this module before): nothing to add.
        var head = update.Body.Instructions;
        if (head.Count >= 2 && head[1].OpCode == OpCodes.Call && head[1].Operand is MethodReference &&
            ((MethodReference)head[1].Operand).Name == "BrainUpdate" &&
            ((MethodReference)head[1].Operand).DeclaringType.Name == "TimelineCameras")
        {
            log.Add("FIXES CinemachineTimelineShots: CinemachineBrain.ManualUpdate already calls TimelineCameras.BrainUpdate");
            return 0;
        }
        TypeReference cameras = FindOrMakeCompatType(module, "TimelineCameras");
        var step = new MethodReference("BrainUpdate", module.TypeSystem.Void, cameras) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));

        ExpandShortBranches(update.Body);
        ILProcessor il = update.Body.GetILProcessor();
        Instruction first = update.Body.Instructions[0];
        il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
        il.InsertBefore(first, il.Create(OpCodes.Call, step));
        log.Add("FIXES CinemachineTimelineShots: prepended TimelineCameras.BrainUpdate(this) to CinemachineBrain.ManualUpdate");
        return 1;
    }

    // Removes UniTask<T>.SuppressCancellationThrow() and UniTaskExtensions.Timeout/TimeoutWithoutException<T>,
    // which otherwise trigger infinite generic recursion UniTask<(bool, (bool, ...))> during AOT compilation.
    public static int TrimUniTaskRecursion(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition task = module.GetType("Cysharp.Threading.Tasks.UniTask`1");
        TypeDefinition extensions = module.GetType("Cysharp.Threading.Tasks.UniTaskExtensions");
        if (task == null || extensions == null) return 0;

        int count = 0;
        MethodDefinition suppress = task.Methods.SingleOrDefault(m => m.Name == "SuppressCancellationThrow" && !m.HasParameters);
        if (suppress != null) { task.Methods.Remove(suppress); count++; }

        TypeDefinition source = task.NestedTypes.SingleOrDefault(t => t.Name == "IsCanceledSource");
        if (source != null) { task.NestedTypes.Remove(source); count++; }

        foreach (MethodDefinition method in extensions.Methods
                     .Where(m => (m.Name == "Timeout" || m.Name == "TimeoutWithoutException") && m.HasGenericParameters).ToList())
        {
            CustomAttribute machine = method.CustomAttributes.FirstOrDefault(a => a.AttributeType.Name == "AsyncStateMachineAttribute");
            var machineType = machine == null ? null : machine.ConstructorArguments[0].Value as TypeReference;
            TypeDefinition nested = machineType == null ? null : extensions.NestedTypes.FirstOrDefault(t => t.Name == machineType.Name);
            if (nested != null)
            {
                extensions.NestedTypes.Remove(nested);
                count++;
            }
            extensions.Methods.Remove(method);
            count++;
        }

        if (count != 6)
            errors.Add("TrimUniTaskRecursion: UniTask is not the expected version (" + count + " of 6)");
        else
            log.Add("FIXES TrimUniTaskRecursion: removed " + count + " recursive generic members");
        return count;
    }

    // Removes unused 2..15-tuple WhenAll/WhenAny overloads, their promise classes, and ValueTuple GetAwaiter extensions.
    public static int TrimUniTaskWhenAll(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition task = module.GetType("Cysharp.Threading.Tasks.UniTask");
        TypeDefinition extensions = module.GetType("Cysharp.Threading.Tasks.UniTaskExtensions");
        if (task == null || extensions == null) return 0;

        Func<string, int> arity = name => int.Parse(name.Substring(name.IndexOf('`') + 1));
        var methods = task.Methods.Where(m =>
            (m.Name == "WhenAll" && m.GenericParameters.Count >= 2) ||
            (m.Name == "WhenAny" && m.GenericParameters.Count >= 3)).ToList();
        var promises = task.NestedTypes.Where(t =>
            (t.Name.StartsWith("WhenAllPromise`") && arity(t.Name) >= 2) ||
            (t.Name.StartsWith("WhenAnyPromise`") && arity(t.Name) >= 3)).ToList();
        var awaiters = extensions.Methods.Where(m =>
            m.Name == "GetAwaiter" && m.Parameters.Any(p => p.ParameterType.Name.StartsWith("ValueTuple`"))).ToList();

        if (methods.Count != 27 || promises.Count != 27 || awaiters.Count != 28)
        {
            errors.Add("TrimUniTaskWhenAll: unexpected UniTask version (" + methods.Count + " methods, " +
                       promises.Count + " promises, " + awaiters.Count + " awaiters)");
            return 0;
        }

        var gone = new HashSet<string>(methods.Concat(awaiters).Select(m => m.FullName));
        var goneTypes = new HashSet<string>();
        foreach (TypeDefinition promise in promises)
        {
            goneTypes.Add(promise.FullName);
            foreach (TypeDefinition nested in promise.NestedTypes) goneTypes.Add(nested.FullName);
        }

        foreach (MethodDefinition m in methods) task.Methods.Remove(m);
        foreach (TypeDefinition t in promises) task.NestedTypes.Remove(t);
        foreach (MethodDefinition m in awaiters) extensions.Methods.Remove(m);

        foreach (TypeDefinition type in module.GetTypes())
            foreach (MethodDefinition method in type.Methods.Where(m => m.HasBody))
                foreach (Instruction i in method.Body.Instructions)
                {
                    var member = i.Operand as MemberReference;
                    if (member == null) continue;
                    TypeReference declaring = member.DeclaringType != null ? member.DeclaringType.GetElementType() : member as TypeReference;
                    var mref = member as MethodReference;
                    MethodReference element = mref != null ? mref.GetElementMethod() : null;
                    bool named = (element != null && (element.DeclaringType == null || gone.Contains(element.FullName))) ||
                                 (declaring != null && !(declaring is GenericParameter) &&
                                  (goneTypes.Contains(declaring.FullName) || goneTypes.Any(t => t.EndsWith("/" + declaring.FullName))));
                    if (named)
                        errors.Add("TrimUniTaskWhenAll: " + type.FullName + "::" + method.Name + " still names " + member.FullName);
                }

        int count = methods.Count + promises.Count + awaiters.Count;
        log.Add("FIXES TrimUniTaskWhenAll: removed " + count + " tuple WhenAll/WhenAny/GetAwaiter items");
        return count;
    }

    // Rewrites Monitor.Enter(obj, ref lockTaken) in Unity main-thread-only singletons to RubCompat.Locks.Enter.
    public static int ElideMainThreadLocks(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int count = 0;
        MethodReference locksEnter = null;

        foreach (string[] entry in MainThreadLocks)
        {
            TypeDefinition type = module.GetType(entry[0]);
            if (type == null) continue;
            MethodDefinition method = type.Methods.SingleOrDefault(m => m.Name == entry[1] && !m.HasParameters && m.HasBody);
            if (method == null) continue;

            int enters = 0;
            foreach (Instruction ins in method.Body.Instructions)
            {
                var callee = ins.Operand as MethodReference;
                if (ins.OpCode.Code != Code.Call || callee == null || callee.DeclaringType.FullName != "System.Threading.Monitor")
                    continue;
                if (callee.Name == "Enter" && callee.Parameters.Count == 2)
                {
                    if (locksEnter == null)
                    {
                        TypeReference locksType = FindOrMakeCompatType(module, "Locks");
                        locksEnter = new MethodReference("Enter", module.TypeSystem.Void, locksType) { HasThis = false };
                        locksEnter.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));
                        locksEnter.Parameters.Add(new ParameterDefinition(new ByReferenceType(module.TypeSystem.Boolean)));
                    }
                    ins.Operand = locksEnter;
                    enters++;
                }
                else if (callee.Name == "Enter" || callee.Name == "TryEnter")
                {
                    errors.Add("ElideMainThreadLocks: " + entry[0] + "::" + entry[1] + " has unexpected lock form " + callee);
                }
            }

            if (enters != 1 && !(entry[1] == "OnDestroy" && enters == 0))
            {
                errors.Add("ElideMainThreadLocks: " + entry[0] + "::" + entry[1] + " has " + enters + " lock statements, expected 1");
                continue;
            }
            if (enters > 0)
            {
                log.Add("FIXES ElideMainThreadLocks: " + entry[0] + "::" + entry[1]);
                count += enters;
            }
        }
        return count;
    }

    // Swaps dialogueFrame.textBox.ShowText(text) and dialogueFrame.textBox.onTextShowed.AddListener(finishAction)
    // in TalkNode.Enter so short lines on slower frames cannot invoke onTextShowed before the listener is attached.
    public static int TalkNodeListenerFirst(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition talk = module.GetType("BehaviourTreeNode.DialogueNodes.TalkNode");
        if (talk == null) return 0;

        MethodDefinition enter = talk.Methods.SingleOrDefault(m => m.Name == "Enter" && !m.HasParameters && m.HasBody);
        if (enter == null) { errors.Add("TalkNodeListenerFirst: TalkNode.Enter not found"); return 0; }

        IList<Instruction> code = enter.Body.Instructions;
        int show = -1;
        for (int i = 0; i < code.Count; i++)
        {
            var called = code[i].Operand as MethodReference;
            if (code[i].OpCode == OpCodes.Callvirt && called != null && called.Name == "ShowText") { show = i; break; }
        }
        if (show < 5 || show + 7 >= code.Count)
        {
            errors.Add("TalkNodeListenerFirst: no ShowText call where expected in TalkNode.Enter");
            return 0;
        }

        var add = code[show + 7].Operand as MethodReference;
        var field = code[show + 4].Operand as FieldReference;
        if (add == null || add.Name != "AddListener" || field == null || field.Name != "onTextShowed" ||
            code[show - 5].OpCode != OpCodes.Ldarg_0 || code[show + 1].OpCode != OpCodes.Ldarg_0)
        {
            errors.Add("TalkNodeListenerFirst: ShowText is not followed by onTextShowed.AddListener");
            return 0;
        }

        var region = new List<Instruction>();
        for (int i = show - 5; i <= show + 7; i++) region.Add(code[i]);
        foreach (Instruction ins in code)
        {
            var target = ins.Operand as Instruction;
            var targets = ins.Operand as Instruction[];
            foreach (Instruction t in targets ?? (target == null ? new Instruction[0] : new[] { target }))
                if (region.IndexOf(t) > 0)
                {
                    errors.Add("TalkNodeListenerFirst: branch lands inside ShowText/AddListener region");
                    return 0;
                }
        }

        var swapped = region.Skip(6).Concat(region.Take(6)).Select(x => new KeyValuePair<OpCode, object>(x.OpCode, x.Operand)).ToList();
        for (int i = 0; i < region.Count; i++)
        {
            region[i].OpCode = swapped[i].Key;
            region[i].Operand = swapped[i].Value;
        }
        log.Add("FIXES TalkNodeListenerFirst: swapped ShowText and onTextShowed.AddListener in TalkNode.Enter");
        return 1;
    }

    // Rewrites Time.deltaTime in RigidbodyTopdown.Process to RubCompat.RubFixes.FrictionStep(this.friction),
    // clamping dt <= 1 / friction so knockback forces never reverse or explode on frames > 62.5 ms.
    public static int RouteForceFriction(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition topdown = module.GetType("RigidbodyTopdown");
        if (topdown == null) return 0;

        MethodDefinition process = topdown.Methods.SingleOrDefault(m => m.Name == "Process" && !m.HasParameters && m.HasBody);
        FieldDefinition friction = topdown.Fields.SingleOrDefault(f => f.Name == "friction");
        if (process == null || friction == null)
        {
            errors.Add("RouteForceFriction: RigidbodyTopdown.Process or friction field not found");
            return 0;
        }

        var reads = process.Body.Instructions.Where(i =>
            i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).Name == "get_deltaTime" &&
            ((MethodReference)i.Operand).DeclaringType.Name.EndsWith("Time")).ToList();
        if (reads.Count != 1)
        {
            errors.Add("RouteForceFriction: expected 1 Time.deltaTime read in RigidbodyTopdown.Process, found " + reads.Count);
            return 0;
        }

        TypeReference fixesType = FindOrMakeCompatType(module, "RubFixes");
        var step = new MethodReference("FrictionStep", module.TypeSystem.Single, fixesType) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));

        ExpandShortBranches(process.Body);
        ILProcessor il = process.Body.GetILProcessor();
        Instruction read = reads[0];
        // Replace in-place: keep `read` as the first instruction (ldarg.0) so branches to it still land cleanly.
        read.OpCode = OpCodes.Ldarg_0;
        read.Operand = null;
        Instruction ldFriction = il.Create(OpCodes.Ldfld, friction);
        Instruction callStep = il.Create(OpCodes.Call, step);
        il.InsertAfter(read, ldFriction);
        il.InsertAfter(ldFriction, callStep);

        log.Add("FIXES RouteForceFriction: RigidbodyTopdown.Process -> RubFixes.FrictionStep(friction)");
        return 1;
    }

    // Prepends RubCompat.RubFixes.PlotWalkStep(this) to PlotMoveAction.Process so stalled cutscene walks
    // (MirrorRoom first-run memory) snap onto their target plot point after 0.5 s.
    public static int PlotWalkArrives(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition action = module.GetType("PlotMoveAction");
        if (action == null) return 0;

        MethodDefinition process = action.Methods.SingleOrDefault(m => m.Name == "Process" && !m.HasParameters && m.HasBody);
        if (process == null)
        {
            errors.Add("PlotWalkArrives: PlotMoveAction.Process not found");
            return 0;
        }

        TypeReference fixesType = FindOrMakeCompatType(module, "RubFixes");
        var step = new MethodReference("PlotWalkStep", module.TypeSystem.Void, fixesType) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));

        ExpandShortBranches(process.Body);
        ILProcessor il = process.Body.GetILProcessor();
        Instruction first = process.Body.Instructions[0];
        Instruction ld0 = il.Create(OpCodes.Ldarg_0);
        Instruction call = il.Create(OpCodes.Call, step);
        il.InsertBefore(first, ld0);
        il.InsertBefore(first, call);

        log.Add("FIXES PlotWalkArrives: prepended RubFixes.PlotWalkStep(this) to PlotMoveAction.Process");
        return 1;
    }

    // Strips Cinemachine's optional PostProcessing (Unity.Postprocessing.Runtime) and PixelPerfect
    // (Unity.2D.PixelPerfect) integrations while preserving the MonoBehaviour types and m_Profile PPtr slot.
    public static int StripCinemachineOptional(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition cmPp = module.GetType("Cinemachine.PostFX.CinemachinePostProcessing");
        TypeDefinition cmPx = module.GetType("Cinemachine.CinemachinePixelPerfect");
        if (cmPp == null && cmPx == null) return 0;

        int sites = 0;
        AssemblyNameReference coreRef = module.AssemblyReferences.FirstOrDefault(
            a => string.Equals(a.Name, "UnityEngine.CoreModule", StringComparison.OrdinalIgnoreCase));
        TypeReference unityObject = coreRef != null
            ? new TypeReference("UnityEngine", "Object", module, coreRef)
            : module.TypeSystem.Object;

        if (cmPp != null)
        {
            foreach (FieldDefinition f in cmPp.Fields.ToList())
            {
                if (f.Name == "m_Profile")
                {
                    f.FieldType = unityObject;
                    sites++;
                }
                else if (TypeMentions(f.FieldType, "Unity.Postprocessing.Runtime"))
                {
                    cmPp.Fields.Remove(f);
                    sites++;
                }
            }
            foreach (TypeDefinition nt in cmPp.NestedTypes.ToList())
            {
                if (nt.Name == "VcamExtraState")
                {
                    cmPp.NestedTypes.Remove(nt);
                    sites++;
                }
            }
            foreach (MethodDefinition m in cmPp.Methods.ToList())
            {
                if (m.IsConstructor && !m.IsStatic) continue;
                if (m.IsStatic && m.Name == ".cctor")
                {
                    m.Body.Variables.Clear();
                    m.Body.ExceptionHandlers.Clear();
                    m.Body.Instructions.Clear();
                    ILProcessor il = m.Body.GetILProcessor();
                    FieldDefinition prio = cmPp.Fields.FirstOrDefault(f => f.Name == "s_VolumePriority");
                    if (prio != null)
                    {
                        il.Append(il.Create(OpCodes.Ldc_R4, 1000f));
                        il.Append(il.Create(OpCodes.Stsfld, prio));
                    }
                    FieldDefinition owner = cmPp.Fields.FirstOrDefault(f => f.Name == "sVolumeOwnerName");
                    if (owner != null)
                    {
                        il.Append(il.Create(OpCodes.Ldstr, "__CMVolumes"));
                        il.Append(il.Create(OpCodes.Stsfld, owner));
                    }
                    il.Append(il.Create(OpCodes.Ret));
                    sites++;
                    continue;
                }
                if (TypeMentions(m.ReturnType, "Unity.Postprocessing.Runtime") ||
                    m.Parameters.Any(p => TypeMentions(p.ParameterType, "Unity.Postprocessing.Runtime")))
                {
                    cmPp.Methods.Remove(m);
                    sites++;
                    continue;
                }
                if (m.HasBody)
                {
                    StubDefault(m, module);
                    sites++;
                }
            }
            log.Add("FIXES StripCinemachineOptional: stubbed CinemachinePostProcessing (" + sites + " edits)");
        }

        if (cmPx != null)
        {
            foreach (MethodDefinition m in cmPx.Methods)
            {
                if (m.IsConstructor || !m.HasBody) continue;
                StubDefault(m, module);
                sites++;
            }
            log.Add("FIXES StripCinemachineOptional: stubbed CinemachinePixelPerfect");
        }

        foreach (string drop in new[] { "Unity.Postprocessing.Runtime", "Unity.2D.PixelPerfect" })
        {
            AssemblyNameReference aref = module.AssemblyReferences.FirstOrDefault(
                a => string.Equals(a.Name, drop, StringComparison.OrdinalIgnoreCase));
            if (aref != null)
            {
                module.AssemblyReferences.Remove(aref);
                log.Add("FIXES StripCinemachineOptional: removed reference " + drop);
            }
        }
        return sites;
    }

    static bool TypeMentions(TypeReference tr, string asmName)
    {
        if (tr == null) return false;
        var gi = tr as GenericInstanceType;
        if (gi != null)
            return TypeMentions(gi.ElementType, asmName) || gi.GenericArguments.Any(a => TypeMentions(a, asmName));
        var ts = tr as TypeSpecification;
        if (ts != null) return TypeMentions(ts.ElementType, asmName);
        var scope = tr.Scope as AssemblyNameReference;
        return scope != null && string.Equals(scope.Name, asmName, StringComparison.OrdinalIgnoreCase);
    }

    static void StubDefault(MethodDefinition m, ModuleDefinition module)
    {
        m.Body.Variables.Clear();
        m.Body.ExceptionHandlers.Clear();
        m.Body.Instructions.Clear();
        ILProcessor il = m.Body.GetILProcessor();
        TypeReference ret = m.ReturnType;
        if (ret.FullName == module.TypeSystem.Void.FullName)
        {
            il.Append(il.Create(OpCodes.Ret));
        }
        else if (ret.FullName == module.TypeSystem.Boolean.FullName ||
                 ret.FullName == module.TypeSystem.Int32.FullName ||
                 ret.FullName == module.TypeSystem.Byte.FullName ||
                 ret.FullName == module.TypeSystem.SByte.FullName ||
                 ret.FullName == module.TypeSystem.Int16.FullName ||
                 ret.FullName == module.TypeSystem.UInt16.FullName ||
                 ret.FullName == module.TypeSystem.UInt32.FullName ||
                 ret.FullName == module.TypeSystem.Char.FullName)
        {
            il.Append(il.Create(OpCodes.Ldc_I4_0));
            il.Append(il.Create(OpCodes.Ret));
        }
        else if (ret.FullName == module.TypeSystem.Single.FullName)
        {
            il.Append(il.Create(OpCodes.Ldc_R4, 0f));
            il.Append(il.Create(OpCodes.Ret));
        }
        else if (!ret.IsValueType)
        {
            il.Append(il.Create(OpCodes.Ldnull));
            il.Append(il.Create(OpCodes.Ret));
        }
        else
        {
            var v = new VariableDefinition(ret);
            m.Body.Variables.Add(v);
            m.Body.InitLocals = true;
            il.Append(il.Create(OpCodes.Ldloca, v));
            il.Append(il.Create(OpCodes.Initobj, ret));
            il.Append(il.Create(OpCodes.Ldloc, v));
            il.Append(il.Create(OpCodes.Ret));
        }
    }

    // Appends RubCompat.RubFixes.EnsureAttackSwingSound(this.player, this.attackCount) to AttackAction.Enter:
    // Girl_Attack_* / Girl_Attack2_* pulse Sounds/Ruby_AttackSwing.m_IsActive for 16.7 ms at t=0, which drops
    // whenever dt >= 16.7 ms (<60 fps on Vita or RADICAL_FIXED_DT=50).
    public static int AttackSwingSound(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition attack = module.GetType("AttackAction");
        if (attack == null) return 0;
        TypeDefinition playerAction = module.GetType("PlayerAction");
        TypeDefinition playerCore = module.GetType("PlayerCore");
        MethodDefinition enter = attack.Methods.SingleOrDefault(m => m.Name == "Enter" && !m.HasParameters && m.HasBody);
        FieldDefinition playerField = playerAction != null ? playerAction.Fields.SingleOrDefault(f => f.Name == "player") : null;
        FieldDefinition countField = attack.Fields.SingleOrDefault(f => f.Name == "attackCount");
        if (enter == null || playerCore == null || playerField == null || countField == null)
        {
            errors.Add("AttackSwingSound: missing AttackAction.Enter / player / attackCount");
            return 0;
        }
        foreach (Instruction i in enter.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == "EnsureAttackSwingSound")
            {
                log.Add("FIXES AttackSwingSound: AttackAction.Enter already calls EnsureAttackSwingSound");
                return 0;
            }
        }
        var helper = new MethodReference("EnsureAttackSwingSound", module.TypeSystem.Void, FindOrMakeCompatType(module, "TimelineFmod"))
        {
            HasThis = false
        };
        helper.Parameters.Add(new ParameterDefinition(playerCore));
        helper.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        ExpandShortBranches(enter.Body);
        ILProcessor il = enter.Body.GetILProcessor();
        List<Instruction> rets = enter.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList();
        foreach (Instruction ret in rets)
        {
            Instruction first = il.Create(OpCodes.Ldarg_0);
            il.InsertBefore(ret, first);
            il.InsertBefore(ret, il.Create(OpCodes.Ldfld, playerField));
            il.InsertBefore(ret, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(ret, il.Create(OpCodes.Ldfld, countField));
            il.InsertBefore(ret, il.Create(OpCodes.Call, helper));
            foreach (Instruction ins in enter.Body.Instructions)
            {
                if (ins.Operand == ret) ins.Operand = first;
                else if (ins.Operand is Instruction[])
                {
                    var targets = (Instruction[])ins.Operand;
                    for (int t = 0; t < targets.Length; t++)
                        if (targets[t] == ret) targets[t] = first;
                }
            }
        }
        log.Add("FIXES AttackSwingSound: hooked EnsureAttackSwingSound in AttackAction.Enter (" + rets.Count + " return(s))");
        return rets.Count;
    }

    // Short-circuits TitleMenu.WarmSaveMenuUI on PS Vita so it doesn't freeze TitleMenu for ~2 s right as
    // TransitionsMask begins FadeOut and TitleMenu BGM begins.
    public static int SkipWarmSaveMenu(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition titleMenu = module.GetType("TitleMenu");
        if (titleMenu == null) return 0;
        MethodDefinition warm = titleMenu.Methods.SingleOrDefault(m => m.Name == "WarmSaveMenuUI" && !m.HasParameters && m.HasBody);
        if (warm == null)
        {
            errors.Add("SkipWarmSaveMenu: TitleMenu.WarmSaveMenuUI not found");
            return 0;
        }
        foreach (Instruction i in warm.Body.Instructions)
        {
            var mr = i.Operand as MethodReference;
            if (i.OpCode == OpCodes.Call && mr != null && mr.Name == "SkipWarmSaveMenuOnVita")
            {
                log.Add("FIXES SkipWarmSaveMenu: TitleMenu.WarmSaveMenuUI already hooked");
                return 0;
            }
        }
        TypeReference rubFixes = FindOrMakeCompatType(module, "RubFixes");
        var check = new MethodReference("SkipWarmSaveMenuOnVita", module.TypeSystem.Boolean, rubFixes) { HasThis = false };
        var empty = new MethodReference("EmptyCoroutine", warm.ReturnType, rubFixes) { HasThis = false };
        ExpandShortBranches(warm.Body);
        ILProcessor il = warm.Body.GetILProcessor();
        Instruction first = warm.Body.Instructions[0];
        il.InsertBefore(first, il.Create(OpCodes.Call, check));
        il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
        il.InsertBefore(first, il.Create(OpCodes.Call, empty));
        il.InsertBefore(first, il.Create(OpCodes.Ret));
        log.Add("FIXES SkipWarmSaveMenu: guarded TitleMenu.WarmSaveMenuUI with SkipWarmSaveMenuOnVita");
        return 1;
    }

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
}
