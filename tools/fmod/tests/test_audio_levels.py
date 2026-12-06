"""End-to-end audio output level regression check for Rubinite on Radical.

Pins the WAV output level (peak and RMS in dBFS) of TitleMenu and the UI OnSelect event
at default (0.5/0.5/0.5) and max (1.0/1.0/1.0) in-game volume settings using Radical's
silent frame-driven WAV writer (`RADICAL_AUDIO=wav:<abs path>`).

Run via unittest:
    RADICAL_EXE=<path/to/radical.exe> RUBINITE_GAME_ASSEMBLY=<path/to/GameAssembly.dll> \
        python -I -m unittest tools/fmod/tests/test_audio_levels.py -v

Or directly as a CLI tool:
    python -I tools/fmod/tests/test_audio_levels.py --radical <radical.exe> \
        --game-assembly <GameAssembly.dll> --events <events.json> --schemas <typetrees>
"""

import argparse
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402


MAX_SETTING_DATA = {
    "lastSaveNumber": 0,
    "audioSetting": {
        "masterVolume": 1.0,
        "BGMVolume": 1.0,
        "SEVolume": 1.0,
    },
    "gameSettingData": {},
    "controllerRebindData": {
        "controlBindingData_Joystick": None,
        "controlBindingData_Keyboard": None,
        "controlBindingData_Unknown": None,
        "enableVibration": True,
    },
    "graphicData": {
        "isFullScreen": True,
        "resolutionIndex": 5,
        "deckResolutionIndex": 9,
        "vSyncEnable": True,
        "frameRateMode": 0,
        "showTalismanIcon": False,
        "graphicQuality": 0,
    },
    "personalBestRecords": None,
}


def read_float32_wav_stats(wav_path: Path, start_s: float = 0.0, end_s: float | None = None):
    """Return (duration_s, peak_linear, peak_dbfs, rms_dbfs) for a Radical IEEE float32 WAV."""
    data = wav_path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"{wav_path}: not a WAV file")
    off = 12
    fmt = ch = rate = bits = 0
    pcm = b""
    while off + 8 <= len(data):
        cid = data[off : off + 4]
        sz = struct.unpack_from("<I", data, off + 4)[0]
        body = data[off + 8 : off + 8 + sz]
        if cid == b"fmt ":
            fmt, ch, rate, _, _, bits = struct.unpack_from("<HHIIHH", body, 0)
        elif cid == b"data":
            pcm = body
        off += 8 + sz + (sz & 1)
    if fmt != 3 or bits != 32 or ch <= 0 or rate <= 0:
        raise ValueError(f"{wav_path}: expected 32-bit IEEE float WAV, got fmt={fmt} bits={bits} ch={ch} rate={rate}")
    vals = struct.unpack(f"<{len(pcm) // 4}f", pcm)
    i0 = max(0, int(start_s * rate) * ch)
    i1 = len(vals) if end_s is None else min(len(vals), int(end_s * rate) * ch)
    seg = vals[i0:i1]
    if not seg:
        return 0.0, 0.0, -240.0, -240.0
    peak = max(abs(v) for v in seg)
    rms = math.sqrt(sum(v * v for v in seg) / len(seg))
    peak_db = 20.0 * math.log10(max(peak, 1e-12))
    rms_db = 20.0 * math.log10(max(rms, 1e-12))
    return len(seg) / (rate * ch), peak, peak_db, rms_db


