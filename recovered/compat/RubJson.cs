// Clean-room, zero-reflection, zero-DLR, C# 5 typed JSON serializer/deserializer for Rubinite's 7 save DTOs.
// Replaces Newtonsoft.Json.dll completely while maintaining 100% wire-format compatibility with PC saves:
//   1. GameData
//   2. SettingData (incl. AudioSettingData, GameSettingData, ControllerRebindData, GraphicData, enums)
//   3. DataSaver.FlagsBundle
//   4. GameFlagBase<bool>.Data
//   5. GameFlagBase<int>.Data
//   6. GameFlagBase<float>.Data
//   7. GameFlagBase<string>.Data
//
// Serializes directly into a pooled char[] buffer (zero intermediate StringBuilder/Stack/Int32.ToString garbage)
// and parses fixed property keys & integers in-place without Substring allocations.
//
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Threading;

namespace RubCompat
{
    public static class RubJson
    {
        // Matches Newtonsoft.Json.Formatting underlying int values (None = 0, Indented = 1).
        public const int FormattingNone = 0;
        public const int FormattingIndented = 1;

        const int MaxPooledChars = 512 * 1024;
        const string HexDigits = "0123456789abcdef";

        static char[] s_pooledChars;

        // ---------------------------------------------------------------- public entry points

        public static string SerializeObject(object value)
        {
            return SerializeObject(value, FormattingNone);
        }

        public static string SerializeObject(object value, int formatting)
        {
            bool indented = formatting == FormattingIndented;
            if (value == null) return "null";
            var gd = value as GameData;
            if (gd != null) return SerializeGameData(gd, indented);
            var sd = value as SettingData;
            if (sd != null) return SerializeSettingData(sd, indented);
            var fb = value as DataSaver.FlagsBundle;
            if (fb != null) return SerializeFlagsBundle(fb, indented);
            if (value is GameFlagBase<bool>.Data) return SerializeBoolFlagData((GameFlagBase<bool>.Data)value, indented);
            if (value is GameFlagBase<int>.Data) return SerializeIntFlagData((GameFlagBase<int>.Data)value, indented);
            if (value is GameFlagBase<float>.Data) return SerializeFloatFlagData((GameFlagBase<float>.Data)value, indented);
            if (value is GameFlagBase<string>.Data) return SerializeStringFlagData((GameFlagBase<string>.Data)value, indented);
            throw new NotSupportedException("RubJson.SerializeObject: unsupported type " + value.GetType().FullName);
        }

