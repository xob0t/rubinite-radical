// Clean-room FMOD Studio P/Invoke redirection pass for FMODUnity.dll (C# 5 + Mono.Cecil 0.10.0-beta6).
//
// Redirects all 124 active `fmodstudio` P/Invokes in FMODUnity.dll to RubFmod.FmodNative (our MIT managed runtime
// shim in recovered/compat/FmodNative.cs), converting FMOD struct/enum parameters at the call site:
//   - FMOD enum by value          -> underlying int / uint
//   - ref/out primitive or IntPtr -> passed directly by ref
//   - ref/out FMOD struct or enum -> address as IntPtr (ldarg; conv.u)
//   - FMOD struct by value        -> address of parameter copy as IntPtr (ldarga; conv.u)
//   - byte[], IntPtr[], IntPtr    -> passed directly
//
// Stubs the remaining 459 inactive `fmodstudio` P/Invokes cleanly (zeroing out params, logging once via
// RubFmod.FmodNative.Unsupported(entryPoint), and returning FMOD.RESULT.OK / false), clears all PInvokeImpl flags,
// removes the `fmodstudio` ModuleReference, and verifies zero `fmodstudio` ImplMaps remain.
//
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class FmodRedirect
{
    public const string ShimAssembly = "RubCompat";
    public const string ShimNamespace = "RubFmod";
    public const string ShimType = "FmodNative";

    // The 120 distinct FMOD Studio entry points implemented in RubFmod.FmodNative (covering 124 P/Invoke
    // declarations in FMODUnity.dll, since GetListenerAttributes, SetListenerAttributes, EventInstance_GetVolume,
    // and EventInstance_GetPitch each have 2 overloads).
    static readonly HashSet<string> ActiveEntryPoints = new HashSet<string>(StringComparer.Ordinal)
    {
        "FMOD_Studio_ParseID",
        "FMOD_Studio_System_Create",
        "FMOD_Studio_System_IsValid",
        "FMOD_Studio_System_Initialize",
        "FMOD_Studio_System_Release",
        "FMOD_Studio_System_Update",
        "FMOD_Studio_System_FlushCommands",
        "FMOD_Studio_System_FlushSampleLoading",
        "FMOD_Studio_System_GetCoreSystem",
        "FMOD_Studio_System_GetEvent",
        "FMOD_Studio_System_GetBus",
        "FMOD_Studio_System_GetVCA",
        "FMOD_Studio_System_GetBank",
        "FMOD_Studio_System_GetEventByID",
        "FMOD_Studio_System_GetBusByID",
        "FMOD_Studio_System_GetVCAByID",
        "FMOD_Studio_System_LookupID",
        "FMOD_Studio_System_LookupPath",
        "FMOD_Studio_System_GetParameterDescriptionByName",
        "FMOD_Studio_System_GetParameterDescriptionByID",
        "FMOD_Studio_System_GetParameterDescriptionCount",
        "FMOD_Studio_System_SetParameterByName",
        "FMOD_Studio_System_SetParameterByID",
        "FMOD_Studio_System_SetParameterByNameWithLabel",
        "FMOD_Studio_System_SetParameterByIDWithLabel",
        "FMOD_Studio_System_GetParameterByName",
        "FMOD_Studio_System_GetParameterByID",
        "FMOD_Studio_System_GetNumListeners",
        "FMOD_Studio_System_SetNumListeners",
        "FMOD_Studio_System_SetListenerAttributes",
        "FMOD_Studio_System_GetListenerAttributes",
        "FMOD_Studio_System_LoadBankFile",
        "FMOD_Studio_System_LoadBankMemory",
        "FMOD_Studio_System_UnloadAll",
        "FMOD_Studio_System_GetBankCount",
        "FMOD_Studio_System_GetBankList",

        "FMOD_Studio_EventDescription_IsValid",
        "FMOD_Studio_EventDescription_GetID",
        "FMOD_Studio_EventDescription_GetPath",
        "FMOD_Studio_EventDescription_GetParameterDescriptionCount",
        "FMOD_Studio_EventDescription_GetParameterDescriptionByIndex",
        "FMOD_Studio_EventDescription_GetParameterDescriptionByName",
        "FMOD_Studio_EventDescription_GetParameterDescriptionByID",
        "FMOD_Studio_EventDescription_GetParameterLabelByIndex",
        "FMOD_Studio_EventDescription_GetParameterLabelByName",
        "FMOD_Studio_EventDescription_GetParameterLabelByID",
        "FMOD_Studio_EventDescription_GetLength",
        "FMOD_Studio_EventDescription_GetMinMaxDistance",
        "FMOD_Studio_EventDescription_GetSoundSize",
        "FMOD_Studio_EventDescription_IsSnapshot",
        "FMOD_Studio_EventDescription_IsOneshot",
        "FMOD_Studio_EventDescription_IsStream",
        "FMOD_Studio_EventDescription_Is3D",
        "FMOD_Studio_EventDescription_IsDopplerEnabled",
        "FMOD_Studio_EventDescription_HasSustainPoint",
        "FMOD_Studio_EventDescription_CreateInstance",
        "FMOD_Studio_EventDescription_GetInstanceCount",
        "FMOD_Studio_EventDescription_GetInstanceList",
        "FMOD_Studio_EventDescription_LoadSampleData",
        "FMOD_Studio_EventDescription_UnloadSampleData",
        "FMOD_Studio_EventDescription_GetSampleLoadingState",
        "FMOD_Studio_EventDescription_ReleaseAllInstances",
        "FMOD_Studio_EventDescription_GetUserData",
        "FMOD_Studio_EventDescription_SetUserData",

        "FMOD_Studio_EventInstance_IsValid",
        "FMOD_Studio_EventInstance_GetDescription",
        "FMOD_Studio_EventInstance_GetSystem",
        "FMOD_Studio_EventInstance_GetVolume",
        "FMOD_Studio_EventInstance_SetVolume",
        "FMOD_Studio_EventInstance_GetPitch",
        "FMOD_Studio_EventInstance_SetPitch",
        "FMOD_Studio_EventInstance_Get3DAttributes",
        "FMOD_Studio_EventInstance_Set3DAttributes",
        "FMOD_Studio_EventInstance_GetProperty",
        "FMOD_Studio_EventInstance_SetProperty",
        "FMOD_Studio_EventInstance_GetPaused",
        "FMOD_Studio_EventInstance_SetPaused",
        "FMOD_Studio_EventInstance_Start",
        "FMOD_Studio_EventInstance_Stop",
        "FMOD_Studio_EventInstance_GetTimelinePosition",
        "FMOD_Studio_EventInstance_SetTimelinePosition",
        "FMOD_Studio_EventInstance_GetPlaybackState",
        "FMOD_Studio_EventInstance_GetMinMaxDistance",
        "FMOD_Studio_EventInstance_Release",
        "FMOD_Studio_EventInstance_IsVirtual",
        "FMOD_Studio_EventInstance_GetParameterByName",
        "FMOD_Studio_EventInstance_SetParameterByName",
        "FMOD_Studio_EventInstance_SetParameterByNameWithLabel",
        "FMOD_Studio_EventInstance_GetParameterByID",
        "FMOD_Studio_EventInstance_SetParameterByID",
        "FMOD_Studio_EventInstance_SetParameterByIDWithLabel",
        "FMOD_Studio_EventInstance_KeyOff",
        "FMOD_Studio_EventInstance_GetUserData",
        "FMOD_Studio_EventInstance_SetUserData",

        "FMOD_Studio_Bus_IsValid",
        "FMOD_Studio_Bus_GetID",
        "FMOD_Studio_Bus_GetPath",
        "FMOD_Studio_Bus_GetVolume",
        "FMOD_Studio_Bus_SetVolume",
        "FMOD_Studio_Bus_GetPaused",
        "FMOD_Studio_Bus_SetPaused",
        "FMOD_Studio_Bus_GetMute",
        "FMOD_Studio_Bus_SetMute",
        "FMOD_Studio_Bus_StopAllEvents",

        "FMOD_Studio_VCA_IsValid",
        "FMOD_Studio_VCA_GetID",
        "FMOD_Studio_VCA_GetPath",
        "FMOD_Studio_VCA_GetVolume",
        "FMOD_Studio_VCA_SetVolume",

        "FMOD_Studio_Bank_IsValid",
        "FMOD_Studio_Bank_GetID",
        "FMOD_Studio_Bank_GetPath",
        "FMOD_Studio_Bank_Unload",
        "FMOD_Studio_Bank_LoadSampleData",
        "FMOD_Studio_Bank_UnloadSampleData",
        "FMOD_Studio_Bank_GetLoadingState",
        "FMOD_Studio_Bank_GetSampleLoadingState",
        "FMOD_Studio_Bank_GetEventCount",
        "FMOD_Studio_Bank_GetEventList",
        "FMOD_Studio_Bank_GetStringCount",
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeReference shimType = FindOrMakeShimType(module);
        var unsupportedRef = new MethodReference("Unsupported", module.TypeSystem.Void, shimType) { HasThis = false };
        unsupportedRef.Parameters.Add(new ParameterDefinition(module.TypeSystem.String));

        int redirected = 0;
        int stubbed = 0;

        foreach (TypeDefinition type in AllTypes(module.Types))
        {
            foreach (MethodDefinition method in type.Methods)
            {
                if (!method.HasPInvokeInfo || method.PInvokeInfo.Module == null) continue;
                string modName = method.PInvokeInfo.Module.Name;
                if (!modName.StartsWith("fmodstudio", StringComparison.OrdinalIgnoreCase)) continue;

                string entryPoint = string.IsNullOrEmpty(method.PInvokeInfo.EntryPoint)
                    ? method.Name
                    : method.PInvokeInfo.EntryPoint;

                // Strip P/Invoke metadata and convert to managed IL.
                method.PInvokeInfo = null;
                method.Attributes &= ~MethodAttributes.PInvokeImpl;
                method.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
                method.Body = new MethodBody(method);

                if (ActiveEntryPoints.Contains(entryPoint))
                {
                    EmitRedirect(module, method, shimType, entryPoint);
                    redirected++;
                }
                else
                {
                    EmitStub(module, method, unsupportedRef, entryPoint);
                    stubbed++;
                }
            }
        }

        // Remove fmodstudio module references.
        foreach (ModuleReference mr in module.ModuleReferences.ToList())
        {
            if (mr.Name.StartsWith("fmodstudio", StringComparison.OrdinalIgnoreCase))
                module.ModuleReferences.Remove(mr);
        }

        // Verify zero fmodstudio P/Invokes remain.
        foreach (TypeDefinition type in AllTypes(module.Types))
            foreach (MethodDefinition m in type.Methods)
                if (m.HasPInvokeInfo && m.PInvokeInfo.Module != null &&
                    m.PInvokeInfo.Module.Name.StartsWith("fmodstudio", StringComparison.OrdinalIgnoreCase))
                    errors.Add("FmodRedirect: P/Invoke remains on " + m.FullName);

        log.Add("FMOD redirected " + redirected + " active P/Invokes to " + ShimNamespace + "." + ShimType +
                ", stubbed " + stubbed + " inactive P/Invokes (total " + (redirected + stubbed) + ")");

        if (redirected != 124 || stubbed != 459)
        {
            // Keep count check strict against Rubinite's FMODUnity.dll (124 active + 459 stubbed = 583).
            if (module.Assembly != null && module.Assembly.Name.Name == "FMODUnity")
                errors.Add("FmodRedirect: expected 124 redirected and 459 stubbed in FMODUnity, got " + redirected + " and " + stubbed);
        }

        return redirected + stubbed;
    }

    static void EmitRedirect(ModuleDefinition module, MethodDefinition method, TypeReference shimType, string entryPoint)
    {
        ILProcessor il = method.Body.GetILProcessor();
        TypeReference retType = MapReturnType(module, method.ReturnType);
        var target = new MethodReference(entryPoint, retType, shimType) { HasThis = false };

        foreach (ParameterDefinition p in method.Parameters)
        {
            TypeReference pt = p.ParameterType;
            if (pt.IsByReference)
            {
                TypeReference elem = ((ByReferenceType)pt).ElementType;
                if (elem.IsPrimitive || elem.FullName == "System.IntPtr")
                {
                    target.Parameters.Add(new ParameterDefinition(pt));
                    il.Emit(OpCodes.Ldarg, p);
                }
                else
                {
                    // ref/out FMOD struct or enum -> pass address as IntPtr (ldarg; conv.u).
                    target.Parameters.Add(new ParameterDefinition(module.TypeSystem.IntPtr));
                    il.Emit(OpCodes.Ldarg, p);
                    il.Emit(OpCodes.Conv_U);
                }
            }
            else if (IsEnum(pt))
            {
                target.Parameters.Add(new ParameterDefinition(EnumUnderlyingType(module, pt)));
                il.Emit(OpCodes.Ldarg, p);
            }
            else if (pt.IsValueType && !pt.IsPrimitive && pt.FullName != "System.IntPtr")
            {
                // Struct passed by value (e.g. PARAMETER_ID) -> pass address of copy as IntPtr.
                target.Parameters.Add(new ParameterDefinition(module.TypeSystem.IntPtr));
                il.Emit(OpCodes.Ldarga, p);
                il.Emit(OpCodes.Conv_U);
            }
            else
            {
                target.Parameters.Add(new ParameterDefinition(pt));
                il.Emit(OpCodes.Ldarg, p);
            }
        }

        il.Emit(OpCodes.Call, target);
        il.Emit(OpCodes.Ret);
    }

    static void EmitStub(ModuleDefinition module, MethodDefinition method, MethodReference unsupportedRef, string entryPoint)
    {
        ILProcessor il = method.Body.GetILProcessor();
        // Zero all out parameters before returning RESULT.OK / false.
        foreach (ParameterDefinition p in method.Parameters)
        {
            if (!p.IsOut || !p.ParameterType.IsByReference) continue;
            TypeReference elem = ((ByReferenceType)p.ParameterType).ElementType;
            il.Emit(OpCodes.Ldarg, p);
            if (elem.IsValueType)
            {
                il.Emit(OpCodes.Initobj, elem);
            }
            else
            {
                il.Emit(OpCodes.Ldnull);
                il.Emit(OpCodes.Stind_Ref);
            }
        }

        il.Emit(OpCodes.Ldstr, entryPoint);
        il.Emit(OpCodes.Call, unsupportedRef);

        if (method.ReturnType.MetadataType != MetadataType.Void)
        {
            // FMOD.RESULT.OK == 0 and bool false == 0.
            il.Emit(OpCodes.Ldc_I4_0);
        }
        il.Emit(OpCodes.Ret);
    }

    static TypeReference MapReturnType(ModuleDefinition module, TypeReference ret)
    {
        if (ret.FullName == "System.Boolean") return module.TypeSystem.Boolean;
        if (IsEnum(ret)) return EnumUnderlyingType(module, ret);
        return ret;
    }

    static bool IsEnum(TypeReference t)
    {
        try
        {
            TypeDefinition td = t.Resolve();
            return td != null && td.IsEnum;
        }
        catch
        {
            return false;
        }
    }

    static TypeReference EnumUnderlyingType(ModuleDefinition module, TypeReference t)
    {
        TypeDefinition td = t.Resolve();
        if (td != null)
        {
            FieldDefinition val = td.Fields.FirstOrDefault(f => !f.IsStatic && f.Name == "value__");
            if (val != null) return val.FieldType;
        }
        return module.TypeSystem.Int32;
    }

    static TypeReference FindOrMakeShimType(ModuleDefinition module)
    {
        TypeDefinition local = module.GetType(ShimNamespace + "." + ShimType);
        if (local != null) return local;
        AssemblyNameReference scope = module.AssemblyReferences.FirstOrDefault(
            a => string.Equals(a.Name, ShimAssembly, StringComparison.OrdinalIgnoreCase));
        if (scope == null)
        {
            scope = new AssemblyNameReference(ShimAssembly, new Version(0, 0, 0, 0));
            module.AssemblyReferences.Add(scope);
        }
        return new TypeReference(ShimNamespace, ShimType, module, scope);
    }

    static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
    {
        foreach (TypeDefinition t in types)
        {
            yield return t;
            foreach (TypeDefinition n in AllTypes(t.NestedTypes)) yield return n;
        }
    }
}
