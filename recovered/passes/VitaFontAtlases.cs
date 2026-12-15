// PS Vita font atlas residency Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6):
// - Assembly-CSharp: prepends RubCompat.VitaFontAtlases.Install() to ApplicationCore.Awake (no-op on PC default).
// - Unity.TextMeshPro: guards TMP fallback lookup entry points with a zero-overhead `s_HasHidden` check so any
//   synchronous ForceMeshUpdate / GetPreferredValues / HasCharacter call during the scene-load prewarm hide window
//   restores hidden fallbacks on demand before returning a missing glyph (while in-locale text never restores early).

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaFontAtlases
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaFontAtlases";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") != null)
            return PatchApplicationCore(module, log, errors);
        if (module.GetType("TMPro.TMP_FontAssetUtilities") != null)
            return PatchTextMeshPro(module, log, errors);
        errors.Add("VitaFontAtlases: unexpected module " + module.Name);
        return 0;
    }

    static AssemblyNameReference EnsureCompatRef(ModuleDefinition module)
    {
        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        return compatRef;
    }

    static int PatchApplicationCore(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition app = module.GetType("ApplicationCore");
        MethodDefinition awake = app.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters);
        if (awake == null || !awake.HasBody)
        {
            errors.Add("VitaFontAtlases: ApplicationCore.Awake not found");
            return 0;
        }
        if (AlreadyCalls(awake, "Install")) return 0;

        var compat = new TypeReference("RubCompat", "VitaFontAtlases", module, EnsureCompatRef(module));
        var install = new MethodReference("Install", module.TypeSystem.Void, compat) { HasThis = false };
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("VITA_FONT_ATLASES install -> ApplicationCore.Awake");
        return 1;
    }

    static int PatchTextMeshPro(ModuleDefinition module, List<string> log, List<string> errors)
    {
        var compat = new TypeReference("RubCompat", "VitaFontAtlases", module, EnsureCompatRef(module));
        var hasHiddenField = new FieldReference("s_HasHidden", module.TypeSystem.Boolean, compat);
        var ensureUnicode = new MethodReference("EnsureFallbackForUnicode", module.TypeSystem.Void, compat) { HasThis = false };
        ensureUnicode.Parameters.Add(new ParameterDefinition(module.TypeSystem.UInt32));
        var ensureString = new MethodReference("EnsureFallbackForString", module.TypeSystem.Void, compat) { HasThis = false };
        ensureString.Parameters.Add(new ParameterDefinition(module.TypeSystem.String));
        var restoreUnicode = new MethodReference("RestoreIfHiddenHasUnicode", module.TypeSystem.Boolean, compat) { HasThis = false };
        restoreUnicode.Parameters.Add(new ParameterDefinition(module.TypeSystem.UInt32));
        var restoreString = new MethodReference("RestoreIfHiddenHasString", module.TypeSystem.Boolean, compat) { HasThis = false };
        restoreString.Parameters.Add(new ParameterDefinition(module.TypeSystem.String));

        int sites = 0;

        TypeDefinition fau = module.GetType("TMPro.TMP_FontAssetUtilities");
        MethodDefinition getChar = fau != null ? fau.Methods.FirstOrDefault(m =>
            m.Name == "GetCharacterFromFontAsset" && m.Parameters.Count == 6 &&
            m.Parameters[0].ParameterType.FullName == "System.UInt32") : null;
        if (getChar == null || !getChar.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontAssetUtilities.GetCharacterFromFontAsset(6) not found");
        else if (PatchLookupMethod(getChar, hasHiddenField, ensureUnicode, restoreUnicode, 0, 2, -1, false, null, null, log))
            sites++;

        MethodDefinition getChars = fau != null ? fau.Methods.FirstOrDefault(m =>
            m.Name == "GetCharacterFromFontAssets" && m.Parameters.Count == 7 &&
            m.Parameters[0].ParameterType.FullName == "System.UInt32") : null;
        if (getChars == null || !getChars.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontAssetUtilities.GetCharacterFromFontAssets(7) not found");
        else if (PatchLookupMethod(getChars, hasHiddenField, ensureUnicode, restoreUnicode, 0, -1, 2, false, null, null, log))
            sites++;

        TypeDefinition fa = module.GetType("TMPro.TMP_FontAsset");
        MethodDefinition hasChar = fa != null ? fa.Methods.FirstOrDefault(m =>
            m.Name == "HasCharacter" && m.Parameters.Count == 3 &&
            m.Parameters[0].ParameterType.FullName == "System.Char") : null;
        if (hasChar == null || !hasChar.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontAsset.HasCharacter(3) not found");
        else if (PatchLookupMethod(hasChar, hasHiddenField, ensureUnicode, restoreUnicode, 1, 2, -1, true, null, null, log))
            sites++;

        MethodDefinition hasChars = fa != null ? fa.Methods.FirstOrDefault(m =>
            m.Name == "HasCharacters" && m.Parameters.Count == 4 &&
            m.Parameters[0].ParameterType.FullName == "System.String" &&
            m.Parameters[1].ParameterType.FullName == "System.UInt32[]&") : null;
        if (hasChars == null || !hasChars.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontAsset.HasCharacters(4) not found");
        else if (PatchLookupMethod(hasChars, hasHiddenField, ensureString, restoreString, 1, 3, -1, true, null, null, log))
            sites++;

        TypeDefinition fu = module.GetType("TMPro.TMP_FontUtilities");
        MethodDefinition searchSingle = fu != null ? fu.Methods.FirstOrDefault(m =>
            m.Name == "SearchForCharacter" && m.Parameters.Count == 3 &&
            m.Parameters[0].ParameterType.FullName == "TMPro.TMP_FontAsset") : null;
        if (searchSingle == null || !searchSingle.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontUtilities.SearchForCharacter(TMP_FontAsset,3) not found");
        else if (PatchLookupMethod(searchSingle, hasHiddenField, ensureUnicode, restoreUnicode, 1, -1, -1, false, null, null, log))
            sites++;

        FieldDefinition searchedField = fu != null ? fu.Fields.FirstOrDefault(f => f.Name == "k_searchedFontAssets") : null;
        MethodReference searchedClear = (searchedField != null && searchSingle != null && searchSingle.HasBody)
            ? searchSingle.Body.Instructions.Select(i => i.Operand as MethodReference)
                .FirstOrDefault(mr => mr != null && mr.Name == "Clear" && mr.DeclaringType != null &&
                                      mr.DeclaringType.FullName == searchedField.FieldType.FullName)
            : null;
        MethodDefinition searchList = fu != null ? fu.Methods.FirstOrDefault(m =>
            m.Name == "SearchForCharacter" && m.Parameters.Count == 3 &&
            m.Parameters[0].ParameterType.FullName.StartsWith("System.Collections.Generic.List`1", StringComparison.Ordinal)) : null;
        if (searchList == null || !searchList.HasBody)
            errors.Add("VitaFontAtlases: TMP_FontUtilities.SearchForCharacter(List,3) not found");
        else if (searchedField == null || searchedClear == null)
            errors.Add("VitaFontAtlases: TMP_FontUtilities.k_searchedFontAssets or List<int>.Clear() not found");
        else if (PatchLookupMethod(searchList, hasHiddenField, ensureUnicode, restoreUnicode, 1, -1, 0, false, searchedField, searchedClear, log))
            sites++;

        return sites;
    }

    static bool AlreadyCalls(MethodDefinition m, string methodName)
    {
        foreach (Instruction ins in m.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == methodName && mr.DeclaringType != null && mr.DeclaringType.FullName == CompatType)
                return true;
        }
        return false;
    }

    static Instruction LoadArg(ILProcessor il, int index)
    {
        if (index == 0) return il.Create(OpCodes.Ldarg_0);
        if (index == 1) return il.Create(OpCodes.Ldarg_1);
        if (index == 2) return il.Create(OpCodes.Ldarg_2);
        if (index == 3) return il.Create(OpCodes.Ldarg_3);
        return il.Create(OpCodes.Ldarg, index);
    }

    static void ExpandShortBranches(MethodBody body)
    {
        foreach (Instruction ins in body.Instructions)
        {
            OpCode c = ins.OpCode;
            if (c == OpCodes.Br_S) ins.OpCode = OpCodes.Br;
            else if (c == OpCodes.Brfalse_S) ins.OpCode = OpCodes.Brfalse;
            else if (c == OpCodes.Brtrue_S) ins.OpCode = OpCodes.Brtrue;
            else if (c == OpCodes.Beq_S) ins.OpCode = OpCodes.Beq;
            else if (c == OpCodes.Bge_S) ins.OpCode = OpCodes.Bge;
            else if (c == OpCodes.Bgt_S) ins.OpCode = OpCodes.Bgt;
            else if (c == OpCodes.Ble_S) ins.OpCode = OpCodes.Ble;
            else if (c == OpCodes.Blt_S) ins.OpCode = OpCodes.Blt;
            else if (c == OpCodes.Bne_Un_S) ins.OpCode = OpCodes.Bne_Un;
            else if (c == OpCodes.Bge_Un_S) ins.OpCode = OpCodes.Bge_Un;
            else if (c == OpCodes.Bgt_Un_S) ins.OpCode = OpCodes.Bgt_Un;
            else if (c == OpCodes.Ble_Un_S) ins.OpCode = OpCodes.Ble_Un;
            else if (c == OpCodes.Blt_Un_S) ins.OpCode = OpCodes.Blt_Un;
            else if (c == OpCodes.Leave_S) ins.OpCode = OpCodes.Leave;
        }
    }

    // Rewrites a TMP lookup method with:
    // 1) Entry fast-path guard: if (s_HasHidden [&& flagArg]) EnsureFallbackFor*(keyArg);
    // 2) Miss retry at each Ret: if (retVal == null/false && s_HasHidden [&& flagArg] [&& nonNullArg != null] &&
    //    RestoreIfHiddenHas*(keyArg)) [if (clearListField != null) clearListField.Clear();] retry from origFirst
    //    (bounded to at most one retry since RestoreFallbacks clears s_HasHidden).
    static bool PatchLookupMethod(MethodDefinition method, FieldReference hasHiddenField, MethodReference ensureMethod,
                                  MethodReference restoreMethod, int keyArgIndex, int flagArgIndex, int nonNullArgIndex,
                                  bool returnsBool, FieldReference clearListField, MethodReference clearListMethod,
                                  List<string> log)
    {
        if (AlreadyCalls(method, ensureMethod.Name)) return false;
        ExpandShortBranches(method.Body);
        ILProcessor il = method.Body.GetILProcessor();
        Instruction origFirst = method.Body.Instructions[0];

        // 1. Entry guard (branches to origFirst when s_HasHidden is false — 0 overhead on PC and non-load frames).
        var entry = new List<Instruction>();
        entry.Add(il.Create(OpCodes.Ldsfld, hasHiddenField));
        entry.Add(il.Create(OpCodes.Brfalse, origFirst));
        if (flagArgIndex >= 0)
        {
            entry.Add(LoadArg(il, flagArgIndex));
            entry.Add(il.Create(OpCodes.Brfalse, origFirst));
        }
        entry.Add(LoadArg(il, keyArgIndex));
        entry.Add(il.Create(OpCodes.Call, ensureMethod));
        for (int i = 0; i < entry.Count; i++)
            il.InsertBefore(origFirst, entry[i]);

        // 2. Miss retry at each existing Ret instruction (in-place mutation of Ret -> Dup preserves incoming branch targets).
        List<Instruction> rets = method.Body.Instructions.Where(ins => ins.OpCode == OpCodes.Ret).ToList();
        for (int r = 0; r < rets.Count; r++)
        {
            Instruction ret = rets[r];
            ret.OpCode = OpCodes.Dup;
            Instruction realRet = il.Create(OpCodes.Ret);
            var tail = new List<Instruction>();
            tail.Add(il.Create(OpCodes.Brtrue, realRet));
            tail.Add(il.Create(OpCodes.Ldsfld, hasHiddenField));
            tail.Add(il.Create(OpCodes.Brfalse, realRet));
            if (flagArgIndex >= 0)
            {
                tail.Add(LoadArg(il, flagArgIndex));
                tail.Add(il.Create(OpCodes.Brfalse, realRet));
            }
            if (nonNullArgIndex >= 0)
            {
                tail.Add(LoadArg(il, nonNullArgIndex));
                tail.Add(il.Create(OpCodes.Brfalse, realRet));
            }
            tail.Add(LoadArg(il, keyArgIndex));
            tail.Add(il.Create(OpCodes.Call, restoreMethod));
            tail.Add(il.Create(OpCodes.Brfalse, realRet));
            tail.Add(il.Create(OpCodes.Pop));
            if (clearListField != null && clearListMethod != null)
            {
                tail.Add(il.Create(OpCodes.Ldsfld, clearListField));
                tail.Add(il.Create(OpCodes.Brfalse, origFirst));
                tail.Add(il.Create(OpCodes.Ldsfld, clearListField));
                tail.Add(il.Create(OpCodes.Callvirt, clearListMethod));
            }
            tail.Add(il.Create(OpCodes.Br, origFirst));
            tail.Add(realRet);
            Instruction cur = ret;
            for (int i = 0; i < tail.Count; i++)
            {
                il.InsertAfter(cur, tail[i]);
                cur = tail[i];
            }
        }

        // Ensure MaxStack has headroom for our dup + guard values.
        if (method.Body.MaxStackSize < 8) method.Body.MaxStackSize = 8;
        log.Add("VITA_FONT_ATLASES lookup-guard -> " + method.DeclaringType.Name + "." + method.Name +
                " (" + rets.Count + " ret(s), bool=" + returnsBool + ")");
        return true;
    }
}
