// PS Vita pad driver backing InControl.RubVitaInputDevice and ApplicationCore's keyboard/mouse mode guard
// (recovered/passes/VitaInput.cs). Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t) tools/downgrade/compat/Input.cs.
//
// Active automatically on the PS Vita (Radical.Runtime.Target() == "vita"), and also on PC when joystick 1 is named
// "PS Vita" (so scripted PC runs with `frame -1 connect joystick1 "PS Vita"` exercise the exact same code path) or
// when RUBINITE_VITA_PAD=1 is set; RUBINITE_VITA_PAD=0 forces it off.
using System;
using UnityEngine;

namespace RubCompat
{
    public static class Pad
    {
        static bool s_Checked;
        static bool s_Native;
        static bool s_Started;
        static int s_CacheFrame = -1;
        static bool s_HasL1, s_L1, s_HasR1, s_R1;
        static bool s_HasAx4, s_HasAx5;
        static float s_Ax4, s_Ax5;

        // Unity PSP2 / Radical input_vita.cpp axes:
        //   0, 1: left stick (x right, y down)
        //   3, 4: right stick (x right, y down)
        //   5, 6: D-pad (x right, y up)
        static readonly string[] AxisNames =
        {
            "joystick 1 analog 0",
            "joystick 1 analog 1",
            "joystick 1 analog 3",
            "joystick 1 analog 4",
            "joystick 1 analog 5",
            "joystick 1 analog 6",
        };

        static bool Native
        {
            get
            {
                // Decided once at InControl startup (RubVitaInputDevice.Setup) and cached for the process lifetime:
                // on PC, a "PS Vita" joystick must be connected before InControlManager.OnEnable (e.g. `frame -1 connect`).
                if (!s_Checked)
                {
                    s_Checked = true;
                    string env = Environment.GetEnvironmentVariable("RUBINITE_VITA_PAD");
                    if (env == "0")
                    {
                        s_Native = false;
                    }
                    else if (env == "1")
                    {
                        s_Native = true;
                    }
                    else
                    {
                        bool vita = false;
                        try { vita = string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase); }
                        catch { vita = false; }
                        if (vita)
                        {
                            s_Native = true;
                        }
                        else
                        {
                            string[] names = Input.GetJoystickNames();
                            if (names != null)
                            {
                                for (int i = 0; i < names.Length; i++)
                                {
                                    if (string.Equals(names[i], "PS Vita", StringComparison.OrdinalIgnoreCase))
                                    {
                                        s_Native = true;
                                        break;
                                    }
                                }
                            }
                        }
                    }
                    if (s_Native)
                        Debug.Log("RubCompat.Pad: native PS Vita InControl device enabled (no touch-to-keyboard switch)");
                }
                return s_Native;
            }
        }

        // Called by InControl.RubVitaInputDevice.Setup(): true attaches RubVitaInputDevice instead of UnityInputDeviceManager.
        public static bool NativeDevice()
        {
            return Native;
        }

        // Reads PS Vita joystick 1 button index 0..11 (Cross=0, Circle=1, Square=2, Triangle=3, L=4, R=5,
        // Select=6, Start=7, D-pad Up=8, Right=9, Down=10, Left=11). D-pad indices also accept axes 5/6
        // so both button-based and axis-based Vita scripts drive the D-pad identically.
        public static bool Button(int index)
        {
            if (index < 0 || index > 11) return false;
            if (!VitaHotScriptCuts.s_InControl)
            {
                if (Input.GetKey((KeyCode)((int)KeyCode.Joystick1Button0 + index))) return true;
                if (index == 8) return Input.GetAxisRaw(AxisNames[5]) > 0.5f;
                if (index == 9) return Input.GetAxisRaw(AxisNames[4]) > 0.5f;
                if (index == 10) return Input.GetAxisRaw(AxisNames[5]) < -0.5f;
                if (index == 11) return Input.GetAxisRaw(AxisNames[4]) < -0.5f;
                return false;
            }
            int frame = Time.frameCount;
            if (s_CacheFrame != frame)
            {
                s_CacheFrame = frame;
                s_HasL1 = false;
                s_HasR1 = false;
                s_HasAx4 = false;
                s_HasAx5 = false;
            }
            if (index == 4)
            {
                if (!s_HasL1) { s_L1 = Input.GetKey(KeyCode.Joystick1Button4); s_HasL1 = true; }
                return s_L1;
            }
            if (index == 5)
            {
                if (!s_HasR1) { s_R1 = Input.GetKey(KeyCode.Joystick1Button5); s_HasR1 = true; }
                return s_R1;
            }
            if (Input.GetKey((KeyCode)((int)KeyCode.Joystick1Button0 + index))) return true;
            if (index == 8 || index == 10)
            {
                if (!s_HasAx5) { s_Ax5 = Input.GetAxisRaw(AxisNames[5]); s_HasAx5 = true; }
                return index == 8 ? (s_Ax5 > 0.5f) : (s_Ax5 < -0.5f);
            }
            if (index == 9 || index == 11)
            {
                if (!s_HasAx4) { s_Ax4 = Input.GetAxisRaw(AxisNames[4]); s_HasAx4 = true; }
                return index == 9 ? (s_Ax4 > 0.5f) : (s_Ax4 < -0.5f);
            }
            return false;
        }

        // InControl expects up positive; Unity PSP2 / input_vita.cpp reports y down positive.
        public static Vector2 LeftStick()
        {
            return new Vector2(Input.GetAxisRaw(AxisNames[0]), -Input.GetAxisRaw(AxisNames[1]));
        }

        public static Vector2 RightStick()
        {
            return new Vector2(Input.GetAxisRaw(AxisNames[2]), -Input.GetAxisRaw(AxisNames[3]));
        }

        // Prepended to ApplicationCore.CheckAnyKeyBoardOrMouseInput and CheckMouseMove: front-panel touches
        // simulate mouse movement / Mouse0 and must not flip the game out of controller mode.
        public static bool NoKeyboard()
        {
            return Native;
        }

        // Wraps ApplicationCore.HandleCheckControl's CheckAnyJoystickInput() result: with the native pad,
        // the first check counts as pad input so the game starts in ControllerType.JoyStick with PS prompts.
        public static bool JoystickInput(bool pressed)
        {
            if (pressed || s_Started || !Native) return pressed;
            s_Started = true;
            return true;
        }
    }
}
