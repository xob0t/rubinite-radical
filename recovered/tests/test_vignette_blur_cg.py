"""Tests for Custom/VignetteBlur Vita Cg program (recovered/cg/vignette-blur.{vert,frag}.cg)."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CG_DIR = REPO / "recovered" / "cg"
MANIFEST_PATH = CG_DIR / "cg-programs.txt"
VERT_PATH = CG_DIR / "vignette-blur.vert.cg"
FRAG_PATH = CG_DIR / "vignette-blur.frag.cg"

PSP2CGC_CANDIDATES = (
    Path(r"C:\vitasdk\sdk\host_tools\bin\psp2cgc.exe"),
)

PSP2CGC_STRICT_FLAGS = (
    "-entry", "main",
    "-fx",
    "-O3",
    "-nofastmath",
    "-nofastint",
    "-W4",
    "-Werror",
    "-lang", "en",
    "-nocolor",
)


def find_psp2cgc():
    env = os.environ.get("PSP2CGC")
    if env and Path(env).is_file():
        return Path(env)
    found = shutil.which("psp2cgc")
    if found:
        return Path(found)
    for cand in PSP2CGC_CANDIDATES:
        if cand.is_file():
            return cand
    return None


class VignetteBlurCgSourceTest(unittest.TestCase):
    def test_manifest_registration_and_no_grabtex_sampling(self):
        lines = [
            ln.strip()
            for ln in MANIFEST_PATH.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        matches = [
            ln.split("\t")
            for ln in lines
            if ln.startswith("program\tCustom/VignetteBlur\t")
        ]
        self.assertEqual(len(matches), 1, "Expected exactly 1 Custom/VignetteBlur entry in cg-programs.txt")
        fields = matches[0]
        self.assertEqual(fields[1], "Custom/VignetteBlur")
        self.assertEqual(fields[2], "1", "Custom/VignetteBlur Pass 0 is GrabPass; drawing pass is Pass 1")
        self.assertEqual(fields[3], "-")
        self.assertEqual(fields[4], "vignette-blur.vert.cg")
        self.assertEqual(fields[5], "vignette-blur.frag.cg")
        self.assertEqual(fields[6], "blend=Zero:One")

        vert_src = VERT_PATH.read_text(encoding="utf-8")
        frag_src = FRAG_PATH.read_text(encoding="utf-8")
        # Never sample _GrabTex on GXM (no GrabPass -> 1x1 white fallback would white-out cutscenes).
        self.assertNotIn("tex2D(_GrabTex", vert_src)
        self.assertNotIn("tex2D(_GrabTex", frag_src)
        self.assertNotIn("sampler2D _GrabTex", frag_src)


class VignetteBlurPsp2cgcCompileTest(unittest.TestCase):
    def test_psp2cgc_compiles_vert_and_frag_zero_warnings(self):
        psp2cgc = find_psp2cgc()
        if psp2cgc is None:
            self.skipTest("psp2cgc not available on this host")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for stage, profile, src_path in (
                ("vert", "sce_vp_psp2", VERT_PATH),
                ("frag", "sce_fp_psp2", FRAG_PATH),
            ):
                out_gxp = tmp_path / f"vignette-blur.{stage}.gxp"
                cmd = [str(psp2cgc), "-profile", profile, *PSP2CGC_STRICT_FLAGS, "-o", str(out_gxp), str(src_path)]
                res = subprocess.run(cmd, capture_output=True, text=True)
                msg = (res.stdout + res.stderr).strip()
                self.assertEqual(res.returncode, 0, f"{stage}: psp2cgc failed:\n{msg}")
                self.assertEqual(msg, "", f"{stage}: unexpected psp2cgc warning/output:\n{msg}")
                blob = out_gxp.read_bytes()
                self.assertGreaterEqual(len(blob), 156, f"{stage}: truncated GXP")
                self.assertEqual(blob[:4], b"GXP\x00", f"{stage}: invalid GXP magic")
                if stage == "vert":
                    # POSITION attribute must stay live so sceGxmShaderPatcherCreateVertexProgram has >=1 stream/attr.
                    self.assertIn(b"position\x00", blob, "vert: POSITION attribute was optimized away")


if __name__ == "__main__":
    unittest.main()
