// Pure-C# preset parsing, decorative allowlist, exclusion, and revert-symmetry rules for VitaLowCuts.
// Kept free of UnityEngine dependencies so unit tests execute the exact production rules directly.

using System;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        public const string OneCamera = "light-off,ui,aim,masks";
        public const string OneCameraFlat = "light-flat,ui,aim,masks";
        public const string FlatLightDefaultScene = "NestlingLevel";
        public const string LowDefault = "glow,ambient,light-nestling,aim-ui";

        static readonly char[] s_Comma = { ',' };

        public struct PresetConfig
        {
            public bool Grass;
            public bool Glow;
            public bool Ambient;
            public bool Particles;
            public bool Ui;
            public bool Aim;
            public bool AimUi;
            public bool MaskCams;
            public string Light; // game | flat | flat-nestling | off
            public string PartsText;
        }

        public static string ResolveDefaultPreset(bool isVita, string envValue)
        {
            if (!string.IsNullOrEmpty(envValue)) return envValue.Trim();
            return isVita ? "on" : "off";
        }

        public static bool ResolveDefaultCosmeticOff(bool isVita, string envValue)
        {
            // ParkCosmeticScripts (EyeMoveController, MoveOnWaterFX) is opt-in on all targets
            // because real Vita benchmarks showed no measurable win over noise.
            if (string.IsNullOrEmpty(envValue)) return false;
            string s = envValue.Trim().ToLowerInvariant();
            if (s == "1" || s == "on" || s == "true" || s == "yes") return true;
            if (s == "0" || s == "off" || s == "false" || s == "no") return false;
            return false;
        }

        public static string ResolveEffectiveLightMode(string configuredLight, string sceneName, bool suspended)
        {
            if (suspended || string.IsNullOrEmpty(configuredLight) || configuredLight == "game")
                return "game";
            if (configuredLight == "flat-nestling")
                return string.Equals(sceneName, FlatLightDefaultScene, StringComparison.OrdinalIgnoreCase) ? "flat" : "game";
            return configuredLight;
        }

        public static bool NeedsHook(PresetConfig cfg, string abMode, string warpScene)
        {
            return cfg.PartsText != "off" || !string.IsNullOrEmpty(abMode) || !string.IsNullOrEmpty(warpScene);
        }

        public static bool NeedsCameraMaintenance(PresetConfig cfg, string effectiveLight)
        {
            return (!string.IsNullOrEmpty(effectiveLight) && effectiveLight != "game") ||
                   cfg.Ui || cfg.Aim || cfg.AimUi || cfg.MaskCams;
        }

        public static bool NeedsPeriodicCameraRecheck(
            PresetConfig cfg,
            string effectiveLight,
            bool hasFlatMask,
            bool hasOffLightCam,
            bool hasAimGate = false)
        {
            if (!NeedsCameraMaintenance(cfg, effectiveLight)) return false;
            if (cfg.Ui || cfg.Aim || cfg.MaskCams) return true;
            bool needLight = (!string.IsNullOrEmpty(effectiveLight) && effectiveLight != "game") &&
                             !(effectiveLight == "flat" && hasFlatMask && hasOffLightCam);
            bool needAimUi = cfg.AimUi && !hasAimGate;
            return needLight || needAimUi;
        }

        public static bool ShouldKeepRunnerEnabled(
            bool scanPending,
            bool scanActive,
            bool suspended,
            bool hasAbOrWarp,
            bool needPeriodicCamera,
            bool hasCameraKeepWork,
            bool postLateHooked)
        {
            if (hasAbOrWarp) return true;
            if (hasCameraKeepWork && !postLateHooked) return true;
            if (suspended) return false;
            return scanPending || scanActive || needPeriodicCamera;
        }

        public static bool CanSkipParticleEarly(string psName, bool wantAmbient, bool wantParticles)
        {
            return !wantParticles && (!wantAmbient || !IsAmbientParticleName(psName));
        }

        public static bool HasGlowName(string name)
        {
            return !string.IsNullOrEmpty(name) &&
                   (ContainsCI(name, "light") || ContainsCI(name, "glow") ||
                    ContainsCI(name, "fade_circle") || ContainsCI(name, "FadeCircle"));
        }

        public static bool TryParsePreset(string value, out PresetConfig cfg)
        {
            cfg = new PresetConfig { Light = "game", PartsText = "off" };
            string raw = string.IsNullOrEmpty(value) ? "off" : value.Trim().ToLowerInvariant();
            if (raw == "1" || raw == "true") raw = "on";
            else if (raw == "0" || raw == "false") raw = "off";
            string text = raw == "on" ? LowDefault : raw.Replace('_', '-');
            text = text.Replace("one-camera-flat", OneCameraFlat).Replace("one-camera", OneCamera);
            if (text != "off" && text != "game")
            {
                string[] parts = text.Split(s_Comma);
                for (int i = 0; i < parts.Length; i++)
                {
                    string part = parts[i].Trim();
                    if (part.Length == 0) continue;
                    switch (part)
                    {
                        case "grass": cfg.Grass = true; break;
                        case "glow": cfg.Glow = true; break;
                        case "ambient": cfg.Ambient = true; break;
                        case "particles": cfg.Particles = true; break;
                        case "light-flat":
                        case "lighting-flat":
                        case "lighting": cfg.Light = "flat"; break;
                        case "light-nestling":
                        case "lighting-nestling":
                        case "nestling-light-flat": cfg.Light = "flat-nestling"; break;
                        case "light-off": cfg.Light = "off"; break;
                        case "ui":
                        case "ui-fold": cfg.Ui = true; break;
                        case "aim": cfg.Aim = true; break;
                        case "aim-ui": cfg.AimUi = true; break;
                        case "masks":
                        case "shadows": cfg.MaskCams = true; break;
                        default: return false;
                    }
                }
            }
            bool any = cfg.Grass || cfg.Glow || cfg.Ambient || cfg.Particles || cfg.Ui || cfg.Aim || cfg.AimUi || cfg.MaskCams || cfg.Light != "game";
            cfg.PartsText = (!any || text == "game" || text == "off") ? "off" : raw;
            return true;
        }

        static bool ContainsCI(string text, string part)
        {
            return text != null && text.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        public static bool IsExcludedHierarchyName(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            return name.EndsWith("(Clone)", StringComparison.Ordinal) ||
                   name.StartsWith("Objectpool", StringComparison.OrdinalIgnoreCase);
        }

        public static bool IsAmbientParticleName(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            return name.StartsWith("Scene_Particle", StringComparison.Ordinal) ||
                   ContainsCI(name, "DustInAir") ||
                   ContainsCI(name, "Cloud_Particle") ||
                   name.StartsWith("LightParticle", StringComparison.Ordinal) ||
                   name.StartsWith("LigjtParticle", StringComparison.Ordinal) ||
                   ContainsCI(name, "Ambient");
        }

        // Explicit conservative allowlist of purely decorative particle systems.
        // Combat/boss/hazard/pooled/event-driven systems are never allowlisted (and also excluded upstream).
        public static bool IsAllowedDecorativeParticleName(string name, string rootName)
        {
            if (IsAmbientParticleName(name)) return true;
            if (!string.IsNullOrEmpty(name))
            {
                if (name.StartsWith("FloatParticle", StringComparison.OrdinalIgnoreCase) ||
                    ContainsCI(name, "Snow") ||
                    name.StartsWith("Rain", StringComparison.OrdinalIgnoreCase) ||
                    ContainsCI(name, "_Rain") ||
                    ContainsCI(name, "Leaf") ||
                    ContainsCI(name, "Leaves") ||
                    ContainsCI(name, "Petal") ||
                    ContainsCI(name, "AmbientDust") ||
                    ContainsCI(name, "AshParticle") ||
                    ContainsCI(name, "FallingAsh") ||
                    ContainsCI(name, "Ember") ||
                    ContainsCI(name, "Firefly") ||
                    ContainsCI(name, "Candle") ||
                    ContainsCI(name, "Torch") ||
                    ContainsCI(name, "Waterfall") ||
                    ContainsCI(name, "Bubble"))
                    return true;
            }
            if (!string.IsNullOrEmpty(rootName))
            {
                if (rootName.EndsWith("_Art", StringComparison.OrdinalIgnoreCase) ||
                    rootName.EndsWith("_Effect", StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        public static bool ShouldCutParticle(
            string psName,
            string rootName,
            bool hasExcludedComponent,
            bool hasExcludedAncestorName,
            bool hasFireAncestor,
            bool isUiOrCanvas,
            bool hasNonNoneStopAction,
            bool wantAmbient,
            bool wantParticles,
            out bool isAmbient)
        {
            isAmbient = false;
            if (isUiOrCanvas || hasNonNoneStopAction || hasExcludedComponent || hasExcludedAncestorName)
                return false;

            if (IsAmbientParticleName(psName) && !hasFireAncestor)
            {
                if (!wantAmbient) return false;
                isAmbient = true;
                return true;
            }

            if (!wantParticles) return false;
            return IsAllowedDecorativeParticleName(psName, rootName);
        }

        public static bool ShouldHideGlow(
            string name,
            string sortingLayer,
            string shader,
            string spriteName,
            bool isSpriteRenderer,
            bool isParticleRenderer,
            bool hasBlendModeEffect,
            int layer,
            bool hasExcludedHierarchy)
        {
            if (hasExcludedHierarchy || layer == 5) return false;
            if (string.IsNullOrEmpty(name) || ContainsCI(name, "mask")) return false;

            if (!isParticleRenderer && !string.IsNullOrEmpty(shader) && shader.StartsWith("BlendModes/", StringComparison.Ordinal))
            {
                if (sortingLayer == "Near" || sortingLayer == "Background" || sortingLayer == "Far")
                    return true;
            }
            if (!isSpriteRenderer) return false;

            bool named = HasGlowName(name);
            if (!named) return false;

            if (!string.IsNullOrEmpty(shader) && shader.StartsWith("BlendModes/", StringComparison.Ordinal)) return true;
            if (hasBlendModeEffect) return true;
            return !string.IsNullOrEmpty(spriteName) &&
                   (ContainsCI(spriteName, "light_fade") || ContainsCI(spriteName, "fade_circle") || ContainsCI(spriteName, "light_mask"));
        }

        public static bool ShouldRestoreOnRevert(bool trackedDisabledByUs, bool currentlyEnabled, bool activeInHierarchy)
        {
            return trackedDisabledByUs && !currentlyEnabled && activeInHierarchy;
        }
    }
}
