"""Reference screenshots from the real Rubinite, at the spots of a Radical run (docs/reference-capture.md).

    python -I tools/reference-capture/capture.py --route <radical input script> --radical-log <radical.log> \
        --shots 1250,1400,11000,13499,14999 [--landmarks 1,60,250] [--out <reference folder>] [--game <install>]

It builds RefCapture.dll (tools/reference-capture/RefCapture) against the game's Managed DLLs, turns the Radical run's
input script and shot frames into a plan anchored on scene loads (Radical's frame F in scene S, which Radical loaded at
frame L, is the real game's frame "S loaded + (F - L)"), and starts the game's own Rubinite.exe through its
UnityDoorstop with --doorstop-target-assembly pointing at RefCapture.dll. The game folder is only read.

The game runs on its own hidden desktop at BelowNormal priority (hidden_launch.py), muted (FMOD NOSOUND, Unity audio at
0), without Steam (SteamManager takes the game's own "no app id" path), without Mixpanel, with saves in a sandbox under
work/, and quits after its last shot. Unity's PlayerPrefs (the registry key) and the player's real save folder are
snapshotted before and checked after: the registry key is put back as it was, and a changed save folder is reported
and restored from the copy.

Shots go to <out>/<scene>/shot-<radical frame>.png and <out>/<scene>/landmark-load+<n>.png, described in
<out>/index.json; each run's log, plan and Unity log stay in <out>/runs/<timestamp>/.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import hidden_launch  # noqa: E402

COMPANY, PRODUCT = "Cup Dog Games", "Rubinite"
REG_KEY = rf"Software\{COMPANY}\{PRODUCT}"
TRANSIENT_SCENES = ("SceneTransition",)
FIRST_SCENE = "GameStartup"
BOOT_WATCHDOG_S = 5.0
MUTE_WATCHDOG_S = 15.0
BOOT_PATCHED_RE = re.compile(r"patched \d+ of 7 methods at boot")
BOOT_FAIL_PATTERNS = (
    "boot failed",
    "patch target missing for setoutput",
)


def _read_logs(*paths):
    chunks = []
    for p in paths:
        if p.is_file():
            chunks.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def boot_failure_reason(*paths):
    """Return the first fatal RefCapture boot failure line found in logs, or None."""
    for p in paths:
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            low = line.lower()
            if any(pat in low for pat in BOOT_FAIL_PATTERNS):
                return line.strip()
    return None


def has_boot_confirmation(*paths):
    """True once RefCapture has logged both FMOD.System.setOutput prefix and boot patch count."""
    text = _read_logs(*paths)
    return "prefix FMOD.System.setOutput" in text and bool(BOOT_PATCHED_RE.search(text))


def has_mute_confirmation(*paths):
    """True once RefCapture has logged FMOD NOSOUND (or, with --wav, WAVWRITER: a file, no device) or master-muted
    confirmation."""
    text = _read_logs(*paths)
    return ("FMOD setOutput" in text and ("-> NOSOUND" in text or "-> WAVWRITER" in text)) or "master muted" in text


def allocate_run_dir(out_dir, stamp):
    """Create a fresh <out_dir>/runs/<stamp> folder without reusing an existing run directory."""
    runs_root = Path(out_dir) / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    candidate = stamp
    suffix = 0
    while True:
        run_dir = (runs_root / candidate).resolve()
        try:
            run_dir.mkdir(exist_ok=False)
            return run_dir, candidate
        except FileExistsError:
            suffix += 1
            candidate = f"{stamp}-{suffix}"


def clear_run_logs(run_dir):
    """Remove any stale refcap.log or player.log before launching the game."""
    for name in ("refcap.log", "player.log"):
        p = Path(run_dir) / name
        if p.exists():
            p.unlink()


def foreign_relaunch_detected(exit_code, foreign_pids):
    """True when our Rubinite.exe exited and a different Rubinite.exe PID appeared (e.g. Steam relaunch)."""
    return exit_code is not None and bool(foreign_pids)


# ------------------------------------------------------------------------------------------------ inputs

def game_dir(arg):
    if arg:
        return Path(arg)
    if os.environ.get("RUBINITE_GAME"):
        return Path(os.environ["RUBINITE_GAME"])
    pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
    return Path(pack["game"]["install"])


def default_out():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "radical" / "reference" / "rubinite"


def find_dotnet(arg):
    if arg:
        return Path(arg)
    if os.environ.get("RADICAL_DOTNET"):
        return Path(os.environ["RADICAL_DOTNET"])
    kit = Path(os.environ.get("VITA_PORT_KIT_HOME") or Path(os.environ.get("LOCALAPPDATA", "")) / "vita-port-kit")
    for cand in sorted(kit.glob("dotnet-*/dotnet.exe"), reverse=True):
        return cand
    found = shutil.which("dotnet")
    if found:
        return Path(found)
    sys.exit("no dotnet SDK found: pass --dotnet or set RADICAL_DOTNET")


def parse_route(path):
    """Radical's input script (runtime/input/script.cpp): [(frame, 'down'|'up', key)], 'tap' expanded, mouse buttons as
    keys Mouse<n> and mouse positions as (frame, 'pos', 'x,y'); the end frame."""
    events, end = [], None
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        t = line.split()
        if t[0] != "frame" or len(t) < 3:
            sys.exit(f"{path}:{n}: not 'frame <n> <verb> ...'")
        f, verb = int(t[1]), t[2]
        if verb == "tap":
            hold = int(t[4]) if len(t) > 4 else 2
            events += [(f, "down", t[3]), (f + hold, "up", t[3])]
        elif verb in ("down", "up"):
            events.append((f, verb, t[3]))
        elif verb in ("mousedown", "mouseup"):
            events.append((f, verb[5:], f"Mouse{int(t[3])}"))
        elif verb == "mouse":
            events.append((f, "pos", f"{float(t[3]):g},{float(t[4]):g}"))
        elif verb == "end":
            end = f
        else:
            sys.exit(f"{path}:{n}: verb '{verb}' isn't supported by the reference capture (keys and mouse only)")
    return sorted(events), end


# Build indices of RubTrace.LoadLevel (recovered/compat/RubTrace.cs).
LEVEL_NAMES = [
    "GameStartup", "TitleMenu", "Intro", "Prologue", "NamelessChurch", "Corridor", "PrisonCell", "Map",
    "TutorialLevel", "BeastLevel", "GuardianLevel", "ChallengeSetupGuardian", "ChallengeSetupBeast", "DemoEnd",
    "MasterSceneCamp", "KingdomDoor", "TutorialSpecialAttackLevel", "TutorialShootLevel", "PlagueLevel",
    "GhostLevel", "EyesTreeLevel", "MasterLevel", "NestlingLevel", "PlagueRootLevel", "CultLevel", "GuardianLevel2",
    "QueenLevel", "WitchLevel", "Witch2Level", "Witch_FirstRunLevel", "Hall", "Garden", "Corridor2", "Corridor3",
    "Library", "MirrorRoom", "BedRoom", "Office", "NunRoom", "WitchRoom", "Belfry", "FirstRunEnding",
    "MasterMemoryAndExecution", "WhiteRoom", "DarkRubyLevel", "ChallengeArea", "BloodSea", "QueenSceneCamp",
    "EndingSea", "BadWichiwi", "SceneTransition"
]


def parse_calls(path):
    """The run's RADICAL_TEST_CALLS file: [(frame, level name)] for its RubTrace.LoadLevel warps. Other calls (the
    trace) don't change the game and are skipped."""
    loads = []
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        t = raw.split("#", 1)[0].split()
        if len(t) >= 6 and t[0] == "frame" and t[2] == "call" and t[3] == "RubCompat.RubTrace" and t[4] == "LoadLevel":
            i = int(t[5])
            if not 0 <= i < len(LEVEL_NAMES):
                sys.exit(f"{path}:{n}: no level at build index {i}")
            loads.append((int(t[1]), LEVEL_NAMES[i]))
    return loads


