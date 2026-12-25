"""Unit tests for RubCompat.VitaLowCuts (PR #90): PC-off defaults, preset parsing,
decorative particle allowlist & exclusions, glow exclusions, and revert symmetry.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "recovered" / "tests"))
import locate  # noqa: E402
from _helpers import find_csc  # noqa: E402

TEST_DRIVER_CS = r"""
using System;
using RubCompat;

static class VitaLowCutsUnitDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static int Main()
    {
        // 1. PC default is OFF with zero hooks/runner; Vita default is glow,ambient,light-nestling,aim-ui,particles,bursts.
        string pcDef = VitaLowCuts.ResolveDefaultPreset(false, null);
        Assert(pcDef == "off", "PC default must be off, got " + pcDef);
        VitaLowCuts.PresetConfig pcCfg;
        Assert(VitaLowCuts.TryParsePreset(pcDef, out pcCfg), "Parse PC default");
        Assert(pcCfg.PartsText == "off", "PC PartsText must be off");
        Assert(!VitaLowCuts.NeedsHook(pcCfg, null, null), "PC default must not spawn runner or hooks");
        Assert(VitaLowCuts.NeedsHook(pcCfg, null, null, true), "dumpParticles opt-in installs hook");
        Assert(!VitaLowCuts.ResolveDefaultCosmeticOff(false, null), "PC ParkCosmetic default must be off");
        Assert(!VitaLowCuts.ResolveDefaultCosmeticOff(true, null), "Vita ParkCosmetic default must be opt-in (off)");
        Assert(VitaLowCuts.ResolveDefaultCosmeticOff(true, "1"), "Vita ParkCosmetic env=1 enables");
        Assert(!VitaLowCuts.ResolveDefaultCosmeticOff(true, "0"), "Vita ParkCosmetic env=0 disables");

        string vitaDef = VitaLowCuts.ResolveDefaultPreset(true, null);
        Assert(vitaDef == "on", "Vita default must be on, got " + vitaDef);
        VitaLowCuts.PresetConfig vitaCfg;
        Assert(VitaLowCuts.TryParsePreset(vitaDef, out vitaCfg), "Parse Vita default");
        Assert(vitaCfg.Light == "flat-nestling", "Vita default must scope flat lighting to NestlingLevel, got " + vitaCfg.Light);
        Assert(vitaCfg.Glow, "Vita default glow");
        Assert(vitaCfg.Ambient, "Vita default ambient");
        Assert(vitaCfg.Particles, "Vita default must enable decorative particles cut");
        Assert(vitaCfg.Bursts, "Vita default must enable pooled burst/wake cut");
        Assert(!vitaCfg.MaskCams, "Vita default must keep shadows/masks opt-in");
        Assert(!vitaCfg.Ui, "Vita default must NOT fold UICamera");
        Assert(!vitaCfg.Aim, "Vita default must NOT fully disable AimingEffectCore without overlay");
        Assert(vitaCfg.AimUi, "Vita default must enable aim-ui UICamera overlay");
        Assert(!vitaCfg.Grass, "Vita default must NOT hide grass (ShareGrass owns grass)");
        Assert(vitaCfg.Distort, "Vita default must draw large AllIn1 distortion overlays static");
        Assert(!pcCfg.Distort, "PC default must keep distortion");
        Assert(vitaCfg.MeshParticles, "Vita default must enable mesh-particles cut");
        Assert(!pcCfg.MeshParticles, "PC default must disable mesh-particles cut");
        Assert(vitaCfg.SpriteMasks, "Vita default must enable sprite-masks cut");
        Assert(!pcCfg.SpriteMasks, "PC default must disable sprite-masks cut");
        Assert(vitaCfg.Trails, "Vita default must enable trails cut");
        Assert(!pcCfg.Trails, "PC default must disable trails cut");
        Assert(VitaLowCuts.NeedsHook(vitaCfg, null, null), "Vita default needs hook");

        // 1b. Nestling-only light scoping & bidirectional env overrides.
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "NestlingLevel", false) == "flat", "NestlingLevel gets flat light by default");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "nestlinglevel", false) == "flat", "NestlingLevel match is case-insensitive");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "BeastLevel", false) == "game", "BeastLevel keeps real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "EyesTreeLevel", false) == "game", "EyesTreeLevel keeps real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "DarkRubyLevel", false) == "game", "DarkRubyLevel keeps real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "WitchLevel", false) == "game", "WitchLevel keeps real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "TitleMenu", false) == "game", "TitleMenu keeps real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode(vitaCfg.Light, "NestlingLevel", true) == "game", "Suspended restores real lighting");
        Assert(VitaLowCuts.ResolveEffectiveLightMode("flat", "BeastLevel", false) == "flat", "Explicit light-flat overrides globally");
        Assert(VitaLowCuts.ResolveEffectiveLightMode("flat", "TitleMenu", true) == "game", "TitleMenu suspend overrides even global light-flat");
        Assert(VitaLowCuts.ResolveEffectiveLightMode("game", "NestlingLevel", false) == "game", "Explicit glow,ambient disables Nestling flat lighting");

        // 2. Preset parsing (aliases, opt-in parts, overrides in both directions, invalid tokens).
        VitaLowCuts.PresetConfig cfg;
        Assert(VitaLowCuts.TryParsePreset("0", out cfg) && cfg.PartsText == "off" && cfg.Light == "game" && !VitaLowCuts.NeedsHook(cfg, null, null), "0 -> off");
        Assert(VitaLowCuts.TryParsePreset("false", out cfg) && cfg.PartsText == "off", "false -> off");
        Assert(VitaLowCuts.TryParsePreset("game", out cfg) && cfg.PartsText == "off", "game -> off");
        Assert(VitaLowCuts.TryParsePreset("1", out cfg) && cfg.Light == "flat-nestling" && cfg.Glow && cfg.Ambient && cfg.AimUi && cfg.Particles && cfg.Bursts && !cfg.MaskCams && !cfg.Ui && !cfg.Aim && !cfg.Grass, "1 -> on (new Vita default)");
        Assert(VitaLowCuts.TryParsePreset("aim-ui", out cfg) && cfg.AimUi && !cfg.Aim && cfg.Light == "game", "explicit aim-ui");
        Assert(VitaLowCuts.TryParsePreset("aim", out cfg) && cfg.Aim && !cfg.AimUi && cfg.Light == "game", "explicit aim");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out cfg) && cfg.Glow && cfg.Ambient && cfg.Light == "game" && !cfg.Particles && !cfg.Bursts && !cfg.MaskCams, "explicit glow,ambient overrides Nestling light-flat, particles, bursts OFF");
        Assert(VitaLowCuts.TryParsePreset("light-nestling", out cfg) && cfg.Light == "flat-nestling" && !cfg.Glow && !cfg.Ambient, "explicit light-nestling");
        Assert(VitaLowCuts.TryParsePreset("nestling-light-flat", out cfg) && cfg.Light == "flat-nestling", "alias nestling-light-flat");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient,light-flat", out cfg) && cfg.Light == "flat" && cfg.Glow && cfg.Ambient, "explicit light-flat overrides to global");
        Assert(VitaLowCuts.TryParsePreset("light-flat", out cfg) && cfg.Light == "flat" && !cfg.Ui && !cfg.Aim && !cfg.MaskCams && !cfg.Glow, "opt-in light-flat");
        Assert(VitaLowCuts.TryParsePreset("lighting-flat", out cfg) && cfg.Light == "flat", "alias lighting-flat");
        Assert(VitaLowCuts.TryParsePreset("lighting", out cfg) && cfg.Light == "flat", "alias lighting");
        Assert(VitaLowCuts.TryParsePreset("ui-fold", out cfg) && cfg.Ui && cfg.Light == "game", "alias ui-fold");
        Assert(VitaLowCuts.TryParsePreset("shadows", out cfg) && cfg.MaskCams && cfg.Light == "game", "alias shadows");
        Assert(VitaLowCuts.TryParsePreset("particles", out cfg) && cfg.Particles && !cfg.Bursts && cfg.Light == "game", "opt-in particles");
        Assert(VitaLowCuts.TryParsePreset("bursts", out cfg) && cfg.Bursts && !cfg.Particles && cfg.Light == "game", "explicit bursts");
        Assert(VitaLowCuts.TryParsePreset("particle-bursts", out cfg) && cfg.Bursts && !cfg.Particles && cfg.Light == "game", "alias particle-bursts");
        Assert(VitaLowCuts.TryParsePreset("one_camera_flat", out cfg) && cfg.Light == "flat" && cfg.Ui && cfg.Aim && cfg.MaskCams, "explicit one_camera_flat");
        Assert(VitaLowCuts.TryParsePreset("one-camera", out cfg) && cfg.Light == "off" && cfg.Ui && cfg.Aim && cfg.MaskCams, "explicit one-camera");
        Assert(VitaLowCuts.TryParsePreset("grass,glow", out cfg) && cfg.Grass && cfg.Glow && !cfg.Particles && cfg.Light == "game", "explicit grass,glow");
        Assert(VitaLowCuts.TryParsePreset("sprite-masks,trails", out cfg) && cfg.SpriteMasks && cfg.Trails && !cfg.Glow, "explicit sprite-masks,trails");
        Assert(VitaLowCuts.TryParsePreset("spritemasks,trail-trim", out cfg) && cfg.SpriteMasks && cfg.Trails, "aliases spritemasks,trail-trim");
        Assert(!VitaLowCuts.TryParsePreset("glow,bogus_part", out cfg), "unknown part must fail parse");

        // 2b. Redundant decorative SpriteMask rules (Witch2Level reflection masks only; horizon/water/cutscene masks untouched).
        Assert(VitaLowCuts.IsRedundantDecorativeSpriteMask("StarsMask", "Cloud_L_Reflection",
            "Witch2Level/Witch2Level_Art/Cloud_L_Reflection/StarsMask", true, -1001, -1201),
            "Cloud_L_Reflection/StarsMask is redundant");
        Assert(VitaLowCuts.IsRedundantDecorativeSpriteMask("StarsMask", "Cloud_M_Reflection",
            "Witch2Level/Witch2Level_Art/Cloud_M_Reflection/StarsMask", true, -1001, -1201),
            "Cloud_M_Reflection/StarsMask is redundant");
        Assert(VitaLowCuts.IsRedundantDecorativeSpriteMask("StarsMask", "Cloud_S_Reflection",
            "Witch2Level/Witch2Level_Art/Cloud_S_Reflection/StarsMask", true, -1001, -1201),
            "Cloud_S_Reflection/StarsMask is redundant");
        Assert(VitaLowCuts.IsRedundantDecorativeSpriteMask("Sea_2", "0",
            "Witch2Level/InfinityArea (2)/0/Sea_2", true, 1000, -1000),
            "Sea_2 SpriteMask is strictly covered by WatermMask U Sea_1");
        Assert(VitaLowCuts.IsRedundantDecorativeSpriteMask("Sea_3", "0",
            "Witch2Level/InfinityArea (1)/0/Sea_3", true, 1000, -1000),
            "Sea_3 SpriteMask is strictly covered by WatermMask U Sea_1");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("StarsMask", "0",
            "Witch2Level/InfinityArea (4)/0/StarsMask", true, -1001, -1201),
            "Horizon StarsMask MUST stay enabled");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("StarsMask", "Moon_Reflection",
            "Witch2Level/Witch2Level_Art/Moon_Reflection/StarsMask", true, -1001, -1201),
            "Moon_Reflection StarsMask MUST stay enabled");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("Sea_1", "0",
            "Witch2Level/InfinityArea (3)/0/Sea_1", true, 1000, -1000),
            "Sea_1 SpriteMask defines top wave crest and MUST stay enabled");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("WatermMask", "0",
            "Witch2Level/InfinityArea/0/WatermMask", true, 1000, -1000),
            "WatermMask MUST stay enabled");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("Sea_2", "0",
            "[Cutscene]/WitchAppearCutScene/Sea_2", true, 1000, -1000),
            "Cutscene SpriteMasks MUST never be disabled");
        Assert(!VitaLowCuts.IsRedundantDecorativeSpriteMask("Sea_2", "0",
            "Witch2Level/InfinityArea (2)/0/Sea_2", false, 1000, -1000),
            "Non-custom-range SpriteMasks MUST never be disabled");

        // 2c. Dense pooled TrailRenderer vertex-distance trim rules.
        float trailTarget;
        Assert(VitaLowCuts.TryPlanTrailMinVertexDistance("Trail",
            "WitchMeteoriteController(Clone)/WitchMeteorite/Animator/Art/Meteorite/Circle/FireBall/Trail",
            0.10f, out trailTarget) && Math.Abs(trailTarget - VitaLowCuts.PooledTrailMinVertexTarget) < 1e-5f,
            "WitchMeteorite FireBall Trail 0.10 -> 0.35");
        Assert(!VitaLowCuts.TryPlanTrailMinVertexDistance("Trail",
            "WitchMeteoriteController(Clone)/WitchMeteorite/Animator/Art/Meteorite/Circle/FireBall/Trail",
            0.35f, out trailTarget),
            "Already-coarse trail is not modified");
        Assert(!VitaLowCuts.TryPlanTrailMinVertexDistance("Trail",
            "Player/Sword/Trail", 0.10f, out trailTarget),
            "Player sword trail MUST stay untouched");

        // 2d. SpriteMask revert symmetry (active-at-cut + inactive-at-revert MUST still re-enable; PR #234 review).
        Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, false, false),
            "SpriteMask cut while active and reverted while parent inactive MUST restore enabled=true");
        Assert(!VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, true, false, false),
            "SpriteMask already re-enabled by game is not touched");

        // 3. Hierarchy name exclusions.
        Assert(VitaLowCuts.IsExcludedHierarchyName("PoisonSmoke(Clone)"), "(Clone) excluded");
        Assert(VitaLowCuts.IsExcludedHierarchyName("ObjectpoolPoint"), "Objectpool excluded");
        Assert(!VitaLowCuts.IsExcludedHierarchyName("BeastLevel_Art"), "Level art root allowed");

        // 4. Particle allowlist & strict exclusions.
        bool isAmb;
        // Ambient decorative allowed when stopAction == None and no exclusions.
        Assert(VitaLowCuts.ShouldCutParticle("Scene_Particle_DustInAir_Particle_Main", "EyesTreeLevel_Effect",
            false, false, false, false, false, true, true, out isAmb) && isAmb,
            "ambient dust should be stopped");
        // Ambient skipped when stopAction != None (cannot revert Disable/Destroy).
        Assert(!VitaLowCuts.ShouldCutParticle("Scene_Particle_DustInAir_Particle_Main", "EyesTreeLevel_Effect",
            false, false, false, false, true, true, true, out isAmb),
            "ambient with stopAction != None must be skipped");
        // Ambient skipped under Fire ancestor (burning hazards).
        Assert(!VitaLowCuts.ShouldCutParticle("LightParticle_", "BloodFireOnGround",
            false, false, true, false, false, true, false, out isAmb),
            "LightParticle under Fire ancestor must not be ambient-stopped");
        // Allowlisted decorative art particle allowed when clean.
        Assert(VitaLowCuts.ShouldCutParticle("Particle System", "BeastLevel_Art",
            false, false, false, false, false, true, true, out isAmb) && !isAmb,
            "art root particle allowlisted");
        Assert(VitaLowCuts.ShouldCutParticle("FloatParticle_Circle", "[LevelProcess]",
            false, false, false, false, false, true, true, out isAmb) && !isAmb,
            "FloatParticle allowlisted");
        // Non-allowlisted combat/hazard particles MUST be skipped even with zero exclusion flags.
        Assert(!VitaLowCuts.ShouldCutParticle("PoisonSmoke", "PlagueRootLevel",
            false, false, false, false, false, true, true, out isAmb),
            "PoisonSmoke must not be allowlisted");
        Assert(!VitaLowCuts.ShouldCutParticle("BloodSlash_Particle", "BeastLevel_GamePlay",
            false, false, false, false, false, true, true, out isAmb),
            "combat BloodSlash_Particle must not be allowlisted");
        Assert(!VitaLowCuts.ShouldCutParticle("DustRound_2", "EyesTreeLevel_GamePlay",
            false, false, false, false, false, true, true, out isAmb),
            "boss DustRound_2 must not be allowlisted");
        Assert(!VitaLowCuts.ShouldCutParticle("AttackHPDrainFX", "GamePlayCore",
            false, false, false, false, false, true, true, out isAmb),
            "Drain substring must not match Rain");
        Assert(!VitaLowCuts.ShouldCutParticle("Particle System", "BeastLevel_GamePlay",
            false, false, false, false, false, true, true, out isAmb),
            "generic gameplay Particle System must not be allowlisted");
        // Any exclusion (component, (Clone)/Objectpool, UI/Canvas, stopAction != None) overrides allowlist.
        Assert(!VitaLowCuts.ShouldCutParticle("DustInAir", "BeastLevel_Art",
            true, false, false, false, false, true, true, out isAmb),
            "excluded component must skip even allowlisted particle");
        Assert(!VitaLowCuts.ShouldCutParticle("DustInAir", "ObjectpoolPoint",
            false, true, false, false, false, true, true, out isAmb),
            "excluded ancestor name must skip even allowlisted particle");
        Assert(!VitaLowCuts.ShouldCutParticle("DustInAir", "BeastLevel_Art",
            false, false, false, true, false, true, true, out isAmb),
            "UI/Canvas must skip");
        Assert(!VitaLowCuts.ShouldCutParticle("DustInAir", "BeastLevel_Art",
            false, false, false, false, true, true, true, out isAmb),
            "stopAction != None must skip allowlisted particle");

        // 4b. ClassifyParticle: Vita undrawable distortion shaders, expanded ambient paths, telegraphs, PoisonSmoke, and pooled bursts.
        Assert(VitaLowCuts.ClassifyParticle(
            "L_Top", "DistortionFX_AroundPilliar", "PlagueRootLevel_Effect",
            "PlagueRootLevel_Effect/DistortionFX_AroundPilliar/L_Top",
            "Legacy Shaders/Particles/Additive", true,
            false, false, false, false, false, false, true, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "Border mist around pillars (even with stopAction=Disable) stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "WaveRain", "SideRain", "PlagueRootLevel_Effect",
            "PlagueRootLevel_Effect/SideRain/WaveRain",
            "Sprites/Default", true,
            false, false, false, false, false, false, false, true,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "SideRain/WaveRain stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System (2)", "Ambience_FX", "Ambience_FX",
            "Ambience_FX/Particle System (2)",
            "Sprites/Default", true,
            false, false, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "Ambience_FX children stop as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System_WaterFall", "ParticleCollection_", "MasterLevel_Art",
            "MasterLevel_Art/RunningWater/Animator/ParticleCollection_/Particle System_WaterFall",
            "Sprites/Default", true,
            false, false, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "_Art RunningWater stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "PlayerTransform", "PlayerTransform",
            "PlayerTransform/Particle System",
            "Sprites/Default", true,
            false, false, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "PlayerTransform ambient dust box stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "Ripple_DistortionFX", "IntoWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/IntoOutWaterFX/IntoWaterFX/Ripple_DistortionFX",
            "Game/Distortion_NamedGrab", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "Undrawable GrabPass distortion shader stops on Vita");

        Assert(VitaLowCuts.ClassifyParticle(
            "Ripple_DistortionFX", "IntoWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/IntoOutWaterFX/IntoWaterFX/Ripple_DistortionFX",
            "Game/Distortion_NamedGrab", false,
            false, true, false, false, false, false, false, false,
            true, false, false) == VitaLowCuts.ParticleCutKind.None,
            "Undrawable GrabPass shader must NOT be StopUndrawable on PC target");

        // 4b2. IsUndrawableVitaParticleMaterial & Particles/Standard Unlit EFFECT_BUMP pure-distortion cuts.
        Assert(VitaLowCuts.IsUndrawableVitaParticleMaterial("Game/Distortion", false, 0f),
            "Game/Distortion always undrawable");
        Assert(VitaLowCuts.IsUndrawableVitaParticleMaterial("Game/Distortion_NamedGrab", false, 0f),
            "Game/Distortion_NamedGrab always undrawable");
        Assert(VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Surface", true, 0f),
            "Particles/Standard Surface with EFFECT_BUMP is undrawable regardless of distortionBlend");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Surface", false, 1f),
            "Particles/Standard Surface without EFFECT_BUMP is not classified undrawable");
        Assert(VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", true, 1f),
            "Particles/Standard Unlit EFFECT_BUMP with _DistortionBlend=1.0 is pure-refraction undrawable");
        Assert(VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", true, 0.999f),
            "Particles/Standard Unlit EFFECT_BUMP at threshold 0.999 is undrawable");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", true, 0.998f),
            "Particles/Standard Unlit EFFECT_BUMP below threshold is drawable");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", true, 0.5f),
            "Particles/Standard Unlit EFFECT_BUMP with _DistortionBlend=0.5 has visible base albedo");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", true, 0f),
            "Particles/Standard Unlit EFFECT_BUMP with _DistortionBlend=0.0 has full base albedo");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Particles/Standard Unlit", false, 1f),
            "Particles/Standard Unlit without EFFECT_BUMP is drawable even if _DistortionBlend=1.0");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial("Sprites/Default", true, 1f),
            "Unrelated shader is not undrawable");
        Assert(!VitaLowCuts.IsUndrawableVitaParticleMaterial(null, true, 1f),
            "Null shader is not undrawable");

        // GhostPrince_Sream/Dostortion (Particles/Standard Unlit, EFFECT_BUMP, _DistortionBlend=1.0) stops on Vita.
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "GhostPrince_Sream/Dostortion pure-distortion particle stops as StopUndrawable on Vita");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", false,
            false, true, false, false, false, false, false, false,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.None,
            "GhostPrince_Sream/Dostortion must NOT stop on PC target");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, true, 0.5f) == VitaLowCuts.ParticleCutKind.None,
            "Partial-blend EFFECT_BUMP (_DistortionBlend=0.5) must NOT stop");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 1f) == VitaLowCuts.ParticleCutKind.None,
            "Particles/Standard Unlit without EFFECT_BUMP must NOT stop");
        Assert(VitaLowCuts.ClassifyParticle(
            "AlcinaByeByeParticle", "BackFromBloodSea", "[Cutscene]",
            "[Cutscene]/BackFromBloodSea/AlcinaByeByeParticle",
            "Particles/Standard Unlit", true,
            false, false, false, false, false, false, true, false,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "Pure-distortion system with stopAction=Disable stops via StopUndrawable (keeps stopAction intact)");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, true,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.HideUndrawableRenderer,
            "Pure-distortion system with SubEmitters hides renderer via HideUndrawableRenderer without stopping sub-emitters");
        Assert(VitaLowCuts.ClassifyParticle(
            "Ripple_DistortionFX", "IntoWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/IntoOutWaterFX/IntoWaterFX/Ripple_DistortionFX",
            "Game/Distortion_NamedGrab", true,
            false, true, false, false, false, false, false, true,
            true, true, true) == VitaLowCuts.ParticleCutKind.HideUndrawableRenderer,
            "Ripple_DistortionFX with SubEmitters hides renderer via HideUndrawableRenderer on Vita");
        Assert(VitaLowCuts.ClassifyParticle(
            "AirDistortion", "FireRipple", "NestlingLevel",
            "NestlingLevel/FireRipple/AirDistortion",
            "Game/Distortion_NamedGrab", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 0f, false, true) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "AirDistortion with EllipseParticleCountControl on self still stops as StopUndrawable on Vita");
        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System LightMask", "FireRipple", "NestlingLevel",
            "NestlingLevel/FireRipple/Particle System LightMask",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 0f, true, true) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "Layer-12 LightMask particle stops when LightMaskCamera is disabled even with EllipseParticleCountControl");
        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System LightMask", "FireRipple", "NestlingLevel",
            "NestlingLevel/FireRipple/Particle System LightMask",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 0f, false, true) == VitaLowCuts.ParticleCutKind.None,
            "Layer-12 LightMask particle stays untouched when LightMaskCamera is active");
        Assert(VitaLowCuts.ClassifyParticle(
            "FireParticle", "FireRipple", "NestlingLevel",
            "NestlingLevel/FireRipple/FireParticle",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 0f, false, true) == VitaLowCuts.ParticleCutKind.None,
            "EllipseParticleCountControl emitter skips static CutBurst (scaled dynamically by ScaleEllipseEmission)");
        Assert(Math.Abs(VitaLowCuts.ScaleEllipseEmissionValue(200f, true) - 70f) < 1e-4f, "ScaleEllipseEmissionValue scales 200 -> 70");
        Assert(Math.Abs(VitaLowCuts.ScaleEllipseEmissionValue(30f, true) - 20f) < 1e-4f, "ScaleEllipseEmissionValue enforces floor 20");
        Assert(Math.Abs(VitaLowCuts.ScaleEllipseEmissionValue(10f, true) - 10f) < 1e-4f, "ScaleEllipseEmissionValue never scales up below floor");
        Assert(Math.Abs(VitaLowCuts.ScaleEllipseEmissionValue(200f, false) - 200f) < 1e-4f, "ScaleEllipseEmissionValue no-op when inactive");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dostortion", "GhostPrince_Sream", "[Boss]",
            "[Boss]/Ghost/Pivot/Animator/Art/GhostPrince_Sream/Dostortion",
            "Particles/Standard Unlit", true,
            false, true, true, false, false, false, false, false,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.None,
            "Pure-distortion system under PoisonSmoke must NOT stop");
        Assert(VitaLowCuts.ClassifyParticle(
            "GlitchLayer3", "EnvironmentEffect", "QueenLevel_Art",
            "QueenLevel_Art/[FX]/EnvironmentEffect/GlitchLayer3",
            "Particles/Standard Unlit", true,
            false, false, false, false, false, true, false, false,
            true, true, true, false, true, 1f) == VitaLowCuts.ParticleCutKind.None,
            "UI/Canvas distortion particle skipped by VitaLowCuts (handled by particles-unlit.frag.cg discard)");
        Assert(VitaLowCuts.ClassifyParticle(
            "HitDistortion", "Overlay", "FX",
            "FX/Overlay/HitDistortion",
            "Particles/Standard Surface", true,
            false, false, false, false, false, false, false, false,
            true, true, true, false, true, 0f) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "Particles/Standard Surface EFFECT_BUMP stops as StopUndrawable on Vita");

        // Telegraphs stay untouched at normal rates, while ultra-high water sprays (>= 500/s) cap cleanly.
        Assert(VitaLowCuts.ClassifyParticle(
            "WaterSplash", "OutWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/IntoOutWaterFX/OutWaterFX/WaterSplash",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 120f) == VitaLowCuts.ParticleCutKind.None,
            "Normal-rate OutWaterFX telegraph stays untouched");

        Assert(VitaLowCuts.ClassifyParticle(
            "WaterSplash", "OutWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/IntoOutWaterFX/OutWaterFX/WaterSplash",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 1400f) == VitaLowCuts.ParticleCutKind.CapHighRateTelegraph,
            "Ultra-high-rate OutWaterFX water spray (1400/s) caps via CapHighRateTelegraph");

        Assert(VitaLowCuts.ClassifyParticle(
            "WaterSplash", "FlyingFish_OutWaterFX", "[Battle]",
            "[Battle]/FlyingFish/FlyingFish_OutWaterFX/WaterSplash",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true, false, false, 0f, 1400f) == VitaLowCuts.ParticleCutKind.CapHighRateTelegraph,
            "Ultra-high-rate FlyingFish_OutWaterFX water spray caps via CapHighRateTelegraph");

        Assert(VitaLowCuts.ClassifyParticle(
            "Ripple_DistortionFX", "FlyingFish_OutWaterFX", "[Battle]",
            "[Battle]/FlyingFish/FlyingFish_OutWaterFX/Ripple_DistortionFX",
            "Game/Distortion_NamedGrab", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "FlyingFish_OutWaterFX undrawable distortion shader stops on Vita while visible splashes stay");

        Assert(VitaLowCuts.ClassifyParticle(
            "Ripple_DistortionFX", "FlyingFish_OutWaterFX", "[Battle]",
            "[Battle]/FlyingFish/FlyingFish_OutWaterFX/Ripple_DistortionFX",
            "Game/Distortion_NamedGrab", true,
            false, true, false, false, false, false, false, true,
            true, true, true) == VitaLowCuts.ParticleCutKind.HideUndrawableRenderer,
            "FlyingFish_OutWaterFX undrawable distortion shader with SubEmitters hides renderer on Vita");

        // Boss bursts (GuardianLevel2 FlowerAttack / FlowerFX / GrabProjectile) & Queen cutscene dust -> CutBurst.
        Assert(VitaLowCuts.ClassifyParticle(
            "PetalBurst", "FlowerAttack_Weapon(Clone)", "ObjectpoolPoint",
            "ObjectpoolPoint/FlowerAttack_Weapon(Clone)/PetalBurst",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "FlowerAttack_Weapon burst uses CutBurst");
        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "FlowerFX_1(Clone)", "ObjectpoolPoint",
            "ObjectpoolPoint/FlowerFX_1(Clone)/Particle System",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "FlowerFX burst uses CutBurst");
        Assert(VitaLowCuts.ClassifyParticle(
            "Trail", "GrabProjectile(Clone)", "ObjectpoolPoint",
            "ObjectpoolPoint/GrabProjectile(Clone)/Trail",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "GrabProjectile burst uses CutBurst");
        Assert(VitaLowCuts.ClassifyParticle(
            "Dust_01", "QueenDisapper", "[Cutscene]",
            "[Cutscene]/QueenDisapper/Dust_01",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "Queen cutscene Dust emitter uses CutBurst");

        // ComputeDistortSpriteArea: inactive zero-scale overlay (BlackMistCircle) falls back to sprite bounds at scale 1.
        Assert(Math.Abs(VitaLowCuts.ComputeDistortSpriteArea(0f, 0f, 20.48f, 20.48f, 0f, 0f, false) - (20.48f * 20.48f)) < 1e-2f,
            "Inactive zero-scale BlackMistCircle falls back to sprite bounds area");
        Assert(VitaLowCuts.ComputeDistortSpriteArea(0f, 0f, 20.48f, 20.48f, 0f, 0f, true) == 0f,
            "Active zero-scale sprite still reports 0 area");
        Assert(Math.Abs(VitaLowCuts.ComputeDistortSpriteArea(0f, 0f, 10f, 5f, -2f, 3f, true) - 300f) < 1e-3f,
            "Zero-bounds active sprite uses sprite * abs(lossyScale)");
        Assert(Math.Abs(VitaLowCuts.ComputeDistortSpriteArea(12f, 8f, 10f, 5f, 1f, 1f, true) - 96f) < 1e-3f,
            "Non-zero renderer bounds uses boundsW * boundsH");

        // PoisonSmoke root drives collider via isPlaying -> NEVER cut; decorative child LittleParticleRound -> CutBurst.
        Assert(VitaLowCuts.ClassifyParticle(
            "PoisonSmoke(Clone)", "ObjectpoolPoint", "ObjectpoolPoint",
            "ObjectpoolPoint/PoisonSmoke(Clone)",
            "Sprites/Default", true,
            false, true, true, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.None,
            "PoisonSmoke root must never be cut");

        Assert(VitaLowCuts.ClassifyParticle(
            "LittleParticleRound (1)", "PoisonSmoke(Clone)", "ObjectpoolPoint",
            "ObjectpoolPoint/PoisonSmoke(Clone)/LittleParticleRound (1)",
            "Sprites/Default", true,
            false, true, true, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "PoisonSmoke decorative LittleParticleRound child uses CutBurst");

        // Pooled combat bursts, blood, poison water bubbles, and boss water wakes use CutBurst.
        Assert(VitaLowCuts.ClassifyParticle(
            "CoverDrip", "IntoWaterSplash(Clone)", "ObjectpoolPoint",
            "ObjectpoolPoint/IntoWaterSplash(Clone)/CoverDrip",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "Pooled IntoWaterSplash/CoverDrip uses CutBurst");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "Mask", "ObjectpoolPoint",
            "ObjectpoolPoint/PoisonWater(Clone)/Animator/Mask/Particle System",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "Pooled PoisonWater bubble emitter uses CutBurst");

        Assert(VitaLowCuts.ClassifyParticle(
            "FX_Blood(Clone)", "ObjectpoolPoint", "ObjectpoolPoint",
            "ObjectpoolPoint/FX_Blood(Clone)",
            "Sprites/Default", true,
            false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "Pooled FX_Blood uses CutBurst");

        // Cosmetic continuous water wakes stop cleanly (Ripple_Line and OutWaterFX telegraphs stay untouched).
        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "MoveOnWaterFX", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/MoveOnWaterFX/Particle System",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "Boss MoveOnWaterFX cosmetic wake stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "MoveSplash_Side", "PlagueBody", "[Battle]",
            "[Battle]/PlagueRootBodyManager_1/PlagueRootBody/Pivot/Animator/Art/PlagueBody/MoveSplash_Side",
            "Particles/Standard Unlit", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "Boss MoveSplash_Side cosmetic wake stops as StopAmbient");

        Assert(VitaLowCuts.ClassifyParticle(
            "Smoke", "Enemy_EyesTree_Scene_SmashOnWallall", "EyesTreeLevel_GamePlay",
            "EyesTreeLevel_GamePlay/EyesTree/Items/TreeRootManager/Roots/TreeRootCore/Pivot/Animator/AttackPart/PointC/FXs/Enemy_EyesTree_Scene_SmashOnWallall/Smoke",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "SmashOnWall burst uses CutBurst");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "FeatherFX", "[Battle]",
            "[Battle]/MasterCore/Pivot/Animator/FXs/FeatherFX/Particle System",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "FeatherFX uses CutBurst");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "InhalationFX", "CultLevel_GamePlay",
            "CultLevel_GamePlay/PriestCore/Pivot/Animator/FXs/InhalationFX/Particle System",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "Priest InhalationFX uses CutBurst (density + NoiseModule off without stopping)");

        Assert(VitaLowCuts.ClassifyParticle(
            "Particle System", "InhalationFX", "CultLevel_GamePlay",
            "CultLevel_GamePlay/PriestCore/Pivot/Animator/FXs/InhalationFX/Particle System",
            "Sprites/Default", true,
            false, true, false, false, false, false, false, false,
            true, true, false) == VitaLowCuts.ParticleCutKind.None,
            "Priest InhalationFX stays untouched when bursts is off");

        Assert(VitaLowCuts.ClassifyParticle(
            "ParticleSystem", "Mask_Left", "(singleton) ApplicationCore",
            "(singleton) ApplicationCore/GamePlayCore(Clone)/Player/UnscaleAction/AimingAction/MaskPivot/MaskAnimator/Left_Offset/Mask_Left/ParticleSystem",
            "2DxFX/AL/Color", true,
            false, true, false, true, false, false, false, false,
            true, true, true, true) == VitaLowCuts.ParticleCutKind.StopUndrawable,
            "AimingAction MaskAnimator ParticleSystem stops when aimMaskDisabled is true");

        Assert(VitaLowCuts.ClassifyParticle(
            "ParticleSystem", "Mask_Left", "(singleton) ApplicationCore",
            "(singleton) ApplicationCore/GamePlayCore(Clone)/Player/UnscaleAction/AimingAction/MaskPivot/MaskAnimator/Left_Offset/Mask_Left/ParticleSystem",
            "2DxFX/AL/Color", true,
            false, true, false, true, false, false, false, false,
            true, true, true, false) == VitaLowCuts.ParticleCutKind.None,
            "AimingAction MaskAnimator ParticleSystem stays untouched when MaskCamera is enabled");

        // Gameplay script components always override every cut kind.
        Assert(VitaLowCuts.ClassifyParticle(
            "FX_Blood(Clone)", "ObjectpoolPoint", "ObjectpoolPoint",
            "ObjectpoolPoint/FX_Blood(Clone)",
            "Sprites/Default", true,
            true, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.None,
            "Gameplay script component always prevents cutting");

        // 5. Glow heuristic & exclusions.
        Assert(VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, false), "decorative Near BlendModes glow hidden");
        Assert(!VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, true), "excluded hierarchy (Clone/Objectpool/actor/Collider2D/HurtFx) must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("AttackFlash", "Default", "BlendModes/SpriteDefault/Grab", "slash",
            true, false, true, 0, false), "BlendModes on Default sorting layer without glow name must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 5, false), "UI layer 5 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("GlowCircle", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 12, false, "PlayerTransform/GlowCircle"), "LightMask layer 12 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("GlobalLight", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 28, false, "DarkRubyLevel/GlobalLight"), "LightMask layer 28 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("GlobalLight", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 29, false, "DarkRubyLevel/GlobalLight"), "LightMask layer 29 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("GlobalLight", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 30, false, "DarkRubyLevel/GlobalLight"), "LightMask layer 30 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("GlobalLight", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, false, "GhostLevel/GlobalLight_Mask/GlobalLight"), "ancestorPath containing 'mask' must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("LightMaskSprite", "Near", "BlendModes/SpriteDefault/Grab", "light_mask",
            true, false, true, 0, false), "mask-named sprite must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("LightParticle", "Near", "BlendModes/ParticleDefault/Grab", "",
            false, true, false, 0, false), "ParticleSystemRenderer must NOT hide as glow");
        // Focus Aiming aim-ui overlay must continue updating while aimGo is active even after the 1-frame aimCamActive edge pulse.
        Assert(VitaLowCuts.ShouldUpdateAimUiOverlay(true, true, 0f, 0f, false), "aim-ui updates on aimCamActive edge pulse");
        Assert(VitaLowCuts.ShouldUpdateAimUiOverlay(true, false, 0f, 0f, true), "aim-ui updates while cached aimGo is active even when alphas are still 0");
        Assert(VitaLowCuts.ShouldUpdateAimUiOverlay(true, false, 0.5f, 0f, false), "aim-ui updates to fade/hide while lastAlphaL > 0");
        Assert(VitaLowCuts.ShouldUpdateAimUiOverlay(true, false, 0f, 0.5f, false), "aim-ui updates to fade/hide while lastAlphaR > 0");
        Assert(!VitaLowCuts.ShouldUpdateAimUiOverlay(true, false, 0f, 0f, false), "aim-ui idle when not aiming and alphas are 0");
        Assert(!VitaLowCuts.ShouldUpdateAimUiOverlay(false, true, 0.5f, 0.5f, true), "aim-ui never updates when aimUi is off");
        // Magic gate / barrier BMOverlay lights stay visible while ambient room/combat lights still hide.
        Assert(!VitaLowCuts.ShouldHideGlow("light", "Near", "BlendModes/SpriteDefault/Grab", "512light_fade_circle",
            true, false, true, 0, false, "MagicLockDoor/Barrier/WallSprite/light"),
            "MagicLockDoor Barrier purple BMOverlay light must stay visible");
        Assert(!VitaLowCuts.ShouldHideGlow("light", "Effect", "BlendModes/SpriteDefault/Grab", "512light_fade_circle",
            true, false, true, 0, false, "[Area_Logic]/MagicLockDoor2/Barrier/WallSprite/light"),
            "Garden Effect-layer MagicLockDoor Barrier light must stay visible");
        Assert(!VitaLowCuts.ShouldHideGlow("light", "Near", "BlendModes/SpriteDefault/Grab", "512light_fade_circle",
            true, false, true, 0, false, "Church/Sanctuary/InAreaObjects/Sanctuary_Art/AllDays/All_Night/MagicDoorFrameFX/light"),
            "MagicDoorFrameFX purple BMOverlay light must stay visible");
        Assert(VitaLowCuts.ShouldHideGlow("light (6)", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, false, "BeastLevel_Art/Lights/Floor/light (6)"),
            "BeastLevel ambient floor light must still hide");
        Assert(VitaLowCuts.ShouldHideGlow("light (6)", "Near", "BlendModes/SpriteDefault/Grab", "512light_fade1",
            true, false, true, 0, false, "Garden_Art/Lights/Floor/light (6)"),
            "Garden ambient floor light must still hide");

        // 6. Revert symmetry (never force on renderers disabled by game or already re-enabled by game).
        Assert(VitaLowCuts.ShouldRestoreOnRevert(true, false, true), "restore renderer we disabled while still active");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(true, true, true), "do not touch renderer game turned back on");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(true, false, false), "do not force on renderer whose GO was deactivated");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(false, false, true), "do not restore renderer we did not disable");
        // Inactive glow disable & revert: restores originally-enabled inactive renderers even if GO is still inactive,
        // while never enabling originally-disabled renderers (trackedDisabledByUs == false) or re-enabled ones.
        Assert(VitaLowCuts.ShouldRestoreOnRevert(true, false, false, true), "restore inactive glow renderer disabled by us");
        Assert(VitaLowCuts.ShouldRestoreOnRevert(true, false, true, true), "restore inactive glow renderer that later activated");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(true, true, false, true), "do not touch inactive glow game re-enabled");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(false, false, false, true), "never enable originally-disabled inactive renderer");
        // Tracked behaviours (BlendModeEffect, LightFlash, light-mask SortOrderSetterParticle):
        // restore cleanly across all 4 (activeAtCut, activeAtRevert) combinations while respecting game re-enable.
        foreach (bool activeAtCut in new[] { true, false })
        {
            foreach (bool activeAtRevert in new[] { true, false })
            {
                Assert(VitaLowCuts.ShouldRestoreTrackedBehaviourOnRevert(true, false),
                    "RevertLightState/RevertLow restores SortOrderSetterParticle for activeAtCut=" + activeAtCut + " activeAtRevert=" + activeAtRevert);
                Assert(!VitaLowCuts.ShouldRestoreTrackedBehaviourOnRevert(true, true),
                    "RevertLightState/RevertLow skips already-enabled SortOrderSetterParticle for activeAtCut=" + activeAtCut + " activeAtRevert=" + activeAtRevert);
                Assert(!VitaLowCuts.ShouldRestoreTrackedBehaviourOnRevert(false, false),
                    "RevertLightState/RevertLow never enables untracked behaviour for activeAtCut=" + activeAtCut + " activeAtRevert=" + activeAtRevert);
            }
        }

        // 4c. AirDirstortion+FireParticle ambient LightParticle* / LigjtParticle* stop while real fire hazards stay protected.
        Assert(!VitaLowCuts.IsGameplayFireAncestorName("AirDirstortion+FireParticle"), "AirDirstortion+FireParticle is ambient container");
        Assert(!VitaLowCuts.IsGameplayFireAncestorName("AirDistortion+FireParticle"), "AirDistortion+FireParticle is ambient container");
        Assert(VitaLowCuts.IsGameplayFireAncestorName("BloodFireOnGround"), "BloodFireOnGround is gameplay fire ancestor");
        Assert(VitaLowCuts.IsGameplayFireAncestorName("FireWall"), "FireWall is gameplay fire ancestor");
        Assert(VitaLowCuts.IsGameplayFireAncestorName("CandleFire"), "CandleFire is gameplay fire ancestor");
        foreach (string lp in new[] { "LightParticle_LeftConner", "LigjtParticle_BackConner", "LightParticle_RightConner", "LightParticle_AllScene" })
        {
            string p = "Phase_Second/AirDirstortion+FireParticle/" + lp;
            Assert(VitaLowCuts.ClassifyParticle(
                lp, "AirDirstortion+FireParticle", "Phase_Second", p,
                "Shader Graphs/Fire_BakedNoise", true,
                false, false, false, false, false, false, false, false,
                true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
                lp + " under AirDirstortion+FireParticle stops as StopAmbient");
            Assert(VitaLowCuts.ClassifyParticle(
                lp, "AirDirstortion+FireParticle", "Phase_Second", p,
                "Shader Graphs/Fire_BakedNoise", true,
                false, false, false, false, true, false, false, false,
                true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
                lp + " under AirDirstortion+FireParticle stops even if caller passed hasFireAncestor=true");
        }
        Assert(VitaLowCuts.ClassifyParticle(
            "LightParticle_", "BloodFireOnGround", "BloodFireOnGround",
            "BloodFireOnGround/LightParticle_",
            "Shader Graphs/Fire_BakedNoise", true,
            false, false, false, false, true, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.None,
            "Real gameplay hazard BloodFireOnGround/LightParticle_ stays protected");
        Assert(VitaLowCuts.ClassifyParticle(
            "LightParticle_", "CandleFire", "Scene_Art",
            "Scene_Art/CandleFire/LightParticle_",
            "Shader Graphs/Fire_BakedNoise", true,
            false, false, false, false, true, false, false, false,
            true, false, false) == VitaLowCuts.ParticleCutKind.None,
            "CandleFire/LightParticle_ stays protected from ambient stop");

        // 4d. TransitionObj/MaskCamera/DecParticle caps to single particle (maxParticles 3 -> 1).
        Assert(VitaLowCuts.ClassifyParticle(
            "DecParticle", "MaskCamera", "[NPC]",
            "[NPC]/MemoryEntrance_FirstRun/TriggerMemoryCutScene_DefaultOff/TransitionObj/MaskCamera/DecParticle",
            "AllIn1SpriteShader/AllIn1SpriteShader", true,
            false, false, false, false, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CapSingle,
            "TransitionObj/MaskCamera/DecParticle uses CapSingle");
        Assert(VitaLowCuts.ClassifyParticle(
            "DecParticle", "MaskCamera", "[NPC]",
            "[NPC]/MemoryEntrance_FirstRun/TriggerMemoryCutScene_DefaultOff/TransitionObj/MaskCamera/DecParticle",
            "AllIn1SpriteShader/AllIn1SpriteShader", true,
            false, false, false, false, false, false, false, false,
            true, false, false) == VitaLowCuts.ParticleCutKind.None,
            "TransitionObj/MaskCamera/DecParticle stays untouched when particles cut is off");

        // 6c2. mask-wave Sprites/Default swap & TransitionObj/MaskCamera 2-frame throttle.
        Assert(VitaLowCuts.ShouldSwapMaskWaveToSpritesDefault(true, 1f, 1f, 1f, 1f, 1f),
            "Distortion_ForAirTwist with fade=1 white color swaps to Sprites/Default");
        Assert(!VitaLowCuts.ShouldSwapMaskWaveToSpritesDefault(false, 1f, 1f, 1f, 1f, 1f),
            "Missing Sprites/Default shader keeps Distortion shader");
        Assert(!VitaLowCuts.ShouldSwapMaskWaveToSpritesDefault(true, 0.5f, 1f, 1f, 1f, 1f),
            "Non-1 _SpriteFade does not swap to Sprites/Default");
        Assert(!VitaLowCuts.ShouldSwapMaskWaveToSpritesDefault(true, 1f, 0.5f, 1f, 1f, 1f),
            "Non-white _Color does not swap to Sprites/Default");
        int tmStart = -1;
        Assert(VitaLowCuts.ShouldDrawTransitionMaskCamera(10, ref tmStart, false) && tmStart == -1,
            "Inactive TransitionObj/MaskCamera keeps enabled=true and resets start");
        Assert(VitaLowCuts.ShouldDrawTransitionMaskCamera(100, ref tmStart, true) && tmStart == 100,
            "First active frame of TransitionObj/MaskCamera ALWAYS renders");
        Assert(!VitaLowCuts.ShouldDrawTransitionMaskCamera(101, ref tmStart, true),
            "Second active frame of TransitionObj/MaskCamera skips");
        Assert(VitaLowCuts.ShouldDrawTransitionMaskCamera(102, ref tmStart, true),
            "Third active frame of TransitionObj/MaskCamera renders");
        Assert(VitaLowCuts.ShouldDrawTransitionMaskCamera(103, ref tmStart, false) && tmStart == -1,
            "Deactivating TransitionObj/MaskCamera resets for next transition");
        Assert(VitaLowCuts.ShouldDrawTransitionMaskCamera(205, ref tmStart, true) && tmStart == 205,
            "Next TransitionObj activation ALWAYS renders on its first active frame");

        // 6a. Stopped particle renderer revert symmetry (inactive-at-scan emitters like GhostPrince_Sream/Dostortion).
        Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, false, true),
            "inactive-at-cut particle renderer restores on A/B revert while still inactive");
        Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, true, true),
            "inactive-at-cut particle renderer restores on A/B revert after activation");
        Assert(!VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, true, false, true),
            "inactive-at-cut particle renderer already re-enabled by game is untouched");
        Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, false, false),
            "active-at-cut particle renderer later deactivated/returned to pool before revert restores cleanly");
        Assert(VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(true, false, true, false),
            "active-at-cut particle renderer still active restores on revert");
        Assert(!VitaLowCuts.ShouldRestoreStoppedRendererOnRevert(false, false, false, true),
            "untracked particle renderer is never restored");

        // 6b. "distort": large AllIn1 DISTORT_ON scene overlays only (view 143 u^2 ~ PlagueRoot's 4.48 ortho at 16:9).
        VitaLowCuts.PresetConfig dcfg;
        Assert(VitaLowCuts.TryParsePreset("distort", out dcfg) && dcfg.Distort && dcfg.PartsText == "distort", "Parse distort");
        Assert(VitaLowCuts.TryParsePreset("static-distort", out dcfg) && dcfg.Distort, "Parse static-distort alias");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out dcfg) && !dcfg.Distort, "glow,ambient keeps distortion");
        Assert(VitaLowCuts.TryParsePreset("slice-water", out dcfg) && dcfg.SliceWater && dcfg.PartsText == "slice-water",
            "Parse slice-water");
        Assert(VitaLowCuts.TryParsePreset("on", out dcfg) && dcfg.SliceWater && dcfg.Distort, "on has slice-water");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out dcfg) && !dcfg.SliceWater, "glow,ambient keeps slice water");
        Assert(VitaLowCuts.TryParsePreset("mask-wave", out dcfg) && dcfg.MaskWave && dcfg.PartsText == "mask-wave",
            "Parse mask-wave");
        Assert(VitaLowCuts.TryParsePreset("on", out dcfg) && dcfg.MaskWave, "on has mask-wave");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out dcfg) && !dcfg.MaskWave, "glow,ambient keeps the masks' wave");
        // 6c. "mask-wave": only distortion lights drawn into masks, never one the main camera draws.
        Assert(VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/Distortion", true, false, 1f, false),
            "mask-only light loses its wave");
        Assert(!VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/Distortion", true, true, 1f, false),
            "main-camera distortion keeps its wave");
        Assert(!VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/Distortion", true, false, 1f, true),
            "a material a main-camera renderer also uses keeps its wave");
        Assert(!VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/Distortion", false, false, 1f, false),
            "no main camera: nothing is cut");
        Assert(!VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/Distortion", true, false, 0f, false),
            "already undistorted: nothing to cut");
        Assert(!VitaLowCuts.ShouldCutMaskWave("2DxFX_Extra_Shaders/RoarDistortion", true, false, 1f, false),
            "other distortion shaders are untouched");
        const float view = 143f;
        Assert(VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "PlagueRootLevel_Underwater", "PlagueRootLevel_Art/PlagueRootLevel_Underwater", 0, false, true),
            "full-screen underwater layer goes static");
        Assert(VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 25f, view,
            "Darken_UnderPlatform (2)", "PlagueRootLevel_Effect/Darken/Darken_UnderPlatform (2)", 0, false, true),
            "17% dark under-platform blur goes static");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 10f, view,
            "Water_Ripple", "Level_Effect/Water_Ripple", 0, false, true), "small sprite (<10% of the view) keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", false, 792f, view,
            "Back", "Level_Art/Back", 0, false, true), "no DISTORT_ON: nothing to do");
        Assert(!VitaLowCuts.ShouldStaticDistort("2DxFX_Extra_Shaders/Distortion", true, 792f, view,
            "Back", "Level_Art/Back", 0, false, true), "other shaders untouched");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "Barrier", "Boss/Barrier", 0, true, true), "actors, pools, colliders keep distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShaderUiMask", true, 792f, view,
            "Frame", "Canvas/Frame", 5, false, true), "UI layer keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "AttackWarning", "Level_Effect/AttackWarning", 0, false, true), "warnings keep distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "PoisonWater", "Level_Effect/PoisonWater", 4, false, false), "sprites only a mask camera draws keep distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "PoisonWater_Mask", "Level_Effect/PoisonWater_Mask", 0, false, true), "mask sprites keep distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "PoisonWater_Mask", "WaterDecMask/PoisonWater_Mask", 0, false, true, null, true),
            "mask-named sprite keeps distortion even under a SpriteMask parent");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "WaterColor_2", "[Cutscene]/LyingOnBloodSeaCutscene_DOff/Ruby_RedSea/WaterDecMask/WaterColor_2",
            0, false, true, "WaterGround_R_Color2", false),
            "non-SpriteMask mask ancestor still excluded");
        Assert(VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "WaterColor_2", "[Cutscene]/LyingOnBloodSeaCutscene_DOff/Ruby_RedSea/WaterDecMask/WaterColor_2",
            0, false, true, "WaterGround_R_Color2", true),
            "Layer-0 WaterColor_2 under Unity SpriteMask WaterDecMask goes static");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "LightMask_Sprite_White", "TransitionObj/MaskCamera/LightMask_Sprite_White", 27, false, true, "MemoryTransitionMat", true),
            "Layer 27 MaskCamera stays excluded even if flag were set");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "Crystal", "Dimon/Pivot/Animator/Art/CrystalBrokeInMask/Animator/Crystal", 15, false, true, "Focus_MiddleCrystal_Shine", false),
            "CrystalBrokeInMask without SpriteMask stays excluded");

        // 6b3. PlanStaticDistortKeywords: strips DISTORT_ON + Cg-unimplemented & dead-dependent keywords,
        //      and rejects the 5 combinations that would silently upgrade to an unrequested implemented effect.
        string[] dis;
        Assert(VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "ATLAS_ON" }, out dis) &&
            dis.Length == 4,
            "Ruby_InWater strips DISTORT_ON + WAVEUV_ON + ROUNDWAVEUV_ON + dead ATLAS_ON to plain variant");
        Assert(VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "OUTBASE_ON", "ONLYOUTLINE_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "OUTDIST_ON", "OUTBASEPIXELPERF_ON", "ATLAS_ON" }, out dis) &&
            dis.Length == 5,
            "Ruby_InWater_OutLine (OutLine_R) strips DISTORT_ON + unimpl + dead ATLAS_ON, keeping OUTBASE/ONLYOUTLINE/PIXELPERF");
        Assert(VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "FADE_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "ATLAS_ON" }, out dis) &&
            dis.Length == 3,
            "WaterColor_2 strips DISTORT_ON + WAVEUV_ON + ROUNDWAVEUV_ON, keeping FADE_ON + ATLAS_ON");
        Assert(VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "BLUR_ON", "BLURISHD_ON", "GLITCH_ON", "DISTORT_ON" }, out dis) &&
            dis.Length == 3,
            "Mira_InfiniteCorridor strips DISTORT_ON + BLUR_ON + BLURISHD_ON, keeping GLITCH_ON");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "OUTBASE_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "OUTDIST_ON", "OUTBASEPIXELPERF_ON", "ATLAS_ON" }, out dis),
            "Ruby_InWater_OutLine (OutLine_W without ONLYOUTLINE_ON) skipped to avoid accidental ONLYOUTLINE_ON upgrade");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "FADE_ON", "DISTORT_ON" }, out dis),
            "FADE_ON+DISTORT_ON skipped to avoid accidental GLOW_ON upgrade");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "GLITCH_ON", "DISTORT_ON", "BLURISHD_ON", "ATLAS_ON" }, out dis),
            "GLITCH_ON+ATLAS_ON+DISTORT_ON skipped to avoid accidental GLOW_ON upgrade");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "GLOW_ON", "GLITCH_ON", "DOODLE_ON", "DISTORT_ON", "OUTBASE8DIR_ON", "BLURISHD_ON" }, out dis),
            "GLOW_ON+GLITCH_ON+DISTORT_ON skipped to avoid accidental COLORRAMP_ON upgrade");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "GRADIENT_ON", "BLUR_ON", "GLITCH_ON", "DISTORT_ON", "BLURISHD_ON" }, out dis),
            "GRADIENT_ON+GLITCH_ON+DISTORT_ON skipped to avoid accidental GRADIENT2COL_ON upgrade");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "FADE_ON", "INNEROUTLINE_ON", "DISTORT_ON", "ATLAS_ON" }, out dis),
            "Memory4_AlcinaWatcher (FADE_ON+INNEROUTLINE_ON+ATLAS_ON+DISTORT_ON) skipped because no DISTORT_ON-free variant exists");
        Assert(!VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "FADE_ON", "GREYSCALE_ON", "INNEROUTLINE_ON", "DISTORT_ON", "ATLAS_ON" }, out dis),
            "Burnt_Grayscale skipped because no DISTORT_ON-free variant exists");
        Assert(VitaLowCuts.PlanStaticDistortKeywords(
            new string[] { "FADE_ON", "GREYSCALE_ON", "CHROMABERR_ON", "GLITCH_ON", "DISTORT_ON" }, out dis) &&
            dis.Length == 1,
            "FADE_ON+GREYSCALE_ON+CHROMABERR_ON+GLITCH_ON+DISTORT_ON accepted (exact DISTORT_ON-free variant exists)");
        Assert(VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 70f, view,
            "Garden_Ash_Burt", "[MemoryArea]/Plot_InteractItem (3)_DefaultOff/Characters_OnPlace/Garden_Ash/Garden_Ash_Burt",
            7, false, true, "Burnt_Grayscale"), "Cut3 inactive burnt ash overlay goes static");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "LightMask_Sprite_White", "TransitionObj/MaskCamera/LightMask_Sprite_White", 27, false, true, "MemoryTransitionMat"),
            "Layer 27 MemoryTransitionMat keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "TransitionSprite", "TransitionObj/TransitionSprite", 0, false, true, "MemoryTransitionMat"),
            "MemoryTransitionMat keeps distortion even on layer 0");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "FirstDoor", "Sanctuary_Art/AllDays/Day1/BlockedDoor_MagicDoor/FirstDoor", 0, false, true, "DoorBarrier_HideEffect"),
            "DoorBarrier_HideEffect keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "WallSprite", "[Area_Logic]/MagicLockDoor2/Barrier/WallSprite", 0, false, true, "DoorBarrier_HideEffect_LineGlow"),
            "DoorBarrier_HideEffect_LineGlow keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "MagicDoorFrameFX2", "[Area_Logic]/MagicDoorFrameFX2", 0, false, true, "DoorBarrier_HideEffect_LineGlow_OnlyFrmaeLine"),
            "MagicDoorFrameFX keeps distortion");
        Assert(!VitaLowCuts.ShouldStaticDistort("AllIn1SpriteShader/AllIn1SpriteShader", true, 792f, view,
            "MainDoorSprite", "[Area_Logic]/MagicLockDoor2/Barrier/WallSprite/MainDoorSprite", 0, false, true, "DoorBarrier_InnerOne"),
            "DoorBarrier_InnerOne keeps distortion");
        Assert(VitaLowCuts.ShouldRestoreMaterialOnRevert(true), "revert restores our copy");
        Assert(!VitaLowCuts.ShouldRestoreMaterialOnRevert(false), "revert leaves a material the game set");

        // 6b2. "distort" shared-material aggregate group rule (e.g. Memory4_AlcinaWatcher 136 sprites / 30.7% view,
        //      Mira_InfiniteCorridor 84 sprites / 93.8% view) while respecting all existing exclusions.
        Assert(VitaLowCuts.IsStaticDistortEligible("AllIn1SpriteShader/AllIn1SpriteShader", true,
            "EyeSprite", "[MemoryArea]/Memory_Collect_DefaultOff/[Cutscene]/Memory4_Cut1_Cutscene_DefaultOff/AlcinaEyes_Collect_DefaultOff/Collect1/SpellEye/Animator/EyeSprite",
            0, false, true, "Memory4_AlcinaWatcher"), "AlcinaWatcher eye sprite is distort-eligible");
        Assert(VitaLowCuts.IsStaticDistortEligible("AllIn1SpriteShader/AllIn1SpriteShader", true,
            "Mira", "[PuzzleMirrorRoom]/MirrorMaze_DefaultOff/[InteractItem]/5_Room_doff/Mirror/Final_Mirror_F/MirrorCore/ScaryMira/Mira",
            0, false, true, "Mira_InfiniteCorridor"), "Mira_InfiniteCorridor sprite is distort-eligible");
        Assert(!VitaLowCuts.IsStaticDistortEligible("AllIn1SpriteShader/AllIn1SpriteShader", true,
            "TransitionSprite", "TransitionObj/TransitionSprite", 0, false, true, "MemoryTransitionMat"),
            "MemoryTransitionMat remains excluded from group distort");
        Assert(!VitaLowCuts.IsStaticDistortEligible("AllIn1SpriteShader/AllIn1SpriteShader", true,
            "WallSprite", "[Area_Logic]/MagicLockDoor2/Barrier/WallSprite", 0, false, true, "DoorBarrier_HideEffect"),
            "DoorBarrier remains excluded from group distort");
        Assert(VitaLowCuts.ShouldStaticDistortGroup(136, 66.0f, 215.1f), "136 AlcinaWatcher sprites (30.7% view) trigger group static-distort");
        Assert(VitaLowCuts.ShouldStaticDistortGroup(84, 201.9f, 215.1f), "84 Mira_InfiniteCorridor sprites (93.8% view) trigger group static-distort");
        Assert(!VitaLowCuts.ShouldStaticDistortGroup(7, 80.0f, 215.1f), "fewer than 8 sprites do not trigger group rule");
        Assert(!VitaLowCuts.ShouldStaticDistortGroup(20, 40.0f, 215.1f), "total area below 25% of view does not trigger group rule");
        Assert(!VitaLowCuts.ShouldStaticDistortGroup(20, 80.0f, 0f), "zero viewArea rejected");

        // 6d. "overlay-cull": skip layers covered by a strictly higher-depth, same-framing screen-space overlay camera.
        Assert(VitaLowCuts.TryParsePreset("overlay-cull", out dcfg) && dcfg.OverlayCull && dcfg.PartsText == "overlay-cull",
            "Parse overlay-cull");
        Assert(VitaLowCuts.TryParsePreset("on", out dcfg) && dcfg.OverlayCull, "on has overlay-cull");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out dcfg) && !dcfg.OverlayCull, "glow,ambient disables overlay-cull");
        int mainMask = (1 << 0) | (1 << 7) | (1 << 8) | (1 << 9);
        int cut3OverlayMask = (1 << 5) | (1 << 8) | (1 << 9);
        // Cut3 PlayerCamera_1 (depth 0 > -1, layers 5|8|9) skips layers 8|9 on Main Camera (never layer 5 or 0).
        int skip = VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, -9.48f, 3.92f, 0f, 0f, 1f, 1f,
            false, true, false, cut3OverlayMask, 0f, 0f, -9.48f, 3.92f, 0f, 0f, 1f, 1f);
        Assert(skip == ((1 << 8) | (1 << 9)), "Cut3 PlayerCamera_1 skips L8|L9 on Main Camera, got " + skip);
        // Equal-depth camera (Camera_OnlyPlayer depth -1 == -1) is NOT skipped here (handled by SkipRenderersCoveredByOverlayCamera).
        Assert(VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, 0f, 4.6f, 0f, 0f, 1f, 1f,
            false, true, false, (1 << 7) | (1 << 8) | (1 << 9), -1f, 0f, 0f, 4.6f, 0f, 0f, 1f, 1f) == 0,
            "equal-depth overlay camera not skipped");
        // Overlay rendering Layer 0 (BGReflectionCamera) or clearing color or rendering to RT or mismatched pos/size is rejected.
        Assert(VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, 0f, 5f, 0f, 0f, 1f, 1f,
            false, true, false, (1 << 0) | (1 << 9), 0f, 0f, 0f, 5f, 0f, 0f, 1f, 1f) == 0,
            "overlay with Layer 0 rejected");
        Assert(VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, 0f, 5f, 0f, 0f, 1f, 1f,
            false, true, true, cut3OverlayMask, 0f, 0f, 0f, 5f, 0f, 0f, 1f, 1f) == 0,
            "color-clearing overlay rejected");
        Assert(VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, 0f, 5f, 0f, 0f, 1f, 1f,
            true, true, false, cut3OverlayMask, 0f, 0f, 0f, 5f, 0f, 0f, 1f, 1f) == 0,
            "render-texture overlay rejected");
        Assert(VitaLowCuts.ComputeCoveredOverlayLayerMask(
            false, true, mainMask, -1f, 0f, 0f, 5f, 0f, 0f, 1f, 1f,
            false, true, false, cut3OverlayMask, 0f, 2f, 0f, 5f, 0f, 0f, 1f, 1f) == 0,
            "different-position overlay rejected");

        // 6e. "mesh-particles": low-poly extrudedSurface1 substitute + per-system triangle-budget emission cap.
        Assert(VitaLowCuts.TryParsePreset("mesh-particles", out dcfg) && dcfg.MeshParticles && !dcfg.Glow && dcfg.PartsText == "mesh-particles",
            "Parse mesh-particles");
        Assert(VitaLowCuts.TryParsePreset("mesh-ps", out dcfg) && dcfg.MeshParticles, "Parse mesh-ps alias");
        Assert(VitaLowCuts.TryParsePreset("on", out dcfg) && dcfg.MeshParticles, "on has mesh-particles");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out dcfg) && !dcfg.MeshParticles, "glow,ambient disables mesh-particles");

        Assert(VitaLowCuts.ShouldReplaceSwirlParticleMesh("extrudedSurface1", 612), "extrudedSurface1 (612v) is replaced");
        Assert(!VitaLowCuts.ShouldReplaceSwirlParticleMesh("extrudedSurface1", 68), "already low-poly mesh is not replaced");
        Assert(!VitaLowCuts.ShouldReplaceSwirlParticleMesh("ShellQuad", 293), "ShellQuad cone is not replaced by swirl ribbon");
        Assert(!VitaLowCuts.ShouldReplaceSwirlParticleMesh("Twist2", 68), "Twist2 is not replaced");
        Assert(!VitaLowCuts.ShouldReplaceSwirlParticleMesh("Cube", 24), "Cube is not replaced");
        Assert(!VitaLowCuts.ShouldReplaceSwirlParticleMesh(null, 612), "null mesh name rejected");
        Assert(VitaLowCuts.ShouldRestoreMeshOnRevert(true), "revert restores our substitute mesh");
        Assert(!VitaLowCuts.ShouldRestoreMeshOnRevert(false), "revert leaves a mesh the game replaced");

        // Triangle-budget emission cap math.
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(60f, 96) == 10, "WindSwirl (60 live x 96t) caps to 10 live");
        Assert(Math.Abs(VitaLowCuts.ComputeMeshParticleRateScale(60f, 96) - (10f / 60f)) < 1e-4f, "WindSwirl rate scale = 10/60");
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(120f, 96) == 10, "TornadoEffectInside (120 live x 96t) caps to 10 live");
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(4f, 96) == 0, "Projectile (4 live x 96t = 384t) stays uncapped");
        Assert(VitaLowCuts.ComputeMeshParticleRateScale(4f, 96) == 1f, "Projectile rate scale = 1");
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(20f, 500) == 8, "Generic 500-tri high-rate system caps to minLive=8");
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(4f, 500) == 0, "Low-live system below minLive is never scaled up");
        Assert(VitaLowCuts.ComputeMeshParticleTargetLive(0f, 96) == 0, "Zero live returns 0");

        // Procedural low-poly extrudedSurface1 geometry validation (exact production generator).
        float[] posXyz;
        float[] uvXy;
        int[] tris;
        VitaLowCuts.BuildExtrudedSurface1LowPolyData(out posXyz, out uvXy, out tris);
        Assert(posXyz.Length == VitaLowCuts.SwirlLowPolyVertexCount * 3 && VitaLowCuts.SwirlLowPolyVertexCount == 68,
            "68 vertices generated");
        Assert(uvXy.Length == VitaLowCuts.SwirlLowPolyVertexCount * 2, "68 UVs generated");
        Assert(tris.Length == VitaLowCuts.SwirlLowPolyTriangleCount * 3 && VitaLowCuts.SwirlLowPolyTriangleCount == 96,
            "96 triangles generated");
        float minX = 1e9f, maxX = -1e9f, minY = 1e9f, maxY = -1e9f, minZ = 1e9f, maxZ = -1e9f;
        float minU = 1e9f, maxU = -1e9f, minV = 1e9f, maxV = -1e9f;
        for (int i = 0; i < VitaLowCuts.SwirlLowPolyVertexCount; i++)
        {
            float x = posXyz[i * 3], y = posXyz[i * 3 + 1], z = posXyz[i * 3 + 2];
            if (x < minX) minX = x; if (x > maxX) maxX = x;
            if (y < minY) minY = y; if (y > maxY) maxY = y;
            if (z < minZ) minZ = z; if (z > maxZ) maxZ = z;
            float u = uvXy[i * 2], v = uvXy[i * 2 + 1];
            if (u < minU) minU = u; if (u > maxU) maxU = u;
            if (v < minV) minV = v; if (v > maxV) maxV = v;
        }
        Assert(minX < -0.050f && maxX > 0.055f, "X bounds match extrudedSurface1");
        Assert(minY < -0.005f && maxY > 0.040f, "Y bounds match extrudedSurface1");
        Assert(minZ < -0.055f && maxZ > 0.055f, "Z bounds match extrudedSurface1");
        Assert(Math.Abs(minU) < 1e-5f && Math.Abs(maxU - 1f) < 1e-5f, "U spans [0, 1]");
        Assert(Math.Abs(minV) < 1e-5f && Math.Abs(maxV - 1f) < 1e-5f, "V spans [0, 1]");
        for (int t = 0; t < VitaLowCuts.SwirlLowPolyTriangleCount; t++)
        {
            int ia = tris[t * 3], ib = tris[t * 3 + 1], ic = tris[t * 3 + 2];
            Assert(ia >= 0 && ia < 68 && ib >= 0 && ib < 68 && ic >= 0 && ic < 68, "triangle index in range");
            float ax = posXyz[ia * 3], ay = posXyz[ia * 3 + 1], az = posXyz[ia * 3 + 2];
            float abx = posXyz[ib * 3] - ax, aby = posXyz[ib * 3 + 1] - ay, abz = posXyz[ib * 3 + 2] - az;
            float acx = posXyz[ic * 3] - ax, acy = posXyz[ic * 3 + 1] - ay, acz = posXyz[ic * 3 + 2] - az;
            float crx = aby * acz - abz * acy;
            float cry = abz * acx - abx * acz;
            float crz = abx * acy - aby * acx;
            double area = 0.5 * Math.Sqrt((double)crx * crx + (double)cry * cry + (double)crz * crz);
            Assert(area > 1e-6, "non-degenerate triangle " + t);
            float cx = (ax + posXyz[ib * 3] + posXyz[ic * 3]) / 3f;
            float cz = (az + posXyz[ib * 3 + 2] + posXyz[ic * 3 + 2]) / 3f;
            Assert((crx * cx + crz * cz) > 0f || cry > 0f, "outward/upward winding on triangle " + t);
        }

        // 6f. Ghost P2 pooled fire & arrow particle rules:
        Assert(VitaLowCuts.ClassifyParticle(
            "LightParticle_", "FireOnGround(Clone)", "LevelManager",
            "LevelManager/ObjectpoolPoint/FireOnGround(Clone)/LightParticle_",
            "Shader Graphs/Fire_BakedNoise", true, false, true, false, true, true, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "FireOnGround LightParticle_ stopped under bursts");
        Assert(VitaLowCuts.ClassifyParticle(
            "LightParticle_", "FireOnGroundNoEndTime", "LevelManager",
            "LevelManager/ObjectpoolPoint/RandomDownArrow(Clone)/Animator/FX/FireOnGroundNoEndTime/LightParticle_",
            "Shader Graphs/Fire_BakedNoise", true, false, true, false, true, true, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.StopAmbient,
            "RandomDownArrow embedded FireOnGroundNoEndTime LightParticle_ stopped");
        Assert(VitaLowCuts.ClassifyParticle(
            "BurntOnGroundFX", "FireOnGround(Clone)", "LevelManager",
            "LevelManager/ObjectpoolPoint/FireOnGround(Clone)/BurntOnGroundFX",
            "Particles/Standard Unlit", true, false, true, false, true, true, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CapShortBurnt,
            "FireOnGround BurntOnGroundFX capped + lifetime trimmed");
        Assert(VitaLowCuts.ClassifyParticle(
            "Smoke", "Carmot_ArrowOnGround", "LevelManager",
            "LevelManager/ObjectpoolPoint/RandomDownArrow(Clone)/Animator/Art/Carmot_ArrowOnGround/Smoke",
            "Sprites/Default", true, false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "RandomDownArrow Smoke sub-emitter CutBurst");
        Assert(VitaLowCuts.ClassifyParticle(
            "Rocks", "GhostPrince_pp_ArrowOnGround", "LevelManager",
            "LevelManager/ObjectpoolPoint/DownArrow(Clone)/Animator/Art/GhostPrince_pp_ArrowOnGround/Rocks",
            "Sprites/Default", true, false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.CutBurst,
            "DownArrow Rocks sub-emitter CutBurst");
        Assert(VitaLowCuts.ClassifyParticle(
            "Carmot_ArrowOnGround", "Art", "LevelManager",
            "LevelManager/ObjectpoolPoint/RandomDownArrow(Clone)/Animator/Art/Carmot_ArrowOnGround",
            "Sprites/Default", true, false, true, false, true, false, false, false, false,
            true, true, true) == VitaLowCuts.ParticleCutKind.None,
            "RandomDownArrow primary impact PS untouched");

        // 7. Runner idle-parking, periodic camera gating, and fast particle/glow early-skip rules.
        Assert(VitaLowCuts.HasGlowName("Light_Glow_01"), "HasGlowName light/glow");
        Assert(VitaLowCuts.HasGlowName("FadeCircle_BG"), "HasGlowName FadeCircle");
        Assert(!VitaLowCuts.HasGlowName("BrickWall_01"), "HasGlowName rejects plain sprite");

        Assert(!VitaLowCuts.CanSkipParticleEarly("BloodSlash_Particle", true, false),
            "Ambient preset checks ancestor paths and shaders so cannot early-skip by psName alone");
        Assert(!VitaLowCuts.CanSkipParticleEarly("Scene_Particle_DustInAir", true, false),
            "Ambient preset must NOT early-skip ambient particle names");
        Assert(!VitaLowCuts.CanSkipParticleEarly("BloodSlash_Particle", false, false, true),
            "Bursts preset must NOT early-skip before checking ancestor path");
        Assert(VitaLowCuts.CanSkipParticleEarly("Scene_Particle_DustInAir", false, false, false),
            "None of ambient/particles/bursts enabled skips all particles early");

        // Vita default in Beast/EyesTree (effLight=game): aim-ui needs camera maintenance until AimingEffectCore is tracked, then parks idle.
        Assert(VitaLowCuts.NeedsCameraMaintenance(vitaCfg, "game"), "Vita default with aim-ui needs camera maintenance");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "game", false, false, false),
            "Vita default with aim-ui rechecks until AimingEffectCore cameras are tracked");
        Assert(!VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "game", false, false, true),
            "Vita default with aim-ui stops periodic camera recheck once AimingEffectCore cameras are tracked");
        Assert(!VitaLowCuts.ShouldKeepRunnerEnabled(false, false, false, false, false, false, false),
            "Steady-state Beast/EyesTree must park LowCutsRunner disabled");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(true, false, false, false, false, false, false),
            "Pending scene-load scan keeps runner enabled");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(false, true, false, false, false, false, false),
            "Active incremental scan keeps runner enabled");

        // Vita default in NestlingLevel (effLight=flat): needs camera maintenance; rechecks until flat mask + light cam + aim cam found, then parks.
        Assert(VitaLowCuts.NeedsCameraMaintenance(vitaCfg, "flat"), "NestlingLevel needs camera maintenance");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "flat", false, false, true), "NestlingLevel rechecks before cameras found");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "flat", true, false, true), "NestlingLevel rechecks until LightMaskCamera found");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "flat", false, true, true), "NestlingLevel rechecks until AmplifyColor_Dark found");
        Assert(!VitaLowCuts.NeedsPeriodicCameraRecheck(vitaCfg, "flat", true, true, true),
            "NestlingLevel stops periodic camera recheck once flat mask, LightMaskCamera, and aim cameras are tracked");
        Assert(!VitaLowCuts.ShouldKeepRunnerEnabled(false, false, false, false, false, true, true),
            "Steady-state NestlingLevel with PostLateUpdate hooked parks LowCutsRunner disabled");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(false, false, false, false, false, true, false),
            "Fallback LateUpdate keeps runner enabled if PostLateUpdate hook is not installed");

        // Suspended TitleMenu parks runner unless AB/warp or dumpParticles is active.
        Assert(!VitaLowCuts.ShouldKeepRunnerEnabled(false, false, true, false, false, false, false, false),
            "Suspended TitleMenu parks runner disabled");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(false, false, true, true, false, false, false, false),
            "AB/warp mode keeps runner enabled even on TitleMenu");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(false, false, false, false, false, false, false, true),
            "dumpParticles opt-in keeps runner enabled");

        // Opt-in camera cuts (aim/ui/masks) retain periodic camera recheck.
        VitaLowCuts.PresetConfig aimCfg;
        Assert(VitaLowCuts.TryParsePreset("aim", out aimCfg), "Parse aim");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(aimCfg, "game", false, false), "Opt-in aim retains periodic camera check");

        // Universal Object.Instantiate O(1) clean-prefab cache rules (strictly zero-particle templates only).
        Assert(!VitaLowCuts.ShouldCacheCleanPrefab(0, 0, false, false), "origId==0 never cached");
        Assert(!VitaLowCuts.ShouldCacheCleanPrefab(42, 3, true, false), "cuttable prefab never cached as clean");
        Assert(VitaLowCuts.ShouldCacheCleanPrefab(42, 0, false, false), "0-PS root prefab cached as clean");
        Assert(VitaLowCuts.ShouldCacheCleanPrefab(42, 0, false, true), "0-PS parented prefab cached as clean");
        Assert(!VitaLowCuts.ShouldCacheCleanPrefab(42, 2, false, false), "particle-bearing root prefab must NOT be cached across parent contexts");
        Assert(!VitaLowCuts.ShouldCacheCleanPrefab(42, 2, false, true), "particle-bearing parented prefab must NOT be cached");

        // Stopped ParticleSystem A/B revert replay rules (including inactive playOnAwake clones activated under Low,
        // while never spuriously restarting an active-at-cut playOnAwake emitter that had already finished before cut).
        Assert(VitaLowCuts.ShouldReplayStoppedPsOnRevert(true, false, false, true), "playing-at-cut active PS replays on revert");
        Assert(VitaLowCuts.ShouldReplayStoppedPsOnRevert(false, true, true, true), "inactive-at-cut playOnAwake clone activated under Low replays on revert");
        Assert(!VitaLowCuts.ShouldReplayStoppedPsOnRevert(false, false, true, true), "active-at-cut already-finished playOnAwake PS must NOT spuriously restart on revert");
        Assert(!VitaLowCuts.ShouldReplayStoppedPsOnRevert(false, true, true, false), "still-inactive playOnAwake clone waits for activation on revert");
        Assert(!VitaLowCuts.ShouldReplayStoppedPsOnRevert(false, true, false, true), "non-playOnAwake idle PS must not spuriously start on revert");
        Assert(!VitaLowCuts.ShouldReplayStoppedPsOnRevert(true, false, true, false), "inactive GO never calls Play on revert");

        // 8. GameOver AimingEffectCore exemption & TrackedAimVolume OriginalWeight restoration.
        Assert(VitaLowCuts.ShouldCutAimingEffectCore("AimingEffectCore", "Main Camera", false),
            "Main Camera/AimingEffectCore is cut by aim/aim-ui");
        Assert(VitaLowCuts.ShouldCutAimingEffectCore("AimingEffectCore (1)", "Main Camera", false),
            "Main Camera/AimingEffectCore variant is cut by aim/aim-ui");
        Assert(!VitaLowCuts.ShouldCutAimingEffectCore("AimingEffectCore ", "EffectCamera", false),
            "GameOver EffectCamera/AimingEffectCore (trailing space) MUST be exempt by parent name");
        Assert(!VitaLowCuts.ShouldCutAimingEffectCore("AimingEffectCore", "EffectCamera", true),
            "GameOver EffectCamera/AimingEffectCore MUST be exempt");
        Assert(!VitaLowCuts.ShouldCutAimingEffectCore("AimingEffectCore ", "OtherParent", true),
            "Any AimingEffectCore under a GameOverEffect ancestor MUST be exempt");
        Assert(!VitaLowCuts.ShouldCutAimingEffectCore("TransitionObj", "Main Camera", false),
            "Non-AimingEffectCore parent is not cut");
        Assert(!VitaLowCuts.ShouldCutAimingEffectCore(null, "Main Camera", false),
            "Null AimingEffectCore name is not cut");
        Assert(Math.Abs(VitaLowCuts.ComputeRestoredAimVolumeWeight(0f, 1f) - 1f) < 1e-5f,
            "Zeroed aim volume restores OriginalWeight=1f");
        Assert(Math.Abs(VitaLowCuts.ComputeRestoredAimVolumeWeight(0f, 0.75f) - 0.75f) < 1e-5f,
            "Zeroed aim volume restores arbitrary OriginalWeight");
        Assert(VitaLowCuts.ComputeRestoredAimVolumeWeight(0f, 0f) == 0f,
            "Originally-zero aim volume stays 0f on revert");
        Assert(Math.Abs(VitaLowCuts.ComputeRestoredAimVolumeWeight(0.5f, 1f) - 0.5f) < 1e-5f,
            "Non-zero weight written by the game is not clobbered on revert");

        Console.WriteLine("VITA_LOW_CUTS_UNIT_OK");
        return 0;
    }
}
"""


class VitaLowCutsTest(unittest.TestCase):
    def test_source_invariants(self):
        src = (REPO / "recovered" / "compat" / "VitaLowCuts.cs").read_text(encoding="utf-8")
        self.assertNotIn("FindObjectsOfTypeAll<SwitchLightMaskCameraThrottle>", src)
        self.assertNotIn("FindObjectsOfTypeAll<PlagueRootMaskCameraThrottle>", src)
        self.assertNotIn("DisableBehaviour(grassComp)", src)
        self.assertNotIn("_2dxFX_GrassFX grassComp", src)
        self.assertNotIn("static void Reassert()", src)
        self.assertNotIn("GetRootGameObjects(", src)
        self.assertNotIn("s_DueFrames", src)
        self.assertIn("FindObjectsByType<Renderer>", src)
        self.assertIn("FindObjectsByType<ParticleSystem>", src)
        self.assertIn("UpdateRunnerEnabled(", src)
        self.assertIn("SceneManager.sceneUnloaded += OnSceneUnloaded", src)
        self.assertIn("RevertLightState()", src)
        self.assertIn("KeepAimPostVolumesOff(", src)
        self.assertIn("s_OffAimVolumes", src)
        self.assertIn("IsGameOverAimCore(", src)
        self.assertIn("ShouldCutAimingEffectCore(", src)
        self.assertIn("OriginalWeight = v.weight", src)
        self.assertIn("ComputeRestoredAimVolumeWeight(", src)
        keep_cams_body = src.split("static void KeepCameras()", 1)[1].split("static void RestoreStoppedPs(", 1)[0]
        self.assertNotIn("if (tv.WasEnabled && !v.enabled) v.enabled = true;", keep_cams_body,
                         "KeepCameras must not re-enable Main Camera AimingEffectCore PostProcessVolume during Game Over")
        self.assertIn("UpdateAimUiOverlay(IsGameOverEffectActive());", keep_cams_body)
        revert_low_aim_body = src.split("for (int i = 0; i < s_OffAimVolumes.Count; i++)", 1)[1].split("s_OffAimVolumes.Clear();", 1)[0]
        self.assertLess(
            revert_low_aim_body.index("ComputeRestoredAimVolumeWeight("),
            revert_low_aim_body.index("tv.Vol.enabled = true;"),
            "RevertLow must restore TrackedAimVolume.OriginalWeight before re-enabling the PostProcessVolume",
        )
        self.assertIn("PruneMeshParticles()", src)
        self.assertIn("RevertMeshParticles()", src)
        self.assertIn("ScanAllMeshParticles()", src)
        self.assertIn("bool includeInactiveRend = s_Config.Distort || s_Config.Glow || s_Config.MaskWave || s_Config.Trails;", src)
        self.assertIn("DisableGlowExtras(", src)
        self.assertIn("r.GetComponent<LightFlash>()", src)
        self.assertIn("ShouldRestoreTrackedBehaviourOnRevert(", src)
        self.assertIn("s_TransitionMaskCams", src)
        self.assertIn("ShouldDrawTransitionMaskCamera(", src)
        self.assertIn("ParticleCutKind.CapSingle", src)
        mask_wave_src = (REPO / "recovered" / "compat" / "VitaLowMaskWave.cs").read_text(encoding="utf-8")
        self.assertIn('Shader.Find("Sprites/Default")', mask_wave_src)
        self.assertIn("ShouldSwapMaskWaveToSpritesDefault(", mask_wave_src)
        self.assertIn("RestoreMaskWaveEntry(", mask_wave_src)
        self.assertIn('mat.IsKeywordEnabled("EFFECT_BUMP")', src)
        self.assertIn('mat.HasProperty("_DistortionBlend")', src)
        self.assertIn('mat.GetFloat("_DistortionBlend")', src)
        self.assertRegex(
            src,
            r"ClassifyParticle\([\s\S]*?hasEffectBump,\s*distortionBlend,\s*rateOverTime,\s*lightMaskLayerOff,\s*hasEllipseControlOnSelf\);",
            "ProcessParticleSystem must pass hasEffectBump, distortionBlend, rateOverTime, lightMaskLayerOff, hasEllipseControlOnSelf to ClassifyParticle",
        )
        self.assertIn("WasInactiveAtCut = !ps.gameObject.activeInHierarchy", src)
        self.assertIn("ShouldRestoreStoppedRendererOnRevert(", src)
        self.assertIn("ShouldReplayStoppedPsOnRevert(", src)
        self.assertIn("ParticleCutKind.HideUndrawableRenderer", src)
        self.assertIn("ParticleCutKind.CapHighRateTelegraph", src)
        self.assertIn("ScaleEllipseEmission(", src)
        self.assertIn("StoppedForLightMask", src)
        self.assertIn("DisableBehaviour(sosp, st.StoppedForLightMask, true);", src)
        # RevertLightState must restore Layer-12 s_StoppedPs renderers BEFORE re-enabling tracked light behaviours
        # (including SortOrderSetterParticle) and use ShouldRestoreTrackedBehaviourOnRevert across all 4 active/inactive combos.
        revert_light_body = src.split("static void RevertLightState()", 1)[1].split("static void LogLightState(", 1)[0]
        self.assertIn("s_StoppedPs.Count == 0", revert_light_body)
        self.assertIn("ShouldRestoreTrackedBehaviourOnRevert(true, tb.Behaviour.enabled)", revert_light_body)
        self.assertLess(
            revert_light_body.index("RestoreStoppedPs("),
            revert_light_body.index("ShouldRestoreTrackedBehaviourOnRevert("),
            "RevertLightState must restore s_StoppedPs renderers before re-enabling s_OffBehaviours",
        )
        distort_src = (REPO / "recovered" / "compat" / "VitaLowDistort.cs").read_text(encoding="utf-8")
        self.assertIn("ComputeDistortSpriteArea(", distort_src)
        bench_src = (REPO / "recovered" / "compat" / "RubFightBench.cs").read_text(encoding="utf-8")
        self.assertIn("if (ghostBowMode) TrackGhostBowPuppet(boss);", bench_src)
        self.assertIn("if (!ghostBowMode) return;", bench_src)
        # RevertLow must restore stopped ParticleSystemRenderers BEFORE re-enabling tracked behaviours
        # (such as SortOrderSetterParticle) so synchronous OnEnable() -> Set() sees psr.enabled == true.
        revert_low_body = src.split("static void RevertLow()", 1)[1]
        self.assertLess(
            revert_low_body.index("s_StoppedPs"),
            revert_low_body.index("s_OffBehaviours"),
            "RevertLow must restore s_StoppedPs renderers before re-enabling s_OffBehaviours",
        )
        # Mutual exclusion: ProcessParticleSystem must skip ParticleSystems already capped by mesh-particles,
        # and ScanAllMeshParticles owns all mesh particle cuts without redundant double-scanning in ProcessParticleSystem.
        self.assertIn("s_CutPsIds.Contains(id) || s_StoppedPsIds.Contains(id) || s_MeshPsCapIds.Contains(id)", src)
        self.assertNotIn("TryCutMeshParticleSystem(", src)
        mesh_src = (REPO / "recovered" / "compat" / "VitaLowMeshParticles.cs").read_text(encoding="utf-8")
        self.assertNotIn(".UploadMeshData(", mesh_src)
        self.assertIn("ShouldReplaceSwirlParticleMesh(", mesh_src)
        self.assertIn("ComputeMeshParticleTargetLive(", mesh_src)
        self.assertIn("ShouldRestoreMeshOnRevert(", mesh_src)
        # Emission caps must stay restricted to scene instances (prefabs get mesh swap only),
        # and unused rateOverDistanceMultiplier must not be saved/overwritten on revert.
        self.assertIn("if (!ps.gameObject.scene.IsValid())", mesh_src)
        self.assertNotIn("OrigRateDist", mesh_src)
        revert_body = mesh_src.split("static void RevertMeshParticles()", 1)[1]
        self.assertNotIn("ParticleSystemRenderMode.Mesh", revert_body)
        distort_src = (REPO / "recovered" / "compat" / "VitaLowDistort.cs").read_text(encoding="utf-8")
        self.assertIn("AncestorMaskIsOnlySpriteMask(", distort_src)
        self.assertIn("cur.GetComponent<SpriteMask>()", distort_src)
        self.assertIn("PlanStaticDistortKeywords(", distort_src)

    def test_static_distort_keyword_plan_matches_allin1_cg_and_shipped_variants(self):
        """Verify VitaLowRules.PlanStaticDistortKeywords stays synced with allin1.{vert,frag}.cg and produces
        zero accidental implemented-keyword upgrades across all 41 shipped AllIn1SpriteShader DISTORT_ON variants."""
        import re
        cg_dir = REPO / "recovered" / "cg"
        cg_kws = set()
        for fn in ("allin1.vert.cg", "allin1.frag.cg"):
            txt = (cg_dir / fn).read_text(encoding="utf-8")
            for m in re.finditer(r"(?:#ifdef|#ifndef|defined\()\s*([A-Z0-9_]+)", txt):
                kw = m.group(1)
                if not kw.startswith("HAS_"):
                    cg_kws.add(kw)

        rules_txt = (REPO / "recovered" / "compat" / "VitaLowRules.cs").read_text(encoding="utf-8")
        plan_section = rules_txt.split("static bool IsVitaAllIn1CoreKeyword", 1)[1].split("ShouldRestoreMaterialOnRevert", 1)[0]
        for kw in sorted(cg_kws - {"DISTORT_ON"}):
            self.assertIn(f'"{kw}"', plan_section, f"AllIn1 Cg keyword {kw} missing from VitaLowRules.PlanStaticDistortKeywords")

        # If Rubinite's shipped resources.assets and cg-jobs.tsv are available, execute the REAL C#
        # PlanStaticDistortKeywords against ALL shipped DISTORT_ON variants with Radical's exact select_variant_impl!
        csc = find_csc()
        res_assets = locate.default_game() / "Rubinite_Data" / "resources.assets"
        tsv = REPO / "work" / "recovered" / "armv7-shader-cache" / "cg-jobs.tsv"
        if not tsv.is_file():
            # Worktrees may keep the shader cache in the main checkout.
            common = subprocess.run(
                ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                capture_output=True, text=True,
            )
            if common.returncode == 0:
                alt = Path(common.stdout.strip()).parent / "work" / "recovered" / "armv7-shader-cache" / "cg-jobs.tsv"
                if alt.is_file():
                    tsv = alt
        if csc is None or not res_assets.is_file() or not tsv.is_file():
            return
        try:
            import UnityPy
        except ImportError:
            return

        env_res = UnityPy.load(str(res_assets))
        kw_names = None
        for obj in env_res.objects:
            if obj.type.name == "Shader":
                tt = obj.read_typetree()
                pf = tt.get("m_ParsedForm", {})
                if pf.get("m_Name") == "AllIn1SpriteShader/AllIn1SpriteShader":
                    kw_names = pf["m_KeywordNames"]
                    break
        self.assertIsNotNone(kw_names)
        kw_idx = {k: i for i, k in enumerate(kw_names)}

        fs_variants = []
        vs_variants = []
        for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]:
            _, stage, label, _ = ln.split("\t")
            if not label.startswith("AllIn1SpriteShader/AllIn1SpriteShader pass 0 "):
                continue
            m = re.match(r"^AllIn1SpriteShader/AllIn1SpriteShader pass 0 (vs|fs)(?: \[(.*?)\])?$", label)
            if not m:
                continue
            st, kw_s = m.groups()
            names = tuple(kw_s.split()) if kw_s else ()
            entry = ([kw_idx[k] for k in names], names)
            (fs_variants if st == "fs" else vs_variants).append(entry)
        dist_vars = [names for _, names in fs_variants if "DISTORT_ON" in names]
        self.assertGreaterEqual(len(dist_vars), 40)

        def select_exact_radical(stage_variants, enabled_names):
            en = [1 if n in enabled_names else 0 for n in kw_names]
            best = None
            best_on = best_off = best_rank = 0
            for ki, names in stage_variants:
                on = off = rank = 0
                for k in ki:
                    if k < len(en) and en[k]:
                        on += 1
                    else:
                        off += 1
                        rank += k
                if best is None or on > best_on or (on == best_on and (off < best_off or (off == best_off and rank < best_rank))):
                    best = names
                    best_on, best_off, best_rank = on, off, rank
            return best

        def effective_cg(kws):
            s = set(kws) & cg_kws
            if not (s & {"DISTORT_ON", "GLITCH_ON", "FADE_ON"}):
                s.discard("ATLAS_ON")
            if "GRADIENT_ON" not in s:
                s.discard("GRADIENT2COL_ON")
                s.discard("RADIALGRADIENT_ON")
            if "OUTBASE_ON" not in s:
                s.discard("OUTBASEPIXELPERF_ON")
                s.discard("ONLYOUTLINE_ON")
            if "CHANGECOLOR_ON" not in s:
                for i in range(1, 11):
                    s.discard(f"CHANGECOLOR{i}_ON")
            return s

        driver = r"""
