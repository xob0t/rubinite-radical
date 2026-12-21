"""Tests for tools/reference-capture/capture.py's parse_radical_log: scene loads and the frames they happened in."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture import Anchors, parse_radical_log  # noqa: E402

# Shaped like radical.log: the first scene loads before frame 0, then a long stretch names no frame before two loads.
# The tagged load lines are the ones Radical prints (its player::scene_load_log_line, checked by its
# scene_lifetime_test): "... scripts) [frame N]" and "... scripts) [before frame 0]".
LOG = """I scene    LoadScene(0 'GameStartup', mode=Single) -> handle 1 (3 GameObjects, 2 scripts){first}
I progress frame 0 end: active scene 'GameStartup', 1 loaded
I icall    #412 impl UnityEngine.SpriteMask::set_sprite_Injected(System.IntPtr,System.IntPtr) [frame 10428 LateUpdate] caller x
I stats    frames 10200-10499: work p50 19.17 p99 29.13 max 33.35 ms
I scene    LoadScene(50 'SceneTransition', mode=Additive) -> handle 8 (0 GameObjects, 0 scripts){transition}
I scene    LoadScene(8 'TutorialLevel', mode=Additive) -> handle 9 (1916 GameObjects, 1748 scripts){level}
I icall    #417 impl UnityEngine.Transform::SetAsLastSibling_Injected(System.IntPtr) [frame 11405 PlayerUI.Start] caller x
"""


def parse(text):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "radical.log"
        p.write_text(text, encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            loads = parse_radical_log(p)
        return loads, err.getvalue()


class ParseRadicalLog(unittest.TestCase):
    def test_same_frame_loads_keep_the_log_order(self):
        # Two scenes loading in one frame, in the log's order TitleMenu then HUD: the later one anchors the frames
        # after. Sorting by (frame, name) would put HUD first and anchor them on TitleMenu.
        anchors = Anchors([(0, "GameStartup"), (670, "SceneTransition"), (670, "TitleMenu"), (670, "HUD")])
        self.assertEqual([p[1] for p in anchors.points], ["start", "GameStartup#1", "TitleMenu#1", "HUD#1"])
        self.assertEqual(anchors.of(700)[1], "HUD#1")

    def test_load_lines_that_name_their_frame(self):
        loads, err = parse(LOG.format(first=" [before frame 0]", transition=" [frame 11402]", level=" [frame 11402]"))
        self.assertEqual(loads, [(0, "GameStartup"), (11402, "SceneTransition"), (11402, "TutorialLevel")])
        self.assertEqual(err, "")

    def test_untagged_loads_fall_back_and_warn(self):
        loads, err = parse(LOG.format(first="", transition="", level=""))
        # The old guess: the last frame any line named (here ~1000 frames before the real loads).
        self.assertEqual(loads, [(0, "GameStartup"), (10428, "SceneTransition"), (10428, "TutorialLevel")])
        self.assertIn("3 LoadScene line(s) name no frame", err)
        self.assertIn("TutorialLevel", err)

    def test_perf_compare_imports_without_winreg(self):
        import subprocess

        perf_path = Path(__file__).resolve().parents[2] / "perf_compare.py"
        code = (
            "import importlib.util, sys\n"
            "sys.modules['winreg'] = None\n"
            f"spec = importlib.util.spec_from_file_location('_test_perf_compare_linux', {str(perf_path)!r})\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "assert callable(mod.parse_radical_log)\n"
            "assert 'capture' not in sys.modules\n"
        )
        res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