def parse_hooks(path):
    """The calls file's TEST-ONLY fight hooks, RubTrace.BossHp(<hp>), God(<1|2|0>) and NearBoss(<1|0>): [(frame, verb, value)].
    The real game applies them through the same fields (RefCapture's Driver.Hook)."""
    hooks = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        t = raw.split("#", 1)[0].split()
        if len(t) >= 6 and t[0] == "frame" and t[2] == "call" and t[3] == "RubCompat.RubTrace" and t[4] in ("BossHp", "God", "NearBoss", "ToExit"):
            hooks.append((int(t[1]), t[4].lower(), int(t[5])))
    return hooks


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


SHOT_LINE = re.compile(r"\[(-?\d+)\] shot (\S+) \(.*\) (\d+)x(\d+) scene '([^']*)'"
                       r"(?: drift (\S+) total (\S+))?")


def parse_shot_line(line):
    """A refcap.log shot line -> (file, fields for index.json), or None. `unscaled_drift_s`: how far the native wall
    clock ran ahead of game time between two frames after the shot's anchor loaded and the shot (what an Animator or
    ParticleSystem on unscaled time sees; the game's managed reads are frame-locked); `unscaled_drift_total_s`: the same
    since the start. None when the log predates the measurement (or the shot came before its anchor's baseline)."""
    m = SHOT_LINE.search(line)
    if not m:
        return None

    def num(v):
        return float(v) if v not in (None, "na") else None

    return m.group(2), {"unity_frame": int(m.group(1)), "size": [int(m.group(3)), int(m.group(4))],
                        "unity_active_scene": m.group(5), "unscaled_drift_s": num(m.group(6)),
                        "unscaled_drift_total_s": num(m.group(7))}


