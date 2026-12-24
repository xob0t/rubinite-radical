// Shared Mono.Cecil IL helpers for Rubinite's repair and PS Vita passes (C# 5 + Mono.Cecil 0.10.0-beta6).
// Compiled alongside all pass sources via game-pack.json "pass_sources": ["passes/*.cs"]; never invoked as a pass.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class PassHelpers
{
    public const string CompatAssembly = "RubCompat";

    public static AssemblyNameReference EnsureAssemblyRef(ModuleDefinition module, string assemblyName)
    {
        AssemblyNameReference scope = module.AssemblyReferences.FirstOrDefault(
            a => string.Equals(a.Name, assemblyName, StringComparison.OrdinalIgnoreCase));
        if (scope == null)
        {
            scope = new AssemblyNameReference(assemblyName, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(scope);
        }
        return scope;
    }

    public static TypeReference FindOrMakeCompatType(ModuleDefinition module, string typeName)
    {
        return FindOrMakeCompatType(module, CompatAssembly, typeName, CompatAssembly);
    }

    public static TypeReference FindOrMakeCompatType(ModuleDefinition module, string ns, string typeName, string assemblyName)
    {
        TypeDefinition local = module.GetType(ns + "." + typeName);
        if (local != null) return local;
        AssemblyNameReference scope = EnsureAssemblyRef(module, assemblyName);
        return new TypeReference(ns, typeName, module, scope);
    }

    public static bool HasCallTo(MethodDefinition method, string declaringTypeFullName, string methodName)
    {
        if (method == null || !method.HasBody) return false;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == methodName && mr.DeclaringType != null &&
                mr.DeclaringType.FullName == declaringTypeFullName)
                return true;
        }
        return false;
    }

    public static MethodReference MakeCompatMethod(TypeReference compat, string name, TypeReference ret, params TypeReference[] ptypes)
    {
        var mr = new MethodReference(name, ret, compat) { HasThis = false };
        for (int i = 0; i < ptypes.Length; i++)
            mr.Parameters.Add(new ParameterDefinition(ptypes[i]));
        return mr;
    }

    public static FieldReference MakeCompatBool(ModuleDefinition module, TypeReference compat, string name)
    {
        return new FieldReference(name, module.TypeSystem.Boolean, compat);
    }

    public static FieldDefinition EnsureNonSerializedField(TypeDefinition type, string name, TypeReference fieldType, bool internalAccess)
    {
        FieldDefinition existing = type.Fields.FirstOrDefault(x => x.Name == name);
        if (existing != null) return existing;
        FieldAttributes attr = (internalAccess ? FieldAttributes.Assembly : FieldAttributes.Private) | FieldAttributes.NotSerialized;
        var field = new FieldDefinition(name, attr, fieldType);
        type.Fields.Add(field);
        return field;
    }

    public static MethodDefinition EnsureLifecycleMethod(ModuleDefinition module, TypeDefinition type, string name)
    {
        MethodDefinition m = type.Methods.FirstOrDefault(x => x.Name == name && !x.HasParameters && !x.IsStatic);
        if (m != null) return m;
        m = new MethodDefinition(name, MethodAttributes.Private | MethodAttributes.HideBySig, module.TypeSystem.Void);
        m.Body.GetILProcessor().Emit(OpCodes.Ret);
        type.Methods.Add(m);
        return m;
    }

    public static void ExpandShortBranches(MethodBody body)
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

    public static void RedirectBranches(MethodBody body, Instruction oldTarget, Instruction newTarget, Instruction skipInstruction)
    {
        foreach (Instruction ins in body.Instructions)
        {
            if (ins == skipInstruction) continue;
            if (ReferenceEquals(ins.Operand, oldTarget))
            {
                ins.Operand = newTarget;
            }
            else if (ins.Operand is Instruction[])
            {
                var targets = (Instruction[])ins.Operand;
                for (int i = 0; i < targets.Length; i++)
                    if (ReferenceEquals(targets[i], oldTarget)) targets[i] = newTarget;
            }
        }
        foreach (ExceptionHandler eh in body.ExceptionHandlers)
        {
            if (ReferenceEquals(eh.TryStart, oldTarget)) eh.TryStart = newTarget;
            if (ReferenceEquals(eh.TryEnd, oldTarget)) eh.TryEnd = newTarget;
            if (ReferenceEquals(eh.HandlerStart, oldTarget)) eh.HandlerStart = newTarget;
            if (ReferenceEquals(eh.HandlerEnd, oldTarget)) eh.HandlerEnd = newTarget;
            if (ReferenceEquals(eh.FilterStart, oldTarget)) eh.FilterStart = newTarget;
        }
    }

    public static void Prepend(MethodDefinition method, params Instruction[] ins)
    {
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        Instruction first = method.Body.Instructions[0];
        for (int i = 0; i < ins.Length; i++)
            il.InsertBefore(first, ins[i]);
    }

    public static int InsertBeforeRets(MethodDefinition method, Func<Instruction[]> makeIns)
    {
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        List<Instruction> rets = method.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToList();
        int n = 0;
        for (int r = 0; r < rets.Count; r++)
        {
            Instruction ret = rets[r];
            Instruction[] added = makeIns();
            if (added == null || added.Length == 0) continue;
            Instruction firstNew = added[0];
            for (int k = 0; k < added.Length; k++)
                il.InsertBefore(ret, added[k]);
            RedirectBranches(method.Body, ret, firstNew, null);
            n++;
        }
        return n;
    }

    public static TypeReference FindTypeRef(ModuleDefinition module, string ns, string name)
    {
        foreach (TypeReference tr in module.GetTypeReferences())
            if (tr.Namespace == ns && tr.Name == name) return tr;
        return null;
    }

    public static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
    {
        foreach (TypeDefinition t in types)
        {
            yield return t;
            if (t.HasNestedTypes)
                foreach (TypeDefinition n in AllTypes(t.NestedTypes))
                    yield return n;
        }
    }

    public static MethodDefinition FindMethod(TypeDefinition type, string name)
    {
        return type == null ? null : type.Methods.FirstOrDefault(m => m.Name == name && !m.HasParameters && m.HasBody);
    }

    public static FieldDefinition FindField(TypeDefinition type, string name)
    {
        return type == null ? null : type.Fields.FirstOrDefault(f => f.Name == name);
    }

    public static void PrependIfFlag(MethodDefinition method, FieldReference flag, params Instruction[] body)
    {
        Instruction first = method.Body.Instructions[0];
        var all = new Instruction[body.Length + 2];
        all[0] = Instruction.Create(OpCodes.Ldsfld, flag);
        all[1] = Instruction.Create(OpCodes.Brfalse, first);
        Array.Copy(body, 0, all, 2, body.Length);
        Prepend(method, all);
    }

    public static int PrependCacheReset(
        ModuleDefinition module,
        MethodDefinition method,
        TypeReference compat,
        FieldReference flag,
        FieldDefinition cacheField,
        string resetMethodName)
    {
        if (HasCallTo(method, compat.FullName, resetMethodName)) return 0;
        MethodReference reset = MakeCompatMethod(compat, resetMethodName, module.TypeSystem.Void, module.TypeSystem.Object);
        PrependIfFlag(method, flag,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldfld, cacheField),
            Instruction.Create(OpCodes.Call, reset));
        return 1;
    }

    public static int ReplaceGameObjectSetActive(MethodDefinition method, MethodReference helper)
    {
        int count = 0;
        foreach (Instruction ins in method.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if ((ins.OpCode == OpCodes.Callvirt || ins.OpCode == OpCodes.Call) && mr != null &&
                mr.DeclaringType.FullName == "UnityEngine.GameObject" && mr.Name == "SetActive" && mr.Parameters.Count == 1)
            {
                ins.OpCode = OpCodes.Call;
                ins.Operand = helper;
                count++;
            }
        }
        return count;
    }

    public static int PatchApplicationCoreInstall(
        ModuleDefinition module,
        TypeReference compat,
        string passName,
        string logLine,
        List<string> log,
        List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        MethodDefinition awake = FindMethod(core, "Awake");
        if (awake == null)
        {
            errors.Add(passName + ": ApplicationCore.Awake not found");
            return 0;
        }
        if (HasCallTo(awake, compat.FullName, "Install")) return 0;
        Prepend(awake, Instruction.Create(OpCodes.Call, MakeCompatMethod(compat, "Install", module.TypeSystem.Void)));
        log.Add(logLine);
        return 1;
    }
}
