// PS Vita static-cosmetic script cuts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Makes purely cosmetic per-frame scripts static or camera-dirty-driven on PS Vita
// while keeping PC completely untouched (feature flags are checked in IL BEFORE any
// argument evaluation or helper call).
//
// Dispatches by types present in `module`:
//   - Assembly-CSharp.dll:
//       Install (ApplicationCore.Awake)
//       BrokenExplosion.{Start, Broken}
//       ParallaxObject.LateUpdate
//   - Assembly-CSharp-firstpass.dll:
//       BlendModes.BlendModeEffect.LateUpdate

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaStaticCosmetics
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaStaticCosmetics";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool isMain = module.GetType("ApplicationCore") != null;
        bool isFirstpass = module.GetType("BlendModes.BlendModeEffect") != null;
        if (!isMain && !isFirstpass)
        {
            errors.Add("VitaStaticCosmetics: unexpected module " + module.Name);
            return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compatTypeRef = new TypeReference("RubCompat", "VitaStaticCosmetics", module, compatRef);

        int sites = 0;
        if (isMain)
        {
            sites += PatchInstall(module, compatTypeRef, log, errors);
            sites += PatchBrokenExplosion(module, compatTypeRef, log, errors);
            sites += PatchParallaxObject(module, compatTypeRef, log, errors);
        }
        if (isFirstpass)
        {
            sites += PatchBlendModeEffect(module, compatTypeRef, log, errors);
        }
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName)
    {
        if (method == null || !method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == methodName && mr.DeclaringType != null && mr.DeclaringType.FullName == CompatType)
                return true;
        }
        return false;
    }

    static MethodReference MakeCompat(
        TypeReference compatTypeRef,
        string name,
        TypeReference ret,
        params TypeReference[] ptypes)
    {
        var mr = new MethodReference(name, ret, compatTypeRef) { HasThis = false };
        for (int i = 0; i < ptypes.Length; i++)
            mr.Parameters.Add(new ParameterDefinition(ptypes[i]));
        return mr;
    }

    static FieldReference MakeCompatBoolField(ModuleDefinition module, TypeReference compatTypeRef, string name)
    {
        return new FieldReference(name, module.TypeSystem.Boolean, compatTypeRef);
    }

    static void Prepend(MethodDefinition method, params Instruction[] ins)
    {
        ILProcessor il = method.Body.GetILProcessor();
        Instruction first = method.Body.Instructions[0];
        for (int i = 0; i < ins.Length; i++)
            il.InsertBefore(first, ins[i]);
    }

    static TypeReference FindCoreType(ModuleDefinition module, string ns, string name)
    {
        foreach (TypeReference tr in module.GetTypeReferences())
            if (tr.Namespace == ns && tr.Name == name) return tr;
        return null;
    }

    static MethodReference FindMethodRef(ModuleDefinition module, string declFullName, string name, int paramCount)
    {
        foreach (MemberReference mr in module.GetMemberReferences())
        {
            var m = mr as MethodReference;
            if (m != null && m.DeclaringType != null && m.DeclaringType.FullName == declFullName &&
                m.Name == name && m.Parameters.Count == paramCount)
                return m;
        }
        return null;
    }

    static int PatchInstall(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition app = module.GetType("ApplicationCore");
        MethodDefinition awake = app != null ? app.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters) : null;
        if (awake == null || !awake.HasBody)
        {
            errors.Add("VitaStaticCosmetics: ApplicationCore.Awake not found");
            return 0;
        }
        if (HasCallTo(awake, "Install")) return 0;

        MethodReference installRef = MakeCompat(compat, "Install", module.TypeSystem.Void);
        Prepend(awake, Instruction.Create(OpCodes.Call, installRef));
        log.Add("VITA_STATIC_COSMETICS install -> ApplicationCore.Awake");
        return 1;
    }

    static int PatchBrokenExplosion(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("BrokenExplosion");
        if (t == null)
        {
            errors.Add("VitaStaticCosmetics: BrokenExplosion not found");
            return 0;
        }
        FieldDefinition isBrokenField = t.Fields.FirstOrDefault(f => f.Name == "isBroken");
        FieldDefinition brokenParts = t.Fields.FirstOrDefault(f => f.Name == "brokenPartsPoint");
        MethodDefinition start = t.Methods.FirstOrDefault(m => m.Name == "Start" && !m.HasParameters);
        MethodDefinition broken = t.Methods.FirstOrDefault(m => m.Name == "Broken" && m.Parameters.Count == 1);
        TypeReference behaviourRef = FindCoreType(module, "UnityEngine", "Behaviour");
        TypeReference goRef = FindCoreType(module, "UnityEngine", "GameObject");
        if (isBrokenField == null || brokenParts == null || start == null || !start.HasBody ||
            broken == null || !broken.HasBody || behaviourRef == null || goRef == null)
        {
            errors.Add("VitaStaticCosmetics: BrokenExplosion members or Unity types not found");
            return 0;
        }

        FieldReference brokenOnField = MakeCompatBoolField(module, compat, "s_BrokenOn");
        int sites = 0;

        if (!HasCallTo(start, "OnBrokenStart"))
        {
            MethodReference onStartRef = MakeCompat(compat, "OnBrokenStart", module.TypeSystem.Void,
                behaviourRef, module.TypeSystem.Boolean, goRef);
            ILProcessor il = start.Body.GetILProcessor();
            List<Instruction> rets = start.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList();
            Instruction epilogue = Instruction.Create(OpCodes.Ldsfld, brokenOnField);
            Instruction done = Instruction.Create(OpCodes.Ret);
            il.Append(epilogue);
            il.Append(Instruction.Create(OpCodes.Brfalse, done));
            il.Append(Instruction.Create(OpCodes.Ldarg_0));
            il.Append(Instruction.Create(OpCodes.Ldarg_0));
            il.Append(Instruction.Create(OpCodes.Ldfld, isBrokenField));
            il.Append(Instruction.Create(OpCodes.Ldarg_0));
            il.Append(Instruction.Create(OpCodes.Ldfld, brokenParts));
            il.Append(Instruction.Create(OpCodes.Call, onStartRef));
            il.Append(done);
            foreach (Instruction ret in rets)
            {
                ret.OpCode = OpCodes.Br;
                ret.Operand = epilogue;
            }
            log.Add("VITA_STATIC_COSMETICS BrokenExplosion.Start -> guarded park unbroken");
            sites++;
        }

        // Hook ONLY post-commit returns in Broken(Vector2) (after `stfld isBroken`), leaving the
        // early `if (isBroken) return;` untouched so already-broken / disabled props are never woken.
        if (!HasCallTo(broken, "OnBrokenCommitted"))
        {
            var body = broken.Body.Instructions;
            int commitIdx = -1;
            for (int i = 0; i < body.Count; i++)
            {
                var fr = body[i].Operand as FieldReference;
                if (body[i].OpCode == OpCodes.Stfld && fr != null && fr.Name == "isBroken")
                {
                    commitIdx = i;
                    break;
                }
            }
            if (commitIdx < 0)
            {
                errors.Add("VitaStaticCosmetics: BrokenExplosion.Broken missing stfld isBroken");
                return sites;
            }
            List<Instruction> postCommitRets = new List<Instruction>();
            for (int i = commitIdx + 1; i < body.Count; i++)
            {
                if (body[i].OpCode == OpCodes.Ret)
                    postCommitRets.Add(body[i]);
            }
            if (postCommitRets.Count == 0)
            {
                errors.Add("VitaStaticCosmetics: BrokenExplosion.Broken missing post-commit ret");
                return sites;
            }

            MethodReference wakeRef = MakeCompat(compat, "OnBrokenCommitted", module.TypeSystem.Void, behaviourRef);
            ILProcessor il = broken.Body.GetILProcessor();
            Instruction epilogue = Instruction.Create(OpCodes.Ldsfld, brokenOnField);
            Instruction done = Instruction.Create(OpCodes.Ret);
            il.Append(epilogue);
            il.Append(Instruction.Create(OpCodes.Brfalse, done));
            il.Append(Instruction.Create(OpCodes.Ldarg_0));
            il.Append(Instruction.Create(OpCodes.Call, wakeRef));
            il.Append(done);
            foreach (Instruction ret in postCommitRets)
            {
                ret.OpCode = OpCodes.Br;
                ret.Operand = epilogue;
            }
            log.Add("VITA_STATIC_COSMETICS BrokenExplosion.Broken -> post-commit guarded wake (" + postCommitRets.Count + " rets)");
            sites++;
        }

        return sites;
    }

    static int PatchParallaxObject(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ParallaxObject");
        MethodDefinition late = t != null ? t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters) : null;
        if (t == null || late == null || !late.HasBody)
        {
            errors.Add("VitaStaticCosmetics: ParallaxObject.LateUpdate not found");
            return 0;
        }
        if (HasCallTo(late, "RegisterParallax")) return 0;

        // Insert right before the final `ret` (which only runs after Camera.main positioned the layer).
        Instruction lastRet = late.Body.Instructions.LastOrDefault(i => i.OpCode == OpCodes.Ret);
        if (lastRet == null)
        {
            errors.Add("VitaStaticCosmetics: ParallaxObject.LateUpdate missing ret");
            return 0;
        }

        FieldReference parallaxOnField = MakeCompatBoolField(module, compat, "s_ParallaxOn");
        MethodReference regRef = MakeCompat(compat, "RegisterParallax", module.TypeSystem.Void, t);
        ILProcessor il = late.Body.GetILProcessor();
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Ldsfld, parallaxOnField));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Brfalse, lastRet));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Call, regRef));
        log.Add("VITA_STATIC_COSMETICS ParallaxObject.LateUpdate -> guarded hub registration");
        return 1;
    }

    static int PatchBlendModeEffect(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("BlendModes.BlendModeEffect");
        MethodDefinition late = t != null ? t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters) : null;
        FieldDefinition skipping = t != null ? t.Fields.FirstOrDefault(f => f.Name == "_skippingRender") : null;
        FieldDefinition graphic = t != null ? t.Fields.FirstOrDefault(f => f.Name == "_maskableGraphic") : null;
        TypeReference behaviourRef = FindCoreType(module, "UnityEngine", "Behaviour");
        MethodReference opInequality = FindMethodRef(module, "UnityEngine.Object", "op_Inequality", 2);
        if (t == null || late == null || !late.HasBody || skipping == null || graphic == null ||
            behaviourRef == null || opInequality == null)
        {
            errors.Add("VitaStaticCosmetics: BlendModeEffect members not found");
            return 0;
        }
        if (HasCallTo(late, "AfterBlendModeLateUpdate")) return 0;

        // Find the initial `Application.isPlaying` guard so any ret emitted before it (e.g. a
        // prepended VitaScriptCuts guard) or the guard's own early-return ret is left untouched.
        var body = late.Body.Instructions;
        int isPlayingIdx = -1;
        for (int i = 0; i < body.Count; i++)
        {
            var mr = body[i].Operand as MethodReference;
            if (mr != null && mr.Name == "get_isPlaying") { isPlayingIdx = i; break; }
        }
        if (isPlayingIdx < 0)
        {
            errors.Add("VitaStaticCosmetics: BlendModeEffect.LateUpdate missing get_isPlaying");
            return 0;
        }
        int guardRetIdx = -1;
        for (int i = isPlayingIdx + 1; i < body.Count; i++)
        {
            if (body[i].OpCode == OpCodes.Ret) { guardRetIdx = i; break; }
        }
        if (guardRetIdx < 0)
        {
            errors.Add("VitaStaticCosmetics: BlendModeEffect.LateUpdate missing isPlaying guard ret");
            return 0;
        }
        List<Instruction> tailRets = new List<Instruction>();
        for (int i = guardRetIdx + 1; i < body.Count; i++)
        {
            if (body[i].OpCode == OpCodes.Ret) tailRets.Add(body[i]);
        }
        if (tailRets.Count == 0)
        {
            errors.Add("VitaStaticCosmetics: BlendModeEffect.LateUpdate missing body ret");
            return 0;
        }

        FieldReference blendOnField = MakeCompatBoolField(module, compat, "s_BlendModeOn");
        MethodReference afterRef = MakeCompat(compat, "AfterBlendModeLateUpdate", module.TypeSystem.Void,
            behaviourRef, module.TypeSystem.Boolean, module.TypeSystem.Boolean);
        ILProcessor il = late.Body.GetILProcessor();
        Instruction epilogue = Instruction.Create(OpCodes.Ldsfld, blendOnField);
        Instruction done = Instruction.Create(OpCodes.Ret);
        il.Append(epilogue);
        il.Append(Instruction.Create(OpCodes.Brfalse, done));
        il.Append(Instruction.Create(OpCodes.Ldarg_0));
        il.Append(Instruction.Create(OpCodes.Ldarg_0));
        il.Append(Instruction.Create(OpCodes.Ldfld, skipping));
        il.Append(Instruction.Create(OpCodes.Ldarg_0));
        il.Append(Instruction.Create(OpCodes.Ldfld, graphic));
        il.Append(Instruction.Create(OpCodes.Ldnull));
        il.Append(Instruction.Create(OpCodes.Call, opInequality));
        il.Append(Instruction.Create(OpCodes.Call, afterRef));
        il.Append(done);

        for (int i = 0; i < tailRets.Count; i++)
        {
            tailRets[i].OpCode = OpCodes.Br;
            tailRets[i].Operand = epilogue;
        }
        log.Add("VITA_STATIC_COSMETICS BlendModeEffect.LateUpdate -> guarded allowlist freeze");
        return 1;
    }
}
