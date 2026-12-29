"""Replay a Rubinite gate fight twice in a private Unity Mono player and compare scene-relative samples."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture
import compare_traces as traces


def stage(game, editor, root, dll):
    """Only the editor supplies executables. RefCapture starts before the first scene."""
    player = editor / "Data/PlaybackEngines/WindowsStandaloneSupport/Variations/win64_player_nondevelopment_mono"
    pack = json.loads((capture.REPO / "recovered/game-pack.json").read_text(encoding="utf-8"))
    source = game / "Rubinite_Data"
    pins = {"UnityPlayer.dll": capture.sha256(player / "UnityPlayer.dll"),
            "Rubinite_Data/globalgamemanagers": capture.sha256(source / "globalgamemanagers"),
            "Rubinite_Data/Managed/Assembly-CSharp.dll": capture.sha256(source / "Managed/Assembly-CSharp.dll")}
    if not any(all(b["files"].get(k) == v for k, v in pins.items()) for b in pack["game"]["builds"]):
        raise ValueError("editor player and game data do not match a pinned build")
    shutil.copyfile(player / "WindowsPlayer.exe", root / "Oracle.exe")
    shutil.copyfile(player / "UnityPlayer.dll", root / "UnityPlayer.dll")
    shutil.copytree(player / "MonoBleedingEdge", root / "MonoBleedingEdge")
    data = root / "Oracle_Data"
    shutil.copytree(source, data, ignore=shutil.ignore_patterns("steam_api*", "Steamworks.NET.txt"))
    for module in (dll, dll.with_name("0Harmony.dll")):
        shutil.copyfile(module, data / "Managed" / module.name)
    boot = data / "boot.config"
    options = [s for s in boot.read_text().splitlines() if not s.startswith(("nolog=", "job-worker-count="))]
    boot.write_text("\n".join(options + ["job-worker-count=2", ""]))
    assemblies = data / "ScriptingAssemblies.json"
    config = json.loads(assemblies.read_text())
    config["names"].append("RefCapture.dll")
    config["types"].append(16)
    assemblies.write_text(json.dumps(config))
    init = data / "RuntimeInitializeOnLoads.json"
    config = json.loads(init.read_text())
    entry = dict(assemblyName="RefCapture", nameSpace="RefCapture", className="Capture",
                 methodName="Boot", loadTypes=4, isUnityClass=False)
    config["root"] = [entry] + [r for r in config["root"] if r["assemblyName"] != "Mixpanel"]
    init.write_text(json.dumps(config))
    return (data / "globalgamemanagers").read_bytes()


def isolate(data, original):
    # Same byte lengths and padding in the staging copy. Unity uses these for PlayerPrefs and LocalLow.
    old = b"Cup Dog Games\0\0\0\x08\0\0\0Rubinite"
    product = uuid.uuid4().hex[:8]
    if original.count(old) != 1:
        raise ValueError("unexpected PlayerSettings identity")
    new = b"Radical Tests\0\0\0\x08\0\0\0" + product.encode()
    (data / "globalgamemanagers").write_bytes(original.replace(old, new))
    (data / "app.info").write_text("Radical Tests\n" + product + "\n")
    return product


@contextmanager
def sandbox(data, original):
    product = isolate(data, original)
    prefs = rf"Software\Radical Tests\{product}"
    base = (capture.real_data_dir().parents[1] / "Radical Tests").resolve()
    folder = base / product
    # Refuse collisions and remove only this run's disposable test identity.
    folder.mkdir(parents=True)
    try:
        with capture.winreg.OpenKey(capture.winreg.HKEY_CURRENT_USER, prefs):
            raise FileExistsError(prefs)
    except FileNotFoundError:
        try:
            yield
        finally:
            capture._delete_tree(prefs)
            if folder.resolve() == folder:
                shutil.rmtree(folder, ignore_errors=False)
    except FileExistsError:
        folder.rmdir()
        raise


def replay(root, run, plan, timeout):
    log = run / "refcap.log"
    player_log = run / "player.log"
    path = run / "plan.txt"
    path.write_text(plan, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.lower().startswith("steam")}
    env["RUBINITE_REFCAP"] = str(path)
    argv = [str(root / "Oracle.exe"), "-noaudio", "-force-d3d11", "-screen-fullscreen", "0", "-popupwindow",
            "-screen-width", "1920", "-screen-height", "1080", "-logFile", str(player_log),
            "-job-worker-count", "2", "-disable-crash-handler"]
    start = time.monotonic()
    booted = muted = False
    with capture.hidden_launch.HiddenProcess(argv, root, env=env, idle=True) as proc:
        while (code := proc.wait(5 if muted and booted else 0.5)) is None:
            elapsed = time.monotonic() - start
            if elapsed > timeout:
                raise TimeoutError(run)
            if booted and muted:
                continue
            failure = capture.boot_failure_reason(log, player_log)
            if failure:
                raise RuntimeError(failure)
            booted = capture.has_boot_confirmation(log, player_log)
            muted = capture.has_mute_confirmation(log, player_log)
            if elapsed > capture.BOOT_WATCHDOG_S and not booted:
                raise RuntimeError(f"missing RefCapture boot confirmation in {run}")
            if elapsed > capture.MUTE_WATCHDOG_S and not muted:
                raise RuntimeError(f"missing mute confirmation in {run}")
    if code != 0:
        raise RuntimeError(f"Unity exited with {code} or timed out in {run}")


def prepare(candidate, route, run, pace):
    cmd = json.loads((candidate / "cmd.json").read_text(encoding="utf-8"))
    env = cmd["env"]
    frames = route["frames"]
    if env["RADICAL_FIXED_DT"] != "50" or int(cmd["cmd"][cmd["cmd"].index("--frames") + 1]) != frames:
        raise ValueError("gate timing changed")
    for key, var in (("input", "RADICAL_INPUT_SCRIPT"), ("calls", "RADICAL_TEST_CALLS")):
        if (capture.REPO / route[key]).read_bytes() != Path(env[var]).read_bytes():
            raise ValueError(f"gate {key} changed")
    calls = capture.REPO / route["calls"]
    for line in calls.read_text(encoding="utf-8").splitlines():
        call = line.partition("#")[0].strip()
        if call and not re.fullmatch(r"frame \d+ call RubCompat\.RubTrace (Install|LoadLevel|God|BossHp|NearBoss|ToExit) \d+", call):
            raise ValueError(f"unsupported gate call {call}")
    (_, level), = capture.parse_calls(calls)
    log = candidate / "work/run/radical.log"
    # Input scripts use zero-based engine frames. RUB_TRACE uses managed Time.frameCount (one-based).
    loads = capture.parse_radical_log(log)
    (load,) = [f for f, scene in loads if scene == level]
    # A win can load an ending. If Unity is still fighting, it must still receive the remaining inputs.
    anchors = ",".join(f"{scene}={f}" for f, scene in loads if f <= load)
    text = log.read_text(encoding="utf-8", errors="replace")
    if f"({frames} frames)" not in text:
        raise ValueError("Radical did not complete the route")
    if f"RUB_DET load scene={level} f={load + 1} " not in text:
        raise ValueError("missing matching managed scene load")
    args = argparse.Namespace(route=capture.REPO / route["input"], calls=calls, scene_frames=anchors,
                              shots="", landmarks="", extra=[], fps=50, pace=pace, width=1920, height=1080,
                              max_frames=frames + 15000, quit_after=f"{level}#1+{frames - load - 1}")
    plan, _, _ = capture.make_plan(args, run, run / "sandbox")
    return plan + "bosstrace 1 late\n", level, load + 1, log


def unity_rows(run, level, load):
    log = run / "refcap.log"
    text = log.read_text(encoding="utf-8", errors="replace")
    required = [f"quit: quit at {level}#1+", "patched 7 of 7 methods at boot", "patched 4 of 4 input methods", "-> NOSOUND",
                "Steam API not started", "unscaled lock:", "] done"]
    if (not all(s in text for s in required) or " failed:" in text or ", 0 failed" not in text
            or "Initialize engine version:" not in (run / "player.log").read_text(encoding="utf-8", errors="replace")):
        raise ValueError(f"missing or failed Unity capture in {run}")
    rows, start = traces.real_game(log, level, load)
    if not rows or not any("hp" in row for row in rows.values()):
        raise ValueError(f"no Unity fight in {run}")
    end = int(re.search(r"quit: quit at .*?#1\+(\d+)", text)[1])
    death = traces.death(rows)
    for frame in re.findall(r"\[(\d+)\] hook bosshp: no ", text):
        if death is None or int(frame) - start + load <= death:
            raise ValueError(f"missing live boss for HP hook in {run}")
    if death is None and max(rows) < load + end - 1:
        raise ValueError(f"Unity boss trace ended early in {run}")
    return rows


def compare(reference, other, load):
    """Exact shared sample frames only. Stop at the first death on either side."""
    if not reference or not other:
        raise ValueError("missing fight samples")
    end = min(traces.death(rows) or max(rows) for rows in (reference, other))
    common = [f for f in sorted(reference.keys() & other.keys())
              if load <= f <= end and all("player" in r[f] and "hp" in r[f] for r in (reference, other))]
    if not common:
        raise ValueError("no overlapping boss and player samples")
    return {"samples": len(common),
            "first_hp": next((f - load for f in common if reference[f]["hp"] != other[f]["hp"]
                              or reference[f].get("worms") != other[f].get("worms")), None),
            "first_position_over_0.1": next((f - load for f in common
                                              if math.dist(reference[f]["player"], other[f]["player"]) > 0.1), None)}


def report(radical, a, b, load):
    def death(rows):
        frame = traces.death(rows)
        return frame - load if frame is not None else None
    return {"death_offsets": {"radical": death(radical), "unity_a": death(a), "unity_b": death(b)},
            "unity_a_vs_b": compare(a, b, load), "radical_vs_a": compare(radical, a, load),
            "radical_vs_b": compare(radical, b, load)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", type=Path, help="full gate output containing rubinite/<route>/candidate")
    routes = json.loads((capture.REPO / "gate.json").read_text(encoding="utf-8"))["routes"]
    parser.add_argument("routes", nargs="+", choices=[k for k, v in routes.items() if "death" in v])
    parser.add_argument("--editor", type=Path, required=True, help="matching Unity Editor directory containing Data")
    parser.add_argument("--game")
    parser.add_argument("--dotnet")
    parser.add_argument("--pace", type=int, choices=[0, 50], default=50)
    args = parser.parse_args()
    game = capture.game_dir(args.game).resolve()
    work = capture.REPO / "work/reference-capture"
    work.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="unity-", dir=work))
    print(out, flush=True)
    dll = capture.build(capture.find_dotnet(args.dotnet), game / "Rubinite_Data/Managed", out)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        original = stage(game, args.editor, root, dll)
        for name in args.routes:
            pair = []
            for repeat in ("a", "b"):
                run = out / name / repeat
                run.mkdir(parents=True)
                plan, level, load, log = prepare(args.gate / "rubinite" / name / "candidate", routes[name], run, args.pace)
                with sandbox(root / "Oracle_Data", original):
                    replay(root, run, plan, 120 + routes[name]["frames"] / 15)
                pair.append(unity_rows(run, level, load))
            result = report(traces.radical(log), *pair, load)
            (out / name / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")
            print(name, result, flush=True)


if __name__ == "__main__":
    main()
