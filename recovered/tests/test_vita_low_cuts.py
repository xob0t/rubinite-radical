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
import locate  # noqa: E402

CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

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
        // 1. PC default is OFF with zero hooks/runner; Vita default is glow,ambient,light-nestling,aim-ui (particles/shadows/cosmetic/ui/aim/grass opt-in).
        string pcDef = VitaLowCuts.ResolveDefaultPreset(false, null);
        Assert(pcDef == "off", "PC default must be off, got " + pcDef);
        VitaLowCuts.PresetConfig pcCfg;
        Assert(VitaLowCuts.TryParsePreset(pcDef, out pcCfg), "Parse PC default");
        Assert(pcCfg.PartsText == "off", "PC PartsText must be off");
        Assert(!VitaLowCuts.NeedsHook(pcCfg, null, null), "PC default must not spawn runner or hooks");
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
        Assert(!vitaCfg.Particles, "Vita default must keep particles opt-in");
        Assert(!vitaCfg.MaskCams, "Vita default must keep shadows/masks opt-in");
        Assert(!vitaCfg.Ui, "Vita default must NOT fold UICamera");
        Assert(!vitaCfg.Aim, "Vita default must NOT fully disable AimingEffectCore without overlay");
        Assert(vitaCfg.AimUi, "Vita default must enable aim-ui UICamera overlay");
        Assert(!vitaCfg.Grass, "Vita default must NOT hide grass (ShareGrass owns grass)");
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
        Assert(VitaLowCuts.TryParsePreset("1", out cfg) && cfg.Light == "flat-nestling" && cfg.Glow && cfg.Ambient && cfg.AimUi && !cfg.Particles && !cfg.MaskCams && !cfg.Ui && !cfg.Aim && !cfg.Grass, "1 -> on (new Vita default)");
        Assert(VitaLowCuts.TryParsePreset("aim-ui", out cfg) && cfg.AimUi && !cfg.Aim && cfg.Light == "game", "explicit aim-ui");
        Assert(VitaLowCuts.TryParsePreset("aim", out cfg) && cfg.Aim && !cfg.AimUi && cfg.Light == "game", "explicit aim");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient", out cfg) && cfg.Glow && cfg.Ambient && cfg.Light == "game" && !cfg.Particles && !cfg.MaskCams, "explicit glow,ambient overrides Nestling light-flat OFF");
        Assert(VitaLowCuts.TryParsePreset("light-nestling", out cfg) && cfg.Light == "flat-nestling" && !cfg.Glow && !cfg.Ambient, "explicit light-nestling");
        Assert(VitaLowCuts.TryParsePreset("nestling-light-flat", out cfg) && cfg.Light == "flat-nestling", "alias nestling-light-flat");
        Assert(VitaLowCuts.TryParsePreset("glow,ambient,light-flat", out cfg) && cfg.Light == "flat" && cfg.Glow && cfg.Ambient, "explicit light-flat overrides to global");
        Assert(VitaLowCuts.TryParsePreset("light-flat", out cfg) && cfg.Light == "flat" && !cfg.Ui && !cfg.Aim && !cfg.MaskCams && !cfg.Glow, "opt-in light-flat");
        Assert(VitaLowCuts.TryParsePreset("lighting-flat", out cfg) && cfg.Light == "flat", "alias lighting-flat");
        Assert(VitaLowCuts.TryParsePreset("lighting", out cfg) && cfg.Light == "flat", "alias lighting");
        Assert(VitaLowCuts.TryParsePreset("ui-fold", out cfg) && cfg.Ui && cfg.Light == "game", "alias ui-fold");
        Assert(VitaLowCuts.TryParsePreset("shadows", out cfg) && cfg.MaskCams && cfg.Light == "game", "alias shadows");
        Assert(VitaLowCuts.TryParsePreset("particles", out cfg) && cfg.Particles && cfg.Light == "game", "opt-in particles");
        Assert(VitaLowCuts.TryParsePreset("one_camera_flat", out cfg) && cfg.Light == "flat" && cfg.Ui && cfg.Aim && cfg.MaskCams, "explicit one_camera_flat");
        Assert(VitaLowCuts.TryParsePreset("one-camera", out cfg) && cfg.Light == "off" && cfg.Ui && cfg.Aim && cfg.MaskCams, "explicit one-camera");
        Assert(VitaLowCuts.TryParsePreset("grass,glow", out cfg) && cfg.Grass && cfg.Glow && !cfg.Particles && cfg.Light == "game", "explicit grass,glow");
        Assert(!VitaLowCuts.TryParsePreset("glow,bogus_part", out cfg), "unknown part must fail parse");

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

        // 5. Glow heuristic & exclusions.
        Assert(VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, false), "decorative Near BlendModes glow hidden");
        Assert(!VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 0, true), "excluded hierarchy (Clone/Objectpool/actor/Collider2D/HurtFx) must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("AttackFlash", "Default", "BlendModes/SpriteDefault/Grab", "slash",
            true, false, true, 0, false), "BlendModes on Default sorting layer without glow name must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("Light_Glow_01", "Near", "BlendModes/SpriteDefault/Grab", "light_fade",
            true, false, true, 5, false), "UI layer 5 must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("LightMaskSprite", "Near", "BlendModes/SpriteDefault/Grab", "light_mask",
            true, false, true, 0, false), "mask-named sprite must NOT hide");
        Assert(!VitaLowCuts.ShouldHideGlow("LightParticle", "Near", "BlendModes/ParticleDefault/Grab", "",
            false, true, false, 0, false), "ParticleSystemRenderer must NOT hide as glow");

        // 6. Revert symmetry (never force on renderers disabled by game or already re-enabled by game).
        Assert(VitaLowCuts.ShouldRestoreOnRevert(true, false, true), "restore renderer we disabled while still active");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(true, true, true), "do not touch renderer game turned back on");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(true, false, false), "do not force on renderer whose GO was deactivated");
        Assert(!VitaLowCuts.ShouldRestoreOnRevert(false, false, true), "do not restore renderer we did not disable");

        // 7. Runner idle-parking, periodic camera gating, and fast particle/glow early-skip rules.
        Assert(VitaLowCuts.HasGlowName("Light_Glow_01"), "HasGlowName light/glow");
        Assert(VitaLowCuts.HasGlowName("FadeCircle_BG"), "HasGlowName FadeCircle");
        Assert(!VitaLowCuts.HasGlowName("BrickWall_01"), "HasGlowName rejects plain sprite");

        Assert(VitaLowCuts.CanSkipParticleEarly("BloodSlash_Particle", true, false),
            "Ambient-only preset must early-skip non-ambient particles before component walk");
        Assert(!VitaLowCuts.CanSkipParticleEarly("Scene_Particle_DustInAir", true, false),
            "Ambient-only preset must NOT early-skip ambient particle names");
        Assert(!VitaLowCuts.CanSkipParticleEarly("BloodSlash_Particle", true, true),
            "Opt-in particles preset must NOT early-skip before checking root allowlist");
        Assert(VitaLowCuts.CanSkipParticleEarly("Scene_Particle_DustInAir", false, false),
            "Neither ambient nor particles enabled skips all particles early");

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

        // Suspended TitleMenu parks runner unless AB/warp is active.
        Assert(!VitaLowCuts.ShouldKeepRunnerEnabled(false, false, true, false, false, false, false),
            "Suspended TitleMenu parks runner disabled");
        Assert(VitaLowCuts.ShouldKeepRunnerEnabled(false, false, true, true, false, false, false),
            "AB/warp mode keeps runner enabled even on TitleMenu");

        // Opt-in camera cuts (aim/ui/masks) retain periodic camera recheck.
        VitaLowCuts.PresetConfig aimCfg;
        Assert(VitaLowCuts.TryParsePreset("aim", out aimCfg), "Parse aim");
        Assert(VitaLowCuts.NeedsPeriodicCameraRecheck(aimCfg, "game", false, false), "Opt-in aim retains periodic camera check");

        Console.WriteLine("VITA_LOW_CUTS_UNIT_OK");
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


if __name__ == "__main__":
    unittest.main()
