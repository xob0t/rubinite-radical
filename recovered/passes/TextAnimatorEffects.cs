// Febucci TextAnimator 1.x finds its built-in effects (<shake>, <wave>, <fade>...) by scanning
// AppDomain.GetAssemblies() for classes carrying an EffectInfoAttribute (C# 5 + Mono.Cecil 0.10.0-beta6). dn2cpp
// collapses every assembly into one image and answers GetAssemblies() with an empty array, so the scan finds nothing:
// every effect tag is unknown, TextAnimator logs "Effect Tag ... is not recognized" and leaves tags such as
// <shake a=0.2> in the text, where TMP shows them as written.
//
// This pass replaces the body of TAnimBuilder's PopulateEffectsFromAssembly<T>(ref Dictionary<string, Type>) with
// the scan's result, read from this module at build time: for each non-abstract class with an EffectInfoAttribute
// and a tag, `if (typeof(C).IsSubclassOf(typeof(T)) && !d.ContainsKey(tag)) d.Add(tag, typeof(C));`. Rubinite's
// effects are all in this assembly. The classes are then created as before, through Activator.CreateInstance(Type).
using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class TextAnimatorEffects
{
    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition builder = module.GetType("Febucci.UI.Core.TAnimBuilder");
        MethodDefinition populate = builder == null ? null : builder.Methods.FirstOrDefault(
            m => m.Name.Contains("PopulateEffectsFromAssembly") && m.HasGenericParameters && m.Parameters.Count == 1);
        if (populate == null)
        {
            errors.Add("TEXTANIMATOR: TAnimBuilder.PopulateEffectsFromAssembly<T> not found");
            return 0;
        }
        // The references the new body needs, all already in the module: Dictionary<string, Type>.ContainsKey and
        // .Add (this method), Type.GetTypeFromHandle (BuildTagsDatabase) and Type.IsSubclassOf (the scan's filter).
        MethodReference containsKey = Called(populate, "ContainsKey");
        MethodReference add = Called(populate, "Add");
        MethodReference typeFromHandle = CalledAnywhere(module, "GetTypeFromHandle", "System.Type");
        MethodReference isSubclassOf = CalledAnywhere(module, "IsSubclassOf", "System.Type");
        if (containsKey == null || add == null || typeFromHandle == null || isSubclassOf == null)
        {
            errors.Add("TEXTANIMATOR: a method the new body calls isn't referenced in the module");
            return 0;
        }

        var effects = new List<KeyValuePair<string, TypeDefinition>>();
        foreach (TypeDefinition t in module.GetTypes())
        {
            if (!t.IsClass || t.IsAbstract) continue;
            CustomAttribute info = t.CustomAttributes.FirstOrDefault(a => a.AttributeType.Name == "EffectInfoAttribute");
            if (info == null || info.ConstructorArguments.Count == 0) continue;
            string tag = info.ConstructorArguments[0].Value as string;
            if (string.IsNullOrEmpty(tag)) continue;
            effects.Add(new KeyValuePair<string, TypeDefinition>(tag, t));
        }

        MethodBody body = populate.Body;
        body.Instructions.Clear();
        body.Variables.Clear();
        body.ExceptionHandlers.Clear();
        ILProcessor il = body.GetILProcessor();
        GenericParameter T = populate.GenericParameters[0];
        foreach (var e in effects)
        {
            Instruction next = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldtoken, e.Value);
            il.Emit(OpCodes.Call, typeFromHandle);
            il.Emit(OpCodes.Ldtoken, T);
            il.Emit(OpCodes.Call, typeFromHandle);
            il.Emit(OpCodes.Callvirt, isSubclassOf);
            il.Emit(OpCodes.Brfalse, next);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldind_Ref);
            il.Emit(OpCodes.Ldstr, e.Key);
            il.Emit(OpCodes.Callvirt, containsKey);
            il.Emit(OpCodes.Brtrue, next);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldind_Ref);
            il.Emit(OpCodes.Ldstr, e.Key);
            il.Emit(OpCodes.Ldtoken, e.Value);
            il.Emit(OpCodes.Call, typeFromHandle);
            il.Emit(OpCodes.Callvirt, add);
            il.Append(next);
        }
        il.Emit(OpCodes.Ret);
        log.Add("TEXTANIMATOR " + effects.Count + " effects registered without the assembly scan: " +
                string.Join(", ", effects.Select(e => e.Key + "=" + e.Value.Name).ToArray()));
        return effects.Count;
    }

    static MethodReference Called(MethodDefinition method, string name)
    {
        return method.Body.Instructions.Select(i => i.Operand as MethodReference)
            .FirstOrDefault(m => m != null && m.Name == name);
    }

    static MethodReference CalledAnywhere(ModuleDefinition module, string name, string declaringType)
    {
        foreach (TypeDefinition t in module.GetTypes())
            foreach (MethodDefinition m in t.Methods)
            {
                if (!m.HasBody) continue;
                foreach (Instruction i in m.Body.Instructions)
                {
                    var r = i.Operand as MethodReference;
                    if (r != null && r.Name == name && r.DeclaringType.FullName == declaringType) return r;
                }
            }
        return null;
    }
}
