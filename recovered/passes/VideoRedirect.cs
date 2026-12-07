// Routes the game's VideoPlayer and VideoClip calls to the port's stand-in, RubCompat.RubVideo (C# 5 + Mono.Cecil
// 0.10.0-beta6). Radical has no video decoder and its VideoPlayer icalls are stubs: isPlaying is always false, so
// VideoPlayer-driven tutorials and intro clips would never advance or display stills without redirection.
//
// Every call or callvirt to a member of UnityEngine.Video.VideoPlayer or VideoClip that RubVideo implements becomes a
// call to RubVideo.<Type>_<member>(instance, arguments...), same return type, so the stack is unchanged. Members
// RubVideo doesn't implement are left alone and listed in the log. RubiniteFixes prepends RubVideo.Install() to
// ApplicationCore.Awake, which loads the stills table and starts the driver.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VideoRedirect
{
    const string CompatAssembly = "RubCompat";
    const string CompatType = "RubVideo";

    // RubVideo's methods, by the name the redirected member gets (<Type>_<member>).
    static readonly HashSet<string> Implemented = new HashSet<string>(StringComparer.Ordinal)
    {
        "VideoPlayer_Play", "VideoPlayer_Pause", "VideoPlayer_Stop", "VideoPlayer_Prepare",
        "VideoPlayer_get_isPlaying", "VideoPlayer_get_isPaused", "VideoPlayer_get_isPrepared",
        "VideoPlayer_get_clip", "VideoPlayer_set_clip", "VideoPlayer_get_time", "VideoPlayer_set_time",
        "VideoPlayer_get_frame", "VideoPlayer_get_frameCount", "VideoPlayer_get_length",
        "VideoPlayer_get_isLooping", "VideoPlayer_set_isLooping", "VideoPlayer_get_playbackSpeed",
        "VideoPlayer_set_playbackSpeed", "VideoPlayer_get_skipOnDrop", "VideoPlayer_set_skipOnDrop",
        "VideoPlayer_add_started", "VideoPlayer_remove_started", "VideoPlayer_add_loopPointReached",
        "VideoPlayer_remove_loopPointReached", "VideoPlayer_add_prepareCompleted", "VideoPlayer_remove_prepareCompleted",
        "VideoClip_get_length", "VideoClip_get_frameRate", "VideoClip_get_frameCount",
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        TypeReference compat = null;
        var skipped = new SortedSet<string>(StringComparer.Ordinal);
        foreach (TypeDefinition type in AllTypes(module))
        {
            foreach (MethodDefinition method in type.Methods)
            {
                if (!method.HasBody) continue;
                foreach (Instruction ins in method.Body.Instructions)
                {
                    if (ins.OpCode != OpCodes.Call && ins.OpCode != OpCodes.Callvirt) continue;
                    var mr = ins.Operand as MethodReference;
                    if (mr == null || !mr.HasThis) continue;
                    string owner = mr.DeclaringType.FullName;
                    if (owner != "UnityEngine.Video.VideoPlayer" && owner != "UnityEngine.Video.VideoClip") continue;
                    string name = mr.DeclaringType.Name + "_" + mr.Name;
                    if (!Implemented.Contains(name))
                    {
                        skipped.Add(owner + "::" + mr.Name);
                        continue;
                    }
                    if (compat == null) compat = CompatTypeRef(module);
                    var target = new MethodReference(name, mr.ReturnType, compat) { HasThis = false };
                    target.Parameters.Add(new ParameterDefinition(mr.DeclaringType));
                    foreach (ParameterDefinition p in mr.Parameters) target.Parameters.Add(new ParameterDefinition(p.ParameterType));
                    ins.OpCode = OpCodes.Call;
                    ins.Operand = module.ImportReference(target);
                    sites++;
                }
            }
        }
        foreach (string s in skipped) log.Add("VIDEO left to Radical (not in RubVideo): " + s);
        log.Add("VIDEO " + module.Name + ": " + sites + " call sites routed to RubCompat.RubVideo");
        return sites;
    }

    static TypeReference CompatTypeRef(ModuleDefinition module)
    {
        AssemblyNameReference scope = module.AssemblyReferences.FirstOrDefault(
            a => string.Equals(a.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (scope == null)
        {
            scope = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(scope);
        }
        return new TypeReference(CompatAssembly, CompatType, module, scope);
    }

    static IEnumerable<TypeDefinition> AllTypes(ModuleDefinition module)
    {
        var stack = new Stack<TypeDefinition>(module.Types);
        while (stack.Count > 0)
        {
            TypeDefinition t = stack.Pop();
            yield return t;
            foreach (TypeDefinition n in t.NestedTypes) stack.Push(n);
        }
    }
}
