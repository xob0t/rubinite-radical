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
//   - Assembly-CSharp.dll: TalkNodeListenerFirst + RouteForceFriction + PlotWalkArrives + BindDummyShadow
//   - Cinemachine.dll:     StripCinemachineOptional + CinemachineTimelineShots

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class RubiniteFixes
{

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
        sites += BindDummyShadow(module, log, errors);
        sites += StripCinemachineOptional(module, log, errors);
        sites += CinemachineTimelineShots(module, log, errors);
        sites += InstallPostFx(module, log, errors);
        sites += InstallCompat(module, "RubVideo", log, errors);
        sites += InstallCompat(module, "TimelineFmod", log, errors);
        sites += HookTimelineFmodDirectors(module, log, errors);
        sites += WarmSaveMenuInStart(module, log, errors);
        sites += FixUSpriteAtlasRect(module, log, errors);
        sites += FixGameOverCameraSync(module, log, errors);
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
        var install = new MethodReference("Install", module.TypeSystem.Void, PassHelpers.FindOrMakeCompatType(module, typeName)) { HasThis = false };
        PassHelpers.ExpandShortBranches(awake.Body);
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("FIXES InstallCompat: " + typeName + ".Install() prepended to ApplicationCore.Awake");
        return 1;
    }

    // Hooks CutSceneController.Awake / StartCutScene and all PlayableDirector.Play() callsites in Assembly-CSharp
    // into RubCompat.TimelineFmod so dynamically instantiated directors register immediately, cutscene FMOD clips
    // preload ahead of playback (including during transition masks), and t==0 clips align with first visual evaluation.
    public static int HookTimelineFmodDirectors(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition csc = module.GetType("CutSceneController");
        if (csc == null) return 0;

        FieldDefinition dirField = PassHelpers.FindField(csc, "playableDirector");
        TypeReference compType = module.GetTypeReferences().FirstOrDefault(t => t.FullName == "UnityEngine.Component");
        if (dirField == null || compType == null)
        {
            errors.Add("HookTimelineFmodDirectors: CutSceneController.playableDirector or UnityEngine.Component ref not found");
            return 0;
        }
        TypeReference dirType = dirField.FieldType;
        TypeReference tfType = PassHelpers.FindOrMakeCompatType(module, "TimelineFmod");

        var registerRef = new MethodReference("RegisterDirector", module.TypeSystem.Void, tfType) { HasThis = false };
        registerRef.Parameters.Add(new ParameterDefinition(dirType));

        var prepareRef = new MethodReference("PrepareCutScene", module.TypeSystem.Void, tfType) { HasThis = false };
        prepareRef.Parameters.Add(new ParameterDefinition(compType));

        var playRef = new MethodReference("PlayDirector", module.TypeSystem.Void, tfType) { HasThis = false };
        playRef.Parameters.Add(new ParameterDefinition(dirType));

        int sites = 0;

        // 1. CutSceneController.Awake: register director immediately on Awake (covers dynamically instantiated prefabs).
        MethodDefinition awake = csc.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
        if (awake == null)
        {
            errors.Add("HookTimelineFmodDirectors: CutSceneController.Awake not found");
        }
        else if (!awake.Body.Instructions.Any(i => i.Operand is MethodReference &&
                 ((MethodReference)i.Operand).Name == "RegisterDirector" &&
                 ((MethodReference)i.Operand).DeclaringType.Name == "TimelineFmod"))
        {
            Instruction ret = awake.Body.Instructions.LastOrDefault(i => i.OpCode == OpCodes.Ret);
            if (ret == null)
            {
                errors.Add("HookTimelineFmodDirectors: CutSceneController.Awake has no ret");
            }
            else
            {
                PassHelpers.ExpandShortBranches(awake.Body);
                ILProcessor il = awake.Body.GetILProcessor();
                il.InsertBefore(ret, il.Create(OpCodes.Ldarg_0));
                il.InsertBefore(ret, il.Create(OpCodes.Ldfld, dirField));
                il.InsertBefore(ret, il.Create(OpCodes.Call, registerRef));
                sites++;
                log.Add("FIXES TimelineFmod: CutSceneController.Awake calls TimelineFmod.RegisterDirector");
            }
        }

        // 2. CutSceneController.StartCutScene: preload cutscene FMOD clips before transition mask or Play().
        MethodDefinition start = csc.Methods.SingleOrDefault(m => m.Name == "StartCutScene" && !m.HasParameters && m.HasBody);
        if (start == null)
        {
            errors.Add("HookTimelineFmodDirectors: CutSceneController.StartCutScene not found");
        }
        else if (!start.Body.Instructions.Any(i => i.Operand is MethodReference &&
                 ((MethodReference)i.Operand).Name == "PrepareCutScene" &&
                 ((MethodReference)i.Operand).DeclaringType.Name == "TimelineFmod"))
        {
            var ins = start.Body.Instructions;
            Instruction anchor = null;
            for (int i = 1; i < ins.Count; i++)
            {
                var fr = ins[i].Operand as FieldReference;
                if (ins[i].OpCode == OpCodes.Ldfld && fr != null && fr.Name == "useTransitionMask" &&
                    ins[i - 1].OpCode == OpCodes.Ldarg_0)
                {
                    anchor = ins[i - 1];
                    break;
                }
            }
            if (anchor == null)
            {
                errors.Add("HookTimelineFmodDirectors: CutSceneController.StartCutScene useTransitionMask check not found");
            }
            else
            {
                PassHelpers.ExpandShortBranches(start.Body);
                ILProcessor il = start.Body.GetILProcessor();
                il.InsertBefore(anchor, il.Create(OpCodes.Ldarg_0));
                il.InsertBefore(anchor, il.Create(OpCodes.Call, prepareRef));
                sites++;
                log.Add("FIXES TimelineFmod: CutSceneController.StartCutScene calls TimelineFmod.PrepareCutScene");
            }
        }

        // 3. Redirect PlayableDirector.Play() callsites to TimelineFmod.PlayDirector(PlayableDirector).
        int playCalls = 0;
        foreach (TypeDefinition t in AllTypesInModule(module.Types))
        {
            foreach (MethodDefinition m in t.Methods)
            {
                if (!m.HasBody) continue;
                var ins = m.Body.Instructions;
                for (int i = 0; i < ins.Count; i++)
                {
                    if (ins[i].OpCode != OpCodes.Call && ins[i].OpCode != OpCodes.Callvirt) continue;
                    var mr = ins[i].Operand as MethodReference;
                    if (mr == null || mr.Name != "Play" || mr.HasParameters) continue;
                    if (mr.DeclaringType == null || mr.DeclaringType.FullName != "UnityEngine.Playables.PlayableDirector") continue;
                    ins[i].OpCode = OpCodes.Call;
                    ins[i].Operand = playRef;
                    playCalls++;
                    sites++;
                }
            }
        }
        if (playCalls > 0)
            log.Add("FIXES TimelineFmod: redirected " + playCalls + " PlayableDirector.Play() callsites to TimelineFmod.PlayDirector");

        return sites;
    }

    static IEnumerable<TypeDefinition> AllTypesInModule(IEnumerable<TypeDefinition> types)
    {
        foreach (TypeDefinition t in types)
        {
            yield return t;
            foreach (TypeDefinition n in AllTypesInModule(t.NestedTypes)) yield return n;
        }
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
        TypeReference postFx = PassHelpers.FindOrMakeCompatType(module, "PostFx");
        var install = new MethodReference("Install", module.TypeSystem.Void, postFx) { HasThis = false };
        PassHelpers.ExpandShortBranches(awake.Body);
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
        TypeReference cameras = PassHelpers.FindOrMakeCompatType(module, "TimelineCameras");
        var step = new MethodReference("BrainUpdate", module.TypeSystem.Void, cameras) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(module.TypeSystem.Object));

        PassHelpers.ExpandShortBranches(update.Body);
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
                        TypeReference locksType = PassHelpers.FindOrMakeCompatType(module, "Locks");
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

        TypeReference fixesType = PassHelpers.FindOrMakeCompatType(module, "RubFixes");
        var step = new MethodReference("FrictionStep", module.TypeSystem.Single, fixesType) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));

        PassHelpers.ExpandShortBranches(process.Body);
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

    // Prepends RubCompat.RubFixes.PlotWalkStep(this.player) to PlotMoveAction.Process so stalled cutscene walks
    // (MirrorRoom first-run memory) snap onto their target plot point after 0.5 s without runtime reflection.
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
        if (process.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).Name == "PlotWalkStep"))
        {
            return 0;
        }

        FieldDefinition playerField = null;
        for (TypeDefinition cur = action; cur != null && playerField == null; cur = cur.BaseType != null ? cur.BaseType.Resolve() : null)
            playerField = cur.Fields.SingleOrDefault(f => f.Name == "player" && !f.IsStatic);
        if (playerField == null)
        {
            errors.Add("PlotWalkArrives: PlayerAction.player field not found");
            return 0;
        }

        TypeReference fixesType = PassHelpers.FindOrMakeCompatType(module, "RubFixes");
        var step = new MethodReference("PlotWalkStep", module.TypeSystem.Void, fixesType) { HasThis = false };
        step.Parameters.Add(new ParameterDefinition(playerField.FieldType));

        PassHelpers.ExpandShortBranches(process.Body);
        ILProcessor il = process.Body.GetILProcessor();
        Instruction first = process.Body.Instructions[0];
        Instruction ld0 = il.Create(OpCodes.Ldarg_0);
        Instruction ldf = il.Create(OpCodes.Ldfld, playerField);
        Instruction call = il.Create(OpCodes.Call, step);
        il.InsertBefore(first, ld0);
        il.InsertBefore(first, ldf);
        il.InsertBefore(first, call);

        log.Add("FIXES PlotWalkArrives: prepended RubFixes.PlotWalkStep(this.player) to PlotMoveAction.Process");
        return 1;
    }

    // Resolve missing shadow anchors before OnEnable passes the dummy to GamePlayCore.
    public static int BindDummyShadow(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition dummy = module.GetType("IDummyPlayer");
        if (dummy == null) return 0;
        var bind = new MethodReference("BindDummyShadow", module.TypeSystem.Void, PassHelpers.FindOrMakeCompatType(module, "RubFixes")) { HasThis = false };
        bind.Parameters.Add(new ParameterDefinition(dummy));
        int sites = 0;
        foreach (var type in module.Types.Where(t => t.BaseType != null && t.BaseType.FullName == dummy.FullName))
        {
            var awake = type.Methods.SingleOrDefault(m => m.Name == "Awake" && !m.HasParameters && m.HasBody);
            if (awake == null)
            {
                errors.Add("BindDummyShadow: missing Awake on " + type.FullName);
                continue;
            }
            if (awake.Body.Instructions.Any(i => i.OpCode == OpCodes.Call &&
                ((MethodReference)i.Operand).FullName == bind.FullName)) continue;
            PassHelpers.ExpandShortBranches(awake.Body);
            ILProcessor il = awake.Body.GetILProcessor();
            Instruction first = awake.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(first, il.Create(OpCodes.Call, bind));
            log.Add("FIXES BindDummyShadow: prepended to " + type.FullName + ".Awake");
            sites++;
        }
        return sites;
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
                    FieldDefinition prio = PassHelpers.FindField(cmPp, "s_VolumePriority");
                    if (prio != null)
                    {
                        il.Append(il.Create(OpCodes.Ldc_R4, 1000f));
                        il.Append(il.Create(OpCodes.Stsfld, prio));
                    }
                    FieldDefinition owner = PassHelpers.FindField(cmPp, "sVolumeOwnerName");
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

    // TitleMenu.Start's MenuCore.Instance.StartCoroutine(WarmSaveMenuUI()) goes through RubFixes.StartWarmSaveMenu,
    // which on PS Vita runs the whole warm-up in the scene load's frame instead of on the first frames the TitleMenu
    // shows; the warm-up's levelLoader.isLoading read goes through RubFixes.WarmSaveMenuLoading, so it still puts the
    // save slot back when run inside the load. That restore's RefreshForSaveSlot clears the running cutscene and
    // re-enables the menu (ApplyRefreshForSlot), and inside the load it can run after Start began the WhiteRoom
    // cutscene: there, the cutscene registration, buttonActive and enableOption are kept across it. Three sites.
    public static int WarmSaveMenuInStart(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition titleMenu = module.GetType("TitleMenu");
        if (titleMenu == null) return 0;
        MethodDefinition start = titleMenu.Methods.SingleOrDefault(m => m.Name == "Start" && !m.HasParameters && m.HasBody);
        TypeDefinition machine = titleMenu.NestedTypes.SingleOrDefault(t => t.Name.Contains("WarmSaveMenuUI"));
        MethodDefinition moveNext = machine == null ? null : machine.Methods.SingleOrDefault(m => m.Name == "MoveNext" && m.HasBody);
        if (start == null || moveNext == null)
        {
            errors.Add("WarmSaveMenuInStart: TitleMenu.Start or WarmSaveMenuUI's MoveNext not found");
            return 0;
        }
        Func<MethodDefinition, string, bool> calls = (m, name) => m.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call && i.Operand is MethodReference && ((MethodReference)i.Operand).Name == name);
        if (calls(start, "StartWarmSaveMenu") && calls(moveNext, "WarmSaveMenuLoading"))
        {
            log.Add("FIXES WarmSaveMenuInStart: TitleMenu.Start already hooked");
            return 0;
        }
        TypeReference rubFixes = PassHelpers.FindOrMakeCompatType(module, "RubFixes");
        var ins = start.Body.Instructions;
        int site = -1;
        for (int k = 0; k + 1 < ins.Count && site < 0; k++)
        {
            var warm = ins[k].Operand as MethodReference;
            var startCo = ins[k + 1].Operand as MethodReference;
            if (warm != null && warm.Name == "WarmSaveMenuUI" && startCo != null && startCo.Name == "StartCoroutine" &&
                ins[k + 1].OpCode == OpCodes.Callvirt && startCo.Parameters.Count == 1 &&
                startCo.Parameters[0].ParameterType.FullName == "System.Collections.IEnumerator")
                site = k + 1;
        }
        var loading = moveNext.Body.Instructions.Where(i =>
            (i.OpCode == OpCodes.Callvirt || i.OpCode == OpCodes.Call) && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).Name == "get_isLoading" &&
            ((MethodReference)i.Operand).DeclaringType.Name == "LevelLoader").ToList();
        if (site < 0 || loading.Count != 1)
        {
            errors.Add("WarmSaveMenuInStart: expected StartCoroutine(WarmSaveMenuUI()) in TitleMenu.Start and one " +
                       "LevelLoader.isLoading read in WarmSaveMenuUI, found " + (site < 0 ? 0 : 1) + " and " + loading.Count);
            return 0;
        }
        var startCoRef = (MethodReference)ins[site].Operand;
        var hook = new MethodReference("StartWarmSaveMenu", startCoRef.ReturnType, rubFixes) { HasThis = false };
        hook.Parameters.Add(new ParameterDefinition(startCoRef.DeclaringType));
        hook.Parameters.Add(new ParameterDefinition(startCoRef.Parameters[0].ParameterType));
        ins[site].OpCode = OpCodes.Call;
        ins[site].Operand = hook;
        var filter = new MethodReference("WarmSaveMenuLoading", module.TypeSystem.Boolean, rubFixes) { HasThis = false };
        filter.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));
        PassHelpers.ExpandShortBranches(moveNext.Body);
        moveNext.Body.GetILProcessor().InsertAfter(loading[0], Instruction.Create(OpCodes.Call, filter));
        if (!KeepCutsceneAcrossWarmRefresh(module, titleMenu, machine, moveNext, rubFixes, errors)) return 0;
        log.Add("FIXES WarmSaveMenuInStart: TitleMenu.Start starts WarmSaveMenuUI through RubFixes.StartWarmSaveMenu; " +
                "its isLoading read goes through RubFixes.WarmSaveMenuLoading; its restore keeps a running cutscene");
        return 3;
    }

    // Around WarmSaveMenuUI's RefreshForSaveSlot(originalSlot): while RubFixes.WarmSaveMenuInLoad(), snapshot
    // ApplicationCore.Instance.currentCutScene, TitleMenu.buttonActive and MenuCore.Instance.enableOption before it and put
    // them back after it. The field and accessor references come from TitleMenu.ApplyRefreshForSlot, which sets them.
    static bool KeepCutsceneAcrossWarmRefresh(ModuleDefinition module, TypeDefinition titleMenu, TypeDefinition machine,
                                              MethodDefinition moveNext, TypeReference rubFixes, List<string> errors)
    {
        MethodDefinition apply = titleMenu.Methods.SingleOrDefault(m => m.Name == "ApplyRefreshForSlot" && m.HasBody);
        FieldReference cutField = null, buttonField = null;
        MethodReference appInstance = null, menuInstance = null, setOption = null;
        if (apply != null)
        {
            var a = apply.Body.Instructions;
            for (int k = 0; k < a.Count; k++)
            {
                var f = a[k].Operand as FieldReference;
                var m = a[k].Operand as MethodReference;
                if (a[k].OpCode == OpCodes.Stfld && f != null && f.Name == "currentCutScene" && cutField == null)
                {
                    cutField = f;
                    for (int j = k - 1; j >= 0 && appInstance == null; j--)
                    {
                        var g = a[j].Operand as MethodReference;
                        if (g != null && g.Name == "get_Instance") appInstance = g;
                    }
                }
                if (a[k].OpCode == OpCodes.Stfld && f != null && f.Name == "buttonActive") buttonField = f;
                if ((a[k].OpCode == OpCodes.Callvirt || a[k].OpCode == OpCodes.Call) && m != null && m.Name == "set_enableOption")
                {
                    setOption = m;
                    for (int j = k - 1; j >= 0 && menuInstance == null; j--)
                    {
                        var g = a[j].Operand as MethodReference;
                        if (g != null && g.Name == "get_Instance" && g.DeclaringType.Name == "MenuCore") menuInstance = g;
                    }
                }
            }
        }
        FieldDefinition owner = machine.Fields.FirstOrDefault(f => f.FieldType.FullName == titleMenu.FullName);
        var ins = moveNext.Body.Instructions;
        var refreshes = ins.Where(i => i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
                                       ((MethodReference)i.Operand).Name == "RefreshForSaveSlot").ToList();
        if (cutField == null || buttonField == null || appInstance == null || menuInstance == null || setOption == null ||
            owner == null || refreshes.Count != 1)
        {
            errors.Add("WarmSaveMenuInStart: ApplyRefreshForSlot's cutscene/button/option writes, the warm-up's TitleMenu " +
                       "field or its one RefreshForSaveSlot call not found");
            return false;
        }
        var getOption = new MethodReference("get_enableOption", module.TypeSystem.Boolean, setOption.DeclaringType) { HasThis = true };
        var inLoad = new MethodReference("WarmSaveMenuInLoad", module.TypeSystem.Boolean, rubFixes) { HasThis = false };
        var keep = new VariableDefinition(module.TypeSystem.Boolean);
        var cut = new VariableDefinition(cutField.FieldType);
        var button = new VariableDefinition(module.TypeSystem.Boolean);
        var option = new VariableDefinition(module.TypeSystem.Boolean);
        foreach (var v in new[] { keep, cut, button, option }) moveNext.Body.Variables.Add(v);
        moveNext.Body.InitLocals = true;
        PassHelpers.ExpandShortBranches(moveNext.Body);
        ILProcessor il = moveNext.Body.GetILProcessor();
        Instruction call = refreshes[0];
        Instruction after = call.Next;
        // Before: keep = WarmSaveMenuInLoad(); if (keep) { cut = ...; button = ...; option = ...; }
        var before = new List<Instruction>
        {
            il.Create(OpCodes.Call, inLoad), il.Create(OpCodes.Stloc, keep),
            il.Create(OpCodes.Ldloc, keep), il.Create(OpCodes.Brfalse, call),
            il.Create(OpCodes.Call, appInstance), il.Create(OpCodes.Ldfld, cutField), il.Create(OpCodes.Stloc, cut),
            il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, owner), il.Create(OpCodes.Ldfld, buttonField),
            il.Create(OpCodes.Stloc, button),
            il.Create(OpCodes.Call, menuInstance), il.Create(OpCodes.Callvirt, getOption), il.Create(OpCodes.Stloc, option),
        };
        foreach (Instruction i in before) il.InsertBefore(call, i);
        // After: if (keep) { put them back }
        var back = new List<Instruction>
        {
            il.Create(OpCodes.Ldloc, keep), il.Create(OpCodes.Brfalse, after),
            il.Create(OpCodes.Call, appInstance), il.Create(OpCodes.Ldloc, cut), il.Create(OpCodes.Stfld, cutField),
            il.Create(OpCodes.Ldarg_0), il.Create(OpCodes.Ldfld, owner), il.Create(OpCodes.Ldloc, button),
            il.Create(OpCodes.Stfld, buttonField),
            il.Create(OpCodes.Call, menuInstance), il.Create(OpCodes.Ldloc, option), il.Create(OpCodes.Callvirt, setOption),
        };
        Instruction at = call;
        foreach (Instruction i in back)
        {
            il.InsertAfter(at, i);
            at = i;
        }
        return true;
    }

    // Redirects USprite.UpdateVertex() and USprite.UpdateMeshAndUV() to RubCompat.USpriteAtlasFix so USprite
    // uses Sprite.textureRect + Sprite.textureRectOffset instead of Sprite.rect / (texture.width, texture.height).
    // Preserves bit-exact vertices and UVs for uncompacted full-rect sprites while keeping compacted/tight atlases
    // (e.g. GuardianLevel2's FayeShadow) aligned in world space with valid [0, 1] UVs and zero per-call GC allocations.
    public static int FixUSpriteAtlasRect(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition usprite = module.GetType("USprite");
        if (usprite == null) return 0;

        MethodDefinition updateVertex = usprite.Methods.SingleOrDefault(
            m => m.Name == "UpdateVertex" && !m.HasParameters && m.HasBody);
        MethodDefinition updateMeshAndUv = usprite.Methods.SingleOrDefault(
            m => m.Name == "UpdateMeshAndUV" && !m.HasParameters && m.HasBody);
        MethodDefinition getMeshFilter = usprite.Methods.SingleOrDefault(
            m => m.Name == "get_meshFilter" && !m.HasParameters);

        FieldDefinition fSprite = usprite.Fields.SingleOrDefault(f => f.Name == "m_Sprite");
        FieldDefinition fMesh = usprite.Fields.SingleOrDefault(f => f.Name == "m_Mesh");
        FieldDefinition fPivot = usprite.Fields.SingleOrDefault(f => f.Name == "m_Pivot");
        FieldDefinition fSkewX = usprite.Fields.SingleOrDefault(f => f.Name == "m_skewX");
        FieldDefinition fSkewY = usprite.Fields.SingleOrDefault(f => f.Name == "m_skewY");
        FieldDefinition fRotatePersp = usprite.Fields.SingleOrDefault(f => f.Name == "m_RotatePerspective");
        FieldDefinition fPerspRange = usprite.Fields.SingleOrDefault(f => f.Name == "m_PerspectiveRange");
        TypeReference compType = module.GetTypeReferences().FirstOrDefault(t => t.FullName == "UnityEngine.Component");

        if (updateVertex == null || updateMeshAndUv == null || getMeshFilter == null ||
            fSprite == null || fMesh == null || fPivot == null || fSkewX == null || fSkewY == null ||
            fRotatePersp == null || fPerspRange == null || compType == null)
        {
            errors.Add("FixUSpriteAtlasRect: expected USprite members or UnityEngine.Component ref not found");
            return 0;
        }

        Func<MethodDefinition, string, bool> callsFix = (m, name) => m.Body.Instructions.Any(i =>
            i.OpCode == OpCodes.Call && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.Name == "USpriteAtlasFix" &&
            ((MethodReference)i.Operand).Name == name);
        bool vertDone = callsFix(updateVertex, "UpdateVertex");
        bool meshDone = callsFix(updateMeshAndUv, "UpdateMeshAndUV");
        if (vertDone && meshDone)
        {
            log.Add("FIXES FixUSpriteAtlasRect: USprite.UpdateVertex and UpdateMeshAndUV already patched");
            return 0;
        }
        if (vertDone || meshDone)
        {
            errors.Add("FixUSpriteAtlasRect: USprite is partially patched (UpdateVertex=" + vertDone + ", UpdateMeshAndUV=" + meshDone + ")");
            return 0;
        }

        Func<MethodDefinition, string, string, bool> callsMember = (m, declaring, name) => m.Body.Instructions.Any(i =>
            (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) && i.Operand is MethodReference &&
            ((MethodReference)i.Operand).Name == name &&
            ((MethodReference)i.Operand).DeclaringType.FullName == declaring);

        if (!callsMember(updateVertex, "USprite", "get_size") ||
            !callsMember(updateVertex, "UnityEngine.Mesh", "set_vertices"))
        {
            errors.Add("FixUSpriteAtlasRect: USprite.UpdateVertex IL does not match expected get_size/Mesh.set_vertices");
            return 0;
        }
        if (!callsMember(updateMeshAndUv, "USprite", "UpdateVertex") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Sprite", "get_rect") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Texture", "get_width") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Texture", "get_height") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Mesh", "set_uv") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Mesh", "set_triangles") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Mesh", "RecalculateBounds") ||
            !callsMember(updateMeshAndUv, "UnityEngine.Mesh", "RecalculateNormals") ||
            !callsMember(updateMeshAndUv, "UnityEngine.MeshFilter", "set_sharedMesh"))
        {
            errors.Add("FixUSpriteAtlasRect: USprite.UpdateMeshAndUV IL does not match expected rect/texture/mesh calls");
            return 0;
        }

        TypeReference fixType = PassHelpers.FindOrMakeCompatType(module, "USpriteAtlasFix");

        var helperVert = new MethodReference("UpdateVertex", module.TypeSystem.Void, fixType) { HasThis = false };
        helperVert.Parameters.Add(new ParameterDefinition(compType));
        helperVert.Parameters.Add(new ParameterDefinition(fSprite.FieldType));
        helperVert.Parameters.Add(new ParameterDefinition(fMesh.FieldType));
        helperVert.Parameters.Add(new ParameterDefinition(fPivot.FieldType));
        helperVert.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));
        helperVert.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));
        helperVert.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));
        helperVert.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));

        var helperMesh = new MethodReference("UpdateMeshAndUV", fMesh.FieldType, fixType) { HasThis = false };
        helperMesh.Parameters.Add(new ParameterDefinition(compType));
        helperMesh.Parameters.Add(new ParameterDefinition(fSprite.FieldType));
        helperMesh.Parameters.Add(new ParameterDefinition(fMesh.FieldType));
        helperMesh.Parameters.Add(new ParameterDefinition(getMeshFilter.ReturnType));
        helperMesh.Parameters.Add(new ParameterDefinition(fPivot.FieldType));
        helperMesh.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));
        helperMesh.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));
        helperMesh.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));
        helperMesh.Parameters.Add(new ParameterDefinition(module.TypeSystem.Single));

        // Replace USprite.UpdateVertex() body.
        updateVertex.Body.Variables.Clear();
        updateVertex.Body.ExceptionHandlers.Clear();
        updateVertex.Body.Instructions.Clear();
        updateVertex.Body.InitLocals = false;
        ILProcessor ilV = updateVertex.Body.GetILProcessor();
        ilV.Append(ilV.Create(OpCodes.Ldarg_0));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fSprite));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fMesh));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fPivot));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fSkewX));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fSkewY));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fRotatePersp));
        ilV.Append(ilV.Create(OpCodes.Ldarg_0)); ilV.Append(ilV.Create(OpCodes.Ldfld, fPerspRange));
        ilV.Append(ilV.Create(OpCodes.Call, helperVert));
        ilV.Append(ilV.Create(OpCodes.Ret));

        // Replace USprite.UpdateMeshAndUV() body.
        updateMeshAndUv.Body.Variables.Clear();
        updateMeshAndUv.Body.ExceptionHandlers.Clear();
        updateMeshAndUv.Body.Instructions.Clear();
        updateMeshAndUv.Body.InitLocals = false;
        ILProcessor ilM = updateMeshAndUv.Body.GetILProcessor();
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); // receiver for stfld m_Mesh
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); // Component self
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fSprite));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fMesh));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Call, getMeshFilter));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fPivot));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fSkewX));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fSkewY));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fRotatePersp));
        ilM.Append(ilM.Create(OpCodes.Ldarg_0)); ilM.Append(ilM.Create(OpCodes.Ldfld, fPerspRange));
        ilM.Append(ilM.Create(OpCodes.Call, helperMesh));
        ilM.Append(ilM.Create(OpCodes.Stfld, fMesh));
        ilM.Append(ilM.Create(OpCodes.Ret));

        log.Add("FIXES FixUSpriteAtlasRect: redirected USprite.UpdateVertex and UpdateMeshAndUV to RubCompat.USpriteAtlasFix");
        return 2;
    }

    // Post-confiner Game Over camera sync (xob0t/rubinite-radical#210):
    // Prepends an unconditional RubCompat.GameOverCameraSync.TrySyncGameOver call to CameraSizeSetFromMain.LateUpdate
    // (execution order 10900, strictly after CinemachineBrain at 100 and CameraConfinerPostClamp at 10000).
    // Non-GameOver cameras return false immediately (cached once per instance) and fall through untouched;
    // GameOver cameras (PlayerCamera and EffectCamera/AimingEffectCore/MaskCamera) lock EffectCamera,
    // PlayerCam_followCamPos, and their own Camera lens to Camera.main on every frame (including frame 0 of death)
    // on both PC and Vita.
    public static int FixGameOverCameraSync(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition csm = module.GetType("CameraSizeSetFromMain");
        if (csm == null) return 0;

        MethodDefinition late = PassHelpers.FindMethod(csm, "LateUpdate");
        FieldDefinition fCam = PassHelpers.FindField(csm, "camera");
        if (late == null || fCam == null)
        {
            errors.Add("FixGameOverCameraSync: CameraSizeSetFromMain missing LateUpdate or camera field");
            return 0;
        }
        if (PassHelpers.HasCallTo(late, "RubCompat.GameOverCameraSync", "TrySyncGameOver"))
        {
            log.Add("FIXES FixGameOverCameraSync: CameraSizeSetFromMain.LateUpdate already patched");
            return 0;
        }

        FieldDefinition cacheField = PassHelpers.EnsureNonSerializedField(
            csm, "_rubGameOverCamSyncCache", module.TypeSystem.Object, false);
        TypeReference syncType = PassHelpers.FindOrMakeCompatType(module, "GameOverCameraSync");
        MethodReference fn = PassHelpers.MakeCompatMethod(
            syncType,
            "TrySyncGameOver",
            module.TypeSystem.Boolean,
            csm,
            new ByReferenceType(fCam.FieldType),
            new ByReferenceType(module.TypeSystem.Object));

        Instruction first = late.Body.Instructions[0];
        PassHelpers.Prepend(late,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, fCam),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldflda, cacheField),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("FIXES FixGameOverCameraSync: prepended GameOverCameraSync.TrySyncGameOver to CameraSizeSetFromMain.LateUpdate");
        return 1;
    }

}
