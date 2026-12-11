// Diagnostics (`fmodtrace 1`, capture.py --fmod-trace): every FMOD.Studio.EventInstance.start the game makes, logged to
// <out>/fmod-events.log as the port's RUBINITE_FMOD_TRACE=1 does in Radical (RUB_FMOD_EV lines: frame, path, volume,
// the event's parameters, instances of the event), so the two runs' event streams line up.
using System;
using System.Globalization;
using System.IO;
using System.Text;
using HarmonyLib;

namespace RefCapture
{
    internal static class FmodTrace
    {
        static StreamWriter log;
        static bool softwareLogged;

        internal static void Patch(Harmony h, string outDir)
        {
            log = new StreamWriter(System.IO.Path.Combine(outDir, "fmod-events.log"), false) { AutoFlush = true };
            var start = AccessTools.Method(typeof(FMOD.Studio.EventInstance), "start");
            h.Patch(start, prefix: new HarmonyMethod(typeof(FmodTrace).GetMethod(nameof(StartPrefix),
                System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic)));
            Capture.Log("fmodtrace: EventInstance.start patched");
        }

        // Diagnostics (`fmoddry 1`, capture.py --fmod-dry): the game's reverbs off, to tell what they add: every bus whose
        // path names a reverb (the send returns) muted, and every SFX reverb DSP on the other buses bypassed. Called
        // every 60 frames, since buses get their channel groups as they come into use.
        internal static void Dry(bool log)
        {
            int muted = 0, bypassed = 0;
            try
            {
                FMODUnity.RuntimeManager.StudioSystem.getBankList(out FMOD.Studio.Bank[] banks);
                foreach (var bank in banks)
                {
                    if (bank.getBusList(out FMOD.Studio.Bus[] buses) != FMOD.RESULT.OK) continue;
                    foreach (var bus in buses)
                    {
                        bus.getPath(out string path);
                        if (path != null && path.IndexOf("reverb", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            bus.setMute(true);
                            muted++;
                            continue;
                        }
                        bus.lockChannelGroup();
                        if (bus.getChannelGroup(out FMOD.ChannelGroup group) != FMOD.RESULT.OK) continue;
                        group.getNumDSPs(out int count);
                        for (int i = 0; i < count; i++)
                        {
                            if (group.getDSP(i, out FMOD.DSP dsp) != FMOD.RESULT.OK) continue;
                            dsp.getType(out FMOD.DSP_TYPE type);
                            if (type != FMOD.DSP_TYPE.SFXREVERB) continue;
                            dsp.setBypass(true);
                            bypassed++;
                            if (log) Capture.Log("fmoddry: SFX reverb bypassed on " + path);
                        }
                    }
                }
            }
            catch (Exception e) { if (log) Capture.Log("fmoddry: " + e.Message); }
            if (log) Capture.Log("fmoddry: " + muted + " reverb buses muted, " + bypassed + " SFX reverbs bypassed");
        }

        static void StartPrefix(FMOD.Studio.EventInstance __instance)
        {
            try
            {
                var sb = new StringBuilder(160);
                sb.Append("RUB_FMOD_EV f=").Append(Capture.CurrentFrame()).Append(" start ");
                if (__instance.getDescription(out FMOD.Studio.EventDescription d) != FMOD.RESULT.OK) { log.WriteLine(sb + "?"); return; }
                d.getPath(out string path);
                sb.Append(path);
                __instance.getVolume(out float volume);
                sb.Append(" vol=").Append(volume.ToString("0.###", CultureInfo.InvariantCulture));
                d.getParameterDescriptionCount(out int count);
                for (int i = 0; i < count; i++)
                {
                    if (d.getParameterDescriptionByIndex(i, out FMOD.Studio.PARAMETER_DESCRIPTION p) != FMOD.RESULT.OK) continue;
                    if ((p.flags & FMOD.Studio.PARAMETER_FLAGS.GLOBAL) != 0) continue;
                    __instance.getParameterByID(p.id, out float value);
                    sb.Append(' ').Append((string)p.name).Append('=').Append(value.ToString("0.###", CultureInfo.InvariantCulture));
                }
                d.getInstanceCount(out int instances);
                sb.Append(" instances=").Append(instances);
                if (FMODUnity.RuntimeManager.CoreSystem.getChannelsPlaying(out int channels, out int real) == FMOD.RESULT.OK)
                    sb.Append(" channels=").Append(channels).Append(" real=").Append(real);
                if (!softwareLogged && FMODUnity.RuntimeManager.CoreSystem.getSoftwareChannels(out int software) == FMOD.RESULT.OK)
                {
                    softwareLogged = true;
                    log.WriteLine("RUB_FMOD_EV software channels " + software);
                }
                log.WriteLine(sb.ToString());
            }
            catch (Exception e) { log.WriteLine("RUB_FMOD_EV error " + e.Message); }
        }
    }
}