        public static string SerializeGameData(GameData value, bool indented = true)
        {
            var w = new Writer(indented, 256);
            try
            {
                WriteGameData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeSettingData(SettingData value, bool indented = true)
        {
            var w = new Writer(indented, 2048);
            try
            {
                WriteSettingData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeFlagsBundle(DataSaver.FlagsBundle value, bool indented = true)
        {
            // A 495-flag bundle serializes to ~56 KiB; start at 64 KiB chars so it never reallocates.
            var w = new Writer(indented, 65536);
            try
            {
                WriteFlagsBundle(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeBoolFlagData(GameFlagBase<bool>.Data value, bool indented = true)
        {
            var w = new Writer(indented, 256);
            try
            {
                WriteBoolFlagData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeIntFlagData(GameFlagBase<int>.Data value, bool indented = true)
        {
            var w = new Writer(indented, 256);
            try
            {
                WriteIntFlagData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeFloatFlagData(GameFlagBase<float>.Data value, bool indented = true)
        {
            var w = new Writer(indented, 256);
            try
            {
                WriteFloatFlagData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static string SerializeStringFlagData(GameFlagBase<string>.Data value, bool indented = true)
        {
            var w = new Writer(indented, 256);
            try
            {
                WriteStringFlagData(ref w, value);
                return w.Finish();
            }
            finally { w.Dispose(); }
        }

        public static GameData DeserializeGameData(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return null;
            if (r.TryNull()) { r.ExpectEnd(); return null; }
            GameData result = ReadGameData(ref r);
            r.ExpectEnd();
            return result;
        }

        public static SettingData DeserializeSettingData(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return null;
            if (r.TryNull()) { r.ExpectEnd(); return null; }
            SettingData result = ReadSettingData(ref r);
            r.ExpectEnd();
            return result;
        }

        public static DataSaver.FlagsBundle DeserializeFlagsBundle(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return null;
            if (r.TryNull()) { r.ExpectEnd(); return null; }
            DataSaver.FlagsBundle result = ReadFlagsBundle(ref r);
            r.ExpectEnd();
            return result;
        }

        public static GameFlagBase<bool>.Data DeserializeBoolFlagData(string json)
        {
            if (string.IsNullOrEmpty(json)) return default(GameFlagBase<bool>.Data);
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return default(GameFlagBase<bool>.Data);
            if (r.TryNull()) { r.ExpectEnd(); return default(GameFlagBase<bool>.Data); }
            GameFlagBase<bool>.Data result = ReadBoolFlagData(ref r);
            r.ExpectEnd();
            return result;
        }

        public static GameFlagBase<int>.Data DeserializeIntFlagData(string json)
        {
            if (string.IsNullOrEmpty(json)) return default(GameFlagBase<int>.Data);
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return default(GameFlagBase<int>.Data);
            if (r.TryNull()) { r.ExpectEnd(); return default(GameFlagBase<int>.Data); }
            GameFlagBase<int>.Data result = ReadIntFlagData(ref r);
            r.ExpectEnd();
            return result;
        }

        public static GameFlagBase<float>.Data DeserializeFloatFlagData(string json)
        {
            if (string.IsNullOrEmpty(json)) return default(GameFlagBase<float>.Data);
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return default(GameFlagBase<float>.Data);
            if (r.TryNull()) { r.ExpectEnd(); return default(GameFlagBase<float>.Data); }
            GameFlagBase<float>.Data result = ReadFloatFlagData(ref r);
            r.ExpectEnd();
            return result;
        }

        public static GameFlagBase<string>.Data DeserializeStringFlagData(string json)
        {
            if (string.IsNullOrEmpty(json)) return default(GameFlagBase<string>.Data);
            var r = new Reader(json);
            r.SkipWs();
            if (r.AtEnd) return default(GameFlagBase<string>.Data);
            if (r.TryNull()) { r.ExpectEnd(); return default(GameFlagBase<string>.Data); }
            GameFlagBase<string>.Data result = ReadStringFlagData(ref r);
            r.ExpectEnd();
            return result;
        }

        // ---------------------------------------------------------------- DTO writers

        static void WriteGameData(ref Writer w, GameData d)
        {
            if (d == null) { w.Null(); return; }
            w.BeginObject();
            w.Prop("saveNumber"); w.Int(d.saveNumber);
            w.Prop("playtime"); w.Int(d.playtime);
            w.EndObject();
        }

        static void WriteSettingData(ref Writer w, SettingData d)
        {
            if (d == null) { w.Null(); return; }
            w.BeginObject();
            w.Prop("lastSaveNumber"); w.Int(d.lastSaveNumber);
            w.Prop("audioSetting"); WriteAudioSettingData(ref w, d.audioSetting);
            w.Prop("gameSettingData"); WriteGameSettingData(ref w);
            w.Prop("controllerRebindData"); WriteControllerRebindData(ref w, d.controllerRebindData);
            w.Prop("graphicData"); WriteGraphicData(ref w, d.graphicData);
            w.Prop("personalBestRecords"); w.String(d.personalBestRecords);
            w.EndObject();
        }

        static void WriteAudioSettingData(ref Writer w, AudioSettingData a)
        {
            w.BeginObject();
            w.Prop("masterVolume"); w.Float(a.masterVolume);
            w.Prop("BGMVolume"); w.Float(a.BGMVolume);
            w.Prop("SEVolume"); w.Float(a.SEVolume);
            w.EndObject();
        }

        static void WriteGameSettingData(ref Writer w)
        {
            w.BeginObject();
            w.EndObject();
        }

        static void WriteControllerRebindData(ref Writer w, ControllerRebindData c)
        {
            w.BeginObject();
            w.Prop("controlBindingData_Joystick"); w.String(c.controlBindingData_Joystick);
            w.Prop("controlBindingData_Keyboard"); w.String(c.controlBindingData_Keyboard);
            w.Prop("controlBindingData_Unknown"); w.String(c.controlBindingData_Unknown);
            w.Prop("enableVibration"); w.Bool(c.enableVibration);
            w.EndObject();
        }

        static void WriteGraphicData(ref Writer w, GraphicData g)
        {
            w.BeginObject();
            w.Prop("isFullScreen"); w.Bool(g.isFullScreen);
            w.Prop("resolutionIndex"); w.Int(g.resolutionIndex);
            w.Prop("deckResolutionIndex");
            if (g.deckResolutionIndex.HasValue) w.Int(g.deckResolutionIndex.Value); else w.Null();
            w.Prop("vSyncEnable"); w.Bool(g.vSyncEnable);
            w.Prop("frameRateMode");
            if (g.frameRateMode.HasValue) w.Int((int)g.frameRateMode.Value); else w.Null();
            w.Prop("showTalismanIcon"); w.Bool(g.showTalismanIcon);
            w.Prop("graphicQuality");
            if (g.graphicQuality.HasValue) w.Int((int)g.graphicQuality.Value); else w.Null();
            w.EndObject();
        }

        static void WriteFlagsBundle(ref Writer w, DataSaver.FlagsBundle b)
        {
            if (b == null) { w.Null(); return; }
            w.BeginObject();
            w.Prop("version"); w.Int(b.version);

            w.Prop("bools");
            if (b.bools == null) w.Null();
            else
            {
                w.BeginObject();
                foreach (KeyValuePair<string, GameFlagBase<bool>.Data> kv in b.bools)
                {
                    w.Prop(kv.Key);
                    WriteBoolFlagData(ref w, kv.Value);
                }
                w.EndObject();
            }

            w.Prop("ints");
            if (b.ints == null) w.Null();
            else
            {
                w.BeginObject();
                foreach (KeyValuePair<string, GameFlagBase<int>.Data> kv in b.ints)
                {
                    w.Prop(kv.Key);
                    WriteIntFlagData(ref w, kv.Value);
                }
                w.EndObject();
            }

            w.Prop("floats");
            if (b.floats == null) w.Null();
            else
            {
                w.BeginObject();
                foreach (KeyValuePair<string, GameFlagBase<float>.Data> kv in b.floats)
                {
                    w.Prop(kv.Key);
                    WriteFloatFlagData(ref w, kv.Value);
                }
                w.EndObject();
            }

            w.Prop("strings");
            if (b.strings == null) w.Null();
            else
            {
                w.BeginObject();
                foreach (KeyValuePair<string, GameFlagBase<string>.Data> kv in b.strings)
                {
                    w.Prop(kv.Key);
                    WriteStringFlagData(ref w, kv.Value);
                }
                w.EndObject();
            }

            w.EndObject();
        }

        static void WriteBoolFlagData(ref Writer w, GameFlagBase<bool>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Bool(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteIntFlagData(ref Writer w, GameFlagBase<int>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Int(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteFloatFlagData(ref Writer w, GameFlagBase<float>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Float(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteStringFlagData(ref Writer w, GameFlagBase<string>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.String(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        // ---------------------------------------------------------------- DTO readers

        static GameData ReadGameData(ref Reader r)
        {
            r.Expect('{');
            var d = new GameData(0);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "saveNumber")) d.saveNumber = r.ReadInt();
                else if (r.KeyEquals(ks, kl, ke, "playtime")) d.playtime = r.ReadInt();
                else r.SkipValue();
            }
            return d;
        }

        static SettingData ReadSettingData(ref Reader r)
        {
            r.Expect('{');
            var d = new SettingData();
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "lastSaveNumber")) d.lastSaveNumber = r.ReadInt();
                else if (r.KeyEquals(ks, kl, ke, "audioSetting")) d.audioSetting = r.TryNull() ? default(AudioSettingData) : ReadAudioSettingData(ref r);
                else if (r.KeyEquals(ks, kl, ke, "gameSettingData")) { if (!r.TryNull()) r.SkipValue(); d.gameSettingData = default(GameSettingData); }
                else if (r.KeyEquals(ks, kl, ke, "controllerRebindData")) d.controllerRebindData = r.TryNull() ? default(ControllerRebindData) : ReadControllerRebindData(ref r);
                else if (r.KeyEquals(ks, kl, ke, "graphicData")) d.graphicData = r.TryNull() ? default(GraphicData) : ReadGraphicData(ref r);
                else if (r.KeyEquals(ks, kl, ke, "personalBestRecords")) d.personalBestRecords = r.ReadNullableString();
                else r.SkipValue();
            }
            return d;
        }

        static AudioSettingData ReadAudioSettingData(ref Reader r)
        {
            r.Expect('{');
            var a = default(AudioSettingData);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "masterVolume")) a.masterVolume = r.ReadFloat();
                else if (r.KeyEquals(ks, kl, ke, "BGMVolume")) a.BGMVolume = r.ReadFloat();
                else if (r.KeyEquals(ks, kl, ke, "SEVolume")) a.SEVolume = r.ReadFloat();
                else r.SkipValue();
            }
            return a;
        }

        static ControllerRebindData ReadControllerRebindData(ref Reader r)
        {
            r.Expect('{');
            var c = default(ControllerRebindData);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "controlBindingData_Joystick")) c.controlBindingData_Joystick = r.ReadNullableString();
                else if (r.KeyEquals(ks, kl, ke, "controlBindingData_Keyboard")) c.controlBindingData_Keyboard = r.ReadNullableString();
                else if (r.KeyEquals(ks, kl, ke, "controlBindingData_Unknown")) c.controlBindingData_Unknown = r.ReadNullableString();
                else if (r.KeyEquals(ks, kl, ke, "enableVibration")) c.enableVibration = r.ReadBool();
                else r.SkipValue();
            }
            return c;
        }

        static GraphicData ReadGraphicData(ref Reader r)
        {
            r.Expect('{');
            // Start from default(GraphicData) (matching Newtonsoft.Json on value types) so missing nullable fields
            // stay null and trigger DataSaver.MigrateDeckResolutionIndex / MigrateFrameRateMode on legacy saves.
            var g = default(GraphicData);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "isFullScreen")) g.isFullScreen = r.ReadBool();
                else if (r.KeyEquals(ks, kl, ke, "resolutionIndex")) g.resolutionIndex = r.ReadInt();
                else if (r.KeyEquals(ks, kl, ke, "deckResolutionIndex")) g.deckResolutionIndex = r.ReadNullableInt();
                else if (r.KeyEquals(ks, kl, ke, "vSyncEnable")) g.vSyncEnable = r.ReadBool();
                else if (r.KeyEquals(ks, kl, ke, "frameRateMode")) g.frameRateMode = ReadNullableFrameRateMode(ref r);
                else if (r.KeyEquals(ks, kl, ke, "showTalismanIcon")) g.showTalismanIcon = r.ReadBool();
                else if (r.KeyEquals(ks, kl, ke, "graphicQuality")) g.graphicQuality = ReadNullableGraphicQuality(ref r);
                else r.SkipValue();
            }
            return g;
        }

        static FrameRateMode? ReadNullableFrameRateMode(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            if (r.Peek() == '"')
            {
                string s = r.ReadString();
                if (Eq(s, "VSync")) return FrameRateMode.VSync;
                if (Eq(s, "Fps60")) return FrameRateMode.Fps60;
                if (Eq(s, "Fps120")) return FrameRateMode.Fps120;
                if (Eq(s, "Unlimited")) return FrameRateMode.Unlimited;
                if (Eq(s, "HalfVSync")) return FrameRateMode.HalfVSync;
                int parsed;
                if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                    return (FrameRateMode)parsed;
                throw new FormatException("Unknown FrameRateMode: " + s);
            }
            return (FrameRateMode)r.ReadInt();
        }

        static GraphicQuality? ReadNullableGraphicQuality(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            if (r.Peek() == '"')
            {
                string s = r.ReadString();
                if (Eq(s, "High")) return GraphicQuality.High;
                if (Eq(s, "Medium")) return GraphicQuality.Medium;
                if (Eq(s, "Low")) return GraphicQuality.Low;
                int parsed;
                if (int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed))
                    return (GraphicQuality)parsed;
                throw new FormatException("Unknown GraphicQuality: " + s);
            }
            return (GraphicQuality)r.ReadInt();
        }

        static DataSaver.FlagsBundle ReadFlagsBundle(ref Reader r)
        {
            r.Expect('{');
            var b = new DataSaver.FlagsBundle();
            bool large = r.Length > 4096;
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "version")) b.version = r.ReadInt();
                else if (r.KeyEquals(ks, kl, ke, "bools")) b.bools = ReadBoolFlagDict(ref r, large ? 256 : 8);
                else if (r.KeyEquals(ks, kl, ke, "ints")) b.ints = ReadIntFlagDict(ref r, large ? 128 : 8);
                else if (r.KeyEquals(ks, kl, ke, "floats")) b.floats = ReadFloatFlagDict(ref r, large ? 16 : 4);
                else if (r.KeyEquals(ks, kl, ke, "strings")) b.strings = ReadStringFlagDict(ref r, large ? 128 : 8);
                else r.SkipValue();
            }
            return b;
        }

        static Dictionary<string, GameFlagBase<bool>.Data> ReadBoolFlagDict(ref Reader r, int capacity)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<bool>.Data>(capacity);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                string k = r.ReadString();
                r.Expect(':');
                dict[k] = r.TryNull() ? default(GameFlagBase<bool>.Data) : ReadBoolFlagData(ref r);
            }
            return dict;
        }

