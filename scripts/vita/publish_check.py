"""Checks stage_data.py's publish program on the Vita host, in a scratch folder under /tmp there (removed at the end), not in
the staging tree. Nothing of the game is sent.

    python -I scripts/vita/publish_check.py

The scenarios (scripts/vita/publish_check_host.py): a first publish names both version folders in one request and
points the links; a republish of versions already there writes the same request; --keep 2 removes the oldest data
version; a damaged, requested version that a run holds is repaired under a new name (the request switches, the held
folder is never moved or removed, and it loses its record) and goes at the next publish once the hold is gone; a
requested version whose manifest is {} is replaced by a forced republish; and a publish whose session drops (output
closed, SIGHUP) while it checks a 3 GiB version under the lock finishes, keeping the lock until it ends.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    spec = importlib.util.spec_from_file_location("rubinite_stage_data", HERE / "stage_data.py")
    stage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stage)
    driver = (HERE / "publish_check_host.py").read_text(encoding="utf-8")
    program = f"PUBLISH = {stage.staging.PUBLISH!r}\nVERIFY = {stage.staging.VERIFY!r}\n" + driver
    return subprocess.run(["ssh", stage.HOST, "python3 -"], input=program.encode("utf-8")).returncode


if __name__ == "__main__":
    sys.exit(main())
