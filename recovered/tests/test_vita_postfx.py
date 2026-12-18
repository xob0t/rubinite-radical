"""Tests for Vita memory-transition & glitch post-processing shaders, PostFx whitelist, and C# 5 compilation."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CG_DIR = REPO / "recovered" / "cg"
MANIFEST = CG_DIR / "cg-programs.txt"

CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

EXPECTED_MANIFEST_ENTRIES = {
    ("Hidden/Pug-PostProcessing/EdgeDetectionRoberts", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/AnalogNoise", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/DigitalStripe", "0", "NEED_TRASH_FRAME"),
    ("Hidden/X-PostProcessing/Glitch/DigitalStripe", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlock", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlock", "1", "-"),
    ("Hidden/X-PostProcessing/Glitch/ImageBlockV4", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ScanLineJitter", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/ScanLineJitter", "1", "-"),
    ("Hidden/X-PostProcessing/Glitch/TileJitter", "0", "-"),
    ("Hidden/X-PostProcessing/Glitch/TileJitter", "1", "-"),
}

POSTFX_CG_FILES = [
    "edge-detection-roberts.vert.cg",
    "edge-detection-roberts.frag.cg",
    "glitch-fullscreen.vert.cg",
    "glitch-analog-noise.frag.cg",
    "glitch-digital-stripe.frag.cg",
    "glitch-image-block.frag.cg",
    "glitch-image-block-debug.frag.cg",
    "glitch-image-block-v4.frag.cg",
    "glitch-scanline-jitter.frag.cg",
    "glitch-scanline-jitter-v.frag.cg",
    "glitch-tile-jitter.frag.cg",
    "glitch-tile-jitter-v.frag.cg",
]

EXPECTED_VITA_WHITELIST = [
    "Vignette",
    "RapidVignetteV2",
    "EdgeDetectionRoberts",
    "GlitchAnalogNoise",
    "GlitchDigitalStripe",
    "GlitchImageBlock",
    "GlitchImageBlockV4",
    "GlitchScanLineJitter",
    "GlitchTileJitter",
]


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


class VitaPostFxTest(unittest.TestCase):
    def test_cg_manifest_registers_edge_and_glitch_programs(self):
        rows = {}
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("radical-cg-programs"):
                continue
            parts = line.split("\t")
            self.assertGreaterEqual(len(parts), 6, line)
            self.assertEqual(parts[0], "program", line)
            key = (parts[1], parts[2], parts[3])
            rows[key] = (parts[4], parts[5])
        for key in EXPECTED_MANIFEST_ENTRIES:
            self.assertIn(key, rows, f"Missing cg-programs.txt entry: {key}")
            vs, fs = rows[key]
            self.assertTrue((CG_DIR / vs).is_file(), f"Missing vertex Cg file: {vs}")
            self.assertTrue((CG_DIR / fs).is_file(), f"Missing fragment Cg file: {fs}")

    def test_postfx_cg_sources_syntax_and_has_guards(self):
        for fn in POSTFX_CG_FILES:
            text = (CG_DIR / fn).read_text(encoding="utf-8")
            self.assertIn("main(", text, fn)
            depth = 0
            for ln in text.splitlines():
                s = ln.strip()
                if s.startswith("#if"):
                    depth += 1
                elif s.startswith("#endif"):
                    depth -= 1
                self.assertGreaterEqual(depth, 0, f"{fn}: negative #if depth")
            self.assertEqual(depth, 0, f"{fn}: unbalanced #if/#endif")
            uniforms = re.findall(r"uniform\s+(?!sampler2D)\S+\s+(\w+)\s*;", text)
            for u in uniforms:
                self.assertIn(f"#ifdef HAS_{u}", text, f"{fn}: uniform {u} missing HAS_ guard")
                self.assertIn(f"#define {u} ", text, f"{fn}: uniform {u} missing #define fallback")
            if fn.endswith(".vert.cg"):
                self.assertIn("_RenderViewportScaleFactor < 0.0", text, f"{fn}: missing Vita V-flip support")

    def test_postfx_vita_registration_and_direct_backbuffer(self):
        postfx = (REPO / "recovered" / "compat" / "PostFx.cs").read_text(encoding="utf-8")
        postfxx = (REPO / "recovered" / "compat" / "PostFxX.cs").read_text(encoding="utf-8")
        for eff in EXPECTED_VITA_WHITELIST:
            self.assertIn(f'"{eff}"', postfx, f"{eff} missing from PostFx.cs Vita whitelist")
        self.assertNotIn("PostFxEffects.edgeEnabled = false", postfx)
        self.assertIn("PostFxEffects.Register(new EdgeDetectionRobertsEffect());", postfx)
        self.assertIn("Prewarm();", postfx)
        self.assertIn("HideFlags.HideAndDontSave", postfx)
        self.assertIn("PostFxX.RegisterVita();", postfx)
        self.assertIn("CanDrawDirectToBackbuffer", postfx)
        self.assertIn("ViewportScale(dst)", postfx)

        self.assertIn("internal static void RegisterVita()", postfxx)
        reg_vita = postfxx.split("internal static void RegisterVita()", 1)[1]
        for cls in (
            "RapidVignetteV2Effect",
            "GlitchAnalogNoiseEffect",
            "GlitchDigitalStripeEffect",
            "GlitchImageBlockEffect",
            "GlitchImageBlockV4Effect",
            "GlitchScanLineJitterEffect",
            "GlitchTileJitterEffect",
        ):
            self.assertIn(f"new {cls}()", reg_vita, f"{cls} missing from PostFxX.RegisterVita()")
        self.assertNotIn("ColorReplaceEffect", reg_vita, "ColorReplaceEffect must stay PC-only")

        # Every Glitch* effect and RapidVignetteV2 must override Active(T s) so zero-intensity profiles
        # (e.g. MemorySceneGrayScale GlitchScanLineJitter JitterIndensity=0) skip full-screen GXM passes.
        for active_sig in (
            "protected override bool Active(RapidVignetteV2 s)",
            "protected override bool Active(GlitchAnalogNoise s)",
            "protected override bool Active(GlitchDigitalStripe s)",
            "protected override bool Active(GlitchImageBlock s)",
            "protected override bool Active(GlitchImageBlockV4 s)",
            "protected override bool Active(GlitchScanLineJitter s)",
            "protected override bool Active(GlitchTileJitter s)",
        ):
            self.assertIn(active_sig, postfxx, f"Missing Active() gating: {active_sig}")
        # GlitchAnalogNoise must skip pure film-grain (LuminanceJitterThreshold >= 1) on Vita unless forced via ONLY/TEST.
        analog_cls = postfxx.split("sealed class GlitchAnalogNoiseEffect", 1)[1].split("sealed class GlitchDigitalStripeEffect", 1)[0]
        self.assertIn("PostFxEffects.skipEmpty && PostFx.SkipGrainOnlyAnalogNoise && s.LuminanceJitterThreshold.value >= 1f", analog_cls)
        self.assertIn("SkipGrainOnlyAnalogNoise = false;", postfx)
        self.assertIn("SkipGrainOnlyAnalogNoise = string.IsNullOrEmpty(envOnly) && string.IsNullOrEmpty(PostFxEffects.test);", postfx)
        # GlitchDigitalStripe must use managed xorshift32 (zero per-pixel UnityEngine.Random icalls) and cap Vita noise size.
        stripe_cls = postfxx.split("sealed class GlitchDigitalStripeEffect", 1)[1].split("sealed class GlitchImageBlockEffect", 1)[0]
        self.assertNotIn("UnityEngine.Random", stripe_cls, "GlitchDigitalStripeEffect must not call UnityEngine.Random per pixel")
        self.assertIn("VitaMaxNoiseWidth = 32", stripe_cls)
        self.assertIn("VitaMaxNoiseHeight = 64", stripe_cls)
        # EdgeDetectionRoberts must gate guaranteed no-op states and Vita must cap stacked Glitch passes.
        self.assertIn("e.edgeWidth.value > 0f || e.backgroundFade.value > 0f", postfx)
        self.assertIn("PostFxEffects.maxGlitchPasses", postfx)

        # PostProcessLayer must preserve quadVignette when after-stack effects also run (e.g. Vignette + GlitchAnalogNoise),
        # and request ARGB32 temp RTs on Vita so Main Camera's HDR B10G11R11_UFloatPack32 does not trigger fallback warnings.
        layer = (REPO / "recovered" / "postprocessing" / "PostProcessLayer.cs").read_text(encoding="utf-8")
        self.assertIn("TryUpdateQuadVignette(out int quadMode)", layer)
        self.assertIn("m_ActiveUber.Count == 1", layer)
        self.assertIn("m_ActiveUber.Count == 0 && m_ActiveAfter.Count >= 1", layer)
        self.assertIn("bool needRender = quadMode == 1 ? (m_ActiveAfter.Count > 0) : (m_ActiveAfter.Count > 1);", layer)
        self.assertIn("int glitchCap = PostFxEffects.maxGlitchPasses;", layer)
        self.assertIn("RenderTextureFormat tempFormat = PostFxEffects.vitaDirectFlip ? RenderTextureFormat.ARGB32 : src.format;", layer)
        vita_branch = layer.split("if (PostFxEffects.skipEmpty)", 1)[1].split("PostFxEffects.EnsureBuiltins();", 1)[0]
        self.assertNotIn("GetTemporary(src.width, src.height, 0, src.format)", vita_branch)

    def test_glitch_cg_shaders_avoid_transcendental_sin_and_pow17(self):
        for fn in (
            "glitch-analog-noise.frag.cg",
            "glitch-image-block.frag.cg",
            "glitch-image-block-v4.frag.cg",
            "glitch-scanline-jitter.frag.cg",
            "glitch-scanline-jitter-v.frag.cg",
        ):
            code = "\n".join(
                ln.split("//", 1)[0] for ln in (CG_DIR / fn).read_text(encoding="utf-8").splitlines()
            )
            self.assertNotIn("sin(", code, f"{fn} should use transcendental-free hash instead of sin()")
        v4_code = "\n".join(
            ln.split("//", 1)[0] for ln in (CG_DIR / "glitch-image-block-v4.frag.cg").read_text(encoding="utf-8").splitlines()
        )
        self.assertNotIn("pow(", v4_code, "glitch-image-block-v4.frag.cg should expand p^17 via multiplies")
        analog_code = "\n".join(
            ln.split("//", 1)[0] for ln in (CG_DIR / "glitch-analog-noise.frag.cg").read_text(encoding="utf-8").splitlines()
        )
        self.assertIn("if (_Params.z < 1.0", analog_code, "glitch-analog-noise.frag.cg should guard uniform luminance jitter")

    def test_postprocessing_and_rubcompat_compile_csharp5(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc.exe not available")
        import sys
        sys.path.insert(0, str(REPO / "scripts"))
        import locate  # noqa: E402
        managed = locate.default_game() / "Rubinite_Data" / "Managed"
        if not (managed / "Assembly-CSharp.dll").is_file():
            self.skipTest(f"Rubinite Managed dir not present at {managed}")

        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            built = {}
            for name in ("Unity.Postprocessing.Runtime", "RubCompat"):
                entry = [a for a in pack["assemblies"] if a["name"] == name][0]["replacement"]
                srcs = []
                for pat in entry["sources"]:
                    srcs.extend(sorted((REPO / "recovered").glob(pat)))
                out = td_path / f"{name}.dll"
                cmd = [str(csc), "/nologo", "/nostdlib+", "/noconfig", "/langversion:5", "/target:library", f"/out:{out}"]
                if entry.get("unsafe"):
                    cmd.append("/unsafe+")
                for ref in entry["references"]:
                    rp = built.get(ref) or (managed / ref)
                    cmd.append(f"/r:{rp}")
                cmd.extend(str(s) for s in srcs)
                res = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{name} compile failed:\n{res.stdout}\n{res.stderr}")
                built[f"{name}.dll"] = out


if __name__ == "__main__":
    unittest.main()
