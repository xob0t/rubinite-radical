// Systemic save-path optimization and PS Vita async save lifecycle hooks for Rubinite on Radical (C# 5, zero reflection).
//
// Eliminates the ~80-200+ ms single-frame freeze on Ruby death (and every other save):
//   1. Caches GameFlag.name in flat ReferenceEquals-checked arrays (eliminates 990 Object.get_name icalls per save).
//   2. Reuses a pre-sized DataSaver.FlagsBundle and serializes Flags.json ONCE per SaveGameData instead of twice.
//   3. Caches verified save folder existence and legacy /Flags/ directory absence (invalidated on any directory delete).
//   4. On PS Vita (default ON; PC default OFF), enables compact JSON (RUBINITE_COMPACT_SAVE) and the serialized
//      background save worker in RubSaveCrypto (RUBINITE_ASYNC_SAVE), flushing on reads, deletes, pause, and quit.
//
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Collections.Generic;
using UnityEngine;

namespace RubCompat
{
    public static class RubSaveHooks
    {
        sealed class FlagNameCache<T>
        {
            GameFlagBase<T>[] m_Flags;
            string[] m_Names;

            public string GetName(List<GameFlagBase<T>> list, int index, GameFlagBase<T> flag)
            {
                if (m_Flags == null || m_Flags.Length != list.Count)
                {
                    m_Flags = new GameFlagBase<T>[list.Count];
                    m_Names = new string[list.Count];
                }
                if (ReferenceEquals(m_Flags[index], flag))
                    return m_Names[index];
                string name = flag.name;
                m_Flags[index] = flag;
                m_Names[index] = name;
                return name;
            }
        }

        sealed class SaveLifecycleHook : MonoBehaviour
        {
            void OnApplicationPause(bool paused)
            {
                if (paused) RubSaveCrypto.FlushAll();
            }

            void OnApplicationQuit()
            {
                RubSaveCrypto.FlushAll();
            }
        }

        static bool s_Installed;
        static readonly FlagNameCache<bool> s_BoolNames = new FlagNameCache<bool>();
        static readonly FlagNameCache<int> s_IntNames = new FlagNameCache<int>();
        static readonly FlagNameCache<float> s_FloatNames = new FlagNameCache<float>();
        static readonly FlagNameCache<string> s_StringNames = new FlagNameCache<string>();

        static DataSaver.FlagsBundle s_ReusableBundle;
        static readonly HashSet<string> s_KnownExistingDirs = new HashSet<string>(StringComparer.Ordinal);
        static readonly HashSet<string> s_KnownNoLegacyFlagsDirs = new HashSet<string>(StringComparer.Ordinal);

        static bool ParseBool(string raw, bool fallback)
        {
            if (string.IsNullOrEmpty(raw)) return fallback;
            string s = raw.ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return fallback;
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;

            string target = "pc";
            try { target = Radical.Runtime.Target() ?? "pc"; }
            catch { target = "pc"; }
            bool isVita = string.Equals(target, "vita", StringComparison.OrdinalIgnoreCase);

            bool asyncOn = ParseBool(VitaPerf.ReadEnv("RUBINITE_ASYNC_SAVE", "RADICAL_GAME_ASYNC_SAVE"), isVita);
            bool compactOn = ParseBool(VitaPerf.ReadEnv("RUBINITE_COMPACT_SAVE", "RADICAL_GAME_COMPACT_SAVE"), isVita);

            RubSaveCrypto.SetAsyncWrites(asyncOn);
            RubSaveCrypto.SetCompactJson(compactOn);
            RubSaveCrypto.OnAsyncWriteError = LogAsyncError;
            RubSaveCrypto.OnDirCacheInvalidated = ClearDirCaches;

            Application.quitting += RubSaveCrypto.FlushAll;

            if (asyncOn)
            {
                var host = new GameObject("RubSaveLifecycle");
                UnityEngine.Object.DontDestroyOnLoad(host);
                host.AddComponent<SaveLifecycleHook>();
            }

            Debug.Log("RubCompat.RubSaveHooks: target=" + target +
                      " async=" + (asyncOn ? "1" : "0") +
                      " compact=" + (compactOn ? "1" : "0"));
        }

        static void LogAsyncError(string message)
        {
            Debug.LogError(message);
        }

        static void ClearDirCaches()
        {
            s_KnownExistingDirs.Clear();
            s_KnownNoLegacyFlagsDirs.Clear();
        }

        static DataSaver.FlagsBundle GetReusableBundle()
        {
            if (s_ReusableBundle == null)
            {
                s_ReusableBundle = new DataSaver.FlagsBundle();
                s_ReusableBundle.bools = new Dictionary<string, GameFlagBase<bool>.Data>(256);
                s_ReusableBundle.ints = new Dictionary<string, GameFlagBase<int>.Data>(128);
                s_ReusableBundle.floats = new Dictionary<string, GameFlagBase<float>.Data>(16);
                s_ReusableBundle.strings = new Dictionary<string, GameFlagBase<string>.Data>(128);
            }
            else
            {
                s_ReusableBundle.version = 2;
                s_ReusableBundle.bools.Clear();
                s_ReusableBundle.ints.Clear();
                s_ReusableBundle.floats.Clear();
                s_ReusableBundle.strings.Clear();
            }
            return s_ReusableBundle;
        }

