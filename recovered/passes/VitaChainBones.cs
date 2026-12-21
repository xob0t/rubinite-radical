// PS Vita: PinePie.ChainBones.ChainBones.UpdateRig in linear time (RubCompat.VitaChainBones, which says why and when).
// Assembly-CSharp-firstpass.dll only. The call is added first in UpdateRig:
//   if (RubCompat.VitaChainBones.TryUpdate(this, lastPositions, lastLocalPositions, OffsetRotations, is2D,
//                                          pinnedPosition)) return;
// TryUpdate returns false at once when the cut is off (the PC's default), so the game's own body runs.

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaChainBones
{
    public const string CompatAssembly = "RubCompat";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition chain = module.GetType("PinePie.ChainBones.ChainBones");
        if (chain == null)
        {
            errors.Add("VitaChainBones: PinePie.ChainBones.ChainBones not found in " + module.Name);
            return 0;
        }
        MethodDefinition rig = chain.Methods.FirstOrDefault(m => m.Name == "UpdateRig" && !m.HasParameters && m.HasBody);
        FieldDefinition fLast = chain.Fields.FirstOrDefault(f => f.Name == "lastPositions");
        FieldDefinition fLocal = chain.Fields.FirstOrDefault(f => f.Name == "lastLocalPositions");
        FieldDefinition fOffsets = chain.Fields.FirstOrDefault(f => f.Name == "OffsetRotations");
        FieldDefinition f2D = chain.Fields.FirstOrDefault(f => f.Name == "is2D");
        FieldDefinition fPinned = chain.Fields.FirstOrDefault(f => f.Name == "pinnedPosition");
        if (rig == null || fLast == null || fLocal == null || fOffsets == null || f2D == null || fPinned == null)
        {
            errors.Add("VitaChainBones: ChainBones is missing UpdateRig or its pose fields");
            return 0;
        }
        if (PassHelpers.HasCallTo(rig, "RubCompat.VitaChainBones", "TryUpdate")) return 0;

        TypeReference compat = PassHelpers.FindOrMakeCompatType(module, "VitaChainBones");
        MethodReference fn = PassHelpers.MakeCompatMethod(compat, "TryUpdate", module.TypeSystem.Boolean,
            chain, fLast.FieldType, fLocal.FieldType, fOffsets.FieldType, module.TypeSystem.Boolean, fPinned.FieldType);

        Instruction first = rig.Body.Instructions[0];
        PassHelpers.Prepend(rig,
            Instruction.Create(OpCodes.Ldarg_0),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLast),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fLocal),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fOffsets),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, f2D),
            Instruction.Create(OpCodes.Ldarg_0), Instruction.Create(OpCodes.Ldfld, fPinned),
            Instruction.Create(OpCodes.Call, fn),
            Instruction.Create(OpCodes.Brfalse, first),
            Instruction.Create(OpCodes.Ret));
        log.Add("VITACHAINBONES: ChainBones.UpdateRig (1)");
        return 1;
    }
}
