"""Tests for recovered/game-pack.json, recovered/build.py, and MIT license hygiene."""

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered"))
sys.path.insert(0, str(REPO / "scripts"))
import build  # noqa: E402
import locate  # noqa: E402

HEX64 = re.compile(r"^[0-9a-f]{64}$")
TITLE_ID = re.compile(r"^[A-Z]{4}[0-9]{5}$")

EXPECTED_PINS = {
    "Rubinite.exe": (667136, "de38d30eed704ee54da12a52d8c59cee2b056bceedade1c1f51d4bcce357fe2f"),
    "UnityPlayer.dll": (36730288, "6aaaa964ebb34fb3d72f14288729e64002e3b917062e313a3452f73a2a9c4cba"),
    "Rubinite_Data/globalgamemanagers": (3808004, "1179ba1a49c69141fe07011e89cc8656001de7e020443e77aaf2f98143ce2596"),
    "Rubinite_Data/Managed/Assembly-CSharp.dll": (
        1359360,
        "5eae3b4bd0ea703c8978a1e63d9f65fdefb7fd4c1036b92e847f526813893f23",
    ),
    "Rubinite_Data/Managed/Assembly-CSharp-firstpass.dll": (
        652800,
        "0d4fb0ec38cd265b259c5b6b950efc78d9cb7b466d3e83c5912e0589dcb86a0a",
    ),
}

REQUIRED_ACTIVE_ASSEMBLIES = {
    "Assembly-CSharp",
    "Assembly-CSharp-firstpass",
    "PugTool",
    "RubyTextMeshPro",
    "AllIn1SpriteShaderAssembly",
    "UnityEngine.UI",
    "Unity.InternalAPIEngineBridge.004",
    "Unity.TextMeshPro",
    "UniTask",
    "Cinemachine",
    "FMODUnity",
    "DOTween",
    "Unity.Timeline",
    "Febucci.TextAnimator.Runtime",
    "Unity.2D.Tilemap.Extras",
    "Sirenix.OdinInspector.Attributes",
}

MUST_BE_EXCLUDED = {
    "UniTask.Linq",
    "UniTask.DOTween",
    "UniTask.TextMeshPro",
    "AmplifyColor",
    "Coffee.UIParticle.R",
    "FMODUnityResonance",
    "Unity.2D.PixelPerfect",
    "Unity.RenderPipelines.Core.Runtime",
    "Newtonsoft.Json",
    "Unity.Postprocessing.Runtime",
    "Unity.Burst",
    "Unity.Collections",
    "Unity.Mathematics",
    "Unity.2D.SpriteShape.Runtime",
    "Unity.2D.Animation.Runtime",
    "com.rlabrecque.steamworks.net",
    "Mixpanel",
    "DiscordWebhook",
}

REQUIRED_FORBID_NATIVE = {
    "steam_api64",
    "fmodstudio",
    "kernel32",
    "InControlNative",
    "XInputInterface",
    "lib_burst_generated",
}

# Identifiers from GPL-3.0 vita-port-kit / rubinite-vita partial-kit files that must NEVER appear in code.
FORBIDDEN_GPL_MARKERS = [
    "vitakit",
    "RubFlags",
    "ProbeFiles",
    "LoadTimer",
    "USCSandbox",
    "kit:compat",
]


class GamePackTest(unittest.TestCase):
    def setUp(self):
        self.manifest = build.load_manifest()

    def test_mono_game_pack_schema_and_pins(self):
        m = self.manifest
        self.assertEqual(m["format"], 1)
        self.assertEqual(m["name"], "rubinite")
        self.assertEqual(m["scripting"], "mono")
        self.assertEqual(m["unity_version"], "6000.3.23f1")

        # Verify all 5 build pins
        builds = m["game"]["builds"]
        self.assertGreaterEqual(len(builds), 1)
        b0 = builds[0]
        self.assertEqual(b0["name"], "Steam build 26734516")
        self.assertEqual(set(b0["files"].keys()), set(EXPECTED_PINS.keys()))
        for rel, (size, digest) in EXPECTED_PINS.items():
            entry = b0["files"][rel]
            self.assertEqual(entry["size"], size, rel)
            self.assertRegex(entry["sha256"], HEX64)
            self.assertEqual(entry["sha256"], digest, rel)

        # Verify active assembly closure and exclusions
        active = {a["name"] for a in m["assemblies"]}
        self.assertEqual(active, REQUIRED_ACTIVE_ASSEMBLIES)
        self.assertTrue(active.isdisjoint(MUST_BE_EXCLUDED))
        self.assertTrue(MUST_BE_EXCLUDED.issubset(set(m["exclude_assemblies"])))
        self.assertTrue(REQUIRED_FORBID_NATIVE.issubset(set(m["forbid_native"])))

        # Verify every glob in pass_sources and compat_sources resolves to existing files
        pack_dir = REPO / "recovered"
        for key in ("pass_sources", "compat_sources"):
            for pattern in m[key]:
                hits = sorted(pack_dir.glob(pattern))
                self.assertGreater(len(hits), 0, f"{key}: {pattern} matched no files")

        # Verify Vita section
        vita = m["vita"]
        self.assertRegex(vita["title_id"], TITLE_ID)
        self.assertEqual(vita["title_id"], "RUBI00001")
        self.assertEqual(vita["title"], "Rubinite")
        self.assertEqual(vita["short_title"], "Rubinite")
        self.assertEqual(vita["data"], "ux0:radical-data/rubinite/Data")
        self.assertEqual(vita["platform"], "WindowsPlayer")

    def test_wrapper_rejects_reserved_args(self):
        self.assertEqual(build.reserved(["--pack", "x"]), ["--pack"])
        self.assertEqual(build.reserved(["--pack=x"]), ["--pack=x"])
        self.assertEqual(build.reserved(["--pa", "x"]), ["--pa"])
        self.assertEqual(build.reserved(["--wo=x"]), ["--wo=x"])
        self.assertEqual(build.reserved(["--work", "w"]), ["--work"])
        self.assertEqual(build.reserved(["--", "--pack", "x"]), [])
        self.assertEqual(build.reserved(["--arch", "armv7"]), [])

    def test_verify_build_pins_on_steam_install(self):
        install = locate.default_game()
        if not (install / "Rubinite.exe").is_file():
            self.skipTest(f"Steam install not present at {install}")
        name, hashes = build.verify_build_pins(install, self.manifest)
        self.assertEqual(name, "Steam build 26734516")
        self.assertEqual(len(hashes), 5)

    def test_zero_gpl_references_in_code(self):
        code_dirs = [REPO / "scripts", REPO / "recovered" / "compat", REPO / "recovered" / "passes", REPO / "tools"]
        for d in code_dirs:
            if not d.is_dir():
                continue
            for path in d.rglob("*"):
                if not path.is_file() or path.suffix not in (".py", ".cs", ".json"):
                    continue
                if path.name == "test_game_pack.py":
                    continue
                text = path.read_text(encoding="utf-8")
                for marker in FORBIDDEN_GPL_MARKERS:
                    self.assertNotIn(marker, text, f"Forbidden GPL marker {marker!r} found in {path}")


if __name__ == "__main__":
    unittest.main()
