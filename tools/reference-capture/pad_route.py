"""Turn a keyboard/mouse route (routes/*.txt) into the same route on the PS Vita pad.

    python -I tools/reference-capture/pad_route.py routes/nestling-win.txt -o work/nestling-win-pad.txt

On the PS Vita, RubCompat.Pad puts Rubinite in ControllerType.JoyStick, so the game reads only InControl's pad actions:
a keyboard route moves nothing there. This writes the pad route a player would play, with the game's default joystick
bindings (Joystick.SetToDefault) on RubCompat.Pad's PS Vita joystick 1 layout:

    Space -> Cross (0, Dash)          mouse 0 -> Square (2, Attack)      F -> Circle (1, Shoot)
    E -> Triangle (3, Interact)       mouse 1 -> R (5, FocusAiming)      LeftShift -> L (4, CriticalStrike)
    R -> D-pad up (UseHPBottle)       Return -> Cross (UI Enter)         Escape -> Start (7)
    W/A/S/D -> left stick (axes 0, 1; y down)

A pad aims with the left stick (IController.AimingStick is the Move action; Joystick.AimingDirection keeps the last
direction longer than 0.5). So while an attack or Focus button is held, the stick points where the mouse pointed,
measured from the screen centre (the camera follows the player); otherwise it is the WASD direction. Frame numbers and
every other line (calls, comments, `end`) are kept, and `frame -1 connect joystick1 "PS Vita"` is added, so a PC run
takes the same code path as the console.

The pad route doesn't replay the keyboard route's fight to the frame (a stick aim is not a pointer, and the player
drifts a little during an attack), so it is for load and perf runs on the console, not for traces against references.
"""
import argparse
import math
import re
import sys
from pathlib import Path

BUTTONS = {"space": 0, "return": 0, "keypadenter": 0, "f": 1, "e": 3, "leftshift": 4, "escape": 7}
MOUSE_BUTTONS = {0: 2, 1: 5}
DPAD_UP_KEYS = {"r"}
STICK_KEYS = {"w": (0, -1), "s": (0, 1), "a": (-1, 0), "d": (1, 0)}
CENTER = (960.0, 540.0)


class Pad:
    def __init__(self):
        self.keys = set()        # held WASD keys
        self.mouse = CENTER
        self.mouse_held = set()  # held mouse buttons (0 attack, 1 focus)
        self.stick = (0.0, 0.0)

    def target(self):
        if self.mouse_held:
            dx, dy = self.mouse[0] - CENTER[0], self.mouse[1] - CENTER[1]  # mouse y grows upward
            n = math.hypot(dx, dy)
            if n > 1e-3:
                return (round(dx / n, 3), round(-dy / n, 3))
        x = sum(STICK_KEYS[k][0] for k in self.keys)
        y = sum(STICK_KEYS[k][1] for k in self.keys)
        n = math.hypot(x, y)
        return (round(x / n, 3), round(y / n, 3)) if n else (0.0, 0.0)


def button(frame, idx, down):
    return f"frame {frame} button joystick1 {idx} {'down' if down else 'up'}"


def key_events(frame, key, down):
    k = key.lower()
    if k in BUTTONS:
        return [button(frame, BUTTONS[k], down)]
    if k in DPAD_UP_KEYS:
        return [button(frame, 8, down), f"frame {frame} axis joystick1 6 {'1.0' if down else '0.0'}"]
    raise SystemExit(f"pad_route: no pad binding for key {key!r} (frame {frame})")


def convert(lines):
    out = ['frame -1 connect joystick1 "PS Vita"']
    pad = Pad()
    pending = {}  # frame -> list of (key, down) releases from `tap`
    events = []   # (frame, order, line-or-action)
    order = 0
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            events.append((None, order, raw.rstrip("\n")))
            order += 1
            continue
        events.append((int(s.split()[1]) if s.startswith("frame ") else None, order, s))
        order += 1
    # Walk the events in file order (scripts are already in frame order), keeping each frame's stick last.
    cur_frame = None

    def flush_stick(frame):
        tgt = pad.target()
        res = []
        if frame is not None and tgt != pad.stick:
            if tgt[0] != pad.stick[0]:
                res.append(f"frame {frame} axis joystick1 0 {tgt[0]}")
            if tgt[1] != pad.stick[1]:
                res.append(f"frame {frame} axis joystick1 1 {tgt[1]}")
            pad.stick = tgt
        return res

    def release_taps_before(frame):
        res = []
        for f in sorted(k for k in pending if frame is None or k < frame):
            for key in pending.pop(f):
                res += key_events(f, key, False)
            res += flush_stick(f)
        return res

    for frame, _, s in events:
        if frame is None:
            out.append(s)
            continue
        if cur_frame is not None and frame != cur_frame:
            out += flush_stick(cur_frame)
        out += release_taps_before(frame)
        cur_frame = frame
        a = s.split()
        verb = a[2]
        if verb in ("call", "end"):
            out += flush_stick(frame)
            out.append(s)
        elif verb in ("down", "up"):
            k = a[3].lower()
            if k in STICK_KEYS:
                (pad.keys.add if verb == "down" else pad.keys.discard)(k)
            else:
                out += key_events(frame, a[3], verb == "down")
        elif verb == "tap":
            n = int(a[4]) if len(a) > 4 else 2
            k = a[3].lower()
            if k in STICK_KEYS:
                raise SystemExit(f"pad_route: tap of a stick key at frame {frame}")
            out += key_events(frame, a[3], True)
            pending.setdefault(frame + n, []).append(a[3])
        elif verb == "mouse":
            pad.mouse = (float(a[3]), float(a[4]))
        elif verb in ("mousedown", "mouseup"):
            b = int(a[3])
            if b not in MOUSE_BUTTONS:
                raise SystemExit(f"pad_route: no pad binding for mouse button {b} (frame {frame})")
            if verb == "mousedown":
                pad.mouse_held.add(b)
                out += flush_stick(frame)  # aim before the press lands
                out.append(button(frame, MOUSE_BUTTONS[b], True))
            else:
                pad.mouse_held.discard(b)
                out.append(button(frame, MOUSE_BUTTONS[b], False))
        else:
            raise SystemExit(f"pad_route: can't convert {s!r}")
    if cur_frame is not None:
        out += flush_stick(cur_frame)
    out += release_taps_before(None)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("route", type=Path)
    ap.add_argument("-o", "--out", type=Path)
    a = ap.parse_args()
    text = a.route.read_text(encoding="utf-8").splitlines()
    if any(re.match(r"\s*frame\s+-?\d+\s+(axis|button|connect)\b", l) for l in text):
        raise SystemExit("pad_route: the route already drives a pad")
    head = [f"# TEST-ONLY pad version of {a.route.name}, written by tools/reference-capture/pad_route.py."]
    res = "\n".join(head + convert(text)) + "\n"
    if a.out:
        a.out.write_text(res, encoding="utf-8")
    else:
        sys.stdout.write(res)


if __name__ == "__main__":
    main()
