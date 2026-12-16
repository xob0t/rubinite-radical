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
        public const string LowDefault = "glow,ambient,light-nestling,aim-ui,particles,bursts,distort,slice-water,mask-wave,overlay-cull";

        static readonly char[] s_Comma = { ',' };

        public enum ParticleCutKind
        {
            None = 0,
            StopAmbient = 1,
            StopUndrawable = 2,
            CutDecorative = 3,
            CutBurst = 4,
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
                        default: return false;
                    }
                }
            }
            bool any = cfg.Grass || cfg.Glow || cfg.Ambient || cfg.Particles || cfg.Bursts ||
                       cfg.Ui || cfg.Aim || cfg.AimUi || cfg.MaskCams || cfg.Distort || cfg.SliceWater || cfg.MaskWave ||
                       cfg.OverlayCull || cfg.Light != "game";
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

        // Explicit allowlist of pooled combat/blood/hit/splash bursts and cosmetic ripples/bubbles.
        // Never stops playback or alters duration/stopAction; only lowers density/burst counts (>= 1) and disables NoiseModule.
        public static bool IsAllowedBurstOrWakeParticlePath(string psName, string parentName, string ancestorPath)
        {
            if (IsTelegraphParticlePath(psName, parentName, ancestorPath))
                return false;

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
                ContainsCI(ancestorPath, "PlagueBird_JumpDownAttack_Particle") ||
                ContainsCI(ancestorPath, "Eyestree_RootPoke"))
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
            bool aimMaskDisabled = false)
        {
            if (isUiOrCanvas || hasGameplayScriptComponent)
                return ParticleCutKind.None;

            if (IsTelegraphParticlePath(psName, parentName, ancestorPath))
                return ParticleCutKind.None;

            // 1. Undrawable GrabPass distortion shaders on Vita (and AimingMask particles when MaskCamera is disabled)
            // draw 0 pixels; stop their simulation if no sub-emitters/PoisonSmoke.
            if (wantAmbient && !hasSubEmitters && !hasPoisonSmoke &&
                ((isVitaTarget && IsUndrawableVitaParticleShader(shaderName)) ||
                 (aimMaskDisabled && IsAimMaskParticlePath(psName, ancestorPath))))
                return ParticleCutKind.StopUndrawable;

            // 2. Purely cosmetic environment/ambient emitters (stopped cleanly; stopAction saved & cleared before Stop()).
            if (wantAmbient && !hasExcludedAncestorName && !hasExcludedActorOrCollider &&
                !hasPoisonSmoke && !hasFireAncestor &&
                IsAmbientParticlePath(psName, parentName, rootName, ancestorPath))
                return ParticleCutKind.StopAmbient;

            // 2b. Purely cosmetic continuous water wake spray on moving water bosses (OutWaterFX telegraphs & Ripple_Line stay).
            if (wantBursts && !hasPoisonSmoke && !hasSubEmitters && !hasNonNoneStopAction &&
                IsCosmeticWakeParticlePath(psName, parentName, ancestorPath))
                return ParticleCutKind.StopAmbient;

            // 3. Decorative scene particles (lower max/rate/bursts, NoiseModule off).
            if (wantParticles && !hasExcludedAncestorName && !hasExcludedActorOrCollider &&
                !hasPoisonSmoke && !hasNonNoneStopAction &&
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
            if (hasExcludedHierarchy || layer == 5) return false;
            if (string.IsNullOrEmpty(name) || ContainsCI(name, "mask")) return false;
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

        public static bool ShouldRestoreOnRevert(bool trackedDisabledByUs, bool currentlyEnabled, bool activeInHierarchy)
        {
            return trackedDisabledByUs && !currentlyEnabled && activeInHierarchy;
        }

        // Share of the camera view a sprite must cover before its AllIn1 distortion is dropped ("distort" part).
        public const float DistortMinViewShare = 0.10f;

        // "distort": an AllIn1SpriteShader sprite with DISTORT_ON that covers at least DistortMinViewShare of the main
        // camera's view draws without the distortion (one texture fetch instead of two dependent ones per pixel; the
        // sprite stops wobbling). Large scene overlays only: water layers, dark under-platform blurs, mist, burnt ash
        // and reflections. Actors, pooled effects, UI, telegraphs, transition masks, magic door barriers and anything
        // only a mask camera draws keep their material.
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
            string materialName = null)
        {
            if (!distortOn || hasExcludedHierarchy || layer == 5 || layer == 27 || !drawnByMainCamera) return false;
            if (string.IsNullOrEmpty(shader) || !shader.StartsWith("AllIn1SpriteShader/", StringComparison.Ordinal))
                return false;
            if (viewArea <= 0f || boundsArea < DistortMinViewShare * viewArea) return false;
            if (IsTelegraphParticlePath(name, null, ancestorPath)) return false;
            if (ContainsCI(name, "mask") || ContainsCI(ancestorPath, "mask")) return false;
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

        public static bool ShouldRestoreMaterialOnRevert(bool currentIsOurClone)
        {
            return currentIsOurClone;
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
    }
}
