// PS Vita InControl native device & touch-to-keyboard guard pass (C# 5 + Mono.Cecil 0.10.0-beta6).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t) tools/downgrade/rewriter/Input.cs.
//
// Dispatches automatically based on the types present in `module`:
//   - InControl.dll:       Defines InControl.RubVitaInputDevice (PlayStationVita style, 14 buttons including L/R as
//                          both bumpers and triggers, left/right sticks), routes InputManager.SetupInternal's
//                          AddDeviceManager<UnityInputDeviceManager>() through RubVitaInputDevice.Setup(), and
//                          removes playerActionSets.Clear() from SetupInternal so early action sets survive.
//   - Assembly-CSharp.dll: Guards ApplicationCore.CheckAnyKeyBoardOrMouseInput & CheckMouseMove against touch-simulated
//                          mouse moves when RubCompat.Pad.NoKeyboard() is true, and seeds initial JoyStick mode via
//                          RubCompat.Pad.JoystickInput().

using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

static class VitaInput
{
    public const string CompatAssembly = "RubCompat";

    // Unity PSP2 / Radical input_vita.cpp button layout. L and R map to both bumpers (menu paging) and triggers
    // (CriticalStrike / FocusAiming), using handle names Rubinite's ControlIconSetting knows for PlayStation icons.
    static readonly object[][] VitaButtons =
    {
        new object[] { "Action1", "Cross", 0 },
        new object[] { "Action2", "Circle", 1 },
        new object[] { "Action3", "Square", 2 },
        new object[] { "Action4", "Triangle", 3 },
        new object[] { "LeftBumper", "Left Bumper", 4 },
        new object[] { "LeftTrigger", "L1", 4 },
        new object[] { "RightBumper", "Right Bumper", 5 },
        new object[] { "RightTrigger", "R1", 5 },
        new object[] { "Select", "Share", 6 },
        new object[] { "Start", "Start", 7 },
        new object[] { "DPadUp", "DPad Up", 8 },
        new object[] { "DPadRight", "DPad Right", 9 },
        new object[] { "DPadDown", "DPad Down", 10 },
        new object[] { "DPadLeft", "DPad Left", 11 },
    };