def parse_scene_frames(text):
    """'TitleMenu=670,Intro=1526' -> [(670, 'TitleMenu'), ...]"""
    out = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, f = part.split("=")
        out.append((int(f), name.strip()))
    return sorted(out)


class Anchors:
    """Radical's frames as (anchor, offset): the last non-transient scene load at or before the frame."""

    def __init__(self, loads):
        self.points = [(0, "start", FIRST_SCENE, 1)]
        seen = {}
        # By frame only, stably: loads in the same frame (SceneTransition, then the level) keep the log's order.
        for f, name in sorted(loads, key=lambda load: load[0]):
            seen[name] = seen.get(name, 0) + 1
            if name in TRANSIENT_SCENES:
                continue
            self.points.append((f, f"{name}#{seen[name]}", name, seen[name]))

    def of(self, frame):
        best = self.points[0]
        for p in self.points:
            if p[0] <= frame:
                best = p
        return best  # (load frame, anchor, scene, occurrence)


# ------------------------------------------------------------------------------------------------ the plan

def make_plan(args, run_dir, sandbox):
    events, end = parse_route(args.route) if args.route else ([], None)
    loads = parse_scene_frames(args.scene_frames) if args.scene_frames else (
        parse_radical_log(args.radical_log) if args.radical_log else [])
    anchors = Anchors(loads)
    shots = sorted({int(s) for s in args.shots.split(",") if s.strip()}) if args.shots else []
    lines = [
        "# written by tools/reference-capture/capture.py",
        f"out {run_dir}",
        f"sandbox {sandbox}",
        f"fps {args.fps}",
        f"pace {args.pace}",
        f"size {args.width} {args.height}",
        *([f"disable {' '.join(getattr(args, 'disable').split(','))}"] if getattr(args, "disable", None) else []),
        *([f"dumprt {' '.join(getattr(args, 'dump_rt').split(','))}"] if getattr(args, "dump_rt", None) else []),
        *[f"hide {h}" for h in getattr(args, "hide", None) or []],
        *[f"probe {h}" for h in getattr(args, "probe", None) or []],
        *([f"perf {args.perf}"] if getattr(args, "perf", None) else []),
        *([f"bosstrace {args.boss_trace}"] if getattr(args, "boss_trace", None) else []),
        *(["exact 1"] if getattr(args, "exact", False) else []),
        *([f"fixeddt {args.fixed_dt_at_start}"] if getattr(args, "fixed_dt_at_start", None) else []),
        *([f"overlaplog {args.overlap_log.replace('-', ' ')}"] if getattr(args, "overlap_log", None) else []),
        *([f"seed {' '.join(args.seed_on_load.rsplit(':', 1))}"] if getattr(args, "seed_on_load", None) else []),
        *([f"pulses {Path(args.pulses).resolve()}"] if getattr(args, "pulses", None) else []),
        *([f"wav {(Path(run_dir) / 'fmod.wav').resolve()}"] if getattr(args, "wav", False) else []),
        *(["fmodtrace 1"] if getattr(args, "fmod_trace", False) else []),
        *(["fmoddry 1"] if getattr(args, "fmod_dry", False) else []),
        f"max_frames {args.max_frames}",
    ]
    for f, verb, key in events:
        lf, anchor, _, _ = anchors.of(f)
        lines.append(f"key {anchor} {f - lf} {verb} {key}")
    for f, level in parse_calls(args.calls) if args.calls else []:
        # Anchored on a scene before the warp: the level's own load can't trigger it (a guessed load frame may even
        # land on the call's frame).
        before = [p for p in anchors.points if p[0] < f and p[2] != level] or anchors.points[:1]
        lf, anchor = before[-1][0], before[-1][1]
        lines.append(f"load {anchor} {f - lf} {level}")
    for f, verb, value in parse_hooks(args.calls) if args.calls else []:
        lf, anchor, _, _ = anchors.of(f)
        lines.append(f"hook {anchor} {f - lf} {verb} {value}")
    if end is not None:
        # Radical's `end` releases every key; the capture does the same.
        lf, anchor, _, _ = anchors.of(end)
        for key in sorted({k for _, v, k in events if v != "pos"}):
            lines.append(f"key {anchor} {end - lf} up {key}")
    meta = []
    for f in shots:
        lf, anchor, scene, _ = anchors.of(f)
        name = f"{scene}/{args.prefix}-{f}.png"
        lines.append(f"shot {anchor} {f - lf} {name}")
        meta.append({"file": name, "scene": scene, "radical_frame": f, "anchor": anchor, "offset": f - lf,
                     "reached": f"Radical frame {f}: {scene} loaded at Radical frame {lf} (+{f - lf})"})
    if getattr(args, "quit_after", None):
        m = re.fullmatch(r"([^#+]+#\d+)\+(\d+)", args.quit_after)
        if not m:
            sys.exit(f"--quit-after {args.quit_after!r}: want <scene>#<n>+<frames>")
        lines.append(f"quit {m.group(1)} {m.group(2)}")
    landmarks = [int(n) for n in args.landmarks.split(",") if n.strip()] if args.landmarks else []
    for lf, anchor, scene, occ in anchors.points:
        for n in landmarks:
            name = f"{scene}/landmark-load+{n}.png" if occ == 1 else f"{scene}/landmark-load{occ}+{n}.png"
            lines.append(f"shot {anchor} {n} {name}")
            meta.append({"file": name, "scene": scene, "radical_frame": lf + n, "anchor": anchor, "offset": n,
                         "reached": f"{n} frames after {scene} loaded (Radical frame {lf + n})"})
    for spec in args.extra or []:
        # <scene>#<n>+<offset>:<name>  e.g. TutorialLevel#1+5000:late-5000
        m = re.fullmatch(r"([^#+]+)#(\d+)\+(\d+):([\w.+-]+)", spec)
        if not m:
            sys.exit(f"--extra {spec!r}: want <scene>#<n>+<offset>:<name>")
        scene, occ, off, label = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        name = f"{scene}/{label}.png"
        lines.append(f"shot {scene}#{occ} {off} {name}")
        lf = next((p[0] for p in anchors.points if p[1] == f"{scene}#{occ}"), None)
        meta.append({"file": name, "scene": scene, "radical_frame": None if lf is None else lf + off,
                     "anchor": f"{scene}#{occ}", "offset": off, "reached": f"{off} frames after {scene} loaded"})
    return "\n".join(lines) + "\n", meta, loads