def run_titlemenu_wav(
    radical_exe: Path,
    game_dir: Path,
    game_assembly: Path,
    events_json: Path,
    schemas_dir: Path,
    work_dir: Path,
    max_volume: bool,
    frames: int = 1500,
    gain_override: str | None = None,
):
    work_dir.mkdir(parents=True, exist_ok=True)
    if max_volume:
        sdir = work_dir / "sandbox" / "Cup Dog Games" / "Rubinite" / "Release"
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SettingData.json").write_text(json.dumps(MAX_SETTING_DATA, indent=2), encoding="utf-8")
    wav_path = (work_dir / ("title-max.wav" if max_volume else "title-default.wav")).resolve()
    env = os.environ.copy()
    env["RADICAL_WINDOW"] = "hidden"
    env["RADICAL_AUDIO"] = f"wav:{wav_path}"
    env["RADICAL_FIXED_DT"] = "0.02"
    env["RUBINITE_FMOD_EVENTS"] = str(events_json.resolve())
    if gain_override is None:
        env.pop("RUBINITE_FMOD_GAIN", None)
    else:
        env["RUBINITE_FMOD_GAIN"] = gain_override
    for k in ("RADICAL_TEST_CALLS", "RADICAL_TEST_CALLS_ALLOW", "RADICAL_RENDER_SHOT"):
        env.pop(k, None)
    cmd = [
        str(radical_exe.resolve()),
        "--game",
        str(game_dir.resolve()),
        "--game-assembly",
        str(game_assembly.resolve()),
        "--schemas",
        str(schemas_dir.resolve()),
        "--work",
        str(work_dir.resolve()),
        "--frames",
        str(frames),
    ]
    res = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        creationflags=getattr(subprocess, "IDLE_PRIORITY_CLASS", 0),
    )
    if res.returncode != 0:
        raise RuntimeError(f"radical exited {res.returncode}:\n{res.stderr[-2000:]}")
    log_text = (work_dir / "run" / "radical.log").read_text(encoding="utf-8", errors="replace")
    return wav_path, log_text


def _resolve_paths():
    game_dir = locate.default_game()
    rad_root = locate._radical_root()
    radical_exe = Path(os.environ["RADICAL_EXE"]) if os.environ.get("RADICAL_EXE") else None
    if radical_exe is None and rad_root:
        cand = rad_root / "build" / "radical.exe"
        if cand.is_file():
            radical_exe = cand
    ga = Path(os.environ["RUBINITE_GAME_ASSEMBLY"]) if os.environ.get("RUBINITE_GAME_ASSEMBLY") else (
        REPO / "work" / "recovered-build" / "x64-dn2cpp" / "GameAssembly.dll"
    )
    events = Path(os.environ["RUBINITE_FMOD_EVENTS"]) if os.environ.get("RUBINITE_FMOD_EVENTS") else (
        REPO / "work" / "fmod" / "events.json"
    )
    schemas = Path(os.environ["RADICAL_SCHEMAS"]) if os.environ.get("RADICAL_SCHEMAS") else None
    if schemas is None and rad_root and (rad_root / "work" / "typetrees").is_dir():
        schemas = rad_root / "work" / "typetrees"
    return radical_exe, game_dir, ga, events, schemas


