// PS Vita font atlas residency Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6): prepends
// RubCompat.VitaFontAtlases.Install() to ApplicationCore.Awake in Assembly-CSharp. Install does nothing on PC
// (compat/VitaFontAtlases.cs).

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
        TypeDefinition app = module.GetType("ApplicationCore");
        if (app == null)
        {
            errors.Add("VitaFontAtlases: unexpected module " + module.Name);
            return 0;
        }
        MethodDefinition awake = app.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.HasParameters);
        if (awake == null || !awake.HasBody)
        {
            errors.Add("VitaFontAtlases: ApplicationCore.Awake not found");
            return 0;
        }
        foreach (Instruction ins in awake.Body.Instructions)
        {
            var mr = ins.Operand as MethodReference;
            if (mr != null && mr.Name == "Install" && mr.DeclaringType != null && mr.DeclaringType.FullName == CompatType)
                return 0;
        }

        AssemblyNameReference compatRef = module.AssemblyReferences
            .FirstOrDefault(r => string.Equals(r.Name, CompatAssembly, StringComparison.OrdinalIgnoreCase));
        if (compatRef == null)
        {
            compatRef = new AssemblyNameReference(CompatAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(compatRef);
        }
        var compat = new TypeReference("RubCompat", "VitaFontAtlases", module, compatRef);
        var install = new MethodReference("Install", module.TypeSystem.Void, compat) { HasThis = false };
        ILProcessor il = awake.Body.GetILProcessor();
        il.InsertBefore(awake.Body.Instructions[0], il.Create(OpCodes.Call, install));
        log.Add("VITA_FONT_ATLASES install -> ApplicationCore.Awake");
        return 1;
    }
}
