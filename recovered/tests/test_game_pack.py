"""Tests for recovered/game-pack.json, recovered/build.py, and MIT license hygiene."""

import importlib.util
import json
import os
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

EXPECTED_CORE_PINS = {
    "Rubinite.exe": "de38d30eed704ee54da12a52d8c59cee2b056bceedade1c1f51d4bcce357fe2f",
    "UnityPlayer.dll": "6aaaa964ebb34fb3d72f14288729e64002e3b917062e313a3452f73a2a9c4cba",
    "Rubinite_Data/globalgamemanagers": "e0573fed9a99dbddf158931ed4c24b3ed297ef3ec70039e49698784cc211af4c",
    "Rubinite_Data/Managed/Assembly-CSharp.dll": "c81154ff35bb3ed11a1a7a52085a5a871f349054597f562edda00e2bea2b19d6",
    "Rubinite_Data/Managed/Assembly-CSharp-firstpass.dll": "0d4fb0ec38cd265b259c5b6b950efc78d9cb7b466d3e83c5912e0589dcb86a0a",
}

REQUIRED_ACTIVE_ASSEMBLIES = {
    "Unity.Postprocessing.Runtime",
    "RubCompat",
    "Coffee.UIParticle",
    "Unity.2D.SpriteShape.Runtime",
    "Unity.2D.Animation.Runtime",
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
    "InControl",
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
    "Unity.Burst",
    "Unity.Collections",
    "Unity.Mathematics",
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
        self.assertEqual(
            set(m.keys()),
            {"format", "name", "game", "toolchain", "pass_sources", "vita", "assemblies"},
        )

        # The repair engine is Radical's built-in tools/recovered/engine (port_helpers 1): the pack names none.
        self.assertNotIn("engine", m["toolchain"])
        self.assertFalse((REPO / "recovered" / "engine").exists())

        game = m["game"]
        self.assertEqual(game["scripting"], "mono")
        self.assertEqual(game["binary"], "Rubinite.exe")
        self.assertEqual(game["managed_dir"], "Rubinite_Data/Managed")

        # Verify build pin format (Radical #82 Mono schema: binary + files hex64 map)
        builds = game["builds"]
        self.assertGreaterEqual(len(builds), 1)
        b0 = builds[0]
        self.assertEqual(b0["name"], "Steam build 27284952")
        self.assertEqual(b0["binary"], EXPECTED_CORE_PINS["Rubinite.exe"])
        self.assertRegex(b0["binary"], HEX64)
        files = b0["files"]
        self.assertGreaterEqual(len(files), 90)
        for rel, digest in files.items():
            self.assertIsInstance(digest, str, rel)
            self.assertRegex(digest, HEX64, rel)
        for rel, digest in EXPECTED_CORE_PINS.items():
            if rel == "Rubinite.exe":
                continue
            self.assertEqual(files.get(rel), digest, rel)

        # Every non-replacement pack assembly must be pinned under game.managed_dir
        managed_dir = game["managed_dir"]
        by_name = {a["name"]: a for a in m["assemblies"]}
        self.assertEqual(set(by_name.keys()), REQUIRED_ACTIVE_ASSEMBLIES)
        self.assertTrue(set(by_name.keys()).isdisjoint(MUST_BE_EXCLUDED))
        for name, entry in by_name.items():
            rep = entry.get("replacement")
            if rep and rep.get("new_assembly"):
                continue
            pin_key = f"{managed_dir}/{name}.dll"
            self.assertIn(pin_key, files, f"Missing build pin for active assembly {name}")

        # Verify RubCompat clean-room replacement entry
        compat = by_name["RubCompat"]["replacement"]
        self.assertTrue(compat["unsafe"])
        self.assertTrue(compat["new_assembly"])
        self.assertNotIn("UnityEngine.JSONSerializeModule.dll", compat["references"])

        # Coffee.UIParticle is replaced by the port's no-op (compat/uiparticle), not taken from the game
        uip = by_name["Coffee.UIParticle"]["replacement"]
        self.assertFalse(uip.get("new_assembly", False))
        self.assertEqual(uip["sources"], ["compat/uiparticle/*.cs"])
        self.assertIn("Coffee.UIParticle", by_name["Assembly-CSharp"]["forbid"])

        # Unity.2D.SpriteShape.Runtime is the port's managed generator (compat/spriteshape), not the game's Burst one;
        # Assembly-CSharp still names it nowhere
        ss = by_name["Unity.2D.SpriteShape.Runtime"]["replacement"]
        self.assertFalse(ss.get("new_assembly", False))
        self.assertEqual(ss["sources"], ["compat/spriteshape/*.cs"])
        self.assertIn("Unity.2D.SpriteShape.Runtime", by_name["Assembly-CSharp"]["forbid"])

        # Post Processing v2 is the port's replacement, bound by Assembly-CSharp, which may name it again
        pp = by_name["Unity.Postprocessing.Runtime"]
        self.assertEqual(pp["replacement"]["sources"], ["postprocessing/*.cs"])
        self.assertEqual(pp["replacement"]["bound_by"], ["Assembly-CSharp"])
        self.assertNotIn("new_assembly", pp["replacement"])
        self.assertNotIn("Unity.Postprocessing.Runtime", by_name["Assembly-CSharp"]["forbid"])
        self.assertIn("Unity.Postprocessing.Runtime.dll", compat["references"])

        # Verify Cinemachine strips optional Postprocessing + PixelPerfect refs
        cm = by_name["Cinemachine"]
        self.assertIn("RubiniteFixes", cm["passes"])
        self.assertIn("Unity.Postprocessing.Runtime", cm["forbid"])
        self.assertIn("Unity.2D.PixelPerfect", cm["forbid"])

        # Verify native P/Invoke guards on Assembly-CSharp and FMODUnity
        self.assertTrue(REQUIRED_FORBID_NATIVE.issubset(set(by_name["Assembly-CSharp"]["forbid_native"])))
        self.assertIn("fmodstudio", by_name["FMODUnity"]["forbid_native"])

        # Verify every glob in pass_sources and RubCompat sources resolves to existing files
        pack_dir = REPO / "recovered"
        for pattern in m["pass_sources"]:
            hits = sorted(pack_dir.glob(pattern))
            self.assertGreater(len(hits), 0, f"pass_sources: {pattern} matched no files")
        for pattern in compat["sources"]:
            hits = sorted(pack_dir.glob(pattern))
            self.assertGreaterEqual(len(hits), 7, f"RubCompat sources: {pattern} matched too few files")

        # Verify Vita section
        vita = m["vita"]
        self.assertRegex(vita["title_id"], TITLE_ID)
        self.assertEqual(vita["title_id"], "RUBI00001")
        self.assertEqual(vita["title"], "Rubinite")
        self.assertEqual(vita["short_title"], "Rubinite")
        self.assertEqual(vita["data"], "ux0:radical-data/rubinite/Data")
        self.assertEqual(vita["platform"], "WindowsPlayer")
        self.assertEqual(vita["gc_time_slice_ms"], 3)

    def test_wrapper_rejects_reserved_args(self):
        self.assertEqual(build.reserved(["--pack", "x"]), ["--pack"])
        self.assertEqual(build.reserved(["--pack=x"]), ["--pack=x"])
        self.assertEqual(build.reserved(["--pa", "x"]), ["--pa"])
        self.assertEqual(build.reserved(["--wo=x"]), ["--wo=x"])
        self.assertEqual(build.reserved(["--work", "w"]), ["--work"])
        self.assertEqual(build.reserved(["--", "--pack", "x"]), [])
        self.assertEqual(build.reserved(["--arch", "armv7"]), [])
        self.assertEqual(build._game_dir_from_args(["--game", "C:/custom"]), Path("C:/custom"))
        self.assertEqual(build._game_dir_from_args(["--game=C:/custom"]), Path("C:/custom"))
        with self.assertRaises(ValueError):
            build._game_dir_from_args(["--game"])
        with self.assertRaises(ValueError):
            build._game_dir_from_args(["--game="])

    def test_wrapper_checks_the_apis_a_build_uses(self):
        self.assertEqual(build.needs(["tools"]), ("pipeline", "port_helpers"))
        self.assertEqual(build.needs(["--arch", "armv7"]), ("pipeline", "port_helpers", "vita_target", "web_builder"))
        self.assertEqual(build.needs(["--arch=armv7"]), ("pipeline", "port_helpers", "vita_target", "web_builder"))
        self.assertEqual(build.needs(["--arch", "armv7", "vpk"]), ("pipeline", "port_helpers", "vita_target", "web_builder"))
        self.assertEqual(build.needs(["--arch", "armv7", "link"]), ("pipeline", "port_helpers", "vita_target"))
        self.assertEqual(build.needs(["--arch", "armv7", "--no-livearea", "vpk"]), ("pipeline", "port_helpers", "vita_target", "web_builder"))
        self.assertEqual(build.needs(["--arch", "armv7", "--no-trophies", "vpk"]), ("pipeline", "port_helpers", "vita_target", "web_builder"))
        self.assertEqual(build.needs(["--arch", "armv7", "--no-livearea", "--no-trophies", "vpk"]), ("pipeline", "port_helpers", "vita_target"))
        self.assertEqual(build.needs(["--", "--arch", "armv7"]), ("pipeline", "port_helpers"))

    def test_verify_build_pins_on_steam_install(self):
        install = locate.default_game()
        if not (install / "Rubinite.exe").is_file():
            self.skipTest(f"Steam install not present at {install}")
        name, hashes = build.verify_build_pins(install, self.manifest)
        self.assertEqual(name, "Steam build 27284952")
        expected_count = 1 + len(self.manifest["game"]["builds"][0]["files"])
        self.assertEqual(len(hashes), expected_count)

    def test_radical_pack_loader_accepts_manifest(self):
        radical = locate.radical(needs=("pipeline", "vita_target", "port_helpers"), exe=False)
        pack_py = radical / "tools" / "recovered" / "pack.py"
        if not pack_py.is_file():
            self.skipTest("Radical tools/recovered/pack.py not found")
        if "SCRIPTING_MODES" not in pack_py.read_text(encoding="utf-8"):
            self.skipTest("Radical checkout does not yet have Mono game-pack support (radical#82)")
        manifest_path = REPO / "recovered" / "game-pack.json"
        if os.name == "nt":
            import subprocess
            res = subprocess.run(
                [sys.executable, "-I", str(pack_py), str(manifest_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"pack.py rejected game-pack.json:\n{res.stdout}\n{res.stderr}")
            self.assertIn("scripting: mono", res.stdout)
        else:
            # On POSIX, pack.py's CLI calls p.install() with the Windows default path, so load the pack
            # directly and validate with an explicit POSIX --game override.
            pack_dir = str(pack_py.parent)
            if pack_dir not in sys.path:
                sys.path.insert(0, pack_dir)
            spec = importlib.util.spec_from_file_location("radical_pack_test", pack_py)
            pack_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(pack_mod)
            p = pack_mod.load(manifest_path)
            self.assertTrue(p.is_mono)
            self.assertEqual(p.install(override="/tmp/rubinite-stub"), Path("/tmp/rubinite-stub").resolve())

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