        static string BuildFlagsJson(out int flagCount)
        {
            DataSaver.FlagsBundle bundle = GetReusableBundle();
            FlagSetting fs = FlagSetting.Instance;
            if (fs != null)
            {
                List<GameFlagBase<bool>> bools = fs.allBoolFlag;
                if (bools != null)
                {
                    for (int i = 0; i < bools.Count; i++)
                    {
                        GameFlagBase<bool> f = bools[i];
                        if (f != null)
                            bundle.bools[s_BoolNames.GetName(bools, i, f)] = f.data;
                    }
                }
                List<GameFlagBase<int>> ints = fs.allIntFlag;
                if (ints != null)
                {
                    for (int i = 0; i < ints.Count; i++)
                    {
                        GameFlagBase<int> f = ints[i];
                        if (f != null)
                            bundle.ints[s_IntNames.GetName(ints, i, f)] = f.data;
                    }
                }
                List<GameFlagBase<float>> floats = fs.allFloatFlag;
                if (floats != null)
                {
                    for (int i = 0; i < floats.Count; i++)
                    {
                        GameFlagBase<float> f = floats[i];
                        if (f != null)
                            bundle.floats[s_FloatNames.GetName(floats, i, f)] = f.data;
                    }
                }
                List<GameFlagBase<string>> strings = fs.allStringFlag;
                if (strings != null)
                {
                    for (int i = 0; i < strings.Count; i++)
                    {
                        GameFlagBase<string> f = strings[i];
                        if (f != null)
                            bundle.strings[s_StringNames.GetName(strings, i, f)] = f.data;
                    }
                }
            }
            flagCount = bundle.bools.Count + bundle.ints.Count + bundle.floats.Count + bundle.strings.Count;
            return RubJson.SerializeFlagsBundle(bundle, !RubSaveCrypto.CompactJson);
        }

        static void EnsureSaveFolder(string folderPath)
        {
            if (string.IsNullOrEmpty(folderPath)) return;
            if (s_KnownExistingDirs.Contains(folderPath)) return;
            if (!RubSaveCrypto.AsyncWrites)
            {
                if (!DataSaver.IO_DirExists(folderPath))
                    DataSaver.IO_CreateDir(folderPath);
            }
            // In async mode, AtomicWriteToDisk creates parent directories on the worker thread.
            s_KnownExistingDirs.Add(folderPath);
        }

        static void CleanLegacyFlagsDir(string folderPath)
        {
            if (string.IsNullOrEmpty(folderPath)) return;
            if (s_KnownNoLegacyFlagsDirs.Contains(folderPath)) return;
            string legacyDir = folderPath + "/Flags/";
            if (DataSaver.IO_DirExists(legacyDir))
                DataSaver.IO_DeleteDir(legacyDir, true);
            s_KnownNoLegacyFlagsDirs.Add(folderPath);
        }

        static void WriteEncryptedWithCache(
            Dictionary<string, DataSaver.FlagsBundle> bundleCache,
            string path,
            string plainText)
        {
            if (RubSaveCrypto.TrySkipEncryptedWrite(path, plainText)) return;
            if (bundleCache != null) bundleCache.Remove(path);
            RubSaveCrypto.WriteEncryptedNoSkip(path, plainText);
        }

        static void WriteFlagsToFolder(
            string folderPath,
            string flagsJson,
            int flagCount,
            Dictionary<string, DataSaver.FlagsBundle> bundleCache)
        {
            EnsureSaveFolder(folderPath);
            WriteEncryptedWithCache(bundleCache, folderPath + "/Flags.json", flagsJson);
            CleanLegacyFlagsDir(folderPath);
            Debug.Log("Save " + flagCount + " Flags (bundle)");
        }

        // Replaces DataSaver.SaveFlag(string folderPath) via Platform.cs.
        public static void SaveFlag(string folderPath, Dictionary<string, DataSaver.FlagsBundle> bundleCache)
        {
            int flagCount;
            string flagsJson = BuildFlagsJson(out flagCount);
            WriteFlagsToFolder(folderPath, flagsJson, flagCount, bundleCache);
        }

        // Replaces the try-body of DataSaver.SaveGameData(string caller) via Platform.cs.
        // Serializes GameData and FlagsBundle ONCE each, then writes primary and backup pairs
        // (reusing ciphertext for backups and offloading crypto + flash I/O on PS Vita).
        public static void SaveGameDataFiles(GameData gameData, Dictionary<string, DataSaver.FlagsBundle> bundleCache)
        {
            string gameDataJson = RubJson.SerializeGameData(gameData, !RubSaveCrypto.CompactJson);
            int flagCount;
            string flagsJson = BuildFlagsJson(out flagCount);

            WriteEncryptedWithCache(bundleCache, DataSaver.path_GameData, gameDataJson);
            WriteFlagsToFolder(DataSaver.path_saveFolder, flagsJson, flagCount, bundleCache);

            string backupFolder = DataSaver.path_backupSaveFolder;
            EnsureSaveFolder(backupFolder);
            WriteEncryptedWithCache(bundleCache, DataSaver.path_backupGameData, gameDataJson);
            WriteFlagsToFolder(backupFolder, flagsJson, flagCount, bundleCache);
        }
    }
}
