// PS Vita Low-preset cosmetic pruning & ParkCosmeticScripts Cecil pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/rewriter/Perf8.cs (ParkCosmeticScripts: EyeMoveController, MoveOnWaterFX)
//   - tools/downgrade/compat/Low.cs     (Low-preset cosmetic renderer, camera & particle pruning)
//
// Runs on Assembly-CSharp.dll (8 sites, idempotent):
//   1. ApplicationCore.Awake    -> RubCompat.VitaLowCuts.Install()
//   2. EyeMoveController.Update -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;
//   3. MoveOnWaterFX.Update     -> if (RubCompat.VitaLowCuts.ParkCosmetic(this)) return;
//   4-7. ObjectPooler.SpawnFromPool (both overloads, 2 Instantiate sites each) -> OnLateSpawn(go) when s_Active
//   8. BasicEnemyCore.Awake     -> OnLateSpawn(this.gameObject) when s_Active

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaLowCuts
{
    public const string CompatAssembly = "RubCompat";
    const string CompatType = "RubCompat.VitaLowCuts";

    static readonly string[][] CosmeticFrameMethods =
    {
        new[] { "EyeMoveController", "Update" },
        new[] { "MoveOnWaterFX", "Update" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        if (module.GetType("ApplicationCore") == null)
        {
            errors.Add("VitaLowCuts: unexpected module " + module.Name);
            return 0;
        }

        TypeReference compatTypeRef = PassHelpers.FindOrMakeCompatType(module, "VitaLowCuts");

        int sites = 0;
        sites += PassHelpers.PatchApplicationCoreInstall(module, compatTypeRef, "VitaLowCuts", "VITALOW: ApplicationCore.Awake -> Install()", log, errors);
        sites += PatchParkCosmeticScripts(module, compatTypeRef, log, errors);
        sites += PatchLateSpawns(module, compatTypeRef, log, errors);
        return sites;
    }

    static bool HasCallTo(MethodDefinition method, string methodName) { return PassHelpers.HasCallTo(method, CompatType, methodName); }
    static MethodReference MakeCompat(TypeReference compatTypeRef, string name, TypeReference ret, params TypeReference[] ptypes) { return PassHelpers.MakeCompatMethod(compatTypeRef, name, ret, ptypes); }
    static FieldReference MakeCompatBool(ModuleDefinition module, TypeReference compat, string name) { return PassHelpers.MakeCompatBool(module, compat, name); }
    static void Prepend(MethodDefinition method, params Instruction[] ins) { PassHelpers.Prepend(method, ins); }
    static TypeReference FindCoreType(ModuleDefinition module, string ns, string name) { return PassHelpers.FindTypeRef(module, ns, name); }

    static int PatchLateSpawns(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference goRef = FindCoreType(module, "UnityEngine", "GameObject");
        if (goRef == null) { errors.Add("VitaLowCuts: UnityEngine.GameObject ref not found"); return 0; }
        FieldReference activeFlag = MakeCompatBool(module, compat, "s_Active");
        MethodReference onLateSpawn = MakeCompat(compat, "OnLateSpawn", module.TypeSystem.Void, goRef);
        int sites = 0;

        // 1. ObjectPooler.SpawnFromPool (both overloads): hook every fresh Object.Instantiate<GameObject> site
        //    so mid-fight pool creations and overflow expansions (e.g., extra FireOnGround/RandomDownArrow)
        //    get Vita low particle cuts applied immediately (0 overhead on queue reuse or when s_Active is false).
        TypeDefinition pooler = module.GetType("ObjectPooler");
        if (pooler == null)
        {
            errors.Add("VitaLowCuts: ObjectPooler not found");
        }
        else
        {
            List<MethodDefinition> spawns = pooler.Methods
                .Where(m => m.Name == "SpawnFromPool" && !m.IsStatic && m.HasBody)
                .ToList();
            if (spawns.Count != 2)
            {
                errors.Add("VitaLowCuts: expected 2 ObjectPooler.SpawnFromPool overloads, found " + spawns.Count);
            }
            else
            {
                foreach (MethodDefinition m in spawns)
                {
                    if (HasCallTo(m, "OnLateSpawn")) continue;
                    PassHelpers.ExpandShortBranches(m.Body);
                    var targets = new List<Instruction>();
                    foreach (Instruction ins in m.Body.Instructions)
                    {
                        var mr = ins.Operand as MethodReference;
                        if (ins.OpCode == OpCodes.Call && mr != null &&
                            mr.Name == "Instantiate" && mr.DeclaringType != null &&
                            mr.DeclaringType.FullName == "UnityEngine.Object" &&
                            ins.Next != null && (ins.Next.OpCode == OpCodes.Stloc_1 || ins.Next.OpCode == OpCodes.Stloc_S || ins.Next.OpCode == OpCodes.Stloc))
                        {
                            targets.Add(ins.Next);
                        }
                    }
                    if (targets.Count != 2)
                    {
                        errors.Add("VitaLowCuts: expected 2 Instantiate sites in " + m.FullName + ", found " + targets.Count);
                        continue;
                    }
                    ILProcessor il = m.Body.GetILProcessor();
                    foreach (Instruction st in targets)
                    {
                        Instruction after = st.Next;
                        VariableDefinition v = st.OpCode == OpCodes.Stloc_1
                            ? m.Body.Variables[1]
                            : (VariableDefinition)st.Operand;
                        Instruction i1 = il.Create(OpCodes.Ldsfld, activeFlag);
                        Instruction i2 = il.Create(OpCodes.Brfalse, after);
                        Instruction i3 = il.Create(OpCodes.Ldloc, v);
                        Instruction i4 = il.Create(OpCodes.Call, onLateSpawn);
                        il.InsertAfter(st, i1);
                        il.InsertAfter(i1, i2);
                        il.InsertAfter(i2, i3);
                        il.InsertAfter(i3, i4);
                        sites++;
                    }
                    log.Add("VITALOW: " + m.FullName + " -> OnLateSpawn (2 Instantiate sites)");
                }
            }
        }

        // 2. BasicEnemyCore.Awake: scan dynamically instantiated enemies (e.g., Ghost_Puppet Variant(Clone)).
        TypeDefinition enemy = module.GetType("BasicEnemyCore");
        MethodDefinition enemyAwake = enemy == null ? null : enemy.Methods.FirstOrDefault(m => m.Name == "Awake" && !m.IsStatic && !m.HasParameters && m.HasBody);
        if (enemyAwake == null)
        {
            errors.Add("VitaLowCuts: BasicEnemyCore.Awake not found");
        }
        else if (!HasCallTo(enemyAwake, "OnLateSpawn"))
        {
            MethodReference getGo = null;
            foreach (TypeDefinition t in module.Types)
            {
                foreach (MethodDefinition m in t.Methods)
                {
                    if (!m.HasBody) continue;
                    foreach (Instruction ins in m.Body.Instructions)
                    {
                        var mr = ins.Operand as MethodReference;
                        if (mr != null && mr.FullName == "UnityEngine.GameObject UnityEngine.Component::get_gameObject()")
                        {
                            getGo = mr;
                            break;
                        }
                    }
                    if (getGo != null) break;
                }
                if (getGo != null) break;
            }
            if (getGo == null)
            {
                errors.Add("VitaLowCuts: Component.get_gameObject() ref not found");
            }
            else
            {
                Instruction first = enemyAwake.Body.Instructions[0];
                Prepend(enemyAwake,
                    Instruction.Create(OpCodes.Ldsfld, activeFlag),
                    Instruction.Create(OpCodes.Brfalse, first),
                    Instruction.Create(OpCodes.Ldarg_0),
                    Instruction.Create(OpCodes.Call, getGo),
                    Instruction.Create(OpCodes.Call, onLateSpawn));
                log.Add("VITALOW: BasicEnemyCore.Awake -> OnLateSpawn");
                sites++;
            }
        }

        return sites;
    }

    static int PatchParkCosmeticScripts(ModuleDefinition module, TypeReference compat, List<string> log, List<string> errors)
    {
        TypeReference mbRef = FindCoreType(module, "UnityEngine", "MonoBehaviour");
        if (mbRef == null) { errors.Add("VitaLowCuts: UnityEngine.MonoBehaviour ref not found"); return 0; }
        MethodReference parkFn = MakeCompat(compat, "ParkCosmetic", module.TypeSystem.Boolean, mbRef);
        int n = 0;
        for (int i = 0; i < CosmeticFrameMethods.Length; i++)
        {
            string typeName = CosmeticFrameMethods[i][0];
            string methodName = CosmeticFrameMethods[i][1];
            TypeDefinition t = module.GetType(typeName);
            if (t == null) { errors.Add("VitaLowCuts: type " + typeName + " not found"); continue; }
            if (t.Methods.Any(m => (m.Name == "OnEnable" || m.Name == "OnDisable") && !m.HasParameters))
            {
                errors.Add("VitaLowCuts: " + typeName + " has OnEnable/OnDisable (refusing to park)");
                continue;
            }
            MethodDefinition method = t.Methods.FirstOrDefault(m => m.Name == methodName && !m.HasParameters && m.HasBody && !m.IsStatic);
            if (method == null) { errors.Add("VitaLowCuts: " + typeName + "." + methodName + " not found"); continue; }
            if (HasCallTo(method, "ParkCosmetic")) continue;
            Instruction first = method.Body.Instructions[0];
            Prepend(method,
                Instruction.Create(OpCodes.Ldarg_0),
                Instruction.Create(OpCodes.Call, parkFn),
                Instruction.Create(OpCodes.Brfalse, first),
                Instruction.Create(OpCodes.Ret));
            log.Add("VITALOW: " + typeName + "." + methodName + " -> ParkCosmetic");
            n++;
        }
        return n;
    }
}
