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
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace RubCompat
{
    public static class RubJson
    {
        // Matches Newtonsoft.Json.Formatting underlying int values (None = 0, Indented = 1).
        public const int FormattingNone = 0;
        public const int FormattingIndented = 1;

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
            var w = new Writer(indented);
            WriteGameData(w, value);
            return w.ToString();
        }

        public static string SerializeSettingData(SettingData value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteSettingData(w, value);
            return w.ToString();
        }

        public static string SerializeFlagsBundle(DataSaver.FlagsBundle value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteFlagsBundle(w, value);
            return w.ToString();
        }

        public static string SerializeBoolFlagData(GameFlagBase<bool>.Data value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteBoolFlagData(w, value);
            return w.ToString();
        }

        public static string SerializeIntFlagData(GameFlagBase<int>.Data value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteIntFlagData(w, value);
            return w.ToString();
        }

        public static string SerializeFloatFlagData(GameFlagBase<float>.Data value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteFloatFlagData(w, value);
            return w.ToString();
        }

        public static string SerializeStringFlagData(GameFlagBase<string>.Data value, bool indented = true)
        {
            var w = new Writer(indented);
            WriteStringFlagData(w, value);
            return w.ToString();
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

        static void WriteGameData(Writer w, GameData d)
        {
            if (d == null) { w.Null(); return; }
            w.BeginObject();
            w.Prop("saveNumber"); w.Int(d.saveNumber);
            w.Prop("playtime"); w.Int(d.playtime);
            w.EndObject();
        }

        static void WriteSettingData(Writer w, SettingData d)
        {
            if (d == null) { w.Null(); return; }
            w.BeginObject();
            w.Prop("lastSaveNumber"); w.Int(d.lastSaveNumber);
            w.Prop("audioSetting"); WriteAudioSettingData(w, d.audioSetting);
            w.Prop("gameSettingData"); WriteGameSettingData(w);
            w.Prop("controllerRebindData"); WriteControllerRebindData(w, d.controllerRebindData);
            w.Prop("graphicData"); WriteGraphicData(w, d.graphicData);
            w.Prop("personalBestRecords"); w.String(d.personalBestRecords);
            w.EndObject();
        }

        static void WriteAudioSettingData(Writer w, AudioSettingData a)
        {
            w.BeginObject();
            w.Prop("masterVolume"); w.Float(a.masterVolume);
            w.Prop("BGMVolume"); w.Float(a.BGMVolume);
            w.Prop("SEVolume"); w.Float(a.SEVolume);
            w.EndObject();
        }

        static void WriteGameSettingData(Writer w)
        {
            w.BeginObject();
            w.EndObject();
        }

        static void WriteControllerRebindData(Writer w, ControllerRebindData c)
        {
            w.BeginObject();
            w.Prop("controlBindingData_Joystick"); w.String(c.controlBindingData_Joystick);
            w.Prop("controlBindingData_Keyboard"); w.String(c.controlBindingData_Keyboard);
            w.Prop("controlBindingData_Unknown"); w.String(c.controlBindingData_Unknown);
            w.Prop("enableVibration"); w.Bool(c.enableVibration);
            w.EndObject();
        }

        static void WriteGraphicData(Writer w, GraphicData g)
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

        static void WriteFlagsBundle(Writer w, DataSaver.FlagsBundle b)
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
                    WriteBoolFlagData(w, kv.Value);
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
                    WriteIntFlagData(w, kv.Value);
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
                    WriteFloatFlagData(w, kv.Value);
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
                    WriteStringFlagData(w, kv.Value);
                }
                w.EndObject();
            }

            w.EndObject();
        }

        static void WriteBoolFlagData(Writer w, GameFlagBase<bool>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Bool(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteIntFlagData(Writer w, GameFlagBase<int>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Int(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteFloatFlagData(Writer w, GameFlagBase<float>.Data d)
        {
            w.BeginObject();
            w.Prop("currentValue"); w.Float(d.currentValue);
            w.Prop("lastUseTime"); w.String(d.lastUseTime);
            w.EndObject();
        }

        static void WriteStringFlagData(Writer w, GameFlagBase<string>.Data d)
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "saveNumber")) d.saveNumber = r.ReadInt();
                else if (Eq(key, "playtime")) d.playtime = r.ReadInt();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "lastSaveNumber")) d.lastSaveNumber = r.ReadInt();
                else if (Eq(key, "audioSetting")) d.audioSetting = r.TryNull() ? default(AudioSettingData) : ReadAudioSettingData(ref r);
                else if (Eq(key, "gameSettingData")) { if (!r.TryNull()) r.SkipValue(); d.gameSettingData = default(GameSettingData); }
                else if (Eq(key, "controllerRebindData")) d.controllerRebindData = r.TryNull() ? default(ControllerRebindData) : ReadControllerRebindData(ref r);
                else if (Eq(key, "graphicData")) d.graphicData = r.TryNull() ? default(GraphicData) : ReadGraphicData(ref r);
                else if (Eq(key, "personalBestRecords")) d.personalBestRecords = r.ReadNullableString();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "masterVolume")) a.masterVolume = r.ReadFloat();
                else if (Eq(key, "BGMVolume")) a.BGMVolume = r.ReadFloat();
                else if (Eq(key, "SEVolume")) a.SEVolume = r.ReadFloat();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "controlBindingData_Joystick")) c.controlBindingData_Joystick = r.ReadNullableString();
                else if (Eq(key, "controlBindingData_Keyboard")) c.controlBindingData_Keyboard = r.ReadNullableString();
                else if (Eq(key, "controlBindingData_Unknown")) c.controlBindingData_Unknown = r.ReadNullableString();
                else if (Eq(key, "enableVibration")) c.enableVibration = r.ReadBool();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "isFullScreen")) g.isFullScreen = r.ReadBool();
                else if (Eq(key, "resolutionIndex")) g.resolutionIndex = r.ReadInt();
                else if (Eq(key, "deckResolutionIndex")) g.deckResolutionIndex = r.ReadNullableInt();
                else if (Eq(key, "vSyncEnable")) g.vSyncEnable = r.ReadBool();
                else if (Eq(key, "frameRateMode")) g.frameRateMode = ReadNullableFrameRateMode(ref r);
                else if (Eq(key, "showTalismanIcon")) g.showTalismanIcon = r.ReadBool();
                else if (Eq(key, "graphicQuality")) g.graphicQuality = ReadNullableGraphicQuality(ref r);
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
            bool first = true;
            while (!r.TryClose('}'))
            {
                if (!first) r.Expect(',');
                first = false;
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "version")) b.version = r.ReadInt();
                else if (Eq(key, "bools")) b.bools = ReadBoolFlagDict(ref r);
                else if (Eq(key, "ints")) b.ints = ReadIntFlagDict(ref r);
                else if (Eq(key, "floats")) b.floats = ReadFloatFlagDict(ref r);
                else if (Eq(key, "strings")) b.strings = ReadStringFlagDict(ref r);
                else r.SkipValue();
            }
            return b;
        }

        static Dictionary<string, GameFlagBase<bool>.Data> ReadBoolFlagDict(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<bool>.Data>();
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

        static Dictionary<string, GameFlagBase<int>.Data> ReadIntFlagDict(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<int>.Data>();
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

        static Dictionary<string, GameFlagBase<float>.Data> ReadFloatFlagDict(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<float>.Data>();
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

        static Dictionary<string, GameFlagBase<string>.Data> ReadStringFlagDict(ref Reader r)
        {
            r.SkipWs();
            if (r.TryNull()) return null;
            r.Expect('{');
            var dict = new Dictionary<string, GameFlagBase<string>.Data>();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "currentValue")) d.currentValue = r.ReadBool();
                else if (Eq(key, "lastUseTime")) d.lastUseTime = r.ReadNullableString();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "currentValue")) d.currentValue = r.ReadInt();
                else if (Eq(key, "lastUseTime")) d.lastUseTime = r.ReadNullableString();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "currentValue")) d.currentValue = r.ReadFloat();
                else if (Eq(key, "lastUseTime")) d.lastUseTime = r.ReadNullableString();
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
                string key = r.ReadString();
                r.Expect(':');
                if (Eq(key, "currentValue")) d.currentValue = r.ReadNullableString();
                else if (Eq(key, "lastUseTime")) d.lastUseTime = r.ReadNullableString();
                else r.SkipValue();
            }
            return d;
        }

        static bool Eq(string a, string b)
        {
            return string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        }

        // ---------------------------------------------------------------- JSON writer

        sealed class Writer
        {
            readonly StringBuilder sb = new StringBuilder(256);
            readonly bool indented;
            readonly Stack<bool> hasItems = new Stack<bool>();
            int depth;

            public Writer(bool indented)
            {
                this.indented = indented;
            }

            public void BeginObject()
            {
                sb.Append('{');
                depth++;
                hasItems.Push(false);
            }

            public void EndObject()
            {
                bool nonEmpty = hasItems.Pop();
                depth--;
                if (indented && nonEmpty) NewLine();
                sb.Append('}');
            }

            public void Prop(string name)
            {
                bool nonEmpty = hasItems.Pop();
                if (nonEmpty) sb.Append(',');
                hasItems.Push(true);
                if (indented) NewLine();
                WriteEscaped(name ?? "");
                sb.Append(indented ? ": " : ":");
            }

            public void Null() { sb.Append("null"); }

            public void Bool(bool v) { sb.Append(v ? "true" : "false"); }

            public void Int(int v) { sb.Append(v.ToString(CultureInfo.InvariantCulture)); }

            public void Float(float v)
            {
                if (float.IsNaN(v)) { sb.Append("\"NaN\""); return; }
                if (float.IsPositiveInfinity(v)) { sb.Append("\"Infinity\""); return; }
                if (float.IsNegativeInfinity(v)) { sb.Append("\"-Infinity\""); return; }
                string s = v.ToString("R", CultureInfo.InvariantCulture);
                if (s.IndexOf('.') < 0 && s.IndexOf('E') < 0 && s.IndexOf('e') < 0) s += ".0";
                sb.Append(s);
            }

            public void String(string v)
            {
                if (v == null) { sb.Append("null"); return; }
                WriteEscaped(v);
            }

            void NewLine()
            {
                sb.Append('\n');
                for (int i = 0; i < depth; i++) sb.Append("  ");
            }

            void WriteEscaped(string s)
            {
                sb.Append('"');
                for (int i = 0; i < s.Length; i++)
                {
                    char c = s[i];
                    switch (c)
                    {
                        case '"': sb.Append("\\\""); break;
                        case '\\': sb.Append("\\\\"); break;
                        case '\b': sb.Append("\\b"); break;
                        case '\f': sb.Append("\\f"); break;
                        case '\n': sb.Append("\\n"); break;
                        case '\r': sb.Append("\\r"); break;
                        case '\t': sb.Append("\\t"); break;
                        case '\u0085': sb.Append("\\u0085"); break;
                        case '\u2028': sb.Append("\\u2028"); break;
                        case '\u2029': sb.Append("\\u2029"); break;
                        default:
                            if (c < 0x20)
                            {
                                sb.Append("\\u");
                                sb.Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                            }
                            else sb.Append(c);
                            break;
                    }
                }
                sb.Append('"');
            }

            public override string ToString() { return sb.ToString(); }
        }

        // ---------------------------------------------------------------- JSON reader

        struct Reader
        {
            readonly string s;
            int pos;

            public Reader(string s)
            {
                this.s = s;
                pos = 0;
                if (s.Length > 0 && s[0] == '\uFEFF') pos = 1; // skip UTF-8 BOM if present
            }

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
                string tok = ReadNumberToken();
                int v;
                if (int.TryParse(tok, NumberStyles.Integer, CultureInfo.InvariantCulture, out v)) return v;
                double d = double.Parse(tok, NumberStyles.Float, CultureInfo.InvariantCulture);
                return (int)d;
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

            public string ReadNullableString()
            {
                if (TryNull()) return null;
                return ReadString();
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
                        string plain = s.Substring(start, pos - start);
                        pos++;
                        return plain;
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
                        ReadString();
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
                else if (c == '"') ReadString();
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
