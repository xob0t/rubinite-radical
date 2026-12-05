"""Writes an open-loop boss-fight input script for Radical's RADICAL_INPUT_SCRIPT (keyboard + mouse, the
game's default PC bindings: WASD move, left mouse attack aimed at the mouse, Space dash, R heal, Return
advances dialogue).

    python -I scripts/input/make_fight.py --start 600 --seconds 120 [--fps 50] [--seed 1] > fight.txt

Open loop: it doesn't see the boss. Each 1.2 s leg moves in one of eight directions (a few steps, so the
boss's swings have to follow her), turns the aim with the mouse around the player (who stays near the
screen centre, the camera follows her), attacks four times a second, dashes once across the leg, and
heals every 25 s. With RADICAL_FIXED_DT=1 a script replays the same fight frame for frame.
"""
import argparse
import math
import random

W, H = 1920, 1080  # the window: mouse positions are pixels from the bottom left


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, required=True, help="first frame of the fight")
    ap.add_argument("--seconds", type=float, default=120)
    ap.add_argument("--fps", type=int, default=62, help="frames per game second (RADICAL_FIXED_DT=1 steps 1/fixedDeltaTime; Rubinite sets 0.016 s)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--end", action="store_true", help="end the script after the fight (hand input back)")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    ev = []
    f = a.start
    last = a.start + int(a.seconds * a.fps)
    leg = int(1.2 * a.fps)
    keys = {(1, 0): ["D"], (-1, 0): ["A"], (0, 1): ["W"], (0, -1): ["S"],
            (1, 1): ["D", "W"], (-1, 1): ["A", "W"], (1, -1): ["D", "S"], (-1, -1): ["A", "S"]}
    dirs = list(keys)
    next_heal = a.start + 25 * a.fps
    angle = 0.0
    while f + leg < last:
        d = rng.choice(dirs)
        walk = int(0.35 * a.fps)
        for k in keys[d]:
            ev.append((f, f"down {k}"))
            ev.append((f + walk, f"up {k}"))
        # Dash mid-leg, sideways to the walk.
        side = (-d[1], d[0]) if rng.random() < 0.5 else (d[1], -d[0])
        side = (max(-1, min(1, side[0])), max(-1, min(1, side[1])))
        if side in keys:
            t = f + walk + 2
            for k in keys[side]:
                ev.append((t, f"down {k}"))
                ev.append((t + 8, f"up {k}"))
            ev.append((t + 1, "tap Space 2"))
        # Attacks aimed around her: the aim turns 45 degrees per attack.
        for i in range(int(leg / (a.fps / 4))):
            t = f + walk + 12 + i * (a.fps // 4)
            if t >= f + leg:
                break
            angle += math.pi / 4
            x = int(W / 2 + 300 * math.cos(angle))
            y = int(H / 2 + 300 * math.sin(angle))
            ev.append((t, f"mouse {x} {y}"))
            ev.append((t + 1, "mousedown 0"))
            ev.append((t + 3, "mouseup 0"))
        if f >= next_heal:
            ev.append((f + 1, "tap R 3"))
            next_heal += 25 * a.fps
        if rng.random() < 0.2:
            ev.append((f + 2, "tap Return 2"))  # a dialogue line between phases
        f += leg
    ev.sort(key=lambda e: e[0])
    print(f"# boss fight, open loop: make_fight.py --start {a.start} --seconds {a.seconds} --fps {a.fps} --seed {a.seed}")
    for t, e in ev:
        print(f"frame {t} {e}")
    if a.end:
        print(f"frame {last + 5} end")


if __name__ == "__main__":
    main()
