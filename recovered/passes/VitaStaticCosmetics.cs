// PS Vita static-cosmetic script cuts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Makes purely cosmetic per-frame scripts static (or event-driven / dirty-checked) on PS Vita
// while keeping PC completely untouched.
//
// Dispatches by types present in `module`:
//   - Assembly-CSharp.dll:
//       Install (ApplicationCore.Awake)
//       BrokenExplosion.{Start, Broken, SetBroken}
//       ParallaxObject.LateUpdate
//       TextAutoSetRectSize.LateUpdate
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
            sites += PatchTextAutoSetRectSize(module, compatTypeRef, log, errors);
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
        FieldDefinition brokenParts = t.Fields.FirstOrDefault(f => f.Name == "brokenPartsPoint");
        MethodDefinition start = t.Methods.FirstOrDefault(m => m.Name == "Start" && !m.HasParameters);
        MethodDefinition broken = t.Methods.FirstOrDefault(m => m.Name == "Broken" && m.Parameters.Count == 1);
        MethodDefinition setBroken = t.Methods.FirstOrDefault(m => m.Name == "SetBroken" && !m.HasParameters);
        TypeReference behaviourRef = FindCoreType(module, "UnityEngine", "Behaviour");
        TypeReference goRef = FindCoreType(module, "UnityEngine", "GameObject");
        if (brokenParts == null || start == null || !start.HasBody || broken == null || !broken.HasBody ||
            setBroken == null || !setBroken.HasBody || behaviourRef == null || goRef == null)
        {
            errors.Add("VitaStaticCosmetics: BrokenExplosion members or Unity types not found");
            return 0;
        }

        int sites = 0;
        if (!HasCallTo(start, "OnBrokenStart"))
        {
            MethodReference onStartRef = MakeCompat(compat, "OnBrokenStart", module.TypeSystem.Void, behaviourRef, goRef);
            ILProcessor il = start.Body.GetILProcessor();
            List<Instruction> rets = start.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList();
            Instruction epilogue = Instruction.Create(OpCodes.Ldarg_0);
            il.Append(epilogue);
            il.Append(Instruction.Create(OpCodes.Ldarg_0));
            il.Append(Instruction.Create(OpCodes.Ldfld, brokenParts));
            il.Append(Instruction.Create(OpCodes.Call, onStartRef));
            il.Append(Instruction.Create(OpCodes.Ret));
            foreach (Instruction ret in rets)
            {
                ret.OpCode = OpCodes.Br;
                ret.Operand = epilogue;
            }
            log.Add("VITA_STATIC_COSMETICS BrokenExplosion.Start -> park unbroken");
            sites++;
        }

        MethodReference wakeRef = MakeCompat(compat, "OnBrokenWake", module.TypeSystem.Void, behaviourRef);
        if (!HasCallTo(broken, "OnBrokenWake"))
        {
            Prepend(broken, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, wakeRef));
            log.Add("VITA_STATIC_COSMETICS BrokenExplosion.Broken -> wake");
            sites++;
        }
        if (!HasCallTo(setBroken, "OnBrokenWake"))
        {
            Prepend(setBroken, Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Call, wakeRef));
            log.Add("VITA_STATIC_COSMETICS BrokenExplosion.SetBroken -> wake");
            sites++;
        }
        return sites;
    }

    static int PatchParallaxObject(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("ParallaxObject");
        TypeDefinition inf = module.GetType("InfinityArea");
        MethodDefinition late = t != null ? t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters) : null;
        TypeReference behaviourRef = FindCoreType(module, "UnityEngine", "Behaviour");
        TypeReference objRef = FindCoreType(module, "UnityEngine", "Object");
        TypeReference compRef = FindCoreType(module, "UnityEngine", "Component");
        if (t == null || inf == null || late == null || !late.HasBody || behaviourRef == null || objRef == null || compRef == null)
        {
            errors.Add("VitaStaticCosmetics: ParallaxObject/InfinityArea or Unity types not found");
            return 0;
        }
        if (HasCallTo(late, "AfterParallaxLateUpdate")) return 0;

        MethodReference opInequality = FindMethodRef(module, "UnityEngine.Object", "op_Inequality", 2);
        if (opInequality == null)
        {
            errors.Add("VitaStaticCosmetics: Object.op_Inequality not found");
            return 0;
        }

        // Build generic Component.GetComponentInParent<InfinityArea>() (zero reflection).
        var getParentOpen = new MethodReference("GetComponentInParent", module.TypeSystem.Void, compRef)
        {
            HasThis = true,
        };
        var gp = new GenericParameter("T", getParentOpen);
        getParentOpen.GenericParameters.Add(gp);
        getParentOpen.ReturnType = gp;
        var getParentInf = new GenericInstanceMethod(getParentOpen);
        getParentInf.GenericArguments.Add(inf);

        // Insert right before the final `ret` (which only runs after Camera.main positioned the layer).
        Instruction lastRet = late.Body.Instructions.LastOrDefault(i => i.OpCode == OpCodes.Ret);
        if (lastRet == null)
        {
            errors.Add("VitaStaticCosmetics: ParallaxObject.LateUpdate missing ret");
            return 0;
        }

        MethodReference afterRef = MakeCompat(compat, "AfterParallaxLateUpdate", module.TypeSystem.Void, behaviourRef, module.TypeSystem.Boolean);
        ILProcessor il = late.Body.GetILProcessor();
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Call, getParentInf));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Ldnull));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Call, opInequality));
        il.InsertBefore(lastRet, Instruction.Create(OpCodes.Call, afterRef));
        log.Add("VITA_STATIC_COSMETICS ParallaxObject.LateUpdate -> freeze static");
        return 1;
    }

    static int PatchTextAutoSetRectSize(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeDefinition t = module.GetType("TextAutoSetRectSize");
        FieldDefinition textField = t != null ? t.Fields.FirstOrDefault(f => f.Name == "_text") : null;
        MethodDefinition late = t != null ? t.Methods.FirstOrDefault(m => m.Name == "LateUpdate" && !m.HasParameters) : null;
        if (t == null || textField == null || late == null || !late.HasBody)
        {
            errors.Add("VitaStaticCosmetics: TextAutoSetRectSize.LateUpdate or _text not found");
            return 0;
        }
        if (HasCallTo(late, "ShouldSkipTextAutoSize")) return 0;

        // Reuse the exact TMP_Text::get_text() and Object::op_Equality / Object::GetInstanceID refs from the module.
        MethodReference getText = late.Body.Instructions
            .Select(i => i.Operand as MethodReference)
            .FirstOrDefault(mr => mr != null && mr.Name == "get_text" && !mr.HasParameters);
        MethodReference opEquality = FindMethodRef(module, "UnityEngine.Object", "op_Equality", 2);
        MethodReference getId = FindMethodRef(module, "UnityEngine.Object", "GetInstanceID", 0);
        if (getText == null || opEquality == null)
        {
            errors.Add("VitaStaticCosmetics: TextAutoSetRectSize helper refs not found");
            return 0;
        }
        if (getId == null)
        {
            TypeReference objRef = FindCoreType(module, "UnityEngine", "Object");
            getId = new MethodReference("GetInstanceID", module.TypeSystem.Int32, objRef) { HasThis = true };
        }

        MethodReference skipRef = MakeCompat(compat, "ShouldSkipTextAutoSize", module.TypeSystem.Boolean,
            module.TypeSystem.Int32, module.TypeSystem.String);

        // Emit at entry:
        //   if (_text != null && ShouldSkipTextAutoSize(this.GetInstanceID(), _text.text)) return;
        Instruction origFirst = late.Body.Instructions[0];
        ILProcessor il = late.Body.GetILProcessor();
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldfld, textField));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldnull));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Call, opEquality));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Brtrue, origFirst));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Call, getId));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldarg_0));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ldfld, textField));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Callvirt, getText));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Call, skipRef));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Brfalse, origFirst));
        il.InsertBefore(origFirst, Instruction.Create(OpCodes.Ret));
        log.Add("VITA_STATIC_COSMETICS TextAutoSetRectSize.LateUpdate -> dirty-check text");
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

        MethodReference afterRef = MakeCompat(compat, "AfterBlendModeLateUpdate", module.TypeSystem.Void,
            behaviourRef, module.TypeSystem.Boolean, module.TypeSystem.Boolean);
        ILProcessor il = late.Body.GetILProcessor();
        Instruction epilogue = Instruction.Create(OpCodes.Ldarg_0);
        il.Append(epilogue);
        il.Append(Instruction.Create(OpCodes.Ldarg_0));
        il.Append(Instruction.Create(OpCodes.Ldfld, skipping));
        il.Append(Instruction.Create(OpCodes.Ldarg_0));
        il.Append(Instruction.Create(OpCodes.Ldfld, graphic));
        il.Append(Instruction.Create(OpCodes.Ldnull));
        il.Append(Instruction.Create(OpCodes.Call, opInequality));
        il.Append(Instruction.Create(OpCodes.Call, afterRef));
        il.Append(Instruction.Create(OpCodes.Ret));

        for (int i = 0; i < tailRets.Count; i++)
        {
            tailRets[i].OpCode = OpCodes.Br;
            tailRets[i].Operand = epilogue;
        }
        log.Add("VITA_STATIC_COSMETICS BlendModeEffect.LateUpdate -> freeze static world lights");
        return 1;
    }
}
