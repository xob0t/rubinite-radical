// Clean-room MIT PS Vita trophy bridge for Rubinite (RUBI00001_00, Steam app 1845250).
//
// Maps every active Rubinite Steam achievement key (1:1 with trophies.lock, IDs 1..38; ID 0 is Platinum)
// to Radical's native SceNpTrophy icall (Radical.Trophy.Unlock) and gates save-load catch-up sync behind
// Radical.Trophy.Available() so PC runs without RADICAL_TROPHIES_TEST=1 stay zero-overhead.

using System.Runtime.CompilerServices;

namespace Radical
{
    public static class Trophy
    {
        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern bool Unlock(int trophyId);

        [MethodImpl(MethodImplOptions.InternalCall)]
        public static extern bool Available();
    }
}

namespace RubCompat
{
    public static class RubTrophies
    {
        // 1:1 with trophies.lock (ID 0 is Rubinite Platinum, awarded automatically by SceNpTrophy).
        // Note: Achievement_30 is an unshipped empty placeholder in resources.assets (absent on Steam).
        public static int MapSteamId(string steamId)
        {
            if (steamId == null) return -1;
            switch (steamId)
            {
                case "Achievement_01": return 1;
                case "Achievement_02": return 2;
                case "Achievement_03": return 3;
                case "Achievement_04": return 4;
                case "Achievement_05": return 5;
                case "Achievement_06": return 6;
                case "Achievement_07": return 7;
                case "Achievement_08": return 8;
                case "Achievement_09": return 9;
                case "Achievement_10": return 10;
                case "Achievement_11": return 11;
                case "Achievement_12": return 12;
                case "Achievement_13": return 13;
                case "Achievement_14": return 14;
                case "Achievement_15": return 15;
                case "Achievement_16": return 16;
                case "Achievement_17": return 17;
                case "Achievement_18": return 18;
                case "Achievement_19": return 19;
                case "Achievement_20": return 20;
                case "Achievement_21": return 21;
                case "Achievement_22": return 22;
                case "Achievement_23": return 23;
                case "Achievement_24": return 24;
                case "Achievement_25": return 25;
                case "Achievement_26": return 26;
                case "Achievement_27": return 27;
                case "Achievement_28": return 28;
                case "Achievement_29": return 29;
                case "Achievement_31": return 30;
                case "Achievement_32": return 31;
                case "Achievement_33": return 32;
                case "Achievement_34": return 33;
                case "Achievement_35": return 34;
                case "Achievement_36": return 35;
                case "Achievement_37": return 36;
                case "Achievement_38": return 37;
                case "Achievement_39": return 38;
                default: return -1;
            }
        }

        public static bool Available()
        {
            try
            {
                return Radical.Trophy.Available();
            }
            catch
            {
                return false;
            }
        }

        public static bool Unlock(string steamId)
        {
            int trophyId = MapSteamId(steamId);
            if (trophyId <= 0) return false;
            try
            {
                return Radical.Trophy.Unlock(trophyId);
            }
            catch
            {
                return false;
            }
        }

        public static bool IsChallengeEligible(bool challengeActive, bool canUnlockInChallengeSave)
        {
            return !challengeActive || canUnlockInChallengeSave;
        }

        // Catch-up sync on save load (AchievementManager.RegisterAllAchievements):
        // unlocks any trophy already earned in the loaded save without mutating save flags.
        // Mirrors AchievementManager.UnlockAchievement's ChallengeSave eligibility guard so
        // Challenge saves never unlock prohibited trophies via automatic skill/talisman grants.
        // Radical's native SceNpTrophy worker deduplicates against sceNpTrophyGetTrophyUnlockState,
        // so already-unlocked Vita trophies do not re-toast.
        public static void SyncAchievement(AchievementData data)
        {
            if (data == null || !Available()) return;
            try
            {
                if (!IsChallengeEligible(ChallengeSave.IsActive, data.canUnlockInChallengeSave)) return;
                bool earned = (data.isUnlockedFlag != null && data.isUnlockedFlag.GetValue())
                    || data.AllConditionsMet();
                if (earned)
                    Unlock(data.steamID);
            }
            catch
            {
                // Never break save loading if trophy inspection throws.
            }
        }
    }
}
