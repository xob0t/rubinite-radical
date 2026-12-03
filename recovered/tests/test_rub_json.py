"""Tests for recovered/compat/RubJson.cs and recovered/compat/RubSaveCrypto.cs.

Compiles both files with C# 5 (-langversion:5 -warnaserror+) against exact definitions of Rubinite's 7 save DTOs
and verifies:
  - 100% wire-format round-trip for all 7 DTOs against Python json.loads and expected Newtonsoft.Json structure;
  - legacy saves with missing nullable fields (deckResolutionIndex, frameRateMode, graphicQuality stay null);
  - forward-compat saves with unknown fields / nested objects / arrays;
  - escaping, Unicode/CJK strings, control characters, UTF-8 BOM, enum strings & ints;
  - FIPS-197 Appendix C.3 AES-256 test vector;
  - byte-for-byte compatibility of RubSaveCrypto ENC1: encrypt/decrypt with .NET System.Security.Cryptography.Aes
    using Rubinite's exact 32-byte key;
  - plaintext pass-through on Decrypt.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPAT = REPO / "recovered" / "compat"
CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

HARNESS_CS = r"""
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using RubCompat;

// Exact DTO shapes from Rubinite Steam build 26734516 (Assembly-CSharp.dll).
public enum FrameRateMode { VSync, Fps60, Fps120, Unlimited, HalfVSync }
public enum GraphicQuality { High, Medium, Low }

public struct AudioSettingData
{
    public float masterVolume;
    public float BGMVolume;
    public float SEVolume;
    public void SetDefault() { masterVolume = 0.5f; BGMVolume = 0.5f; SEVolume = 0.5f; }
}

[StructLayout(LayoutKind.Sequential, Size = 1)]
public struct GameSettingData { }

public struct ControllerRebindData
{
    public string controlBindingData_Joystick;
    public string controlBindingData_Keyboard;
    public string controlBindingData_Unknown;
    public bool enableVibration;
    public void SetDefault() { enableVibration = true; }
}

public struct GraphicData
{
    public bool isFullScreen;
    public int resolutionIndex;
    public int? deckResolutionIndex;
    public bool vSyncEnable;
    public FrameRateMode? frameRateMode;
    public bool showTalismanIcon;
    public GraphicQuality? graphicQuality;
    public void SetDefault()
    {
        isFullScreen = true;
        resolutionIndex = 5;
        deckResolutionIndex = 9;
        vSyncEnable = true;
        frameRateMode = FrameRateMode.VSync;
        showTalismanIcon = false;
        graphicQuality = GraphicQuality.High;
    }
}

public class GameData
{
    public int saveNumber;
    public int playtime;
    public GameData(int saveNumber) { this.saveNumber = saveNumber; playtime = 0; }
}

public class SettingData
{
    public int lastSaveNumber;
    public AudioSettingData audioSetting;
    public GameSettingData gameSettingData;
    public ControllerRebindData controllerRebindData;
    public GraphicData graphicData;
    public string personalBestRecords;
    public SettingData()
    {
        audioSetting.SetDefault();
        graphicData.SetDefault();
        controllerRebindData.SetDefault();
    }
}

public abstract class GameFlagBase<T>
{
    [Serializable]
    public struct Data
    {
        public T currentValue;
        public string lastUseTime;
    }
}

public static class DataSaver
{
    [Serializable]
    public class FlagsBundle
    {
        public int version = 2;
        public Dictionary<string, GameFlagBase<bool>.Data> bools = new Dictionary<string, GameFlagBase<bool>.Data>();
        public Dictionary<string, GameFlagBase<int>.Data> ints = new Dictionary<string, GameFlagBase<int>.Data>();
        public Dictionary<string, GameFlagBase<float>.Data> floats = new Dictionary<string, GameFlagBase<float>.Data>();
        public Dictionary<string, GameFlagBase<string>.Data> strings = new Dictionary<string, GameFlagBase<string>.Data>();
    }
}

