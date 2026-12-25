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
        public const string LowDefault = "glow,ambient,light-nestling,aim-ui,particles,bursts,distort,slice-water,mask-wave,overlay-cull,mesh-particles,sprite-masks,trails";

        static readonly char[] s_Comma = { ',' };

        public enum ParticleCutKind
        {
            None = 0,
            StopAmbient = 1,
            StopUndrawable = 2,
            CutDecorative = 3,
            CutBurst = 4,
            CapSingle = 5,
            CapShortBurnt = 6,
            CapHighRateTelegraph = 7,
            HideUndrawableRenderer = 8,
        }

        // Ultra-high-rate telegraphs (e.g. OutWaterFX / FlyingFish_OutWaterFX at rT=1400, cap=1000)
        // stay dense and unmistakable while cutting ~70-75% of particle CPU & vertex buffer writes.
        public const float HighRateTelegraphThreshold = 500f;
        public const float HighRateTelegraphScale = 0.30f;
        public const int HighRateTelegraphMaxParticles = 200;

        // Dynamic EllipseParticleCountControl emission scaling on Vita Low: keeps small talisman rings
        // (<= 20/s) untouched while scaling large boss fire rings (FireRipple / FlameCircle) cleanly.
        public const float EllipseEmissionScale = 0.35f;
        public const float EllipseEmissionFloor = 20f;

        public static float ScaleEllipseEmissionValue(float rawEmission, bool active)
        {
            if (!active || rawEmission <= EllipseEmissionFloor) return rawEmission;
            float scaled = rawEmission * EllipseEmissionScale;
            return scaled < EllipseEmissionFloor ? EllipseEmissionFloor : scaled;
        }

        // Effective world-space sprite area for static-distort eligibility. Inactive animated overlays
        // (e.g. BlackMistCircle starting at localScale (0, 0, 0) before its Animator scales it up)
        // fall back to unscaled sprite bounds when inactive so genuinely huge sprites (>= 10% view at 1x)
        // are still caught while active zero-scale sprites and small inactive sprites remain untouched.
        public static float ComputeDistortSpriteArea(
            float boundsW, float boundsH,
            float spriteW, float spriteH,
            float lossyScaleX, float lossyScaleY,
            bool activeInHierarchy)
        {
            float area = boundsW * boundsH;
            if (area > 0f) return area;
            if (spriteW <= 0f || spriteH <= 0f) return 0f;
            float sx = Math.Abs(lossyScaleX);
            float sy = Math.Abs(lossyScaleY);
            if (!activeInHierarchy && (sx < 1e-4f || sy < 1e-4f))
            {
                if (sx < 1e-4f) sx = 1f;
                if (sy < 1e-4f) sy = 1f;
            }
            return Math.Abs(spriteW * sx * spriteH * sy);
        }

        public struct PresetConfig
        {
            public bool Grass;
            public bool Glow;
            public bool Ambient;
            public bool Particles;
            public bool Bursts;
            public bool Ui;
            public bool Aim;
            public bool AimUi;
            public bool MaskCams;
            public bool Distort;
            public bool SliceWater;
            public bool MaskWave;
            public bool OverlayCull;
            public bool MeshParticles;
            public bool SpriteMasks;
            public bool Trails;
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

        public static bool NeedsHook(PresetConfig cfg, string abMode, string warpScene, bool dumpParticles = false)
        {
            return cfg.PartsText != "off" || !string.IsNullOrEmpty(abMode) || !string.IsNullOrEmpty(warpScene) || dumpParticles;
        }

        public static bool NeedsCameraMaintenance(PresetConfig cfg, string effectiveLight)
        {
            return (!string.IsNullOrEmpty(effectiveLight) && effectiveLight != "game") ||
                   cfg.Ui || cfg.Aim || cfg.AimUi || cfg.MaskCams || cfg.MaskWave;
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
            bool postLateHooked,
            bool dumpParticles = false)
        {
            if (hasAbOrWarp || dumpParticles) return true;
            if (hasCameraKeepWork && !postLateHooked) return true;
            if (suspended) return false;
            return scanPending || scanActive || needPeriodicCamera;
        }

        public static bool CanSkipParticleEarly(string psName, bool wantAmbient, bool wantParticles, bool wantBursts = false)
        {
            return !wantAmbient && !wantParticles && !wantBursts;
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
                        case "bursts":
                        case "particle-bursts": cfg.Bursts = true; break;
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
                        case "distort":
                        case "static-distort": cfg.Distort = true; break;
                        case "slice-water": cfg.SliceWater = true; break;
                        case "mask-wave": cfg.MaskWave = true; break;
                        case "overlay-cull": cfg.OverlayCull = true; break;
                        case "mesh-particles":
                        case "mesh-ps": cfg.MeshParticles = true; break;
                        case "sprite-masks":
                        case "spritemasks": cfg.SpriteMasks = true; break;
                        case "trails":
                        case "trail-trim": cfg.Trails = true; break;
                        default: return false;
                    }
                }
            }
            bool any = cfg.Grass || cfg.Glow || cfg.Ambient || cfg.Particles || cfg.Bursts ||
                       cfg.Ui || cfg.Aim || cfg.AimUi || cfg.MaskCams || cfg.Distort || cfg.SliceWater || cfg.MaskWave ||
                       cfg.OverlayCull || cfg.MeshParticles || cfg.SpriteMasks || cfg.Trails || cfg.Light != "game";
            cfg.PartsText = (!any || text == "game" || text == "off") ? "off" : raw;
            return true;
        }

        // "mask-wave" (VitaLowMaskWave.cs): a 2DxFX_Extra_Shaders/Distortion material is drawn without its wave when a
        // renderer no main camera draws uses it (a light-mask sprite), its fade is on, and no renderer the main camera
        // draws uses it.
        public const string MaskWaveShaderName = "2DxFX_Extra_Shaders/Distortion";

        public static bool ShouldCutMaskWave(string shader, bool mainCameraKnown, bool mainDraws, float fade,
                                             bool usedByMainRenderer)
        {
            if (shader != MaskWaveShaderName) return false;
            if (!mainCameraKnown || mainDraws || usedByMainRenderer) return false;
            return fade > 0f;
        }

        // When _Effect_Fade is 0, _SpriteFade is 1, and _Color is white, 2DxFX_Extra_Shaders/Distortion outputs
        // RGB identical to Sprites/Default (360 B GXP vs 1208 B GXP) and enables Layer 12 light_mask batching.
        public static bool ShouldSwapMaskWaveToSpritesDefault(
            bool hasSpritesDefaultShader, float spriteFade, float colR, float colG, float colB, float colA)
        {
            return hasSpritesDefaultShader &&
                   Math.Abs(spriteFade - 1f) <= 1e-4f &&
                   Math.Abs(colR - 1f) <= 1e-4f &&
                   Math.Abs(colG - 1f) <= 1e-4f &&
                   Math.Abs(colB - 1f) <= 1e-4f &&
                   Math.Abs(colA - 1f) <= 1e-4f;
        }

        // TransitionObj/MaskCamera (Layer 27 CamMask_MemoryTransition 240x136) renders every 2nd active frame,
        // always drawing on its first active frame and resetting cleanly whenever TransitionObj deactivates.
        public static bool ShouldDrawTransitionMaskCamera(int frame, ref int activeSinceFrame, bool activeInHierarchy)
        {
            if (!activeInHierarchy)
            {
                activeSinceFrame = -1;
                return true;
            }
            if (activeSinceFrame < 0 || frame < activeSinceFrame)
            {
                activeSinceFrame = frame;
                return true;
            }
            return ((frame - activeSinceFrame) & 1) == 0;
        }

        // Returns true when an ancestor transform name containing "Fire" represents a real gameplay fire hazard
        // or candle rather than an ambient particle container such as "AirDirstortion+FireParticle".
        public static bool IsGameplayFireAncestorName(string name)
        {
            if (string.IsNullOrEmpty(name) || !ContainsCI(name, "Fire")) return false;
            if (ContainsCI(name, "AirDirstortion") || ContainsCI(name, "AirDistortion") ||
                ContainsCI(name, "FireParticle"))
                return false;
            return true;
        }

        public static bool IsAmbientFireContainerPath(string parentName, string ancestorPath)
        {
            if (ContainsCI(ancestorPath, "BloodFire")) return false;
            return ContainsCI(parentName, "AirDirstortion+FireParticle") ||
                   ContainsCI(parentName, "AirDistortion+FireParticle") ||
                   ContainsCI(ancestorPath, "AirDirstortion+FireParticle") ||
                   ContainsCI(ancestorPath, "AirDistortion+FireParticle");
        }

        // TransitionObj/MaskCamera/DecParticle (startSize=25 on 240x136 Layer 27 mask RT): capping maxParticles
        // 3 -> 1 preserves the full-screen stylized wipe while cutting 3x overdraw on MemoryTransitionMat.
        public static bool IsTransitionDecParticlePath(string psName, string parentName, string ancestorPath)
        {
            return string.Equals(psName, "DecParticle", StringComparison.Ordinal) &&
                   string.Equals(parentName, "MaskCamera", StringComparison.Ordinal) &&
                   ContainsCI(ancestorPath, "TransitionObj");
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

        // Shaders that rely on GrabPass and have no Vita Cg pass (radical#412 skips rendering them on Vita).
        // Stopping simulation on these systems when safe avoids wasted particles:update CPU for 0 rendered pixels.
        public static bool IsUndrawableVitaParticleShader(string shaderName)
        {
            if (string.IsNullOrEmpty(shaderName)) return false;
            return string.Equals(shaderName, "Game/Distortion", StringComparison.Ordinal) ||
                   string.Equals(shaderName, "Game/Distortion_NamedGrab", StringComparison.Ordinal);
        }

        public const float PureDistortionBlendThreshold = 0.999f;

        // Materials that produce 0 visible pixels on Vita (no GrabPass):
        // - GrabPass-only shaders with no Vita Cg pass (Game/Distortion, Game/Distortion_NamedGrab,
        //   and Particles/Standard Surface with EFFECT_BUMP).
        // - Particles/Standard Unlit with EFFECT_BUMP and _DistortionBlend >= 0.999 (100% refraction,
        //   0% base albedo: particles-unlit.frag.cg discards all fragments, so stopping simulation
        //   avoids wasted CPU updates and texture uploads).
        public static bool IsUndrawableVitaParticleMaterial(string shaderName, bool hasEffectBump, float distortionBlend)
        {
            if (IsUndrawableVitaParticleShader(shaderName)) return true;
            if (string.IsNullOrEmpty(shaderName) || !hasEffectBump) return false;
            if (string.Equals(shaderName, "Particles/Standard Surface", StringComparison.Ordinal))
                return true;
            if (string.Equals(shaderName, "Particles/Standard Unlit", StringComparison.Ordinal))
                return distortionBlend >= PureDistortionBlendThreshold;
            return false;
        }

        static bool ContainsOutWaterTelegraph(string text)
        {
            if (string.IsNullOrEmpty(text)) return false;
            int idx = 0;
            while ((idx = text.IndexOf("OutWaterFX", idx, StringComparison.OrdinalIgnoreCase)) >= 0)
            {
                bool precededByInto = idx >= 4 &&
                    string.Compare(text, idx - 4, "Into", 0, 4, StringComparison.OrdinalIgnoreCase) == 0;
                if (!precededByInto) return true;
                idx += 10;
            }
            return false;
        }

        // Attack telegraphs and warning cues must stay readable and untouched.
        public static bool IsTelegraphParticlePath(string psName, string parentName, string ancestorPath)
        {
            if (ContainsOutWaterTelegraph(psName) || ContainsOutWaterTelegraph(parentName) || ContainsOutWaterTelegraph(ancestorPath))
                return true;
            if (ContainsCI(psName, "Telegraph") || ContainsCI(ancestorPath, "Telegraph"))
                return true;
            if (ContainsCI(psName, "Warning") || ContainsCI(ancestorPath, "Warning"))
                return true;
            return false;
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

        // Generic purely cosmetic environment / ambient emitters (by emitter or container name, never by scene).
        public static bool IsAmbientParticlePath(string psName, string parentName, string rootName, string ancestorPath)
        {
            if (IsAmbientParticleName(psName)) return true;

            if (!string.IsNullOrEmpty(psName))
            {
                if (ContainsCI(psName, "Cloud Particle") ||
                    ContainsCI(psName, "EnvironmentFX") ||
                    ContainsCI(psName, "SeaWaveFX") ||
                    ContainsCI(psName, "Dark_AroundBottom") ||
                    string.Equals(psName, "WaveRain", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(psName, "Sub_Ripple", StringComparison.OrdinalIgnoreCase))
                    return true;
            }

            if (!string.IsNullOrEmpty(ancestorPath))
            {
                if (ContainsCI(ancestorPath, "Ambience_FX") ||
                    ContainsCI(ancestorPath, "DistortionFX_AroundPilliar") ||
                    ContainsCI(ancestorPath, "DistortionFX_AroundPillar") ||
                    ContainsCI(ancestorPath, "SideRain") ||
                    ContainsCI(ancestorPath, "DustInAir") ||
                    ContainsCI(ancestorPath, "CloudCollection"))
                    return true;

                if (string.Equals(psName, "Ripple", StringComparison.OrdinalIgnoreCase) &&
                    ContainsCI(ancestorPath, "Decorations"))
                    return true;

                if (ContainsCI(ancestorPath, "RunningWater") &&
                    !string.IsNullOrEmpty(rootName) &&
                    rootName.EndsWith("_Art", StringComparison.OrdinalIgnoreCase))
                    return true;
            }

            // 50x50 world-unit ambient dust box attached to PlayerTransform in tutorial/corridor scenes.
            if (string.Equals(psName, "Particle System", StringComparison.OrdinalIgnoreCase) &&
                string.Equals(parentName, "PlayerTransform", StringComparison.OrdinalIgnoreCase))
                return true;

            return false;
        }

        // Explicit conservative allowlist of purely decorative particle systems.
        // Combat/boss/hazard/pooled/event-driven systems are never allowlisted here (pooled bursts use CutBurst).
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

        // Purely cosmetic continuous water wake spray emitters (never telegraphs; OutWaterFX is rejected before this).
        public static bool IsCosmeticWakeParticlePath(string psName, string parentName, string ancestorPath)
        {
            if (IsTelegraphParticlePath(psName, parentName, ancestorPath))
                return false;
            return ContainsCI(ancestorPath, "MoveOnWaterFX") ||
                   string.Equals(psName, "MoveSplash_Side", StringComparison.OrdinalIgnoreCase);
        }

        // AimingEffectCore mask-layer particles render only into MaskCamera, which is disabled when aim/aim-ui is active.
        public static bool IsAimMaskParticlePath(string psName, string ancestorPath)
        {
            return ContainsCI(ancestorPath, "AimingAction") && ContainsCI(ancestorPath, "MaskAnimator");
        }

        // Pooled fire spark emitters (2-particle noise=1 Fire_BakedNoise sparks on top of already-animated
        // ground flames in FireOnGround / FireWallOnGroundNoEndTime / BloodFireOnGround / RandomDownArrow).
        public static bool IsPooledFireSparkPath(string psName, string ancestorPath)
        {
            if (!string.Equals(psName, "LightParticle_", StringComparison.Ordinal)) return false;
            return ContainsCI(ancestorPath, "FireOnGround") ||
                   ContainsCI(ancestorPath, "FireWallOnGround") ||
                   ContainsCI(ancestorPath, "BloodFireOnGround");
        }

        // Pooled ground scorch marks (BurntOnGroundFX: 1-particle scorch with maxParticles=1000 and 5..10s
        // lifetime that lingers 7.6s after the 2.4s flame ends -> up to 52 simultaneous 1-particle draws).
        // Capping maxParticles=1 and startLifetime<=3.0s preserves the full scorch under the live flame and
        // its smooth ColorOverLifetime fade-out while eliminating zombie scorch particle systems.
        public const float BurntOnGroundMaxLifetime = 3.0f;

        public static bool IsPooledBurntGroundPath(string psName, string ancestorPath)
        {
            if (!string.Equals(psName, "BurntOnGroundFX", StringComparison.Ordinal)) return false;
            return ContainsCI(ancestorPath, "FireOnGround") ||
                   ContainsCI(ancestorPath, "FireWallOnGround") ||
                   ContainsCI(ancestorPath, "BloodFireOnGround");
        }

        // Explicit allowlist of pooled combat/blood/hit/splash bursts and cosmetic ripples/bubbles.
        // Never stops playback or alters duration/stopAction; only lowers density/burst counts (>= 1) and disables NoiseModule.
        public static bool IsAllowedBurstOrWakeParticlePath(string psName, string parentName, string ancestorPath)
        {
            if (IsTelegraphParticlePath(psName, parentName, ancestorPath))
                return false;

            // Secondary filler sub-emitters on RandomDownArrow & DownArrow ground impacts (keep primary
            // arrow sprite, warning circle, core flame, and root impact flash untouched).
            if ((string.Equals(parentName, "Carmot_ArrowOnGround", StringComparison.Ordinal) ||
                 string.Equals(parentName, "GhostPrince_pp_ArrowOnGround", StringComparison.Ordinal)) &&
                (string.Equals(psName, "Smoke", StringComparison.Ordinal) ||
                 string.Equals(psName, "splash", StringComparison.Ordinal) ||
                 string.Equals(psName, "RoundSmoke", StringComparison.Ordinal) ||
                 string.Equals(psName, "Rocks", StringComparison.Ordinal) ||
                 string.Equals(psName, "Rocks_onground", StringComparison.Ordinal)))
                return true;

            // Dive/entry splashes and footstep ripples (OutWaterFX telegraphs rejected above).
            if (ContainsCI(ancestorPath, "IntoWaterSplash") ||
                ContainsCI(ancestorPath, "IntoWaterFX") ||
                ContainsCI(ancestorPath, "Movement_Ripple_Particle"))
                return true;

            // Poison puddle bubbles and decorative smoke sub-emitters (never the PoisonSmoke root collider driver).
            if (ContainsCI(ancestorPath, "PoisonWater") ||
                ContainsCI(psName, "LittleParticleRound"))
                return true;

            // Pooled blood, slash, hurt, dodge, and impact burst prefabs shared across arenas.
            if (ContainsCI(ancestorPath, "FX_Blood") ||
                ContainsCI(ancestorPath, "FX_CutLeg_Blood") ||
                ContainsCI(ancestorPath, "FX_CutBeastHeadBlood") ||
                ContainsCI(ancestorPath, "FX_RubySlash") ||
                ContainsCI(ancestorPath, "BloodBladeStartFX") ||
                ContainsCI(ancestorPath, "Ruby_BloodBladeFade") ||
                ContainsCI(ancestorPath, "LittleGirl_Hurt") ||
                ContainsCI(ancestorPath, "LittleGirl_Movement_Smoke") ||
                ContainsCI(ancestorPath, "LittleGirl_Movement_Ripple") ||
                ContainsCI(ancestorPath, "LittleGirl_GrabCounter") ||
                ContainsCI(ancestorPath, "PerfectDodge_FX") ||
                ContainsCI(ancestorPath, "RetrieveFocus_Particle") ||
                ContainsCI(ancestorPath, "NeedleHitFX") ||
                ContainsCI(ancestorPath, "ParalysisHitFX") ||
                ContainsCI(ancestorPath, "HitWall") ||
                ContainsCI(ancestorPath, "SmashOnWall") ||
                ContainsCI(ancestorPath, "StuckOnWall") ||
                ContainsCI(ancestorPath, "FeatherFX") ||
                ContainsCI(ancestorPath, "InhalationFX") ||
                ContainsCI(ancestorPath, "PlagueBird_JumpDownAttack_Particle") ||
                ContainsCI(ancestorPath, "Eyestree_RootPoke") ||
                ContainsCI(ancestorPath, "FlowerAttack") ||
                ContainsCI(ancestorPath, "FlowerFX") ||
                ContainsCI(ancestorPath, "GrabProjectile") ||
                ContainsCI(ancestorPath, "FallingAttackFX") ||
                ContainsCI(ancestorPath, "FireRipple"))
                return true;

            // Cutscene grounded dust bursts (e.g. [Cutscene]/QueenDisapper/.../Dust_Grounded*):
            // CutBurst preserves stopAction/duration while trimming particle density & NoiseModule.
            if (ContainsCI(ancestorPath, "[Cutscene]") && ContainsCI(psName, "Dust"))
                return true;

            return false;
        }

        public static ParticleCutKind ClassifyParticle(
            string psName,
            string parentName,
            string rootName,
            string ancestorPath,
            string shaderName,
            bool isVitaTarget,
            bool hasGameplayScriptComponent,
            bool hasExcludedActorOrCollider,
            bool hasPoisonSmoke,
            bool hasExcludedAncestorName,
            bool hasFireAncestor,
            bool isUiOrCanvas,
            bool hasNonNoneStopAction,
            bool hasSubEmitters,
            bool wantAmbient,
            bool wantParticles,
            bool wantBursts,
            bool aimMaskDisabled = false,
            bool hasEffectBump = false,
            float distortionBlend = 0f,
            float rateOverTime = 0f,
            bool lightMaskLayerOff = false,
            bool hasEllipseControlOnSelf = false)
        {
            if (isUiOrCanvas || hasGameplayScriptComponent)
                return ParticleCutKind.None;

            // 1. Undrawable GrabPass distortion shaders/materials on Vita draw 0 pixels (even under
            // telegraph containers like OutWaterFX/Ripple_DistortionFX, where visible sibling splashes stay).
            // EllipseParticleCountControl does not block stopping an undrawable emitter; if sub-emitters
            // depend on this system (e.g. Ripple_DistortionFX -> Ripple_Line), disable only its renderer.
            if (wantAmbient && !hasPoisonSmoke &&
                isVitaTarget && IsUndrawableVitaParticleMaterial(shaderName, hasEffectBump, distortionBlend))
            {
                return hasSubEmitters ? ParticleCutKind.HideUndrawableRenderer : ParticleCutKind.StopUndrawable;
            }

            if (IsTelegraphParticlePath(psName, parentName, ancestorPath))
            {
                if (wantBursts && !hasPoisonSmoke && !hasEllipseControlOnSelf && rateOverTime >= HighRateTelegraphThreshold)
                    return ParticleCutKind.CapHighRateTelegraph;
                return ParticleCutKind.None;
            }

            // 1b. Particles drawn solely into a disabled camera (AimingMask or Layer-12 LightMaskCamera off).
            if (!hasSubEmitters && !hasPoisonSmoke &&
                ((wantAmbient && aimMaskDisabled && IsAimMaskParticlePath(psName, ancestorPath)) ||
                 lightMaskLayerOff))
                return ParticleCutKind.StopUndrawable;

            // Systems directly controlled by EllipseParticleCountControl are dynamically scaled in SetEmission().
            if (hasEllipseControlOnSelf)
                return ParticleCutKind.None;

            // 2. Purely cosmetic environment/ambient emitters (stopped cleanly; stopAction saved & cleared before Stop()).
            if (wantAmbient && !hasExcludedAncestorName && !hasExcludedActorOrCollider &&
                !hasPoisonSmoke && (!hasFireAncestor || IsAmbientFireContainerPath(parentName, ancestorPath)) &&
                IsAmbientParticlePath(psName, parentName, rootName, ancestorPath))
                return ParticleCutKind.StopAmbient;

            // 2b. Purely cosmetic continuous water wake spray on moving water bosses (OutWaterFX telegraphs & Ripple_Line stay).
            if (wantBursts && !hasPoisonSmoke && !hasSubEmitters && !hasNonNoneStopAction &&
                IsCosmeticWakeParticlePath(psName, parentName, ancestorPath))
                return ParticleCutKind.StopAmbient;

            // 2b2. Pooled ground-fire 2-particle noise=1 sparks on top of already-animated ground flames.
            if (wantBursts && hasExcludedAncestorName && !hasPoisonSmoke && !hasSubEmitters && !hasNonNoneStopAction &&
                IsPooledFireSparkPath(psName, ancestorPath))
                return ParticleCutKind.StopAmbient;

            // 2b3. Pooled ground-fire scorch marks: cap maxParticles 1000 -> 1 and trim 10s zombie lifetime -> 3.0s.
            if (wantBursts && hasExcludedAncestorName && !hasPoisonSmoke && !hasSubEmitters && !hasNonNoneStopAction &&
                IsPooledBurntGroundPath(psName, ancestorPath))
                return ParticleCutKind.CapShortBurnt;

            // 2c. Oversized memory-transition mask emitter (TransitionObj/MaskCamera/DecParticle): cap maxParticles 3 -> 1.
            if (wantParticles && !hasExcludedAncestorName && !hasPoisonSmoke &&
                IsTransitionDecParticlePath(psName, parentName, ancestorPath))
                return ParticleCutKind.CapSingle;

            // 3. Decorative scene particles (lower max/rate/bursts, NoiseModule off).
            if (wantParticles && !hasExcludedAncestorName && !hasExcludedActorOrCollider &&
                !hasPoisonSmoke && !hasNonNoneStopAction &&
                (!hasFireAncestor || !IsAmbientParticleName(psName)) &&
                IsAllowedDecorativeParticleName(psName, rootName))
                return ParticleCutKind.CutDecorative;

            // 4. Pooled attack/blood/hit/splash bursts and cosmetic ripples/bubbles (never stopped, never alters duration/stopAction).
            if (wantBursts && IsAllowedBurstOrWakeParticlePath(psName, parentName, ancestorPath))
            {
                // On PoisonSmoke prefabs, only touch the decorative LittleParticleRound* children, never the root system
                // whose isPlaying state controls PoisonSmoke.Update()'s Collider2D.
                if (hasPoisonSmoke && !ContainsCI(psName, "LittleParticleRound"))
                    return ParticleCutKind.None;
                return ParticleCutKind.CutBurst;
            }

            return ParticleCutKind.None;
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

        // Lights attached to magic doors / barriers (Barrier/WallSprite/light, MagicDoorFrameFX/light)
        // are gameplay state indicators using cheap BMOverlay hardware blending (no GrabPass), not
        // background ambient room lights. Keep them visible under the glow cut.
        public static bool IsPreservedGlowPath(string ancestorPath)
        {
            if (string.IsNullOrEmpty(ancestorPath)) return false;
            return ContainsCI(ancestorPath, "MagicDoor") ||
                   ContainsCI(ancestorPath, "MagicLockDoor") ||
                   ContainsCI(ancestorPath, "Barrier");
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
            bool hasExcludedHierarchy,
            string ancestorPath = null)
        {
            if (hasExcludedHierarchy || layer == 5 || layer == 12 || layer == 28 || layer == 29 || layer == 30) return false;
            if (string.IsNullOrEmpty(name) || ContainsCI(name, "mask")) return false;
            if (ContainsCI(ancestorPath, "mask")) return false;
            if (IsPreservedGlowPath(ancestorPath)) return false;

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

        public static bool ShouldUpdateAimUiOverlay(
            bool aimUi, bool aimCamActive, float lastAlphaL, float lastAlphaR, bool aimGoActive)
        {
            return aimUi && (aimCamActive || lastAlphaL > 0f || lastAlphaR > 0f || aimGoActive);
        }

        public static bool ShouldRestoreOnRevert(
            bool trackedDisabledByUs, bool currentlyEnabled, bool activeInHierarchy, bool disabledWhileInactive = false)
        {
            return trackedDisabledByUs && !currentlyEnabled && (activeInHierarchy || disabledWhileInactive);
        }

        // Restoring Behaviour.enabled = true on an inactive GameObject does not run OnEnable() until
        // the game reactivates that GameObject, so tracked behaviours we disabled (e.g. BlendModeEffect
        // or LightFlash) are restored even if their parent was deactivated between cut and RevertLow().
        public static bool ShouldRestoreTrackedBehaviourOnRevert(bool trackedDisabledByUs, bool currentlyEnabled)
        {
            return trackedDisabledByUs && !currentlyEnabled;
        }

        // Restoring Renderer.enabled = true on an inactive GameObject does not draw it while inactive,
        // so any stopped ParticleSystemRenderer we disabled (whether inactive at cut or active at cut
        // and later returned to an ObjectPool / deactivated by the game) is restored unconditionally
        // on revert so subsequent pool reuse or reactivation renders cleanly.
        public static bool ShouldRestoreStoppedRendererOnRevert(
            bool trackedDisabledByUs,
            bool currentlyEnabled,
            bool activeInHierarchy,
            bool wasInactiveAtCut)
        {
            return trackedDisabledByUs && !currentlyEnabled;
        }

        // Share of the camera view a sprite must cover before its AllIn1 distortion is dropped ("distort" part).
        public const float DistortMinViewShare = 0.10f;
        // Aggregate coverage threshold for swarms of smaller sprites sharing one AllIn1 DISTORT_ON material
        // (e.g. 116 Alcina watcher eyes or 84 infinite-corridor figures that individually cover < 10% of the view
        // but collectively cover >= 25% with expensive dependent texture reads).
        public const int DistortGroupMinCount = 8;
        public const float DistortGroupMinViewShare = 0.25f;

        // Shared eligibility guard for both single-sprite and shared-material group static-distort swaps:
        // Actors, pooled effects, UI, telegraphs, transition masks, magic door barriers and anything
        // only a mask camera draws keep their material. Visible main-camera sprites parented solely
        // under a Unity SpriteMask (e.g. WaterDecMask/WaterColor_2) stay eligible when ancestorMaskIsSpriteMaskOnly.
        public static bool IsStaticDistortEligible(
            string shader,
            bool distortOn,
            string name,
            string ancestorPath,
            int layer,
            bool hasExcludedHierarchy,
            bool drawnByMainCamera,
            string materialName = null,
            bool ancestorMaskIsSpriteMaskOnly = false)
        {
            if (!distortOn || hasExcludedHierarchy || layer == 5 || layer == 27 || !drawnByMainCamera) return false;
            if (string.IsNullOrEmpty(shader) || !shader.StartsWith("AllIn1SpriteShader/", StringComparison.Ordinal))
                return false;
            if (IsTelegraphParticlePath(name, null, ancestorPath)) return false;
            if (ContainsCI(name, "mask")) return false;
            if (ContainsCI(ancestorPath, "mask") && !ancestorMaskIsSpriteMaskOnly) return false;
            if (!string.IsNullOrEmpty(materialName))
            {
                if (ContainsCI(materialName, "MemoryTransition") ||
                    materialName.StartsWith("DoorBarrier_", StringComparison.OrdinalIgnoreCase))
                    return false;
            }
            if (ContainsCI(ancestorPath, "MagicLockDoor") ||
                ContainsCI(ancestorPath, "BlockedDoor_MagicDoor") ||
                ContainsCI(name, "MagicDoorFrameFX"))
                return false;
            return true;
        }

        // "distort": an AllIn1SpriteShader sprite with DISTORT_ON that covers at least DistortMinViewShare of the main
        // camera's view draws without the distortion (one texture fetch instead of two dependent ones per pixel; the
        // sprite stops wobbling). Large scene overlays only: water layers, dark under-platform blurs, mist, burnt ash
        // and reflections.
        public static bool ShouldStaticDistort(
            string shader,
            bool distortOn,
            float boundsArea,
            float viewArea,
            string name,
            string ancestorPath,
            int layer,
            bool hasExcludedHierarchy,
            bool drawnByMainCamera,
            string materialName = null,
            bool ancestorMaskIsSpriteMaskOnly = false)
        {
            if (viewArea <= 0f || boundsArea < DistortMinViewShare * viewArea) return false;
            return IsStaticDistortEligible(shader, distortOn, name, ancestorPath, layer, hasExcludedHierarchy, drawnByMainCamera, materialName, ancestorMaskIsSpriteMaskOnly);
        }

        public static bool ShouldStaticDistortGroup(int eligibleCount, float totalBoundsArea, float viewArea)
        {
            return eligibleCount >= DistortGroupMinCount && viewArea > 0f && totalBoundsArea >= DistortGroupMinViewShare * viewArea;
        }

        static bool IsVitaAllIn1CoreKeyword(string kw)
        {
            switch (kw)
            {
                case "FADE_ON":
                case "GLITCH_ON":
                case "CHROMABERR_ON":
                case "CHANGECOLOR_ON":
                case "GREYSCALE_ON":
                case "COLORRAMP_ON":
                case "HITEFFECT_ON":
                case "GHOST_ON":
                case "INNEROUTLINE_ON":
                case "OUTBASE_ON":
                case "GRADIENT_ON":
                case "HSV_ON":
                case "GLOW_ON":
                case "UNITY_UI_CLIP_RECT":
                case "UNITY_UI_ALPHACLIP":
                    return true;
                default:
                    return false;
            }
        }

        static bool IsVitaAllIn1ChangeColorSlotKeyword(string kw)
        {
            switch (kw)
            {
                case "CHANGECOLOR1_ON":
                case "CHANGECOLOR2_ON":
                case "CHANGECOLOR3_ON":
                case "CHANGECOLOR4_ON":
                case "CHANGECOLOR5_ON":
                case "CHANGECOLOR6_ON":
                case "CHANGECOLOR7_ON":
                case "CHANGECOLOR8_ON":
                case "CHANGECOLOR9_ON":
                case "CHANGECOLOR10_ON":
                    return true;
                default:
                    return false;
            }
        }

        // Plans which keywords VitaLowDistort must disable on a cloned AllIn1SpriteShader material so Radical's
        // select_variant_impl does not fall back onto the original DISTORT_ON variant or silently upgrade to an
        // unrequested implemented keyword (e.g. Ruby_InWater upgrading WAVEUV_ON+ROUNDWAVEUV_ON+ATLAS_ON -> FADE_ON).
        // Strips DISTORT_ON plus every keyword that is unimplemented or inert without its parent in allin1.{vert,frag}.cg.
        // Returns false when no DISTORT_ON-free shipped variant matches without turning on an unrequested implemented effect.
        public static bool PlanStaticDistortKeywords(string[] currentKeywords, out string[] keywordsToDisable)
        {
            if (currentKeywords == null || currentKeywords.Length == 0)
            {
                keywordsToDisable = new string[] { "DISTORT_ON" };
                return true;
            }

            bool hasFade = false;
            bool hasGlitch = false;
            bool hasGradient = false;
            bool hasOutbase = false;
            bool hasChangeColor = false;
            bool hasGlow = false;
            bool hasGreyscale = false;
            bool hasChromAberr = false;
            for (int i = 0; i < currentKeywords.Length; i++)
            {
                string kw = currentKeywords[i];
                if (kw == "FADE_ON") hasFade = true;
                else if (kw == "GLITCH_ON") hasGlitch = true;
                else if (kw == "GRADIENT_ON") hasGradient = true;
                else if (kw == "OUTBASE_ON") hasOutbase = true;
                else if (kw == "CHANGECOLOR_ON") hasChangeColor = true;
                else if (kw == "GLOW_ON") hasGlow = true;
                else if (kw == "GREYSCALE_ON") hasGreyscale = true;
                else if (kw == "CHROMABERR_ON") hasChromAberr = true;
            }

            bool hasAtlas = false;
            bool hasOutbasePixelPerf = false;
            bool hasOnlyOutline = false;
            int activeCount = 0;
            int disableCount = 0;
            bool sawDistort = false;

            for (int i = 0; i < currentKeywords.Length; i++)
            {
                string kw = currentKeywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                if (kw == "DISTORT_ON")
                {
                    sawDistort = true;
                    disableCount++;
                    continue;
                }
                bool keep = IsVitaAllIn1CoreKeyword(kw) ||
                            (kw == "ATLAS_ON" && (hasFade || hasGlitch)) ||
                            ((kw == "GRADIENT2COL_ON" || kw == "RADIALGRADIENT_ON") && hasGradient) ||
                            ((kw == "OUTBASEPIXELPERF_ON" || kw == "ONLYOUTLINE_ON") && hasOutbase) ||
                            (hasChangeColor && IsVitaAllIn1ChangeColorSlotKeyword(kw));
                if (keep)
                {
                    activeCount++;
                    if (kw == "ATLAS_ON") hasAtlas = true;
                    else if (kw == "OUTBASEPIXELPERF_ON") hasOutbasePixelPerf = true;
                    else if (kw == "ONLYOUTLINE_ON") hasOnlyOutline = true;
                }
                else
                {
                    disableCount++;
                }
            }

            // Guard shipped AllIn1SpriteShader combinations that have no safe DISTORT_ON-free variant under
            // Radical's select_variant_impl (either silently re-selecting DISTORT_ON on a useless clone, or
            // upgrading to an unrequested implemented effect):
            //   - FADE_ON combinations other than (FADE_ON+ATLAS_ON) and (FADE_ON+GREYSCALE_ON+CHROMABERR_ON+GLITCH_ON):
            //     10 complex multi-effect combinations re-select DISTORT_ON (e.g. Memory4_AlcinaWatcher
            //     FADE_ON+INNEROUTLINE_ON+ATLAS_ON, Burnt_Grayscale, DoorBarrier_HideEffect), and FADE_ON alone upgrades to GLOW_ON.
            //   - OUTBASE_ON + OUTBASEPIXELPERF_ON without ONLYOUTLINE_ON -> upgrades to ONLYOUTLINE_ON.
            //   - GLITCH_ON paired only with ATLAS_ON, GLOW_ON, or GRADIENT_ON -> upgrades to GLOW_ON/COLORRAMP_ON/GRADIENT2COL_ON.
            bool fadeSafe = !hasFade ||
                            (activeCount == 2 && hasAtlas) ||
                            (activeCount == 4 && hasGreyscale && hasChromAberr && hasGlitch);
            if (!fadeSafe ||
                (hasOutbase && hasOutbasePixelPerf && !hasOnlyOutline) ||
                (activeCount == 2 && hasGlitch && (hasAtlas || hasGlow || hasGradient)))
            {
                keywordsToDisable = null;
                return false;
            }

            int totalDisable = disableCount + (sawDistort ? 0 : 1);
            keywordsToDisable = new string[totalDisable];
            int idx = 0;
            if (!sawDistort) keywordsToDisable[idx++] = "DISTORT_ON";
            for (int i = 0; i < currentKeywords.Length; i++)
            {
                string kw = currentKeywords[i];
                if (string.IsNullOrEmpty(kw)) continue;
                bool keep = kw != "DISTORT_ON" &&
                            (IsVitaAllIn1CoreKeyword(kw) ||
                             (kw == "ATLAS_ON" && (hasFade || hasGlitch)) ||
                             ((kw == "GRADIENT2COL_ON" || kw == "RADIALGRADIENT_ON") && hasGradient) ||
                             ((kw == "OUTBASEPIXELPERF_ON" || kw == "ONLYOUTLINE_ON") && hasOutbase) ||
                             (hasChangeColor && IsVitaAllIn1ChangeColorSlotKeyword(kw)));
                if (!keep) keywordsToDisable[idx++] = kw;
            }
            return true;
        }

        public static bool ShouldRestoreMaterialOnRevert(bool currentIsOurClone)
        {
            return currentIsOurClone;
        }

        // "mesh-particles" (VitaLowMeshParticles.cs):
        // High-density 3D Mesh ParticleSystems (e.g. extrudedSurface1: 612 verts / 1,010 tris emitted at 60-120 live
        // instances in CultLevel's WindSwirls and Tornado, plus 10 pooled projectile prefabs) overflow transient vertex
        // and index rings and saturate SGX543 geometry/overdraw budgets.
        // 1. Replace ultra-dense swirl meshes with a faithful low-poly procedural helical ribbon (68 verts / 96 tris).
        // 2. Cap emission rate and maxParticles generically whenever steady-state live triangles exceed MeshPsMaxEffectiveTris.
        public const int SwirlMeshMinVertices = 256;
        public const int MeshPsMaxEffectiveTris = 960;
        public const int MeshPsMinLiveParticles = 8;

        public const int SwirlLowPolyUSteps = 4;
        public const int SwirlLowPolyVSteps = 17;
        public const int SwirlLowPolyVertexCount = SwirlLowPolyUSteps * SwirlLowPolyVSteps; // 68
        public const int SwirlLowPolyTriangleCount = (SwirlLowPolyUSteps - 1) * (SwirlLowPolyVSteps - 1) * 2; // 96

        static readonly float[] s_SwirlU = { 0.0f, 0.4713f, 0.8162f, 1.0f };
        static readonly float[] s_SwirlDr = { -0.00710f, 0.00000f, 0.00104f, -0.00075f };
        static readonly float[] s_SwirlDy = { -0.00079f, 0.00000f, -0.00698f, -0.01024f };

        public static bool ShouldReplaceSwirlParticleMesh(string meshName, int vertexCount)
        {
            if (vertexCount < SwirlMeshMinVertices || string.IsNullOrEmpty(meshName)) return false;
            return string.Equals(meshName, "extrudedSurface1", StringComparison.OrdinalIgnoreCase);
        }

        public static bool ShouldRestoreMeshOnRevert(bool currentIsOurSubstitute)
        {
            return currentIsOurSubstitute;
        }

        // Returns the capped steady-state live particle count (> 0) when estLive * effectiveMeshTris exceeds
        // maxEffectiveTris, or 0 when the system is already within budget (never scales up).
        public static int ComputeMeshParticleTargetLive(
            float estLive,
            int effectiveMeshTris,
            int maxEffectiveTris = MeshPsMaxEffectiveTris,
            int minLive = MeshPsMinLiveParticles)
        {
            if (estLive <= 0f || effectiveMeshTris <= 0 || maxEffectiveTris <= 0) return 0;
            if (estLive * effectiveMeshTris <= (float)maxEffectiveTris) return 0;
            int target = maxEffectiveTris / effectiveMeshTris;
            if (target < minLive) target = minLive;
            if (target < 1) target = 1;
            if (estLive <= (float)target) return 0;
            return target;
        }

        // Rate multiplier in (0, 1) to reach the target live particle budget, or 1 when no cap is needed.
        public static float ComputeMeshParticleRateScale(
            float estLive,
            int effectiveMeshTris,
            int maxEffectiveTris = MeshPsMaxEffectiveTris,
            int minLive = MeshPsMinLiveParticles)
        {
            int target = ComputeMeshParticleTargetLive(estLive, effectiveMeshTris, maxEffectiveTris, minLive);
            if (target <= 0) return 1f;
            return (float)target / estLive;
        }

        // Procedural low-poly substitute for extrudedSurface1 (612v/1,010t -> 68v/96t):
        // 348.23-deg helical C-profile ribbon around Y, matching exact bounds, radial taper, rise, UV [0..1]^2,
        // and outward/upward CW winding in Unity's left-handed local space.
        public static void BuildExtrudedSurface1LowPolyData(out float[] posXyz, out float[] uvXy, out int[] triangles)
        {
            const float angStart = -1.4693927f; // -84.19 deg
            const float angSweep = 6.0777599f;  // +348.23 deg
            const float rStart = 0.06341f;
            const float rEnd = 0.05412f;
            const float yStart = 0.00333f;
            const float yEnd = 0.04341f;

            posXyz = new float[SwirlLowPolyVertexCount * 3];
            uvXy = new float[SwirlLowPolyVertexCount * 2];
            triangles = new int[SwirlLowPolyTriangleCount * 3];

            int vi = 0;
            for (int row = 0; row < SwirlLowPolyVSteps; row++)
            {
                float v = (float)row / (float)(SwirlLowPolyVSteps - 1);
                double ang = (double)angStart + (double)angSweep * (double)v;
                float ca = (float)Math.Cos(ang);
                float sa = (float)Math.Sin(ang);
                float rSpine = rStart + (rEnd - rStart) * v;
                float ySpine = yStart + (yEnd - yStart) * v;

                for (int col = 0; col < SwirlLowPolyUSteps; col++)
                {
                    float r = rSpine + s_SwirlDr[col];
                    float y = ySpine + s_SwirlDy[col];
                    int pOff = vi * 3;
                    posXyz[pOff] = r * ca;
                    posXyz[pOff + 1] = y;
                    posXyz[pOff + 2] = r * sa;
                    int uOff = vi * 2;
                    uvXy[uOff] = s_SwirlU[col];
                    uvXy[uOff + 1] = v;
                    vi++;
                }
            }

            int ti = 0;
            for (int row = 0; row < SwirlLowPolyVSteps - 1; row++)
            {
                int row0 = row * SwirlLowPolyUSteps;
                int row1 = (row + 1) * SwirlLowPolyUSteps;
                for (int col = 0; col < SwirlLowPolyUSteps - 1; col++)
                {
                    int i00 = row0 + col;
                    int i01 = row0 + col + 1;
                    int i10 = row1 + col;
                    int i11 = row1 + col + 1;
                    triangles[ti++] = i00;
                    triangles[ti++] = i10;
                    triangles[ti++] = i01;
                    triangles[ti++] = i10;
                    triangles[ti++] = i11;
                    triangles[ti++] = i01;
                }
            }
        }

        // "overlay-cull" (VitaLowOverlayCull.cs): never skip Layer 0 (world/mirror reflections) or Layer 5 (UI).
        public const int OverlayCullForbiddenMask = (1 << 0) | (1 << 5);

        // Returns the bitmask of layers `cam` can safely skip during culling because `overlay` is an active
        // screen-space orthographic camera that renders strictly after `cam` (`ovDepth > camDepth`) without clearing
        // color and with matching framing (e.g. PlayerCamera_1 in Garden Cut3 redrawing Layers 8 & 9 on top of Main Camera).
        public static int ComputeCoveredOverlayLayerMask(
            bool camHasTarget, bool camOrtho, int camMask, float camDepth,
            float camPosX, float camPosY, float camOrthoSize,
            float camRectX, float camRectY, float camRectW, float camRectH,
            bool ovHasTarget, bool ovOrtho, bool ovClearsColor, int ovMask, float ovDepth,
            float ovPosX, float ovPosY, float ovOrthoSize,
            float ovRectX, float ovRectY, float ovRectW, float ovRectH)
        {
            if (camHasTarget || !camOrtho || ovHasTarget || !ovOrtho || ovClearsColor) return 0;
            if (ovDepth <= camDepth) return 0;
            if ((ovMask & (1 << 0)) != 0) return 0;
            if (Math.Abs(ovOrthoSize - camOrthoSize) > 0.05f) return 0;
            if (Math.Abs(ovPosX - camPosX) > 0.5f || Math.Abs(ovPosY - camPosY) > 0.5f) return 0;
            if (Math.Abs(ovRectX - camRectX) > 0.005f || Math.Abs(ovRectY - camRectY) > 0.005f ||
                Math.Abs(ovRectW - camRectW) > 0.005f || Math.Abs(ovRectH - camRectH) > 0.005f)
                return 0;
            return (camMask & ovMask) & ~OverlayCullForbiddenMask;
        }

        // "sprite-masks": disables strictly redundant decorative SpriteMasks in sea/sky reflection layers
        // (never gameplay, UI, cutscene, transition, or horizon-clipping masks):
        //   - Cloud_L/M/S_Reflection/StarsMask (16..40u giant quads masking only reflected stars behind 8-10% alpha clouds;
        //     InfinityArea (4)/.../StarsMask horizon clip stays untouched).
        //   - Sea_2 / Sea_3 SpriteMasks in Reflection:-1000..1000 (strictly contained in WatermMask U Sea_1;
        //     their SpriteRenderers stay untouched).
        public static bool IsRedundantDecorativeSpriteMask(
            string maskName,
            string parentName,
            string ancestorPath,
            bool isCustomRange,
            int frontOrder,
            int backOrder)
        {
            if (string.IsNullOrEmpty(maskName) || !isCustomRange) return false;
            if (!string.IsNullOrEmpty(ancestorPath) && ContainsCI(ancestorPath, "[Cutscene]"))
                return false;
            if (string.Equals(maskName, "StarsMask", StringComparison.Ordinal) &&
                frontOrder == -1001 && backOrder == -1201 &&
                !string.IsNullOrEmpty(parentName) &&
                (string.Equals(parentName, "Cloud_L_Reflection", StringComparison.Ordinal) ||
                 string.Equals(parentName, "Cloud_M_Reflection", StringComparison.Ordinal) ||
                 string.Equals(parentName, "Cloud_S_Reflection", StringComparison.Ordinal)))
            {
                return true;
            }
            if ((string.Equals(maskName, "Sea_2", StringComparison.Ordinal) ||
                 string.Equals(maskName, "Sea_3", StringComparison.Ordinal)) &&
                frontOrder == 1000 && backOrder == -1000)
            {
                return true;
            }
            return false;
        }

        // "trails": coarsens ultra-dense pooled projectile TrailRenderers (e.g. WitchMeteorite/.../FireBall/Trail
        // minVertexDistance 0.10 -> 0.35) to cut dynamic vertex buffer writes ~3x while keeping trails smooth.
        public const float PooledTrailMinVertexTarget = 0.35f;
        public const float PooledTrailMinVertexThreshold = 0.30f;

        public static bool TryPlanTrailMinVertexDistance(
            string trailName,
            string ancestorPath,
            float currentMinVertexDistance,
            out float targetMinVertexDistance)
        {
            targetMinVertexDistance = currentMinVertexDistance;
            if (currentMinVertexDistance >= PooledTrailMinVertexThreshold) return false;
            if (string.IsNullOrEmpty(ancestorPath)) return false;
            if (ContainsCI(ancestorPath, "WitchMeteorite") &&
                (string.Equals(trailName, "Trail", StringComparison.OrdinalIgnoreCase) ||
                 ContainsCI(trailName, "Trail")))
            {
                targetMinVertexDistance = PooledTrailMinVertexTarget;
                return true;
            }
            return false;
        }

        // O(1) clean-prefab cache eligibility for universal Object.Instantiate late-spawn scanning:
        // Only cache templates with 0 ParticleSystems (bullets, UI, hitboxes, non-PS prefabs).
        // Particle-bearing templates can classify differently depending on their runtime parent
        // (e.g. None at root vs CutDecorative under *_Art vs StopAmbient under MoveOnWaterFX),
        // so they must never be cached in s_CleanPrefabIds.
        public static bool ShouldCacheCleanPrefab(int originalInstanceId, int particleSystemCount, bool anyCut, bool hasParent)
        {
            return originalInstanceId != 0 && !anyCut && particleSystemCount == 0;
        }

        // On RevertLow(), restart a stopped ParticleSystem only if its GameObject is currently active in hierarchy
        // and either it was already playing when cut OR it was inactive at cut with playOnAwake=true (which we
        // cleared under Low, so activating it later under Low left it stopped). An active-at-cut playOnAwake
        // emitter that had already finished/stopped before the cut MUST NOT be spuriously restarted.
        public static bool ShouldReplayStoppedPsOnRevert(
            bool wasPlaying,
            bool wasInactiveAtCut,
            bool origPlayOnAwake,
            bool activeInHierarchy)
        {
            return activeInHierarchy && (wasPlaying || (wasInactiveAtCut && origPlayOnAwake));
        }

        // "aim" / "aim-ui": cut only Main Camera's focus-aiming AimingEffectCore (gated by AimingEffectGate).
        // GamePlayCore/GameOver/AllGameObject/EffectCamera/AimingEffectCore (inactive during gameplay, no
        // AimingEffectGate, owns AimingMask_MissionFailed and AimingPostEffect_Red) must stay untouched.
        public static bool ShouldCutAimingEffectCore(
            string aimCoreName,
            string parentName,
            bool hasGameOverEffectAncestor)
        {
            if (string.IsNullOrEmpty(aimCoreName) ||
                !aimCoreName.StartsWith("AimingEffectCore", StringComparison.Ordinal))
                return false;
            if (hasGameOverEffectAncestor) return false;
            if (string.Equals(parentName, "EffectCamera", StringComparison.Ordinal))
                return false;
            return true;
        }

        // Restores a tracked AimingEffectCore PostProcessVolume's original weight on RevertLow() when our cut
        // left it zeroed, without clobbering a non-zero weight subsequently written by the game.
        public static float ComputeRestoredAimVolumeWeight(float currentWeight, float originalWeight)
        {
            return currentWeight == 0f ? originalWeight : currentWeight;
        }
    }
}