def verify_levels(radical_exe: Path, game_dir: Path, ga: Path, events: Path, schemas: Path):
    with tempfile.TemporaryDirectory(prefix="rub-audio-levels-") as tmp:
        tmp_path = Path(tmp)
        pc_def_wav, pc_def_log = run_titlemenu_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "pc-def", False, gain_override=None
        )
        vita_def_wav, vita_def_log = run_titlemenu_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "vita-def", False, gain_override="3.1622777"
        )
        vita_max_wav, vita_max_log = run_titlemenu_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "vita-max", True, gain_override="3.1622777"
        )
        mute_wav, mute_log = run_titlemenu_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "mute", True, frames=300, gain_override="0"
        )

        if "gain 1.00x, headroom 5.0x" not in pc_def_log:
            raise AssertionError("PC default did not confirm 1.00x gain with dynamic 5.0x headroom in radical.log")
        if "gain 3.16x, headroom 5.0x" not in vita_def_log:
            raise AssertionError("Vita override did not confirm +10 dB (3.16x) gain with 5.0x headroom in radical.log")
        if "gain 0.00x, headroom 1.0x" not in mute_log:
            raise AssertionError("RUBINITE_FMOD_GAIN=0 did not confirm 0.00x silence in radical.log")

        pc_def_title = read_float32_wav_stats(pc_def_wav, 15.0, 29.9)
        vita_def_title = read_float32_wav_stats(vita_def_wav, 15.0, 29.9)
        vita_max_title = read_float32_wav_stats(vita_max_wav, 15.0, 29.9)
        vita_max_click = read_float32_wav_stats(vita_max_wav, 0.0, 1.0)
        mute_stats = read_float32_wav_stats(mute_wav, 0.1, 6.0)

        results = {
            "pc_default_title": pc_def_title,
            "vita_default_title": vita_def_title,
            "vita_max_title": vita_max_title,
            "vita_max_onselect": vita_max_click,
            "mute_gain_zero": mute_stats,
        }
        # Vita +10 dB makeup boosts default TitleMenu by ~+10 dB over PC 1.0x without clipping.
        delta_rms = vita_def_title[3] - pc_def_title[3]
        assert 9.0 <= delta_rms <= 11.0, f"Vita +10 dB RMS delta {delta_rms:+.2f} dB out of [9.0, 11.0]"
        assert vita_def_title[2] <= 0.0, f"Vita default TitleMenu clipped: peak {vita_def_title[2]:+.2f} dBFS > 0"
        # Vita max 1.0/1.0/1.0 must stay <= 0 dBFS (protected by Radical's -1 dBFS output peak limiter).
        assert -8.0 <= vita_max_title[2] <= 0.0, f"Vita max TitleMenu peak {vita_max_title[2]:+.2f} dBFS out of [-8.0, 0.0]"
        assert -22.0 <= vita_max_title[3] <= -13.0, f"Vita max TitleMenu RMS {vita_max_title[3]:+.2f} dBFS out of [-22.0, -13.0]"
        # UI OnSelect (+2.5 dB event) at Vita max: unclamped by dynamic 5.0x voice headroom.
        assert -15.5 <= vita_max_click[2] <= -11.5, f"Vita max OnSelect peak {vita_max_click[2]:+.2f} dBFS out of [-15.5, -11.5]"
        # RUBINITE_FMOD_GAIN=0 must produce digital silence.
        assert mute_stats[2] <= -100.0, f"RUBINITE_FMOD_GAIN=0 not silent: peak {mute_stats[2]:+.2f} dBFS"
        return results


class AudioLevelsTest(unittest.TestCase):
    def test_titlemenu_and_onselect_levels(self):
        radical_exe, game_dir, ga, events, schemas = _resolve_paths()
        for label, p in (
            ("radical.exe", radical_exe),
            ("Rubinite install", game_dir),
            ("GameAssembly.dll", ga),
            ("events.json", events),
            ("typetrees", schemas),
        ):
            if p is None or not p.exists():
                self.skipTest(f"{label} not found ({p})")
        results = verify_levels(radical_exe, game_dir, ga, events, schemas)
        for k, (dur, pk, pk_db, rms_db) in results.items():
            print(f"{k}: {dur:.2f}s peak={pk:.4f} ({pk_db:+.2f} dBFS) rms={rms_db:+.2f} dBFS")


def main():
    parser = argparse.ArgumentParser(description="Verify Rubinite WAV output levels on Radical.")
    parser.add_argument("--radical", type=Path, required=True)
    parser.add_argument("--game", type=Path, default=locate.default_game())
    parser.add_argument("--game-assembly", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--schemas", type=Path, required=True)
    args = parser.parse_args()
    results = verify_levels(args.radical, args.game, args.game_assembly, args.events, args.schemas)
    for k, (dur, pk, pk_db, rms_db) in results.items():
        print(f"PASS {k:14s}: {dur:.2f}s peak={pk:.5f} ({pk_db:+.2f} dBFS) rms={rms_db:+.2f} dBFS")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].startswith("--"):
        main()
    else:
        unittest.main()