        static Dictionary<string, GameFlagBase<int>.Data> ReadIntFlagDict(ref Reader r, int capacity)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<int>.Data>(capacity);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                string k = r.ReadString();
                r.Expect(':');
                dict[k] = r.TryNull() ? default(GameFlagBase<int>.Data) : ReadIntFlagData(ref r);
            }
            return dict;
        }

        static Dictionary<string, GameFlagBase<float>.Data> ReadFloatFlagDict(ref Reader r, int capacity)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<float>.Data>(capacity);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                string k = r.ReadString();
                r.Expect(':');
                dict[k] = r.TryNull() ? default(GameFlagBase<float>.Data) : ReadFloatFlagData(ref r);
            }
            return dict;
        }

        static Dictionary<string, GameFlagBase<string>.Data> ReadStringFlagDict(ref Reader r, int capacity)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<string>.Data>(capacity);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                string k = r.ReadString();
                r.Expect(':');
                dict[k] = r.TryNull() ? default(GameFlagBase<string>.Data) : ReadStringFlagData(ref r);
            }
            return dict;
        }

        static GameFlagBase<bool>.Data ReadBoolFlagData(ref Reader r)
        {
            r.Expect('{');
            var d = default(GameFlagBase<bool>.Data);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "currentValue")) d.currentValue = r.ReadBool();
                else if (r.KeyEquals(ks, kl, ke, "lastUseTime")) d.lastUseTime = r.ReadNullableCachedString();
                else r.SkipValue();
            }
            return d;
        }

        static GameFlagBase<int>.Data ReadIntFlagData(ref Reader r)
        {
            r.Expect('{');
            var d = default(GameFlagBase<int>.Data);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "currentValue")) d.currentValue = r.ReadInt();
                else if (r.KeyEquals(ks, kl, ke, "lastUseTime")) d.lastUseTime = r.ReadNullableCachedString();
                else r.SkipValue();
            }
            return d;
        }

        static GameFlagBase<float>.Data ReadFloatFlagData(ref Reader r)
        {
            r.Expect('{');
            var d = default(GameFlagBase<float>.Data);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "currentValue")) d.currentValue = r.ReadFloat();
                else if (r.KeyEquals(ks, kl, ke, "lastUseTime")) d.lastUseTime = r.ReadNullableCachedString();
                else r.SkipValue();
            }
            return d;
        }

        static GameFlagBase<string>.Data ReadStringFlagData(ref Reader r)
        {
            r.Expect('{');
            var d = default(GameFlagBase<string>.Data);
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                int ks, kl; string ke;
                r.ReadKeySpan(out ks, out kl, out ke);
                r.Expect(':');
                if (r.KeyEquals(ks, kl, ke, "currentValue")) d.currentValue = r.ReadNullableCachedString();
                else if (r.KeyEquals(ks, kl, ke, "lastUseTime")) d.lastUseTime = r.ReadNullableCachedString();
                else r.SkipValue();
            }
            return d;
        }

        static bool Eq(string a, string b)
        {
            return string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        }

        static char[] RentChars(int minCapacity)
        {
            char[] buf = Interlocked.Exchange(ref s_pooledChars, null);
            if (buf != null && buf.Length >= minCapacity) return buf;
            return new char[minCapacity];
        }

        static void ReturnChars(char[] buf)
        {
            if (buf != null && buf.Length <= MaxPooledChars)
                Interlocked.Exchange(ref s_pooledChars, buf);
        }

        // ---------------------------------------------------------------- JSON writer (pooled char[])

        struct Writer
        {
            char[] buf;
            int pos;
            readonly bool indented;
            uint hasItemsMask;
            int depth;

            public Writer(bool indented, int initialCapacity)
            {
                this.indented = indented;
                buf = RentChars(initialCapacity);
                pos = 0;
                hasItemsMask = 0;
                depth = 0;
            }

            public void Dispose()
            {
                char[] b = buf;
                buf = null;
                ReturnChars(b);
            }

            void Grow(int extra)
            {
                int need = pos + extra;
                int nextCap = buf.Length * 2;
                if (nextCap < need) nextCap = need;
                char[] next = new char[nextCap];
                Array.Copy(buf, 0, next, 0, pos);
                buf = next;
            }

            public void BeginObject()
            {
                if (pos >= buf.Length) Grow(1);
                buf[pos++] = '{';
                hasItemsMask &= ~(1u << depth);
                depth++;
            }

            public void EndObject()
            {
                depth--;
                bool nonEmpty = (hasItemsMask & (1u << depth)) != 0;
                if (indented && nonEmpty) NewLine();
                if (pos >= buf.Length) Grow(1);
                buf[pos++] = '}';
            }

            public void Prop(string name)
            {
                uint bit = 1u << (depth - 1);
                if ((hasItemsMask & bit) != 0)
                {
                    if (pos >= buf.Length) Grow(1);
                    buf[pos++] = ',';
                }
                else
                {
                    hasItemsMask |= bit;
                }
                if (indented) NewLine();
                WriteEscaped(name ?? "");
                if (indented)
                {
                    if (pos + 2 > buf.Length) Grow(2);
                    buf[pos++] = ':';
                    buf[pos++] = ' ';
                }
                else
                {
                    if (pos >= buf.Length) Grow(1);
                    buf[pos++] = ':';
                }
            }

            public void Null()
            {
                if (pos + 4 > buf.Length) Grow(4);
                buf[pos++] = 'n'; buf[pos++] = 'u'; buf[pos++] = 'l'; buf[pos++] = 'l';
            }

            public void Bool(bool v)
            {
                if (v)
                {
                    if (pos + 4 > buf.Length) Grow(4);
                    buf[pos++] = 't'; buf[pos++] = 'r'; buf[pos++] = 'u'; buf[pos++] = 'e';
                }
                else
                {
                    if (pos + 5 > buf.Length) Grow(5);
                    buf[pos++] = 'f'; buf[pos++] = 'a'; buf[pos++] = 'l'; buf[pos++] = 's'; buf[pos++] = 'e';
                }
            }

            public void Int(int v)
            {
                if (pos + 11 > buf.Length) Grow(11);
                if (v == 0)
                {
                    buf[pos++] = '0';
                    return;
                }
                uint uv;
                if (v < 0)
                {
                    buf[pos++] = '-';
                    uv = (uint)(-(long)v);
                }
                else
                {
                    uv = (uint)v;
                }
                int start = pos;
                while (uv != 0)
                {
                    uint q = uv / 10u;
                    buf[pos++] = (char)('0' + (uv - q * 10u));
                    uv = q;
                }
                // Reverse digits in-place
                int lo = start, hi = pos - 1;
                while (lo < hi)
                {
                    char tmp = buf[lo];
                    buf[lo++] = buf[hi];
                    buf[hi--] = tmp;
                }
            }

            public void Float(float v)
            {
                if (float.IsNaN(v)) { WriteRaw("\"NaN\""); return; }
                if (float.IsPositiveInfinity(v)) { WriteRaw("\"Infinity\""); return; }
                if (float.IsNegativeInfinity(v)) { WriteRaw("\"-Infinity\""); return; }
                string s = v.ToString("R", CultureInfo.InvariantCulture);
                int slen = s.Length;
                if (pos + slen + 2 > buf.Length) Grow(slen + 2);
                s.CopyTo(0, buf, pos, slen);
                pos += slen;
                bool hasDec = false;
                for (int i = 0; i < slen; i++)
                {
                    char c = s[i];
                    if (c == '.' || c == 'E' || c == 'e') { hasDec = true; break; }
                }
                if (!hasDec)
                {
                    buf[pos++] = '.';
                    buf[pos++] = '0';
                }
            }

            public void String(string v)
            {
                if (v == null) { Null(); return; }
                WriteEscaped(v);
            }

            void WriteRaw(string s)
            {
                int slen = s.Length;
                if (pos + slen > buf.Length) Grow(slen);
                s.CopyTo(0, buf, pos, slen);
                pos += slen;
            }

            void NewLine()
            {
                int spaces = depth * 2;
                if (pos + 1 + spaces > buf.Length) Grow(1 + spaces);
                buf[pos++] = '\n';
                for (int i = 0; i < spaces; i++) buf[pos++] = ' ';
            }

            void WriteEscaped(string s)
            {
                int len = s.Length;
                int firstEsc = -1;
                for (int i = 0; i < len; i++)
                {
                    char c = s[i];
                    if (c < 0x20 || c == '"' || c == '\\' || c == '\u0085' || c == '\u2028' || c == '\u2029')
                    {
                        firstEsc = i;
                        break;
                    }
                }
                if (firstEsc < 0)
                {
                    if (pos + len + 2 > buf.Length) Grow(len + 2);
                    buf[pos++] = '"';
                    if (len > 0)
                    {
                        s.CopyTo(0, buf, pos, len);
                        pos += len;
                    }
                    buf[pos++] = '"';
                    return;
                }

                // Worst case: 6 chars per escaped char + 2 quotes.
                if (pos + len * 6 + 2 > buf.Length) Grow(len * 6 + 2);
                buf[pos++] = '"';
                if (firstEsc > 0)
                {
                    s.CopyTo(0, buf, pos, firstEsc);
                    pos += firstEsc;
                }
                for (int i = firstEsc; i < len; i++)
                {
                    char c = s[i];
                    switch (c)
                    {
                        case '"': buf[pos++] = '\\'; buf[pos++] = '"'; break;
                        case '\\': buf[pos++] = '\\'; buf[pos++] = '\\'; break;
                        case '\b': buf[pos++] = '\\'; buf[pos++] = 'b'; break;
                        case '\f': buf[pos++] = '\\'; buf[pos++] = 'f'; break;
                        case '\n': buf[pos++] = '\\'; buf[pos++] = 'n'; break;
                        case '\r': buf[pos++] = '\\'; buf[pos++] = 'r'; break;
                        case '\t': buf[pos++] = '\\'; buf[pos++] = 't'; break;
                        case '\u0085': WriteHexEscape(0x0085); break;
                        case '\u2028': WriteHexEscape(0x2028); break;
                        case '\u2029': WriteHexEscape(0x2029); break;
                        default:
                            if (c < 0x20) WriteHexEscape(c);
                            else buf[pos++] = c;
                            break;
                    }
                }
                buf[pos++] = '"';
            }

            void WriteHexEscape(int code)
            {
                buf[pos++] = '\\';
                buf[pos++] = 'u';
                buf[pos++] = HexDigits[(code >> 12) & 0xf];
                buf[pos++] = HexDigits[(code >> 8) & 0xf];
                buf[pos++] = HexDigits[(code >> 4) & 0xf];
                buf[pos++] = HexDigits[code & 0xf];
            }

            public string Finish()
            {
                return new string(buf, 0, pos);
            }
        }

        // ---------------------------------------------------------------- JSON reader

        struct Reader
        {
            readonly string s;
            int pos;
            string cached0;
            string cached1;

            public Reader(string s)
            {
                this.s = s;
                pos = 0;
                cached0 = null;
                cached1 = null;
                if (s.Length > 0 && s[0] == '\uFEFF') pos = 1; // skip UTF-8 BOM if present
            }

            public int Length { get { return s.Length; } }
            public bool AtEnd { get { return pos >= s.Length; } }

            public void ExpectEnd()
            {
                SkipWs();
                if (!AtEnd) throw new FormatException("Additional text encountered after finished reading JSON content at position " + pos);
            }

            public char Peek()
            {
                if (pos >= s.Length) throw new FormatException("Unexpected end of JSON");
                return s[pos];
            }

            public void SkipWs()
            {
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if (c == ' ' || c == '\t' || c == '\r' || c == '\n') pos++;
                    else break;
                }
            }

            public void Expect(char expected)
            {
                SkipWs();
                if (pos >= s.Length || s[pos] != expected)
                    throw new FormatException("Expected '" + expected + "' at position " + pos);
                pos++;
            }

            public bool TryClose(char close)
            {
                SkipWs();
                if (pos < s.Length && s[pos] == close)
                {
                    pos++;
                    return true;
                }
                return false;
            }

            public bool TryNull()
            {
                SkipWs();
                if (pos + 4 <= s.Length && s[pos] == 'n' && s[pos + 1] == 'u' && s[pos + 2] == 'l' && s[pos + 3] == 'l')
                {
                    if (pos + 4 == s.Length || !IsIdentChar(s[pos + 4]))
                    {
                        pos += 4;
                        return true;
                    }
                }
                return false;
            }

            public bool ReadBool()
            {
                SkipWs();
                if (pos + 4 <= s.Length && s[pos] == 't' && s[pos + 1] == 'r' && s[pos + 2] == 'u' && s[pos + 3] == 'e')
                {
                    pos += 4;
                    return true;
                }
                if (pos + 5 <= s.Length && s[pos] == 'f' && s[pos + 1] == 'a' && s[pos + 2] == 'l' && s[pos + 3] == 's' && s[pos + 4] == 'e')
                {
                    pos += 5;
                    return false;
                }
                throw new FormatException("Expected boolean at position " + pos);
            }

            public int ReadInt()
            {
                SkipWs();
                int start = pos;
                bool neg = false;
                if (pos < s.Length && s[pos] == '-')
                {
                    neg = true;
                    pos++;
                }
                int digitStart = pos;
                long acc = 0;
                bool overflow = false;
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if (c >= '0' && c <= '9')
                    {
                        if (!overflow)
                        {
                            acc = acc * 10 + (c - '0');
                            if (acc > 2147483648L) overflow = true;
                        }
                        pos++;
                    }
                    else break;
                }
                // Fall back to double.Parse for fractional/scientific notation or out-of-range tokens.
                if (pos == digitStart || overflow || (pos < s.Length && (s[pos] == '.' || s[pos] == 'e' || s[pos] == 'E' || s[pos] == '+' || s[pos] == '-')))
                {
                    pos = start;
                    string tok = ReadNumberToken();
                    int v;
                    if (int.TryParse(tok, NumberStyles.Integer, CultureInfo.InvariantCulture, out v)) return v;
                    double d = double.Parse(tok, NumberStyles.Float, CultureInfo.InvariantCulture);
                    return (int)d;
                }
                if (neg)
                {
                    if (acc == 2147483648L) return int.MinValue;
                    return (int)(-acc);
                }
                if (acc > int.MaxValue)
                {
                    pos = start;
                    string tok = ReadNumberToken();
                    return (int)double.Parse(tok, NumberStyles.Float, CultureInfo.InvariantCulture);
                }
                return (int)acc;
            }

            public int? ReadNullableInt()
            {
                if (TryNull()) return null;
                return ReadInt();
            }

            public float ReadFloat()
            {
                SkipWs();
                if (pos < s.Length && s[pos] == '"')
                {
                    string special = ReadString();
                    if (special == "NaN") return float.NaN;
                    if (special == "Infinity") return float.PositiveInfinity;
                    if (special == "-Infinity") return float.NegativeInfinity;
                    return float.Parse(special, NumberStyles.Float, CultureInfo.InvariantCulture);
                }
                string tok = ReadNumberToken();
                return float.Parse(tok, NumberStyles.Float, CultureInfo.InvariantCulture);
            }

            string ReadNumberToken()
            {
                SkipWs();
                int start = pos;
                if (pos < s.Length && s[pos] == '-') pos++;
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if ((c >= '0' && c <= '9') || c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') pos++;
                    else break;
                }
                if (pos == start) throw new FormatException("Expected number at position " + pos);
                return s.Substring(start, pos - start);
            }

            // Reads a JSON property key without allocating a string when it contains no backslash escapes.
            public void ReadKeySpan(out int start, out int len, out string escaped)
            {
                SkipWs();
                if (pos >= s.Length || s[pos] != '"')
                    throw new FormatException("Expected string at position " + pos);
                int openQuote = pos;
                pos++;
                int st = pos;
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if (c == '"')
                    {
                        start = st;
                        len = pos - st;
                        escaped = null;
                        pos++;
                        return;
                    }
                    if (c == '\\')
                    {
                        pos = openQuote;
                        start = 0;
                        len = 0;
                        escaped = ReadString();
                        return;
                    }
                    pos++;
                }
                throw new FormatException("Unterminated JSON string");
            }

            public bool KeyEquals(int start, int len, string escaped, string literal)
            {
                if (escaped != null) return string.Equals(escaped, literal, StringComparison.OrdinalIgnoreCase);
                if (len != literal.Length) return false;
                for (int i = 0; i < len; i++)
                {
                    char a = s[start + i];
                    char b = literal[i];
                    if (a == b) continue;
                    if (a >= 'A' && a <= 'Z') a = (char)(a + 32);
                    if (b >= 'A' && b <= 'Z') b = (char)(b + 32);
                    if (a != b) return false;
                }
                return true;
            }

            public string ReadNullableString()
            {
                if (TryNull()) return null;
                return ReadString();
            }

            // Like ReadNullableString, but deduplicates repeated short values (such as flag lastUseTime timestamps).
            public string ReadNullableCachedString()
            {
                if (TryNull()) return null;
                return ReadCachedString();
            }

            string ReadCachedString()
            {
                SkipWs();
                if (pos >= s.Length || s[pos] != '"')
                    throw new FormatException("Expected string at position " + pos);
                int openQuote = pos;
                pos++;
                int start = pos;
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if (c == '"')
                    {
                        int len = pos - start;
                        pos++;
                        if (len == 0) return "";
                        if (SliceEquals(start, len, cached0)) return cached0;
                        if (SliceEquals(start, len, cached1))
                        {
                            string hit = cached1;
                            cached1 = cached0;
                            cached0 = hit;
                            return hit;
                        }
                        string created = s.Substring(start, len);
                        if (len <= 32)
                        {
                            cached1 = cached0;
                            cached0 = created;
                        }
                        return created;
                    }
                    if (c == '\\')
                    {
                        pos = openQuote;
                        return ReadString();
                    }
                    pos++;
                }
                throw new FormatException("Unterminated JSON string");
            }

            bool SliceEquals(int start, int len, string candidate)
            {
                if (candidate == null || candidate.Length != len) return false;
                for (int i = 0; i < len; i++)
                    if (s[start + i] != candidate[i]) return false;
                return true;
            }

            public string ReadString()
            {
                SkipWs();
                if (pos >= s.Length || s[pos] != '"')
                    throw new FormatException("Expected string at position " + pos);
                pos++;
                int start = pos;
                // Fast path: no escapes
                while (pos < s.Length)
                {
                    char c = s[pos];
                    if (c == '"')
                    {
                        int len = pos - start;
                        pos++;
                        return len == 0 ? "" : s.Substring(start, len);
                    }
                    if (c == '\\') break;
                    pos++;
                }
                var sb = new StringBuilder(pos - start + 16);
                sb.Append(s, start, pos - start);
                while (pos < s.Length)
                {
                    char c = s[pos++];
                    if (c == '"') return sb.ToString();
                    if (c != '\\') { sb.Append(c); continue; }
                    if (pos >= s.Length) throw new FormatException("Unterminated escape in JSON string");
                    char esc = s[pos++];
                    switch (esc)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u':
                            if (pos + 4 > s.Length) throw new FormatException("Truncated \\u escape");
                            int code = (Hex(s[pos]) << 12) | (Hex(s[pos + 1]) << 8) | (Hex(s[pos + 2]) << 4) | Hex(s[pos + 3]);
                            pos += 4;
                            if (code >= 0xD800 && code <= 0xDBFF)
                            {
                                // Match Json.NET JsonTextReader: pair valid high+low surrogate escapes, replace isolated surrogates with U+FFFD.
                                if (pos + 6 <= s.Length && s[pos] == '\\' && s[pos + 1] == 'u')
                                {
                                    int low = (Hex(s[pos + 2]) << 12) | (Hex(s[pos + 3]) << 8) | (Hex(s[pos + 4]) << 4) | Hex(s[pos + 5]);
                                    if (low >= 0xDC00 && low <= 0xDFFF)
                                    {
                                        pos += 6;
                                        sb.Append((char)code);
                                        sb.Append((char)low);
                                        break;
                                    }
                                }
                                sb.Append('\uFFFD');
                            }
                            else if (code >= 0xDC00 && code <= 0xDFFF)
                            {
                                sb.Append('\uFFFD');
                            }
                            else
                            {
                                sb.Append((char)code);
                            }
                            break;
                        default:
                            throw new FormatException("Invalid escape \\" + esc + " at position " + (pos - 1));
                    }
                }
                throw new FormatException("Unterminated JSON string");
            }

            public void SkipValue()
            {
                SkipWs();
                char c = Peek();
                if (c == '{')
                {
                    pos++;
                    bool first = true;
                    while (!TryClose('}'))
                    {
                        if (!first) Expect(',');
                        first = false;
                        int ks, kl; string ke;
                        ReadKeySpan(out ks, out kl, out ke);
                        Expect(':');
                        SkipValue();
                    }
                }
                else if (c == '[')
                {
                    pos++;
                    bool first = true;
                    while (!TryClose(']'))
                    {
                        if (!first) Expect(',');
                        first = false;
                        SkipValue();
                    }
                }
                else if (c == '"')
                {
                    int ks, kl; string ke;
                    ReadKeySpan(out ks, out kl, out ke);
                }
                else if (c == 't' || c == 'f') ReadBool();
                else if (c == 'n')
                {
                    if (!TryNull()) throw new FormatException("Expected null at position " + pos);
                }
                else ReadNumberToken();
            }

            static int Hex(char c)
            {
                if (c >= '0' && c <= '9') return c - '0';
                if (c >= 'a' && c <= 'f') return c - 'a' + 10;
                if (c >= 'A' && c <= 'F') return c - 'A' + 10;
                throw new FormatException("Invalid hex digit '" + c + "'");
            }

            static bool IsIdentChar(char c)
            {
                return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
            }
        }
    }
}