# ------------------------------------------------------------------------------------------------ guards

def reg_snapshot():
    """{subkey path: {value name: (type, data)}} under HKCU\\Software\\<company>\\<product>, or None if absent."""
    def walk(path):
        out = {}
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            return None
        with k:
            vals, i = {}, 0
            while True:
                try:
                    name, data, typ = winreg.EnumValue(k, i)
                except OSError:
                    break
                vals[name] = (typ, data)
                i += 1
            out[path] = vals
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                out.update(walk(path + "\\" + sub) or {})
                i += 1
        return out
    return walk(REG_KEY)


def reg_restore(before):
    """Put the key back as `before` (values and subkeys); returns a list of what changed."""
    after = reg_snapshot() or {}
    changes = []
    for path, vals in (before or {}).items():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
            now = after.get(path, {})
            for name, (typ, data) in vals.items():
                if now.get(name) != (typ, data):
                    winreg.SetValueEx(k, name, 0, typ, data)
                    changes.append(f"restored {path}\\{name}")
            for name in now:
                if name not in vals:
                    winreg.DeleteValue(k, name)
                    changes.append(f"removed {path}\\{name}")
    for path in sorted(after, key=len, reverse=True):
        if before is None or path not in before:
            _delete_tree(path)
            changes.append(f"removed key {path}")
    return changes


def _delete_tree(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            subs = []
            i = 0
            while True:
                try:
                    subs.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
        for s in subs:
            _delete_tree(path + "\\" + s)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        pass


def real_data_dir():
    base = Path(os.environ.get("USERPROFILE") or Path.home()) / "AppData" / "LocalLow"
    return base / COMPANY / PRODUCT


def tree_hashes(root):
    out = {}
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rubinite_pids():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Rubinite.exe", "/NH", "/FO", "CSV"], capture_output=True,
                         text=True).stdout
    return [int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"Rubinite.exe"')]


def steam_app_id(game):
    """The app id from the Steam library's appmanifest whose installdir is the game's folder (read only)."""
    for acf in game.parent.parent.glob("appmanifest_*.acf"):
        text = acf.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'"installdir"\s+"([^"]+)"', text)
        if m and m.group(1).lower() == game.name.lower():
            return int(re.search(r'"appid"\s+"(\d+)"', text).group(1))
    print("no Steam appmanifest found for the game: starting without SteamAppId (pass --steam-app-id)")
    return None


# ------------------------------------------------------------------------------------------------ build