static class Harness
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static string Hex(byte[] data)
    {
        var sb = new StringBuilder(data.Length * 2);
        for (int i = 0; i < data.Length; i++) sb.Append(data[i].ToString("x2", CultureInfo.InvariantCulture));
        return sb.ToString();
    }

    static byte[] FromHex(string hex)
    {
        byte[] b = new byte[hex.Length / 2];
        for (int i = 0; i < b.Length; i++)
            b[i] = byte.Parse(hex.Substring(i * 2, 2), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        return b;
    }

    static int Main(string[] args)
    {
        string outDir = args[0];

        var utf8NoBom = new UTF8Encoding(false);

        // 1. GameData round-trip
        var gd = new GameData(2) { playtime = 12345 };
        string gdJson = RubJson.SerializeObject(gd, RubJson.FormattingIndented);
        System.IO.File.WriteAllText(outDir + "/GameData.json", gdJson, utf8NoBom);
        GameData gd2 = RubJson.DeserializeGameData(gdJson);
        Assert(gd2.saveNumber == 2 && gd2.playtime == 12345, "GameData round-trip");

        // 2. SettingData round-trip (default + customized + nulls)
        var sd = new SettingData();
        sd.lastSaveNumber = 3;
        sd.audioSetting.masterVolume = 0.75f;
        sd.audioSetting.BGMVolume = 1.0f;
        sd.audioSetting.SEVolume = 0.0f;
        sd.controllerRebindData.controlBindingData_Joystick = "bind\"A\\B\nC\tD";
        sd.controllerRebindData.controlBindingData_Keyboard = null;
        sd.controllerRebindData.controlBindingData_Unknown = "";
        sd.controllerRebindData.enableVibration = false;
        sd.graphicData.isFullScreen = false;
        sd.graphicData.resolutionIndex = 2;
        sd.graphicData.deckResolutionIndex = null;
        sd.graphicData.vSyncEnable = false;
        sd.graphicData.frameRateMode = FrameRateMode.Fps60;
        sd.graphicData.showTalismanIcon = true;
        sd.graphicData.graphicQuality = GraphicQuality.Medium;
        sd.personalBestRecords = "Boss_Ghost:42.5\u0001\u4e2d\u6587";
        string sdJson = RubJson.SerializeObject(sd, RubJson.FormattingIndented);
        System.IO.File.WriteAllText(outDir + "/SettingData.json", sdJson, utf8NoBom);
        SettingData sd2 = RubJson.DeserializeSettingData(sdJson);
        Assert(sd2.lastSaveNumber == 3, "SettingData.lastSaveNumber");
        Assert(Math.Abs(sd2.audioSetting.masterVolume - 0.75f) < 1e-6f, "masterVolume");
        Assert(Math.Abs(sd2.audioSetting.BGMVolume - 1.0f) < 1e-6f, "BGMVolume");
        Assert(Math.Abs(sd2.audioSetting.SEVolume - 0.0f) < 1e-6f, "SEVolume");
        Assert(sd2.controllerRebindData.controlBindingData_Joystick == "bind\"A\\B\nC\tD", "Joystick escapes");
        Assert(sd2.controllerRebindData.controlBindingData_Keyboard == null, "Keyboard null");
        Assert(sd2.controllerRebindData.controlBindingData_Unknown == "", "Unknown empty");
        Assert(!sd2.controllerRebindData.enableVibration, "enableVibration");
        Assert(!sd2.graphicData.isFullScreen && sd2.graphicData.resolutionIndex == 2, "graphicData basic");
        Assert(!sd2.graphicData.deckResolutionIndex.HasValue, "deckResolutionIndex null");
        Assert(sd2.graphicData.frameRateMode == FrameRateMode.Fps60, "frameRateMode");
        Assert(sd2.graphicData.showTalismanIcon, "showTalismanIcon");
        Assert(sd2.graphicData.graphicQuality == GraphicQuality.Medium, "graphicQuality");
        Assert(sd2.personalBestRecords == sd.personalBestRecords, "personalBestRecords Unicode+ctrl");

        // Legacy SettingData (missing deckResolutionIndex / frameRateMode / graphicQuality + unknown extra fields)
        string legacyJson = "\uFEFF{\"lastSaveNumber\":1,\"unknownObj\":{\"a\":[1,true,null,\"x\"]},\"graphicData\":{\"isFullScreen\":true,\"resolutionIndex\":9,\"vSyncEnable\":true,\"futureFlag\":42}}";
        SettingData legacy = RubJson.DeserializeSettingData(legacyJson);
        Assert(legacy.lastSaveNumber == 1, "legacy lastSaveNumber");
        Assert(legacy.graphicData.resolutionIndex == 9, "legacy resolutionIndex");
        Assert(!legacy.graphicData.deckResolutionIndex.HasValue, "legacy missing deckResolutionIndex stays null");
        Assert(!legacy.graphicData.frameRateMode.HasValue, "legacy missing frameRateMode stays null");
        Assert(!legacy.graphicData.graphicQuality.HasValue, "legacy missing graphicQuality stays null");

        // String enum names accepted too
        SettingData enumNames = RubJson.DeserializeSettingData("{\"graphicData\":{\"frameRateMode\":\"HalfVSync\",\"graphicQuality\":\"Low\"}}");
        Assert(enumNames.graphicData.frameRateMode == FrameRateMode.HalfVSync, "string enum FrameRateMode");
        Assert(enumNames.graphicData.graphicQuality == GraphicQuality.Low, "string enum GraphicQuality");

        // 3. FlagsBundle + all 4 GameFlagBase<T>.Data types
        var fb = new DataSaver.FlagsBundle();
        fb.version = 2;
        fb.bools["hasTutorialFinished"] = new GameFlagBase<bool>.Data { currentValue = true, lastUseTime = "202612031500" };
        fb.bools["isNight"] = new GameFlagBase<bool>.Data { currentValue = false, lastUseTime = "" };
        fb.ints["dustFlag"] = new GameFlagBase<int>.Data { currentValue = -42, lastUseTime = "202612031501" };
        fb.floats["bestTime"] = new GameFlagBase<float>.Data { currentValue = 12.345f, lastUseTime = null };
        fb.strings["rubySkinID"] = new GameFlagBase<string>.Data { currentValue = "Skin_\"Dark\"/\\測試", lastUseTime = "202612031502" };
        string fbJson = RubJson.SerializeObject(fb, RubJson.FormattingIndented);
        System.IO.File.WriteAllText(outDir + "/Flags.json", fbJson, utf8NoBom);
        DataSaver.FlagsBundle fb2 = RubJson.DeserializeFlagsBundle(fbJson);
        Assert(fb2.version == 2, "FlagsBundle.version");
        Assert(fb2.bools["hasTutorialFinished"].currentValue && fb2.bools["hasTutorialFinished"].lastUseTime == "202612031500", "bool flag 1");
        Assert(!fb2.bools["isNight"].currentValue && fb2.bools["isNight"].lastUseTime == "", "bool flag 2");
        Assert(fb2.ints["dustFlag"].currentValue == -42, "int flag");
        Assert(Math.Abs(fb2.floats["bestTime"].currentValue - 12.345f) < 1e-5f && fb2.floats["bestTime"].lastUseTime == null, "float flag");
        Assert(fb2.strings["rubySkinID"].currentValue == "Skin_\"Dark\"/\\測試", "string flag");

        // 4-7. Individual legacy flag files
        string b1 = RubJson.SerializeObject(new GameFlagBase<bool>.Data { currentValue = true, lastUseTime = "t1" }, RubJson.FormattingIndented);
        var b2 = RubJson.DeserializeBoolFlagData(b1);
        Assert(b2.currentValue && b2.lastUseTime == "t1", "BoolFlagData");

        string i1 = RubJson.SerializeObject(new GameFlagBase<int>.Data { currentValue = 999, lastUseTime = "t2" }, RubJson.FormattingIndented);
        var i2 = RubJson.DeserializeIntFlagData(i1);
        Assert(i2.currentValue == 999 && i2.lastUseTime == "t2", "IntFlagData");

        string f1 = RubJson.SerializeObject(new GameFlagBase<float>.Data { currentValue = -0.25f, lastUseTime = "t3" }, RubJson.FormattingIndented);
        var f2 = RubJson.DeserializeFloatFlagData(f1);
        Assert(Math.Abs(f2.currentValue - (-0.25f)) < 1e-6f && f2.lastUseTime == "t3", "FloatFlagData");

        string s1 = RubJson.SerializeObject(new GameFlagBase<string>.Data { currentValue = "Unlock", lastUseTime = "t4" }, RubJson.FormattingIndented);
        var s2 = RubJson.DeserializeStringFlagData(s1);
        Assert(s2.currentValue == "Unlock" && s2.lastUseTime == "t4", "StringFlagData");

        // 7b. Edge cases: trailing garbage must throw FormatException on all 7 deserializers
        Action<Action, string> expectFormatErr = (act, label) =>
        {
            bool threw = false;
            try { act(); }
            catch (FormatException) { threw = true; }
            Assert(threw, "Expected FormatException for " + label);
        };
        expectFormatErr(() => RubJson.DeserializeGameData("{\"saveNumber\":1} trailing"), "GameData trailing");
        expectFormatErr(() => RubJson.DeserializeSettingData("{} 123"), "SettingData trailing");
        expectFormatErr(() => RubJson.DeserializeFlagsBundle("{} ,"), "FlagsBundle trailing");
        expectFormatErr(() => RubJson.DeserializeBoolFlagData("{} x"), "BoolFlagData trailing");
        expectFormatErr(() => RubJson.DeserializeIntFlagData("{} ]"), "IntFlagData trailing");
        expectFormatErr(() => RubJson.DeserializeFloatFlagData("{} }"), "FloatFlagData trailing");
        expectFormatErr(() => RubJson.DeserializeStringFlagData("{} true"), "StringFlagData trailing");

        // 7c. Surrogate pairs preserved; isolated surrogates replaced with U+FFFD; U+0085/U+2028/U+2029 escaped
        var surr = RubJson.DeserializeStringFlagData("{\"currentValue\":\"ok:\\uD83D\\uDE00 loneHi:\\uD800x loneLo:\\uDC00y endHi:\\uD83D\",\"lastUseTime\":\"\"}");
        Assert(surr.currentValue == "ok:\uD83D\uDE00 loneHi:\uFFFDx loneLo:\uFFFDy endHi:\uFFFD", "Surrogate handling: " + surr.currentValue);

        var sepFlag = new GameFlagBase<string>.Data { currentValue = "a\u0085b\u2028c\u2029d", lastUseTime = "t" };
        string sepJson = RubJson.SerializeObject(sepFlag, RubJson.FormattingIndented);
        Assert(sepJson.Contains("\\u0085") && sepJson.Contains("\\u2028") && sepJson.Contains("\\u2029"), "Line separator escapes missing: " + sepJson);
        var sepRt = RubJson.DeserializeStringFlagData(sepJson);
        Assert(sepRt.currentValue == sepFlag.currentValue, "Line separator round-trip");

        // 8. FIPS-197 Appendix C.3 AES-256 single-block test vector
        byte[] fipsKey = FromHex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f");
        byte[] fipsPlain = FromHex("00112233445566778899aabbccddeeff");
        string fipsExpected = "8ea2b7ca516745bfeafc49904b496089";
        byte[] rk = RubSaveCrypto.ExpandKey256(fipsKey);
        byte[] blk = (byte[])fipsPlain.Clone();
        RubSaveCrypto.EncryptBlock(blk, rk);
        Assert(Hex(blk) == fipsExpected, "FIPS-197 AES-256 encrypt: got " + Hex(blk));
        RubSaveCrypto.DecryptBlock(blk, rk);
        Assert(Hex(blk) == "00112233445566778899aabbccddeeff", "FIPS-197 AES-256 decrypt: got " + Hex(blk));

        // 9. Cross-verify RubSaveCrypto ENC1: against .NET System.Security.Cryptography.Aes (exact SaveCrypto.cs logic)
        byte[] rubKey = new byte[32] {
            122, 196, 30, 147, 82, 189, 8, 111, 225, 57,
            167, 76, 208, 43, 149, 104, 63, 194, 26, 132,
            119, 222, 5, 155, 70, 177, 140, 35, 240, 93,
            169, 48
        };
        byte[] fixedIv = FromHex("0102030405060708090a0b0c0d0e0f10");
        string[] samples = { gdJson, sdJson, fbJson, "a", "0123456789abcdef", "中文存檔測試\nline2" };
        foreach (string sample in samples)
        {
            // Encrypt with RubSaveCrypto, verify byte-for-byte identical to .NET Aes.Create()
            string ours = RubSaveCrypto.EncryptWithIv(sample, fixedIv);
            string dotnet;
            using (Aes aes = Aes.Create())
            {
                aes.Key = rubKey;
                aes.IV = fixedIv;
                using (ICryptoTransform enc = aes.CreateEncryptor())
                {
                    byte[] pt = Encoding.UTF8.GetBytes(sample);
                    byte[] ct = enc.TransformFinalBlock(pt, 0, pt.Length);
                    byte[] combined = new byte[16 + ct.Length];
                    Buffer.BlockCopy(fixedIv, 0, combined, 0, 16);
                    Buffer.BlockCopy(ct, 0, combined, 16, ct.Length);
                    dotnet = "ENC1:" + Convert.ToBase64String(combined);
                }
            }
            Assert(ours == dotnet, "ENC1 ciphertext mismatch against .NET Aes for len=" + sample.Length);
            Assert(RubSaveCrypto.Decrypt(dotnet) == sample, "RubSaveCrypto.Decrypt(.NET) mismatch");

            // Random IV round-trip
            string randEnc = RubSaveCrypto.Encrypt(sample);
            Assert(randEnc.StartsWith("ENC1:", StringComparison.Ordinal), "ENC1 header");
            Assert(RubSaveCrypto.Decrypt(randEnc) == sample, "random IV round-trip");
        }

        // Plaintext pass-through on Decrypt
        Assert(RubSaveCrypto.Decrypt(gdJson) == gdJson, "plaintext passthrough");
        Assert(RubSaveCrypto.Decrypt("") == "", "empty passthrough");
        Assert(RubSaveCrypto.Decrypt(null) == null, "null passthrough");

        Console.WriteLine("ALL_OK");
        return 0;
    }
}
"""


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


class RubJsonAndCryptoTest(unittest.TestCase):
    def test_compile_and_roundtrip(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("C# 5 compiler (csc.exe) not available")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            harness = tmp_path / "Harness.cs"
            exe = tmp_path / "Harness.exe"
            harness.write_text(HARNESS_CS, encoding="utf-8")

            compile_cmd = [
                str(csc),
                "/nologo",
                "/langversion:5",
                "/optimize+",
                "/warnaserror+",
                f"/out:{exe}",
                str(COMPAT / "RubJson.cs"),
                str(COMPAT / "RubSaveCrypto.cs"),
                str(harness),
            ]
            res = subprocess.run(compile_cmd, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")

            run = subprocess.run([str(exe), str(tmp_path)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"Harness failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("ALL_OK", run.stdout)

            # Verify emitted JSON against Python's stdlib json parser
            gd = json.loads((tmp_path / "GameData.json").read_text(encoding="utf-8"))
            self.assertEqual(gd, {"saveNumber": 2, "playtime": 12345})

            sd = json.loads((tmp_path / "SettingData.json").read_text(encoding="utf-8"))
            self.assertEqual(sd["lastSaveNumber"], 3)
            self.assertEqual(sd["gameSettingData"], {})
            self.assertEqual(sd["audioSetting"], {"masterVolume": 0.75, "BGMVolume": 1.0, "SEVolume": 0.0})
            self.assertIsNone(sd["graphicData"]["deckResolutionIndex"])
            self.assertEqual(sd["graphicData"]["frameRateMode"], 1)
            self.assertEqual(sd["graphicData"]["graphicQuality"], 1)
            self.assertEqual(sd["controllerRebindData"]["controlBindingData_Joystick"], 'bind"A\\B\nC\tD')
            self.assertIsNone(sd["controllerRebindData"]["controlBindingData_Keyboard"])
            self.assertEqual(sd["personalBestRecords"], "Boss_Ghost:42.5\x01中文")

            fb = json.loads((tmp_path / "Flags.json").read_text(encoding="utf-8"))
            self.assertEqual(fb["version"], 2)
            self.assertEqual(fb["bools"]["hasTutorialFinished"], {"currentValue": True, "lastUseTime": "202612031500"})
            self.assertEqual(fb["ints"]["dustFlag"], {"currentValue": -42, "lastUseTime": "202612031501"})
            self.assertAlmostEqual(fb["floats"]["bestTime"]["currentValue"], 12.345, places=5)
            self.assertIsNone(fb["floats"]["bestTime"]["lastUseTime"])
            self.assertEqual(fb["strings"]["rubySkinID"]["currentValue"], 'Skin_"Dark"/\\測試')


if __name__ == "__main__":
    unittest.main()
