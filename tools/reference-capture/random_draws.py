"""How many UnityEngine.Random values were drawn between two RUB_DET lines, from a run seeded at a level's load
(capture.py --seed-on-load / RUBINITE_SEED_ON_LOAD): replays Unity's Xorshift128 from the seed and finds each line's
probe (the next value) in the sequence. Two runs that draw a different number of values on a frame part there.

    python -I random_draws.py <det.log or radical.log> <level> <seed> [from] [to]   (frames from the load)
"""
import re
import struct
import sys

M = 0xffffffff


def seq(seed, n):
    s = [seed & M]
    for i in range(3):
        s.append((s[-1] * 1812433253 + 1) & M)
    out = []
    for _ in range(n):
        t = (s[0] ^ (s[0] << 11)) & M
        s = [s[1], s[2], s[3], (s[3] ^ (s[3] >> 19) ^ t ^ (t >> 8)) & M]
        out.append(struct.unpack("f", struct.pack("f", (s[3] & 0x7fffff) * (1.0 / 8388607.0)))[0])
    return out


def f32(x):
    return struct.unpack("f", struct.pack("f", float(x)))[0]


log, level, seed = sys.argv[1], sys.argv[2], int(sys.argv[3])
lo = int(sys.argv[4]) if len(sys.argv) > 4 else 0
hi = int(sys.argv[5]) if len(sys.argv) > 5 else 10 ** 9
S = seq(seed, 200000)
load = None
idx = 0
last = None
for line in open(log, encoding="utf-8", errors="replace"):
    if "RUB_DET load scene=" + level + " " in line and load is None:
        load = int(re.search(r" f=(\d+)", line).group(1))
        continue
    if load is None or "RUB_DET " not in line or " rnd=" not in line:
        continue
    ph = line.split("RUB_DET ")[1].split()[0]
    f = int(re.search(r" f=(\d+)", line).group(1)) - load
    r = f32(re.search(r" rnd=(\S+)", line).group(1))
    j = idx
    while j < len(S) and S[j] != r:
        j += 1
    if j >= len(S):
        print("load+%d %s: probe not in the sequence after draw %d" % (f, ph, idx))
        break
    if j != idx and lo <= f <= hi:
        print("load+%d %s: %d draw(s) (total %d)" % (f, ph, j - idx, j))
    idx = j
