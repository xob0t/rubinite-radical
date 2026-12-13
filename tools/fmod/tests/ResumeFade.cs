using System;
using System.Collections.Generic;
using System.Reflection;

namespace RubCompat
{
    public static class VitaHotScriptCuts { public static bool s_Fmod; }
}

namespace RubFmod
{
    // Run the real instance state machine without a Unity player or an audio device.
    static class AudioSettings { public static double dspTime; }
    static class Time
    {
        public const int frameCount = 1;
        public const float unscaledDeltaTime = 0.02f, realtimeSinceStartup = 0f;
    }

    static class ResumeFade
    {
        static void Check(double resumeAt, bool expectLive)
        {
            // An active snapshot exposes any placement accidentally scheduled after the fade.
            var data = FmodJson.Deserialize(@"{
                ""events"":[{""snapshot"":-1,""length"":480000,""release"":1,
                             ""placements"":[{""instrument"":0,""length"":480000}]}],
                ""instruments"":[{""kind"":4,""snapshot"":0,""probability"":100}],""snapshots"":[{}]}");
            FmodRuntime.Data = data;
            var instance = new FmodInstance();
            instance.Reset(new FmodEvent { Data = data.events[0], Gain = 0.0001f });
            instance.State = FmodInstance.PLAYING;

            // A voice makes Stop(false) fade instead of stopping immediately. Pause drops it.
            var field = typeof(FmodInstance).GetField("voices", BindingFlags.NonPublic | BindingFlags.Instance);
            var voices = (List<FmodVoice>)field.GetValue(instance);
            voices.Add(new FmodVoice());
            AudioSettings.dspTime = 0;
            instance.Stop(false);
            instance.SetPaused(true);
            if (!instance.Update(0) || voices.Count != 0) throw new Exception("pause failed");

            instance.SetPaused(false);
            AudioSettings.dspTime = resumeAt;
            bool live = instance.Update(resumeAt);
            if (voices.Count != 0 || FmodRuntime.Snapshots.Count != 0)
                throw new Exception("scheduled a placement after stop");
            if (live != expectLive || instance.State != (expectLive ? FmodInstance.STOPPING : FmodInstance.STOPPED))
                throw new Exception("resume at " + resumeAt + " returned " + live + " in state " + instance.State);
            if (live)
            {
                // The quiet event must accumulate only one frame of silence on resume.
                var silent = typeof(FmodInstance).GetField("silentFor", BindingFlags.NonPublic | BindingFlags.Instance);
                if ((float)silent.GetValue(instance) != Time.unscaledDeltaTime) throw new Exception("advanced twice");
                if (instance.Update(1)) throw new Exception("fade never finished");
            }
        }

        static int Main()
        {
            try
            {
                Check(1, false);
                Check(2, false);
                Check(0.5, true);
                return 0;
            }
            catch (Exception e) { Console.Error.WriteLine(e); return 1; }
        }
    }
}
