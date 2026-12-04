"""recovered/build.py's Vita heap default (with_vita_heap)."""

import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("rubinite_build", Path(__file__).resolve().parents[1] / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


class VitaHeap(unittest.TestCase):
    def test_armv7_gets_the_default(self):
        self.assertEqual(build.with_vita_heap(["--arch", "armv7", "vpk"]),
                         ["--vita-heap-mb", str(build.VITA_HEAP_MB), "--arch", "armv7", "vpk"])
        self.assertEqual(build.with_vita_heap(["--arch=armv7"])[:2], ["--vita-heap-mb", str(build.VITA_HEAP_MB)])

    def test_given_heap_and_other_arches_are_left(self):
        for args in (["--arch", "armv7", "--vita-heap-mb", "300"], ["--arch=armv7", "--vita-heap-mb=200"],
                     ["--arch", "x64"], ["vpk"], ["--", "--arch", "armv7"]):
            self.assertEqual(build.with_vita_heap(list(args)), args)


if __name__ == "__main__":
    unittest.main()
