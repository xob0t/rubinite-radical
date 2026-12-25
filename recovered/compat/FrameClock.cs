// Time.frameCount, read once a frame for the port's Vita cuts.
//
// The cuts key their per-frame caches on the frame number and read it in per-object hooks (ColliderTrigger, AroundPoint,
// ShellCore, animator and camera cuts...), about 170 Time.frameCount engine calls a frame in NestlingLevel. With the
// clock on, a PlayerLoop system right after TimeUpdate.WaitForLastPresentationAndUpdateTime (the frame's time update,
// before every script and every other game system) reads it once, and FrameClock.Count is a field read.
//
// FrameClock.Count is Time.frameCount whenever the system isn't running: before it is installed, on PC (off unless
// RUBINITE_FRAME_CLOCK=1), and after a SetPlayerLoop that dropped it, which Check() (once a frame, from the cuts'
// runners) notices and repairs. RUBINITE_FRAME_CLOCK=0|1 overrides the default (on on the PS Vita).
using System;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;

namespace RubCompat
{
    public static class FrameClock
    {
        static bool s_Decided;
        static bool s_Enabled;
        static bool s_Running;
        static int s_Frame;
        static int s_InstallTries;
        static int s_MainCamFrame = -1;
        static Camera s_MainCam;
        static Transform s_MainCamTr;

        public static int Count
        {
            get { return s_Running ? s_Frame : Time.frameCount; }
        }

        // Per-frame cached Camera.main and its Transform shared across Vita cuts.
        public static Camera MainCamera(out Transform camTr)
        {
            int frame = Count;
            if (frame != s_MainCamFrame || s_MainCam == null || !s_MainCam.isActiveAndEnabled)
            {
                s_MainCamFrame = frame;
                s_MainCam = Camera.main;
                s_MainCamTr = s_MainCam != null ? s_MainCam.transform : null;
            }
            camTr = s_MainCamTr;
            return s_MainCam;
        }

        public static Camera MainCamera()
        {
            Transform unused;
            return MainCamera(out unused);
        }

        public static void ClearMainCamera()
        {
            s_MainCamFrame = -1;
            s_MainCam = null;
            s_MainCamTr = null;
        }

        sealed class FrameClockTick { }

        static void Tick()
        {
            s_Frame = Time.frameCount;
            s_Running = true;
        }

        public static void Install()
        {
            if (!s_Decided)
            {
                s_Decided = true;
                string env = VitaEnv.Get("RUBINITE_FRAME_CLOCK", "RADICAL_GAME_FRAME_CLOCK");
                if (env == "0") s_Enabled = false;
                else if (env == "1") s_Enabled = true;
                else s_Enabled = VitaEnv.IsVita();
                Debug.Log("RubCompat.FrameClock: " + (s_Enabled ? "on" : "off"));
            }
            if (s_Enabled) Hook();
        }

        // Once a frame (the cuts' runners): a clock that didn't tick this frame is dropped from the PlayerLoop, so Count
        // falls back to Time.frameCount and the system goes in again (a few tries, then the clock stays off).
        public static void Check()
        {
            if (!s_Running) return;
            int now = Time.frameCount;
            if (s_Frame == now) return;
            s_Running = false;
            Debug.Log("RubCompat.FrameClock: no tick at frame " + now + " (last " + s_Frame + "); reinstalling");
            Hook();
        }

        static void Hook()
        {
            if (s_InstallTries >= 3) return;
            s_InstallTries++;
            try
            {
                PlayerLoopSystem root = PlayerLoop.GetCurrentPlayerLoop();
                PlayerLoopSystem[] groups = root.subSystemList;
                if (groups == null) return;
                for (int i = 0; i < groups.Length; i++)
                {
                    if (groups[i].type != typeof(TimeUpdate)) continue;
                    PlayerLoopSystem[] sub = groups[i].subSystemList;
                    int len = sub != null ? sub.Length : 0;
                    int at = 0;
                    for (int j = 0; j < len; j++)
                    {
                        if (sub[j].type == typeof(FrameClockTick)) return;  // already in
                        if (sub[j].type == typeof(TimeUpdate.WaitForLastPresentationAndUpdateTime)) at = j + 1;
                    }
                    PlayerLoopSystem[] next = new PlayerLoopSystem[len + 1];
                    for (int j = 0, k = 0; j <= len; j++)
                    {
                        if (j == at)
                            next[j] = new PlayerLoopSystem { type = typeof(FrameClockTick), updateDelegate = Tick };
                        else
                            next[j] = sub[k++];
                    }
                    groups[i].subSystemList = next;
                    root.subSystemList = groups;
                    PlayerLoop.SetPlayerLoop(root);
                    return;
                }
                Debug.Log("RubCompat.FrameClock: no TimeUpdate group; the clock stays off");
            }
            catch (Exception e)
            {
                Debug.Log("RubCompat.FrameClock: PlayerLoop hook skipped (" + e.Message + ")");
            }
        }
    }
}
