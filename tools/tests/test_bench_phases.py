"""Tests for tools/bench_phases.py's report and coverage logic (no game data, no Radical run).

    RADICAL_ROOT=<radical> python -I tools/tests/test_bench_phases.py -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bench_phases as bp  # noqa: E402

LOG = """\
RUB_BENCH_FIGHT init scene=WitchLevel phases phase=30s transition=5s cap=90s quit=1
RUB_BENCH_PHASE plan scene=WitchLevel boss=Witch type=WitchCore phases=2 cuts=656>492>0 from=hpBar1=492 at f=300
[RubCompat] RUB_PERF_SEG seg=1 scene=WitchLevel cut=phases kind=transition phase=t1 of=2 range=hp656-492 state=First frames=300-400 n=100 game_s=5.0 fps=60.00
[RubCompat] RUB_PERF_SEG seg=2 scene=WitchLevel cut=phases kind=phase phase=p1 of=2 range=hp656-492 state=First frames=400-1000 n=600 game_s=30.0 fps=60.00
[RubCompat] RUB_PERF_SEG seg=3 scene=WitchLevel cut=phases kind=transition phase=t2 of=2 range=hp492-0 state=Second frames=1000-1100 n=100 game_s=5.0 fps=60.00
[RubCompat] RUB_PERF_SEG seg=4 scene=WitchLevel cut=phases kind=phase phase=p2 of=2 range=hp492-0 state=Second frames=1100-1700 n=600 game_s=30.0 fps=20.00
[RubCompat] RUB_PERF_SEG seg=5 scene=WitchLevel cut=phases kind=death phase=d of=2 range=dead state=Final frames=1700-1800 n=100 game_s=2.0 fps=20.00 killed=1
RUB_PERF_PHASES scene=WitchLevel phases=2
"""


def frames_tsv(path):
    cols = ["frame", "work_ms", "frame_ms", "gpu_wait_ms", "disp_missed", "disp_vblanks", "disp_flips", "disp_max_ms"]
    lines = ["\t".join(cols)]
    for f in range(0, 1800):
        slow = 1100 <= f < 1800
        frame_ms = 50.0 if slow else 16.68
        work = 48.0 if slow else 12.0
        gpu = 40.0 if slow else 4.0
        missed = 2 if slow else 0
        vb = 3 if slow else 1
        lines.append("\t".join(str(v) for v in (f, work, frame_ms, gpu, missed, vb, 1, vb * 16.68)))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


class Report(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name) / "run"
        d.mkdir()
        (d / "radical.log").write_text(LOG, encoding="utf-8")
        frames_tsv(d / "frames.tsv")
        (d / "draw-log.tsv").write_text(
            "kind\tobject\tmaterial\tshader\tscene\tfirst\tlast\tframes\tranges\n"
            "sprite\tWitch\tWitchMat\tSprites/SpriteHDR\tWitchLevel\t300\t1699\t1400\t300-1699\n"
            "particles\tFire (Clone)\tFire_BakedNoise (Instance)\tShader Graphs/Fire_BakedNoise\tWitchLevel\t1800\t1900\t101\t1800-1900\n",
            encoding="utf-8")
        self.dir = d

    def tearDown(self):
        self.tmp.cleanup()

    def test_segments(self):
        segs = bp.parse_segments(LOG)
        self.assertEqual([s["phase"] for s in segs], ["t1", "p1", "t2", "p2", "d"])
        self.assertEqual((segs[3]["lo"], segs[3]["hi"]), (1100, 1700))
        self.assertEqual(bp.run_scene(LOG), "WitchLevel")

    def test_worst_phase_and_gpu_flag(self):
        fights = bp.summarize([self.dir])
        self.assertEqual(len(fights), 1)
        f = fights[0]
        self.assertTrue(f["complete"])
        self.assertEqual(f["worst"], "p2")
        p2 = next(p for p in f["phases"] if p["phase"] == "p2")
        self.assertAlmostEqual(p2["fps"], 20.0, places=1)
        self.assertGreater(p2["dropped_per_min"], 30)
        self.assertTrue(p2["gpu_bound"])  # its own work (8 ms) fits a frame, the frame waits 40 ms for the display queue
        p1 = next(p for p in f["phases"] if p["phase"] == "p1")
        self.assertFalse(p1["misses"])
        table = bp.fmt_verdicts(fights)
        self.assertIn("p2 Second hp492-0", table)

    def test_death_segment_not_in_verdict(self):
        f = bp.summarize([self.dir])[0]
        d = next(p for p in f["phases"] if p["phase"] == "d")
        self.assertEqual(d["kind"], "death")
        self.assertEqual(f["worst"], "p2")
        self.assertIn("d (death)", bp.fmt_fight_table([f]))

    def test_draw_log_windows(self):
        rows = bp.read_draw_log(self.dir / "draw-log.tsv")
        drawn = bp.drawn_in(rows, [(400, 1000), (1100, 1700)])
        self.assertEqual([r["object"] for r in drawn], ["Witch"])
        self.assertEqual(bp.clean_name("Fire_BakedNoise (Instance) (Instance)"), "Fire_BakedNoise")
        self.assertEqual(bp.clean_name("Fire (Clone)"), "Fire")
        self.assertEqual(bp.clean_name("Smoke_Particle(Clone)"), "Smoke_Particle")


class FakeGraph:
    def __init__(self, files):
        self.files = files

    def file(self, name):
        return self.files.get(name)

    def get(self, key):
        f = self.files.get(key[0])
        return f["obj"].get(str(key[1])) if f else None


def tr(go, kids=()):
    return {"t": "Transform", "e": [["level1", k] for k in kids] + [["level1", go]]}


def go(name, *comps):
    return {"t": "GameObject", "n": name, "e": [["level1", c] for c in comps]}


class Known(unittest.TestCase):
    """A hole only the intro cutscene reaches is known; one the fight reaches too stays a hole."""

    def setUp(self):
        level = {
            "1": tr(10, [2]), "10": go("[Cutscene]", 1),
            "2": tr(11, [3]), "11": go("BeastAppearCutscene", 2),
            "3": tr(12), "12": go("WaveFx", 3, 13),
            "13": {"t": "ParticleSystemRenderer", "go": ["level1", 12], "mats": [["res", 100], ["res", 101]],
                   "e": [["res", 100], ["res", 101], ["level1", 12]]},
            "4": tr(14), "14": go("Boss", 4, 15),
            "15": {"t": "SpriteRenderer", "go": ["level1", 14], "mats": [["res", 101]], "e": [["res", 101], ["level1", 14]]},
        }
        res = {"100": {"t": "Material", "n": "IntroOnly", "e": []}, "101": {"t": "Material", "n": "Shared", "e": []}}
        g = FakeGraph({"level1": {"obj": level}, "res": {"obj": res}})
        parent = {("level1", int(k)): None for k in level}
        parent[("res", 100)] = ("level1", 13)
        parent[("res", 101)] = ("level1", 13)
        self.inv = {"graph": g, "parent": parent, "level": "level1"}

    def test_paths(self):
        self.assertEqual(bp.hierarchy_path(self.inv["graph"], ("level1", 13)), "[Cutscene]/BeastAppearCutscene/WaveFx")

    def test_intro_only_is_known(self):
        self.assertEqual(bp.known_reason(self.inv, "BeastLevel", "material", "IntroOnly"), "intro")
        self.assertEqual(bp.known_reason(self.inv, "BeastLevel", "particle", "WaveFx"), "intro")
        self.assertIn("intro", bp.REASONS)

    def test_name_rules(self):
        self.assertEqual(bp.known_reason(self.inv, "QueenLevel", "material", "Fire_Normal"), "fire-default")
        self.assertIsNone(bp.known_reason(self.inv, "QueenLevel", "material", "Fire_Blood"))

    def test_shared_stays_a_hole(self):
        self.assertIsNone(bp.known_reason(self.inv, "BeastLevel", "material", "Shared"))
        self.assertIsNone(bp.known_reason(self.inv, "BeastLevel", "shader", "S", ["IntroOnly", "Shared"]))


class NeverOn(unittest.TestCase):
    """What the game's data can never show: an inactive object no curve turns on and nothing outside names, a disabled
    renderer, what only a disabled script names. A curve or an outside reference keeps it a hole."""

    def setUp(self):
        import zlib

        def comp(t, go, *edges, **kw):
            return dict({"t": t, "go": ["level1", go], "e": [["level1", go]] + [list(e) for e in edges]}, **kw)

        level = {
            # Boss (Animator, a script naming Templ/Item and a disabled script naming a prefab)
            "1": tr(10, [2, 3, 4, 5]), "10": go("Boss", 1, 11, 12, 13),
            "11": comp("Animator", 10, ("res", 200)),
            "12": comp("MonoBehaviour", 10, ("level1", 50), en=True),
            "13": comp("MonoBehaviour", 10, ("res", 300), en=False),
            # Boss/Warn: off, a clip turns it on
            "2": tr(20, [7]), "20": dict(go("Warn", 2), a=False),
            "7": tr(21), "21": go("Diamond", 7, 22),
            "22": {"t": "SpriteRenderer", "go": ["level1", 21], "en": True, "mats": [["res", 101]],
                   "e": [["res", 101], ["level1", 21]]},
            # Boss/Dead: off, nothing turns it on
            "3": tr(30, [8]), "30": dict(go("Dead", 3), a=False),
            "8": tr(31), "31": go("Icon", 8, 32),
            "32": {"t": "SpriteRenderer", "go": ["level1", 31], "en": True, "mats": [["res", 102]],
                   "e": [["res", 102], ["level1", 31]]},
            # Boss/Templ: off, but the script names Templ/Item
            "4": tr(40, [9]), "40": dict(go("Templ", 4), a=False),
            "9": tr(50), "50": go("Item", 9, 51),
            "51": {"t": "SpriteRenderer", "go": ["level1", 50], "en": True, "mats": [["res", 103]],
                   "e": [["res", 103], ["level1", 50]]},
            # Boss/Off: on, its renderer disabled
            "5": tr(60), "60": go("Off", 5, 61),
            "61": {"t": "SpriteRenderer", "go": ["level1", 60], "en": False, "mats": [["res", 104]],
                   "e": [["res", 104], ["level1", 60]]},
        }
        res = {
            "200": {"t": "AnimatorController", "e": [["res", 201]]},
            "201": {"t": "AnimationClip", "act": [zlib.crc32(b"Warn")], "ena": [], "e": []},
            "300": {"t": "GameObject", "n": "SpawnedFx", "e": []},
            "101": {"t": "Material", "n": "WarnMat", "e": []},
            "102": {"t": "Material", "n": "DeadMat", "e": []},
            "103": {"t": "Material", "n": "ItemMat", "e": []},
            "104": {"t": "Material", "n": "OffMat", "e": []},
        }
        g = FakeGraph({"level1": {"obj": level}, "res": {"obj": res}})
        parent = {("level1", int(k)): None for k in level}
        for m, r in ((101, 22), (102, 32), (103, 51), (104, 61)):
            parent[("res", m)] = ("level1", r)
        parent[("res", 300)] = ("level1", 13)
        parent[("res", 200)] = ("level1", 11)
        parent[("res", 201)] = ("res", 200)
        self.inv = {"graph": g, "parent": parent, "level": "level1", "scene": "BeastLevel"}

    def test_never_on(self):
        n = bp.never_on(self.inv)
        self.assertEqual(n.get(("level1", 32)), "never-on")   # under Dead
        self.assertEqual(n.get(("level1", 61)), "never-on")   # disabled renderer
        self.assertEqual(n.get(("level1", 13)), "disabled-script")
        self.assertNotIn(("level1", 22), n)                   # a clip turns Warn on
        self.assertNotIn(("level1", 51), n)                   # the script names Item
        self.assertNotIn(("level1", 12), n)

    def test_known(self):
        kr = bp.known_reason
        self.assertEqual(kr(self.inv, "BeastLevel", "material", "DeadMat"), "never-on")
        self.assertEqual(kr(self.inv, "BeastLevel", "material", "OffMat"), "never-on")
        self.assertIsNone(kr(self.inv, "BeastLevel", "material", "WarnMat"))
        self.assertIsNone(kr(self.inv, "BeastLevel", "material", "ItemMat"))
        self.assertEqual(bp.set_aside(self.inv, ("level1", 13)), "disabled-script")

    def test_cube_mode_path(self):
        def rule(path):
            return next((r for rx, r in bp.PATH_RULES if bp.re.search(rx, path)), None)
        self.assertEqual(rule("[Battle]/WitchCore/Pivot/Animator/Prototype/GrabAttackSignal/ReadyIcon"), "cube-mode")
        self.assertIsNone(rule("[Battle]/MasterCore/Pivot/Animator/FXs/AttackWarningSignal/Animator/Prototype/Isometric"
                               " Diamond"))
        for r in ("never-on", "disabled-script", "cube-mode", "unused-attack"):
            self.assertIn(r, bp.REASONS)


if __name__ == "__main__":
    unittest.main()