def build(dotnet, managed, work):
    work = Path(work).resolve()
    managed = Path(managed).resolve()
    proj = (HERE / "RefCapture" / "RefCapture.csproj").resolve()
    out = work / "bin"
    cmd = [str(dotnet), "build", str(proj), "-c", "Release", "-nologo", "-m:6", f"-p:GameManaged={managed}",
           f"-p:BaseIntermediateOutputPath={work / 'obj'}\\", "-o", str(out)]
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    print("build:", " ".join(cmd[1:4]), flush=True)
    r = subprocess.run(cmd, env=env, capture_output=True, text=True,
                       creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0))
    if r.returncode != 0:
        print(r.stdout[-4000:], r.stderr[-2000:])
        sys.exit("RefCapture build failed")
    dll = (out / "RefCapture.dll").resolve()
    if not dll.is_file():
        sys.exit(f"RefCapture build succeeded but {dll} is missing")
    return dll


# ------------------------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", help="Rubinite install (default: RUBINITE_GAME, else the game pack's install)")
    ap.add_argument("--out", type=Path, default=default_out(), help="reference folder (default %(default)s)")
    ap.add_argument("--route", help="Radical input script the run used (RADICAL_INPUT_SCRIPT)")
    ap.add_argument("--calls", help="the run's RADICAL_TEST_CALLS file: its RubTrace.LoadLevel warps load the same "
                    "level through ApplicationCore.LoadLevel")
    ap.add_argument("--radical-log", help="that run's radical.log (scene-load frames)")
    ap.add_argument("--scene-frames", help="instead of --radical-log: 'TitleMenu=670,Intro=1526,...'")
    ap.add_argument("--shots", help="Radical frames to capture, comma-separated")
    ap.add_argument("--prefix", default="shot", help="file name prefix of --shots (shot-<frame>.png)")
    ap.add_argument("--landmarks", default="1,60,250", help="frames after each scene load to capture too")
    ap.add_argument("--extra", action="append", help="more shots: <scene>#<n>+<offset>:<name>")
    ap.add_argument("--fps", type=int, default=50, help="Time.captureFramerate (RADICAL_FIXED_DT: 50)")
    ap.add_argument("--pace", type=int, help="wall-clock frame cap (default: --fps). Time.captureFramerate fixes "
                                         "deltaTime only: unscaledDeltaTime follows the wall clock, so anything on "
                                         "unscaled time (menu fades, UI tweens) matches Radical only at pace = fps. "
                                         "0: uncapped, for frame times (frametimes.tsv)")
    ap.add_argument("--disable", help="diagnostics: Behaviour class names kept disabled every frame, comma-separated "
                    "(PostProcessLayer, AmplifyColorEffect): the real game without that stage")
    ap.add_argument("--keep-saves", action="store_true", help="copy the run's sandbox saves to <run>/saves before "
                    "they are removed (to compare what the real game wrote with Radical's)")
    ap.add_argument("--seed-saves", type=Path, help="start from these saves: the folder's contents (save<N>/, "
                    "SettingData.json: the game's Release folder, e.g. a copy of a Radical run's "
                    "sandbox/<company>/<product>/Release) are copied into the run's fresh sandbox before the game starts")
    ap.add_argument("--dump-rt", help="diagnostics: RenderTexture names saved beside every shot, comma-separated")
    ap.add_argument("--hide", action="append", help="diagnostics: Renderers whose hierarchy path ends with this (whole "
                    "names, e.g. 'Floor/light (3)/light_mask') kept disabled every frame; repeatable")
    ap.add_argument("--probe", action="append", help="diagnostics: Renderers whose hierarchy path ends with this, logged "
                    "at every shot to refcap.log (colour, material, sorting, bounds); 'camera:<name>' logs every enabled Renderer "
                    "on a layer that camera draws; repeatable")
    ap.add_argument("--perf", type=int, help="diagnostics: at every shot, log the process's memory and the last N "
                    "frames' wall times to refcap.log (with --pace above --fps, the game runs as fast as it can)")
    ap.add_argument("--boss-trace", type=int, metavar="N", help="diagnostics: every N frames, log Ruby's and the level "
                    "boss's position, HP, state and behaviour-tree node to refcap.log (`bosstrace` lines, RUB_TRACE's "
                    "fields): compare_traces.py lines them up with a Radical run's RUB_TRACE lines")
    ap.add_argument("--exact", action="store_true", help="diagnostics: every FixedUpdate and frame, a full-precision "
                    "RUB_DET line (times, Random probe, Ruby and the boss), RubTrace's RUBINITE_TRACE_EXACT format, to "
                    "<run>/det.log: det_compare.py lines it up with a Radical run's radical.log")
    ap.add_argument("--fixed-dt-at-start", type=float, metavar="SECONDS", help="diagnostics: set Time.fixedDeltaTime in "
                    "frame 2's Update, so the fixed steps keep one phase against the frames (the game's own switch lands "
                    "wherever its level warp does); Radical's side is RUBINITE_FIXED_DT_AT_START=SECONDS")
    ap.add_argument("--overlap-log", metavar="FROM-TO", help="diagnostics: log every Collider2D.Overlap(ContactFilter2D, "
                    "List) call in frames FROM-TO and its results, in order, to <run>/det.log (RUB_OVL lines)")
    ap.add_argument("--seed-on-load", metavar="SCENE:N", help="diagnostics: UnityEngine.Random.InitState(N) when SCENE "
                    "first loads (Unity seeds Random from the clock); Radical's side is RUBINITE_SEED_ON_LOAD=SCENE:N")
    ap.add_argument("--pulses", help="diagnostics: a TSV of AnimationClip activation pulses (clip, binding path, "
                    "m_IsActive|m_Enabled, start s, end s, value[, clip length]) to watch: <run>/pulses.log logs, after the Animators ran, "
                    "each watched layer's state and its targets' active/enabled flags every frame a pulse clip plays, the "
                    "targets' OnEnable/OnDisable with their caller, and FMOD emitter plays and AttackTrigger hits on them")
    ap.add_argument("--wav", action="store_true", help="diagnostics: FMOD mixes to <run>/fmod.wav (its WAVWRITER "
                    "output, no audio device; the game is still silent) instead of NOSOUND, to compare with Radical's "
                    "RADICAL_AUDIO=wav:<path>")
    ap.add_argument("--fmod-trace", action="store_true", help="diagnostics: every event the game starts (frame, path, "
                    "volume, parameters, instances) to <run>/fmod-events.log, the fields of the port's "
                    "RUBINITE_FMOD_TRACE=1 RUB_FMOD_EV lines")
    ap.add_argument("--fmod-dry", action="store_true", help="diagnostics: the game's reverbs off (reverb return "
                    "buses muted, SFX reverb DSPs bypassed), to hear what they add")
    ap.add_argument("--quit-after", help="end the run at <scene>#<n>+<frames> (e.g. BeastLevel#1+2500) instead of after "
                    "the last shot")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--max-frames", type=int, default=30000)
    ap.add_argument("--timeout", type=float, default=1800, help="seconds before the game is killed")
    ap.add_argument("--idle", action="store_true", help="Idle priority instead of BelowNormal")
    ap.add_argument("--steam-app-id", type=int, help="default: from the Steam library's appmanifest")
    ap.add_argument("--dotnet")
    ap.add_argument("--work", type=Path, default=REPO / "work" / "reference-capture")
    a = ap.parse_args()
    # Resolve every path handed to the game or build: Rubinite.exe runs with cwd=game, so a relative
    # --doorstop-target-assembly or RUBINITE_REFCAP path fails to load RefCapture (leaving the game unmuted).
    a.work = a.work.resolve()
    a.out = a.out.resolve()
    if a.route:
        a.route = str(Path(a.route).resolve())
    if a.calls:
        a.calls = str(Path(a.calls).resolve())
    if a.radical_log:
        a.radical_log = str(Path(a.radical_log).resolve())
    if a.pace is None:
        a.pace = a.fps
    elif a.pace != a.fps and a.pace > 0:
        print(f"warning: --pace {a.pace} != --fps {a.fps}: unscaled time runs at {a.fps / a.pace:.2f}x the game's "
              "time, so fades and UI tweens on it won't line up with Radical", file=sys.stderr)

    game = game_dir(a.game).resolve()
    exe = (game / "Rubinite.exe").resolve()
    managed = (game / "Rubinite_Data" / "Managed").resolve()
    if not exe.is_file() or not (managed / "Assembly-CSharp.dll").is_file():
        sys.exit(f"{game} isn't a Rubinite install")
    if not (game / "winhttp.dll").is_file():
        sys.exit(f"{game} has no UnityDoorstop (winhttp.dll); the capture loads through it and won't add it")
    if sys.platform != "win32":
        sys.exit("Windows only")
    # Someone else's Rubinite (the player's own session) is never touched: wait for it to exit.
    while rubinite_pids():
        print(f"Rubinite is running (pid {', '.join(map(str, rubinite_pids()))}, not ours): waiting for it to exit",
              flush=True)
        time.sleep(30)
    app_id = a.steam_app_id or steam_app_id(game)

    a.work.mkdir(parents=True, exist_ok=True)
    dll = build(find_dotnet(a.dotnet), managed, a.work)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir, stamp = allocate_run_dir(a.out, stamp)
    clear_run_logs(run_dir)
    sandbox = (a.work / "sandbox" / stamp).resolve()
    if a.seed_saves:
        if not a.seed_saves.is_dir():
            sys.exit(f"--seed-saves: {a.seed_saves} is not a folder")
        shutil.copytree(a.seed_saves, sandbox)
        print(f"sandbox seeded from {a.seed_saves}", flush=True)
    plan, meta, loads = make_plan(a, run_dir, sandbox)
    (run_dir / "plan.txt").write_text(plan, encoding="utf-8")

    # Guards: what the game could change outside the sandbox.
    reg_before = reg_snapshot()
    data_dir = real_data_dir()
    data_before = tree_hashes(data_dir)
    backup = a.work / "backup" / stamp
    if data_dir.is_dir():
        shutil.copytree(data_dir, backup)

    plan_path = (run_dir / "plan.txt").resolve()
    player_log = (run_dir / "player.log").resolve()
    argv = [str(exe), "--doorstop-enabled", "true", "--doorstop-target-assembly", str(dll),
            "--doorstop-redirect-output-log", "false",
            "-screen-fullscreen", "0", "-popupwindow", "-screen-width", str(a.width), "-screen-height", str(a.height),
            "-logFile", str(player_log)]
    env = dict(os.environ, RUBINITE_REFCAP=str(plan_path))
    env.pop("SteamOverlayGameId", None)
    if app_id:
        # As Steam starts its games: SteamAPI_RestartAppIfNecessary then never asks the client to relaunch the game
        # (RefCapture already keeps SteamManager from calling it; this is the second guard).
        env["SteamAppId"] = env["SteamGameId"] = str(app_id)
    print(f"run: {run_dir}", flush=True)
    t0 = time.time()
    code = None
    boot_failed = False
    mute_failed = False
    foreign, ours = set(), None
    try:
        with hidden_launch.HiddenProcess(argv, game, env=env, idle=a.idle) as proc:
            ours = proc.pid
            print(f"Rubinite pid {proc.pid} on a hidden desktop", flush=True)
            log = (run_dir / "refcap.log").resolve()
            seen = 0
            booted = False
            muted = False
            while code is None and time.time() - t0 < a.timeout:
                code = proc.wait(0.5 if not (booted and muted) else 5)
                for pid in rubinite_pids():
                    if pid != proc.pid and pid not in foreign:
                        foreign.add(pid)
                        print(f"another Rubinite appeared (pid {pid}); not ours, left alone. Saves and registry "
                              "will be compared but not restored.", flush=True)
                if log.is_file():
                    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
                    for line in lines[seen:]:
                        if " shot " in line or "scene loaded" in line or "quit" in line or "fail" in line:
                            print("  " + line, flush=True)
                    seen = len(lines)
                fail_line = boot_failure_reason(log, player_log)
                if fail_line:
                    boot_failed = True
                    print(f"ERROR: RefCapture reported boot/patch failure ({fail_line}): "
                          f"killing Rubinite pid {proc.pid}", file=sys.stderr, flush=True)
                    break
                if not booted and has_boot_confirmation(log, player_log):
                    booted = True
                    print(f"  RefCapture boot patches confirmed after {time.time() - t0:.1f} s", flush=True)
                if not booted and code is None and time.time() - t0 >= BOOT_WATCHDOG_S:
                    boot_failed = True
                    print(f"ERROR: RefCapture Doorstop boot lines ('prefix FMOD.System.setOutput' and "
                          f"'patched N of 7 methods at boot') did not appear within {BOOT_WATCHDOG_S:.0f} s: "
                          f"killing Rubinite pid {proc.pid}", file=sys.stderr, flush=True)
                    break
                if not muted and has_mute_confirmation(log, player_log):
                    muted = True
                    print(f"  RefCapture mute confirmed after {time.time() - t0:.1f} s", flush=True)
                if not muted and code is None and time.time() - t0 >= MUTE_WATCHDOG_S:
                    mute_failed = True
                    print(f"ERROR: RefCapture mute line ('FMOD setOutput ... -> NOSOUND' / 'master muted') "
                          f"did not appear within {MUTE_WATCHDOG_S:.0f} s (RefCapture may have failed to load): "
                          f"killing Rubinite pid {proc.pid}", file=sys.stderr, flush=True)
                    break
            if code is None and not boot_failed and not mute_failed:
                print(f"timeout after {a.timeout:.0f} s: killing the game", flush=True)
    finally:
        for pid in rubinite_pids():
            if pid != ours:
                foreign.add(pid)
        data_after = tree_hashes(data_dir)
        if foreign:
            # The player's own session may have changed them on purpose: report only.
            diff = sorted(k for k in set(data_before) | set(data_after) if data_before.get(k) != data_after.get(k))
            print(f"another Rubinite ran meanwhile: not restoring the registry or {data_dir} (changed: {diff})")
            changes = []
        else:
            changes = reg_restore(reg_before)
        if not foreign and data_after != data_before:
            diff = sorted(k for k in set(data_before) | set(data_after) if data_before.get(k) != data_after.get(k))
            saves = [k for k in diff if not k.startswith("Unity" + os.sep)]
            if saves:
                print(f"WARNING: the real saves changed ({', '.join(saves[:20])}); keeping the changed copy in "
                      f"{a.work / 'changed' / stamp} and restoring the original", flush=True)
                shutil.copytree(data_dir, a.work / "changed" / stamp)
            else:
                print(f"Unity's analytics cache in {data_dir} changed ({len(diff)} files): put back as it was",
                      flush=True)
            shutil.rmtree(data_dir)
            if backup.is_dir():
                shutil.copytree(backup, data_dir)
        print(f"registry: {len(changes)} value(s) put back" + (": " + ", ".join(changes) if changes else ""),
              flush=True)
    print(f"game exited with {code} after {time.time() - t0:.0f} s", flush=True)

    # Index: what was taken, where it came from.
    log_lines = (run_dir / "refcap.log").read_text(encoding="utf-8", errors="replace").splitlines() \
        if (run_dir / "refcap.log").is_file() else []
    taken = {}
    locked = None
    for line in log_lines:
        shot = parse_shot_line(line)
        if shot:
            taken[shot[0]] = shot[1]
        m = re.search(r"unscaled lock: (\d+) method", line)
        if m:
            locked = int(m.group(1))
    scenes = []
    if (run_dir / "scenes.tsv").is_file():
        for line in (run_dir / "scenes.tsv").read_text(encoding="utf-8").splitlines():
            f, name, occ, mode = line.split("\t")
            scenes.append({"unity_frame": int(f), "scene": name, "occurrence": int(occ)})
    index_path = a.out / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"shots": {}}
    build_id = sha256(managed / "Assembly-CSharp.dll")[:16]
    now = dt.datetime.now().isoformat(timespec="seconds")
    copied = 0
    for m in meta:
        src = run_dir / m["file"]
        if m["file"] not in taken or not src.is_file():
            continue
        dst = a.out / m["file"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
        index["shots"][m["file"]] = dict(m, **taken[m["file"]], timestamp=now, run=f"runs/{stamp}",
                                         route=Path(a.route).name if a.route else None,
                                         game_assembly_sha256=build_id, fps=a.fps, pace=a.pace,
                                         unscaled_locked_methods=locked,
                                         how="real Rubinite (Steam build) via UnityDoorstop + RefCapture: scripted "
                                             "keys through InControl/uGUI, Time.captureFramerate "
                                             f"{a.fps}, managed unscaled time frame-locked, wall clock paced at "
                                             f"{a.pace} fps, {a.width}x{a.height} windowed, "
                                             + (f"sandbox seeded from {a.seed_saves.name}" if a.seed_saves
                                                else "fresh sandbox save"))
    index["runs"] = index.get("runs", {})
    index["runs"][stamp] = {"route": a.route and Path(a.route).name, "radical_scene_loads": loads,
                            "unity_scene_loads": scenes, "exit_code": code, "seconds": round(time.time() - t0),
                            "fps": a.fps, "pace": a.pace, "unscaled_locked_methods": locked}
    index_path.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")
    missing = [m["file"] for m in meta if m["file"] not in taken]
    print(f"{copied} shot(s) into {a.out}; index {index_path}")
    if missing:
        print("not taken: " + ", ".join(missing))
    if getattr(a, "keep_saves", False):
        kept = run_dir / "saves"
        shutil.copytree(sandbox, kept, dirs_exist_ok=True)
        print(f"saves kept: {kept}")
    shutil.rmtree(sandbox, ignore_errors=True)
    foreign_relaunch = foreign_relaunch_detected(code, foreign)
    if foreign_relaunch:
        print(f"ERROR: our Rubinite.exe (pid {ours}) exited with {code} while another Rubinite.exe "
              f"(pid {', '.join(map(str, sorted(foreign)))}) appeared (possible unpatched Steam relaunch); "
              f"leaving the foreign process untouched and failing this run", file=sys.stderr, flush=True)
    if boot_failed or mute_failed:
        return 2
    if foreign_relaunch:
        return 3
    return 0 if copied or not meta else 1


if __name__ == "__main__":
    sys.exit(main())
