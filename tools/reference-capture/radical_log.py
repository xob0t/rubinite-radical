"""Platform-independent Radical log parser (shared by capture.py and perf_compare.py)."""

import re
import sys


def parse_radical_log(path):
    """[(frame, scene)] for each scene Radical loaded, from its radical.log.

    Radical's LoadScene line ends with the frame it loads in ("[frame N]", "[before frame 0]" for the first scene). A
    log from an older Radical has no such tag: the frame is then the last one any line named before the load, which can
    be hundreds of frames early (nothing names a frame through a quiet cutscene), so this warns about it."""
    loads, frame, untagged = [], 0, []
    tag = re.compile(r"\[frame (\d+)")
    end = re.compile(r"I progress frame (\d+) end")
    load = re.compile(r"I scene\s+LoadScene\(\d+ '([^']+)'")
    own = re.compile(r"\[(?:frame (\d+)|before frame 0)\]\s*$")
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = load.search(line)
            if m:
                o = own.search(line)
                if o:
                    frame = int(o.group(1) or 0)
                else:
                    untagged.append(m.group(1))
                loads.append((frame, m.group(1)))
                continue
            m = tag.search(line)
            if m:
                frame = int(m.group(1))
            m = end.search(line)
            if m:
                frame = int(m.group(1)) + 1
    if untagged:
        print(f"warning: {path}: {len(untagged)} LoadScene line(s) name no frame (from a Radical before LoadScene named its "
              f"frame): their frames are guesses, possibly hundreds of frames early ({', '.join(untagged)})",
              file=sys.stderr)
    return loads