using System;
using RubCompat;
static class PlanAudit {
    public static int Main(string[] args) {
        string line;
        while ((line = Console.ReadLine()) != null) {
            string[] kws = line.Length == 0 ? new string[0] : line.Split(' ');
            string[] dis;
            bool ok = VitaLowCuts.PlanStaticDistortKeywords(kws, out dis);
            Console.WriteLine((ok ? "1|" : "0|") + (dis != null ? string.Join(" ", dis) : ""));
        }
        return 0;
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            drv = tmp_path / "PlanAudit.cs"
            exe = tmp_path / "PlanAudit.exe"
            drv.write_text(driver, encoding="utf-8")
            r = subprocess.run(
                [str(csc), "/nologo", "/langversion:5", "/warnaserror+", f"/out:{exe}",
                 str(REPO / "recovered" / "compat" / "VitaLowRules.cs"), str(drv)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            inp = "\n".join(" ".join(v) for v in dist_vars) + "\n"
            run = subprocess.run([str(exe)], input=inp, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            out_lines = run.stdout.strip().splitlines()
            self.assertEqual(len(out_lines), len(dist_vars))

        accepted = 0
        for orig, res_ln in zip(dist_vars, out_lines):
            flag, dis_str = res_ln.split("|", 1)
            if flag == "0":
                continue
            accepted += 1
            dis_set = set(dis_str.split()) if dis_str else set()
            self.assertIn("DISTORT_ON", dis_set)
            remaining = set(orig) - dis_set
            pick_fs = select_exact_radical(fs_variants, remaining)
            pick_vs = select_exact_radical(vs_variants, remaining)
            # Every accepted clone MUST genuinely drop DISTORT_ON on BOTH fragment and vertex stages,
            # with zero accidental implemented-keyword upgrades and zero lost implemented keywords.
            self.assertNotIn("DISTORT_ON", pick_fs, f"Accepted clone silently re-selected DISTORT_ON (fs) on {orig}: remaining={sorted(remaining)} -> {pick_fs}")
            self.assertNotIn("DISTORT_ON", pick_vs, f"Accepted clone silently re-selected DISTORT_ON (vs) on {orig}: remaining={sorted(remaining)} -> {pick_vs}")
            want_eff = effective_cg(set(orig) - {"DISTORT_ON"})
            got_eff = effective_cg(pick_fs)
            extra = got_eff - want_eff
            lost = want_eff - got_eff
            self.assertFalse(extra, f"Accidental implemented-keyword upgrade on {orig}: remaining={sorted(remaining)} -> {pick_fs} (extra={sorted(extra)})")
            self.assertFalse(lost, f"Lost implemented keyword on {orig}: remaining={sorted(remaining)} -> {pick_fs} (lost={sorted(lost)})")
            # Specific regressions: Ruby_InWater -> plain (), Ruby_InWater_OutLine (OutLine_R) -> DISTORT_ON-free, WaterColor_2 -> FADE_ON+ATLAS_ON.
            if set(orig) == {"WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "ATLAS_ON"}:
                self.assertEqual(pick_fs, (), f"Ruby_InWater must land on plain () variant, got {pick_fs}")
                self.assertEqual(pick_vs, (), f"Ruby_InWater (vs) must land on plain () variant, got {pick_vs}")
            elif set(orig) == {"OUTBASE_ON", "ONLYOUTLINE_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "OUTDIST_ON", "OUTBASEPIXELPERF_ON", "ATLAS_ON"}:
                self.assertNotIn("DISTORT_ON", pick_fs, f"Ruby_InWater_OutLine (OutLine_R) must drop DISTORT_ON, got {pick_fs}")
                self.assertNotIn("DISTORT_ON", pick_vs, f"Ruby_InWater_OutLine (OutLine_R vs) must drop DISTORT_ON, got {pick_vs}")
            elif set(orig) == {"FADE_ON", "WAVEUV_ON", "ROUNDWAVEUV_ON", "DISTORT_ON", "ATLAS_ON"}:
                self.assertEqual(set(pick_fs), {"FADE_ON", "ATLAS_ON"}, f"WaterColor_2 must land on FADE_ON+ATLAS_ON, got {pick_fs}")
        self.assertEqual(accepted, 25, f"Expected all 25 safely-strippable DISTORT_ON variants accepted, got {accepted}")

    def test_low_preset_rules_and_revert_symmetry(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            compat_dir = REPO / "recovered" / "compat"
            driver_cs = tmp_path / "VitaLowCutsUnitDriver.cs"
            driver_exe = tmp_path / "VitaLowCutsUnitDriver.exe"
            driver_cs.write_text(TEST_DRIVER_CS, encoding="utf-8")
            dcmd = [
                str(csc), "/nologo", "/langversion:5", "/optimize+", "/warnaserror+",
                f"/out:{driver_exe}",
                str(compat_dir / "VitaLowRules.cs"),
                str(driver_cs),
            ]
            dres = subprocess.run(dcmd, capture_output=True, text=True)
            self.assertEqual(dres.returncode, 0, f"driver csc failed:\n{dres.stdout}\n{dres.stderr}")

            run = subprocess.run([str(driver_exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"VitaLowCutsUnitDriver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("VITA_LOW_CUTS_UNIT_OK", run.stdout)

        # Source-level revert-symmetry and P1 correctness checks.
        low_src = (REPO / "recovered" / "compat" / "VitaLowCuts.cs").read_text(encoding="utf-8")
        self.assertIn("s_OffSpriteMasks.Clear();", low_src)
        self.assertIn("ShouldRestoreStoppedRendererOnRevert(true, sm.Mask.enabled, sm.Mask.gameObject.activeInHierarchy, sm.WasInactive)", low_src)
        self.assertIn("s_TrimmedTrails.Clear();", low_src)
        self.assertIn("tt.Trail.minVertexDistance == tt.TargetMinVertexDistance", low_src)
        self.assertIn("ShouldCacheCleanPrefab(origId, count + trailCount", low_src)
        # Fix #1: Aiming UI caches s_AimGo and gates KeepCameras on s_AimGo.activeInHierarchy.
        self.assertIn("static GameObject s_AimGo;", low_src)
        self.assertIn("if (aimGo != null) s_AimGo = aimGo;", low_src)
        self.assertIn("ShouldUpdateAimUiOverlay(aimUi, aimCamActive, s_AimUiLastAlphaL, s_AimUiLastAlphaR", low_src)
        self.assertIn("s_AimGo != null && s_AimGo.activeInHierarchy", low_src)
        # Fix #2: IsGlow passes actual r.gameObject.layer (not hardcoded 0) to ShouldHideGlow.
        self.assertIn("ShouldHideGlow(rname, sortingLayer, shader, spriteName, isSr, false, hasBm, layer, false, ancestorPath)", low_src)
        self.assertNotIn("ShouldHideGlow(rname, sortingLayer, shader, spriteName, isSr, false, hasBm, 0, false, ancestorPath)", low_src)
        # Fix #3: OnSceneUnloaded and OnSceneLoaded both call RevertMaskWave() for non-SceneTransition scenes.
        unloaded_start = low_src.index("static void OnSceneUnloaded(")
        loaded_start = low_src.index("static void OnSceneLoaded(")
        prune_start = low_src.index("static void PruneDeadTracked(")
        self.assertIn("RevertMaskWave();", low_src[unloaded_start:loaded_start])
        self.assertIn("RevertMaskWave();", low_src[loaded_start:prune_start])
        # Fix #4: PruneDistortSwaps disposes orphaned s_DistortClones entries.
        distort_src = (REPO / "recovered" / "compat" / "VitaLowDistort.cs").read_text(encoding="utf-8")
        prune_distort_start = distort_src.index("static void PruneDistortSwaps()")
        revert_distort_start = distort_src.index("static void RevertDistort()")
        prune_distort_body = distort_src[prune_distort_start:revert_distort_start]
        self.assertIn("s_DistortClones", prune_distort_body)
        self.assertIn("VitaHotScriptCuts.DisposeIdleGlitchCloneForBase(clone.GetInstanceID());", prune_distort_body)
        self.assertIn("UnityEngine.Object.Destroy(clone);", prune_distort_body)


if __name__ == "__main__":
    unittest.main()