    static readonly string[][] VitaSticks =
    {
        new[] { "LeftStickLeft", "Left Stick Left" },
        new[] { "LeftStickRight", "Left Stick Right" },
        new[] { "LeftStickUp", "Left Stick Up" },
        new[] { "LeftStickDown", "Left Stick Down" },
        new[] { "RightStickLeft", "Right Stick Left" },
        new[] { "RightStickRight", "Right Stick Right" },
        new[] { "RightStickUp", "Right Stick Up" },
        new[] { "RightStickDown", "Right Stick Down" },
    };

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        bool hasManager = module.GetType("InControl.InputManager") != null;
        bool hasCore = module.GetType("ApplicationCore") != null;
        if (!hasManager && !hasCore)
        {
            errors.Add("VitaInput: module " + module.Name + " has neither InControl.InputManager nor ApplicationCore");
            return 0;
        }
        int sites = 0;
        sites += VitaPadDevice(module, log, errors);
        sites += NoKeyboardMode(module, log, errors);
        if (hasCore) sites += PadGlyphs(module, log, errors);
        return sites;
    }

    static int VitaPadDevice(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition manager = module.GetType("InControl.InputManager");
        if (manager == null) return 0;
        if (module.GetType("InControl.RubVitaInputDevice") != null)
        {
            log.Add("VITAINPUT: InControl.RubVitaInputDevice already present");
            return 0;
        }

        TypeDefinition device = module.GetType("InControl.InputDevice");
        TypeDefinition controlType = module.GetType("InControl.InputControlType");
        TypeDefinition styleType = module.GetType("InControl.InputDeviceStyle");
        TypeDefinition classType = module.GetType("InControl.InputDeviceClass");
        if (device == null || controlType == null || styleType == null || classType == null)
        {
            errors.Add("VitaInput: missing core InControl device/enum types");
            return 0;
        }

        Func<TypeDefinition, string, int> enumVal = (enumType, field) =>
            Convert.ToInt32(enumType.Fields.Single(f => f.Name == field).Constant);
        Func<string, Func<MethodDefinition, bool>, MethodReference> member = (name, match) =>
            module.ImportReference(device.Methods.Single(m => m.Name == name && match(m)));

        MethodDefinition setup = manager.Methods.SingleOrDefault(m => m.Name == "SetupInternal" && m.HasBody);
        if (setup == null)
        {
            errors.Add("VitaInput: InputManager.SetupInternal not found");
            return 0;
        }

        Instruction[] unityManager = setup.Body.Instructions.Where(i =>
        {
            var generic = i.Operand as GenericInstanceMethod;
            return i.OpCode == OpCodes.Call && generic != null && generic.Name == "AddDeviceManager" &&
                   generic.GenericArguments.Count == 1 &&
                   generic.GenericArguments[0].FullName == "InControl.UnityInputDeviceManager";
        }).ToArray();
        if (unityManager.Length != 1)
        {
            errors.Add("VitaInput: expected 1 AddDeviceManager<UnityInputDeviceManager>() in InputManager.SetupInternal, found " + unityManager.Length);
            return 0;
        }
        var original = (MethodReference)unityManager[0].Operand;
        if (original.ReturnType.FullName != "System.Void")
        {
            errors.Add("VitaInput: AddDeviceManager<T> no longer returns void");
            return 0;
        }

        TypeReference padType = FindOrMakeCompatType(module, "Pad");
        MethodReference updateLeft = member("UpdateLeftStickWithValue", m => m.Parameters.Count == 3);
        MethodReference updateRight = member("UpdateRightStickWithValue", m => m.Parameters.Count == 3);
        TypeReference vector2Type = updateLeft.Parameters[0].ParameterType;

        var padNative = new MethodReference("NativeDevice", module.TypeSystem.Boolean, padType) { HasThis = false };
        var padButton = new MethodReference("Button", module.TypeSystem.Boolean, padType) { HasThis = false };
        padButton.Parameters.Add(new ParameterDefinition(module.TypeSystem.Int32));
        var padLeftStick = new MethodReference("LeftStick", vector2Type, padType) { HasThis = false };
        var padRightStick = new MethodReference("RightStick", vector2Type, padType) { HasThis = false };

        var type = new TypeDefinition("InControl", "RubVitaInputDevice",
            TypeAttributes.Public | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit | TypeAttributes.Class, device);
        module.Types.Add(type);

        // .ctor: base("PlayStation Vita"), PlayStationVita style, Controller class, all 14 buttons & 8 stick axes.
        var ctor = new MethodDefinition(".ctor",
            MethodAttributes.Public | MethodAttributes.HideBySig | MethodAttributes.SpecialName | MethodAttributes.RTSpecialName,
            module.TypeSystem.Void);
        type.Methods.Add(ctor);
        ILProcessor il = ctor.Body.GetILProcessor();
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Ldstr, "PlayStation Vita");
        il.Emit(OpCodes.Call, member(".ctor", m => m.Parameters.Count == 1 && m.Parameters[0].ParameterType.FullName == "System.String"));
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Ldc_I4, enumVal(styleType, "PlayStationVita"));
        il.Emit(OpCodes.Call, member("set_DeviceStyle", m => true));
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Ldc_I4, enumVal(classType, "Controller"));
        il.Emit(OpCodes.Call, member("set_DeviceClass", m => true));
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Ldstr, "RubCompat native PS Vita pad");
        il.Emit(OpCodes.Call, member("set_Meta", m => true));

        MethodReference addControl = member("AddControl", m => m.Parameters.Count == 2);
        MethodReference addAnalog = member("AddControl", m => m.Parameters.Count == 4);
        foreach (object[] button in VitaButtons)
        {
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldc_I4, enumVal(controlType, (string)button[0]));
            il.Emit(OpCodes.Ldstr, (string)button[1]);
            il.Emit(OpCodes.Call, addControl);
            il.Emit(OpCodes.Pop);
        }
        foreach (string[] stick in VitaSticks)
        {
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldc_I4, enumVal(controlType, stick[0]));
            il.Emit(OpCodes.Ldstr, stick[1]);
            il.Emit(OpCodes.Ldc_R4, 0.2f);
            il.Emit(OpCodes.Ldc_R4, 0.9f);
            il.Emit(OpCodes.Call, addAnalog);
            il.Emit(OpCodes.Pop);
        }
        il.Emit(OpCodes.Ret);

        // override void Update(ulong updateTick, float deltaTime)
        MethodDefinition baseUpdate = device.Methods.Single(m => m.Name == "Update" && m.IsVirtual && m.Parameters.Count == 2);
        var update = new MethodDefinition("Update",
            MethodAttributes.Public | MethodAttributes.Virtual | MethodAttributes.HideBySig,
            module.TypeSystem.Void);
        foreach (ParameterDefinition p in baseUpdate.Parameters)
            update.Parameters.Add(new ParameterDefinition(p.Name, p.Attributes, module.ImportReference(p.ParameterType)));
        type.Methods.Add(update);
        il = update.Body.GetILProcessor();
        Instruction readButtons = il.Create(OpCodes.Nop);
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Call, member("get_LastInputTick", m => true));
        il.Emit(OpCodes.Brtrue, readButtons);
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Call, member("RequestActivation", m => true));
        il.Append(readButtons);

        MethodReference updateWithState = member("UpdateWithState", m => m.Parameters.Count == 4);
        foreach (object[] button in VitaButtons)
        {
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldc_I4, enumVal(controlType, (string)button[0]));
            il.Emit(OpCodes.Ldc_I4, (int)button[2]);
            il.Emit(OpCodes.Call, padButton);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Ldarg_2);
            il.Emit(OpCodes.Call, updateWithState);
        }
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Call, padLeftStick);
        il.Emit(OpCodes.Ldarg_1);
        il.Emit(OpCodes.Ldarg_2);
        il.Emit(OpCodes.Call, updateLeft);
        il.Emit(OpCodes.Ldarg_0);
        il.Emit(OpCodes.Call, padRightStick);
        il.Emit(OpCodes.Ldarg_1);
        il.Emit(OpCodes.Ldarg_2);
        il.Emit(OpCodes.Call, updateRight);
        il.Emit(OpCodes.Ret);

        // public static void Setup(): attach RubVitaInputDevice when Pad.NativeDevice(), else UnityInputDeviceManager.
        var setupMethod = new MethodDefinition("Setup",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig,
            module.TypeSystem.Void);
        type.Methods.Add(setupMethod);
        il = setupMethod.Body.GetILProcessor();
        Instruction fallback = il.Create(OpCodes.Call, original);
        il.Emit(OpCodes.Call, padNative);
        il.Emit(OpCodes.Brfalse, fallback);
        il.Emit(OpCodes.Newobj, ctor);
        il.Emit(OpCodes.Call, manager.Methods.Single(m => m.Name == "AttachDevice" && m.Parameters.Count == 1));
        il.Emit(OpCodes.Ret);
        il.Append(fallback);
        il.Emit(OpCodes.Ret);

        unityManager[0].Operand = setupMethod;
        log.Add("VITAINPUT: added InControl.RubVitaInputDevice and wired InputManager.SetupInternal");

        int kept = KeepEarlyActionSets(setup, log, errors);
        return 3 + kept;
    }

    static int KeepEarlyActionSets(MethodDefinition setup, List<string> log, List<string> errors)
    {
        Instruction[] clears = setup.Body.Instructions.Where(i =>
            i.OpCode == OpCodes.Ldsfld && i.Operand is FieldReference &&
            ((FieldReference)i.Operand).Name == "playerActionSets" &&
            i.Next != null && i.Next.Operand is MethodReference &&
            ((MethodReference)i.Next.Operand).Name == "Clear").ToArray();
        if (clears.Length != 1)
        {
            errors.Add("VitaInput: expected 1 playerActionSets.Clear() in InputManager.SetupInternal, found " + clears.Length);
            return 0;
        }
        clears[0].OpCode = OpCodes.Nop;
        clears[0].Operand = null;
        clears[0].Next.OpCode = OpCodes.Nop;
        clears[0].Next.Operand = null;
        log.Add("VITAINPUT: removed playerActionSets.Clear() from InputManager.SetupInternal");
        return 1;
    }

    static int PadGlyphs(ModuleDefinition module, List<string> log, List<string> errors)
    {
        int sites = 0;
        TypeDefinition icons = module.GetType("ControlIconSetting");
        MethodDefinition get = icons == null ? null : icons.Methods.SingleOrDefault(m =>
            m.Name == "GetDataForJoystickController" && m.HasThis && m.HasBody && m.Parameters.Count == 1 &&
            m.Parameters[0].ParameterType.FullName == "System.String" && m.ReturnType.FullName == "ControlIconData");
        if (get == null)
        {
            errors.Add("VitaInput: missing ControlIconSetting.GetDataForJoystickController(string)");
            return 0;
        }
        TypeReference glyphsType = FindOrMakeCompatType(module, "VitaPadGlyphs");
        if (!get.Body.Instructions.Any(i => i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.VitaPadGlyphs"))
        {
            var resolve = new MethodReference("Resolve", get.ReturnType, glyphsType);
            resolve.Parameters.Add(new ParameterDefinition(module.TypeSystem.String));
            ExpandShortBranches(get.Body);
            ILProcessor il = get.Body.GetILProcessor();
            Instruction first = get.Body.Instructions[0];
            Instruction fallback = il.Create(OpCodes.Pop);
            il.InsertBefore(first, il.Create(OpCodes.Ldarg_1));
            il.InsertBefore(first, il.Create(OpCodes.Call, resolve));
            il.InsertBefore(first, il.Create(OpCodes.Dup));
            il.InsertBefore(first, il.Create(OpCodes.Brfalse, fallback));
            il.InsertBefore(first, il.Create(OpCodes.Ret));
            il.InsertBefore(first, fallback);
            log.Add("VITAINPUT: Vita glyphs for face, shoulder, START and SELECT buttons");
            sites++;
        }

        // ControllerIcon.SetSprite sizes its UI Image from sprite.rect.size (raw texels) and divides
        // sprite.pivot by sizeDelta. Supersampled VitaPadGlyphs sprites use 80 PPU vs 40 PPU, so route
        // them through VitaPadGlyphs.ApplyImageLayout while leaving all other sprites untouched.
        TypeDefinition icon = module.GetType("ControllerIcon");
        MethodDefinition setSprite = icon == null ? null : icon.Methods.SingleOrDefault(m =>
            m.Name == "SetSprite" && m.HasThis && m.HasBody && !m.HasParameters);
        FieldDefinition targetImage = icon == null ? null : icon.Fields.SingleOrDefault(f => f.Name == "targetImage");
        if (setSprite == null || targetImage == null)
        {
            errors.Add("VitaInput: missing ControllerIcon.SetSprite() or targetImage field");
            return sites;
        }
        if (!setSprite.Body.Instructions.Any(i => i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.FullName == "RubCompat.VitaPadGlyphs"))
        {
            Instruction[] setCalls = setSprite.Body.Instructions.Where(i =>
                (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
                i.Operand is MethodReference &&
                ((MethodReference)i.Operand).Name == "set_sprite" &&
                ((MethodReference)i.Operand).DeclaringType.FullName == "UnityEngine.UI.Image").ToArray();
            if (setCalls.Length != 1 || setCalls[0].Next == null)
            {
                errors.Add("VitaInput: expected 1 Image.set_sprite call in ControllerIcon.SetSprite(), found " + setCalls.Length);
                return sites;
            }
            // Locate the RectTransform.set_sizeDelta -> set_pivot layout block immediately following
            // Image.set_sprite and branch past only that block so any trailing instructions still run.
            Instruction afterSprite = setCalls[0].Next;
            Instruction setSize = null;
            Instruction setPivot = null;
            for (Instruction cur = afterSprite; cur != null; cur = cur.Next)
            {
                if ((cur.OpCode == OpCodes.Call || cur.OpCode == OpCodes.Callvirt) && cur.Operand is MethodReference)
                {
                    var mr = (MethodReference)cur.Operand;
                    if (mr.DeclaringType.FullName == "UnityEngine.RectTransform")
                    {
                        if (mr.Name == "set_sizeDelta" && setSize == null) setSize = cur;
                        else if (mr.Name == "set_pivot" && setSize != null && setPivot == null) setPivot = cur;
                    }
                }
            }
            if (setSize == null || setPivot == null || setPivot.Next == null)
            {
                errors.Add("VitaInput: expected RectTransform.set_sizeDelta followed by set_pivot after Image.set_sprite in ControllerIcon.SetSprite()");
                return sites;
            }
            var applyLayout = new MethodReference("ApplyImageLayout", module.TypeSystem.Boolean, glyphsType);
            applyLayout.Parameters.Add(new ParameterDefinition(targetImage.FieldType));
            ExpandShortBranches(setSprite.Body);
            ILProcessor il = setSprite.Body.GetILProcessor();
            Instruction afterLayout = setPivot.Next;
            il.InsertBefore(afterSprite, il.Create(OpCodes.Ldarg_0));
            il.InsertBefore(afterSprite, il.Create(OpCodes.Ldfld, targetImage));
            il.InsertBefore(afterSprite, il.Create(OpCodes.Call, applyLayout));
            il.InsertBefore(afterSprite, il.Create(OpCodes.Brtrue, afterLayout));
            log.Add("VITAINPUT: logical UI sizing for supersampled Vita glyphs in ControllerIcon.SetSprite()");
            sites++;
        }
        return sites;
    }

    static int NoKeyboardMode(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition core = module.GetType("ApplicationCore");
        if (core == null) return 0;

        TypeReference padType = FindOrMakeCompatType(module, "Pad");
        var noKeyboard = new MethodReference("NoKeyboard", module.TypeSystem.Boolean, padType) { HasThis = false };
        var joystickInput = new MethodReference("JoystickInput", module.TypeSystem.Boolean, padType) { HasThis = false };
        joystickInput.Parameters.Add(new ParameterDefinition(module.TypeSystem.Boolean));

        int count = 0;
        foreach (string name in new[] { "CheckAnyKeyBoardOrMouseInput", "CheckMouseMove" })
        {
            MethodDefinition method = core.Methods.SingleOrDefault(m => m.Name == name && !m.HasParameters && m.HasBody);
            if (method == null || method.ReturnType.FullName != "System.Boolean")
            {
                errors.Add("VitaInput: ApplicationCore." + name + " missing or no longer returns bool");
                return count;
            }
            if (method.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "NoKeyboard"))
            {
                log.Add("VITAINPUT: ApplicationCore." + name + " already guarded");
                continue;
            }
            ExpandShortBranches(method.Body);
            ILProcessor il = method.Body.GetILProcessor();
            Instruction first = method.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Call, noKeyboard));
            il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
            il.InsertBefore(first, il.Create(OpCodes.Ldc_I4_0));
            il.InsertBefore(first, il.Create(OpCodes.Ret));
            log.Add("VITAINPUT: guarded ApplicationCore." + name + " with Pad.NoKeyboard()");
            count++;
        }

        MethodDefinition check = core.Methods.SingleOrDefault(m => m.Name == "HandleCheckControl" && !m.HasParameters && m.HasBody);
        if (check == null)
        {
            errors.Add("VitaInput: ApplicationCore.HandleCheckControl not found");
            return count;
        }
        if (check.Body.Instructions.Any(i => i.Operand is MethodReference && ((MethodReference)i.Operand).Name == "JoystickInput"))
        {
            log.Add("VITAINPUT: ApplicationCore.HandleCheckControl already wraps CheckAnyJoystickInput");
            return count;
        }
        Instruction[] calls = check.Body.Instructions.Where(i =>
            (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
            i.Operand is MethodReference &&
            ((MethodReference)i.Operand).DeclaringType.FullName == "ApplicationCore" &&
            ((MethodReference)i.Operand).Name == "CheckAnyJoystickInput").ToArray();
        if (calls.Length != 1)
        {
            errors.Add("VitaInput: expected 1 CheckAnyJoystickInput() call in ApplicationCore.HandleCheckControl, found " + calls.Length);
            return count;
        }
        ExpandShortBranches(check.Body);
        check.Body.GetILProcessor().InsertAfter(calls[0], Instruction.Create(OpCodes.Call, joystickInput));
        log.Add("VITAINPUT: wrapped CheckAnyJoystickInput() in ApplicationCore.HandleCheckControl with Pad.JoystickInput()");
        return count + 1;
    }

    static TypeReference FindOrMakeCompatType(ModuleDefinition module, string typeName) { return PassHelpers.FindOrMakeCompatType(module, typeName); }
    static void ExpandShortBranches(MethodBody body) { PassHelpers.ExpandShortBranches(body); }
}
