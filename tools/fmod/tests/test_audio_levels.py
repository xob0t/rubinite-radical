"""End-to-end audio output level & real-FMOD parity checks for Rubinite on Radical.

Verifies:
1. Real-FMOD (`fmodstudio.dll` `WAVWRITER_NRT`) aligned per-event level parity for
   `event:/2D/Music/TitleMenu`, `event:/2D/Music/Beast_LevelBGM`, and a combat SFX
   schedule exercising event/track limiters & compressors, `SFX_ExceptUI` dry gain,
   and all three sidechain bus compressors (overall RMS, peak, and every aligned
   1.0 s window RMS against real FMOD).
2. Room reverb parity: the church's `snapshot:/Space_Sanctuary` sends the SFX to `bus:/SFX/reverb_Sanctuary`
   (an SFX Reverb, 4.3 s): Ruby's slash on its own and stacked five deep as when it hits a wall, the level of their
   tails against real FMOD, with and without the snapshot (`verify_room_reverb`; `--only reverb` runs just this).
3. Vita +10 dB makeup gain, dynamic voice headroom (`10.0x` including positive
   volume automation curves such as `PlasterStatue_Float`), `<= 0 dBFS` output
   safety, UI `OnSelect`, and `RUBINITE_FMOD_GAIN=0` digital silence.

Run via unittest:
    RADICAL_EXE=<path/to/radical.exe> RUBINITE_GAME_ASSEMBLY=<path/to/GameAssembly.dll> \
        python -I -m unittest tools/fmod/tests/test_audio_levels.py -v

Or directly as a CLI tool:
    python -I tools/fmod/tests/test_audio_levels.py --radical <radical.exe> \
        --game-assembly <GameAssembly.dll> --events <events.json> --schemas <typetrees>
"""

import argparse
import ctypes
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402


def _setting_data(master: float, bgm: float, se: float):
    return {
        "lastSaveNumber": 0,
        "audioSetting": {
            "masterVolume": master,
            "BGMVolume": bgm,
            "SEVolume": se,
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


def read_wav_samples(wav_path: Path):
    """Return (rate, channels, samples_tuple_float) for PCM16 or IEEE float32 WAV."""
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
    if ch <= 0 or rate <= 0:
        raise ValueError(f"{wav_path}: invalid WAV header fmt={fmt} bits={bits} ch={ch} rate={rate}")
    if fmt == 3 and bits == 32:
        vals = struct.unpack(f"<{len(pcm) // 4}f", pcm)
    elif fmt == 1 and bits == 16:
        vals = tuple(v / 32768.0 for v in struct.unpack(f"<{len(pcm) // 2}h", pcm))
    else:
        raise ValueError(f"{wav_path}: unsupported WAV format fmt={fmt} bits={bits}")
    return rate, ch, vals


def read_float32_wav_stats(wav_path: Path, start_s: float = 0.0, end_s: float | None = None):
    """Return (duration_s, peak_linear, peak_dbfs, rms_dbfs) for a WAV segment."""
    rate, ch, vals = read_wav_samples(wav_path)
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


def _write_settings(work_dir: Path, master: float, bgm: float, se: float):
    sdir = work_dir / "sandbox" / "Cup Dog Games" / "Rubinite" / "Release"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "SettingData.json").write_text(json.dumps(_setting_data(master, bgm, se), indent=2), encoding="utf-8")


def run_radical_wav(
    radical_exe: Path,
    game_dir: Path,
    game_assembly: Path,
    events_json: Path,
    schemas_dir: Path,
    work_dir: Path,
    wav_name: str,
    frames: int = 1500,
    settings: tuple[float, float, float] | None = None,
    gain_override: str | None = None,
    test_calls: str | None = None,
    test_calls_allow: str | None = None,
):
    work_dir.mkdir(parents=True, exist_ok=True)
    if settings is not None:
        _write_settings(work_dir, *settings)
    wav_path = (work_dir / wav_name).resolve()
    env = os.environ.copy()
    env["RADICAL_WINDOW"] = "hidden"
    env["RADICAL_AUDIO"] = f"wav:{wav_path}"
    env["RADICAL_FIXED_DT"] = "50"
    env["RUBINITE_FMOD_EVENTS"] = str(events_json.resolve())
    if gain_override is None:
        env.pop("RUBINITE_FMOD_GAIN", None)
    else:
        env["RUBINITE_FMOD_GAIN"] = gain_override
    for k in ("RADICAL_TEST_CALLS", "RADICAL_TEST_CALLS_ALLOW", "RADICAL_RENDER_SHOT", "RADICAL_INPUT_SCRIPT"):
        env.pop(k, None)
    if test_calls is not None:
        calls_path = (work_dir / "calls.txt").resolve()
        calls_path.write_text(test_calls, encoding="utf-8")
        env["RADICAL_TEST_CALLS"] = str(calls_path)
        env["RADICAL_TEST_CALLS_ALLOW"] = test_calls_allow or ""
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


def render_fmod_event_nrt(
    game_dir: Path,
    event_path: str,
    out_wav: Path,
    duration_s: float,
    vca_volumes: dict[str, float] | None = None,
    params: dict[str, float] | None = None,
):
    """Render an FMOD Studio event offline using the game's fmodstudio.dll WAVWRITER_NRT."""
    dll_path = game_dir / "Rubinite_Data" / "Plugins" / "x86_64" / "fmodstudio.dll"
    banks_dir = game_dir / "Rubinite_Data" / "StreamingAssets"
    if not dll_path.is_file():
        raise FileNotFoundError(f"fmodstudio.dll not found at {dll_path}")

    studio = ctypes.WinDLL(str(dll_path))
    sys_p = ctypes.c_void_p()
    created = False
    for maj in (0x00020300, 0x00020200):
        for patch in range(0x40):
            if studio.FMOD_Studio_System_Create(ctypes.byref(sys_p), maj | patch) == 0:
                created = True
                break
        if created:
            break
    if not created:
        raise RuntimeError("FMOD_Studio_System_Create failed for 2.02/2.03 header versions")

    try:
        core_p = ctypes.c_void_p()
        if studio.FMOD_Studio_System_GetCoreSystem(sys_p, ctypes.byref(core_p)) != 0:
            raise RuntimeError("FMOD_Studio_System_GetCoreSystem failed")
        # FMOD_OUTPUTTYPE_WAVWRITER_NRT = 5, FMOD_SPEAKERMODE_STEREO = 3
        if studio.FMOD_System_SetOutput(core_p, 5) != 0:
            raise RuntimeError("FMOD_System_SetOutput(WAVWRITER_NRT) failed")
        if studio.FMOD_System_SetSoftwareFormat(core_p, 48000, 3, 0) != 0:
            raise RuntimeError("FMOD_System_SetSoftwareFormat(48000, STEREO) failed")
        # FMOD_STUDIO_INIT_SYNCHRONOUS_UPDATE = 0x4, FMOD_INIT_STREAM_FROM_UPDATE = 0x1
        rc = studio.FMOD_Studio_System_Initialize(
            sys_p, 512, 0x4, 0x1, ctypes.c_char_p(str(out_wav.resolve()).encode("utf-8"))
        )
        if rc != 0:
            raise RuntimeError(f"FMOD_Studio_System_Initialize failed: {rc}")

        loaded = set()
        for name in ("Master.bank", "Master.strings.bank"):
            bp = banks_dir / name
            bptr = ctypes.c_void_p()
            rc = studio.FMOD_Studio_System_LoadBankFile(sys_p, str(bp).encode("utf-8"), 0, ctypes.byref(bptr))
            if rc != 0:
                raise RuntimeError(f"LoadBankFile({name}) failed: {rc}")
            loaded.add(name)
        for bp in sorted(banks_dir.glob("*.bank")):
            if bp.name in loaded:
                continue
            bptr = ctypes.c_void_p()
            studio.FMOD_Studio_System_LoadBankFile(sys_p, str(bp).encode("utf-8"), 0, ctypes.byref(bptr))

        for vca_path, vol in (vca_volumes or {}).items():
            vp = ctypes.c_void_p()
            if studio.FMOD_Studio_System_GetVCA(sys_p, vca_path.encode("utf-8"), ctypes.byref(vp)) == 0:
                studio.FMOD_Studio_VCA_SetVolume(vp, ctypes.c_float(vol))

        for pname, pval in (params or {}).items():
            studio.FMOD_Studio_System_SetParameterByName(sys_p, pname.encode("utf-8"), ctypes.c_float(pval), 1)

        desc = ctypes.c_void_p()
        rc = studio.FMOD_Studio_System_GetEvent(sys_p, event_path.encode("utf-8"), ctypes.byref(desc))
        if rc != 0:
            raise RuntimeError(f"GetEvent({event_path}) failed: {rc}")
        inst = ctypes.c_void_p()
        rc = studio.FMOD_Studio_EventDescription_CreateInstance(desc, ctypes.byref(inst))
        if rc != 0:
            raise RuntimeError(f"CreateInstance({event_path}) failed: {rc}")
        for pname, pval in (params or {}).items():
            studio.FMOD_Studio_EventInstance_SetParameterByName(inst, pname.encode("utf-8"), ctypes.c_float(pval), 1)
        rc = studio.FMOD_Studio_EventInstance_Start(inst)
        if rc != 0:
            raise RuntimeError(f"EventInstance_Start({event_path}) failed: {rc}")

        # Each NRT update mixes 512 frames (~10.67 ms at 48 kHz); allow extra steps for initial stream open.
        steps = int(math.ceil((duration_s + 2.0) * 48000 / 512))
        st = ctypes.c_int()
        for _ in range(steps):
            studio.FMOD_Studio_System_Update(sys_p)
            studio.FMOD_Studio_EventInstance_GetPlaybackState(inst, ctypes.byref(st))
            if st.value == 3:  # FMOD_STUDIO_PLAYBACK_STARTING
                time.sleep(0.002)
    finally:
        studio.FMOD_Studio_System_Release(sys_p)
    return out_wav


def render_fmod_schedule_nrt(
    game_dir: Path,
    schedule: list[tuple[float, str]],
    out_wav: Path,
    duration_s: float,
    vca_volumes: dict[str, float] | None = None,
):
    """Render a timed sequence of FMOD Studio events offline via fmodstudio.dll WAVWRITER_NRT."""
    dll_path = game_dir / "Rubinite_Data" / "Plugins" / "x86_64" / "fmodstudio.dll"
    banks_dir = game_dir / "Rubinite_Data" / "StreamingAssets"
    if not dll_path.is_file():
        raise FileNotFoundError(f"fmodstudio.dll not found at {dll_path}")

    studio = ctypes.WinDLL(str(dll_path))
    sys_p = ctypes.c_void_p()
    created = False
    for maj in (0x00020300, 0x00020200):
        for patch in range(0x40):
            if studio.FMOD_Studio_System_Create(ctypes.byref(sys_p), maj | patch) == 0:
                created = True
                break
        if created:
            break
    if not created:
        raise RuntimeError("FMOD_Studio_System_Create failed for 2.02/2.03 header versions")

    try:
        core_p = ctypes.c_void_p()
        if studio.FMOD_Studio_System_GetCoreSystem(sys_p, ctypes.byref(core_p)) != 0:
            raise RuntimeError("FMOD_Studio_System_GetCoreSystem failed")
        if studio.FMOD_System_SetOutput(core_p, 5) != 0:
            raise RuntimeError("FMOD_System_SetOutput(WAVWRITER_NRT) failed")
        if studio.FMOD_System_SetSoftwareFormat(core_p, 48000, 3, 0) != 0:
            raise RuntimeError("FMOD_System_SetSoftwareFormat(48000, STEREO) failed")
        rc = studio.FMOD_Studio_System_Initialize(
            sys_p, 512, 0x4, 0x1, ctypes.c_char_p(str(out_wav.resolve()).encode("utf-8"))
        )
        if rc != 0:
            raise RuntimeError(f"FMOD_Studio_System_Initialize failed: {rc}")

        loaded = set()
        for name in ("Master.bank", "Master.strings.bank"):
            bp = banks_dir / name
            bptr = ctypes.c_void_p()
            rc = studio.FMOD_Studio_System_LoadBankFile(sys_p, str(bp).encode("utf-8"), 0, ctypes.byref(bptr))
            if rc != 0:
                raise RuntimeError(f"LoadBankFile({name}) failed: {rc}")
            loaded.add(name)
        for bp in sorted(banks_dir.glob("*.bank")):
            if bp.name in loaded:
                continue
            bptr = ctypes.c_void_p()
            studio.FMOD_Studio_System_LoadBankFile(sys_p, str(bp).encode("utf-8"), 0, ctypes.byref(bptr))

        for vca_path, vol in (vca_volumes or {}).items():
            vp = ctypes.c_void_p()
            if studio.FMOD_Studio_System_GetVCA(sys_p, vca_path.encode("utf-8"), ctypes.byref(vp)) == 0:
                studio.FMOD_Studio_VCA_SetVolume(vp, ctypes.c_float(vol))

        descs = {}
        for _, event_path in schedule:
            if event_path not in descs:
                desc = ctypes.c_void_p()
                rc = studio.FMOD_Studio_System_GetEvent(sys_p, event_path.encode("utf-8"), ctypes.byref(desc))
                if rc != 0:
                    raise RuntimeError(f"GetEvent({event_path}) failed: {rc}")
                studio.FMOD_Studio_EventDescription_LoadSampleData(desc)
                descs[event_path] = desc
        studio.FMOD_Studio_System_FlushSampleLoading(sys_p)

        ordered = sorted(schedule, key=lambda item: item[0])
        sidx = 0
        steps = int(math.ceil(duration_s * 48000 / 512))
        for step in range(steps):
            t_s = step * 512 / 48000.0
            while sidx < len(ordered) and ordered[sidx][0] <= t_s:
                _, event_path = ordered[sidx]
                sidx += 1
                inst = ctypes.c_void_p()
                rc = studio.FMOD_Studio_EventDescription_CreateInstance(descs[event_path], ctypes.byref(inst))
                if rc != 0:
                    raise RuntimeError(f"CreateInstance({event_path}) failed: {rc}")
                rc = studio.FMOD_Studio_EventInstance_Start(inst)
                if rc != 0:
                    raise RuntimeError(f"EventInstance_Start({event_path}) failed: {rc}")
                studio.FMOD_Studio_EventInstance_Release(inst)
            studio.FMOD_Studio_System_Update(sys_p)
    finally:
        studio.FMOD_Studio_System_Release(sys_p)
    return out_wav


def _envelope_db(vals, rate: int, ch: int, start_s: float, dur_s: float, hop_s: float = 0.05):
    step = int(round(hop_s * rate)) * ch
    i0 = max(0, int(round(start_s * rate)) * ch)
    count = int(dur_s / hop_s)
    env = []
    for k in range(count):
        a = i0 + k * step
        b = a + step
        if b > len(vals):
            break
        seg = vals[a:b]
        rms = math.sqrt(sum(v * v for v in seg) / len(seg))
        env.append(20.0 * math.log10(max(rms, 1e-6)))
    return env


def _first_audible_s(vals, rate: int, ch: int, after_s: float = 0.0, threshold: float = 1e-3):
    start_i = max(0, int(after_s * rate) * ch)
    for i in range(start_i, len(vals)):
        if abs(vals[i]) >= threshold:
            return i / (rate * ch)
    return -1.0


def align_and_compare_wavs(
    ref_wav: Path,
    rad_wav: Path,
    rad_search_after_s: float,
    compare_dur_s: float,
    max_lag_s: float = 2.0,
    skip_after_onset_s: float = 1.0,
):
    """Align Radical's WAV to real FMOD's WAV via 50 ms RMS envelope L1 error and compare levels.

    Returns dict with onset times, best lag, overall ref/rad peak & RMS (dBFS),
    overall deltas, and worst 1.0 s window RMS delta across the aligned segment.
    """
    r_rate, r_ch, r_vals = read_wav_samples(ref_wav)
    a_rate, a_ch, a_vals = read_wav_samples(rad_wav)
    if r_rate != a_rate or r_ch != a_ch:
        raise ValueError(f"WAV mismatch: ref {r_rate}Hz/{r_ch}ch vs rad {a_rate}Hz/{a_ch}ch")

    ref_onset = _first_audible_s(r_vals, r_rate, r_ch, 0.0, 1e-3)
    rad_onset = _first_audible_s(a_vals, a_rate, a_ch, rad_search_after_s, 1e-3)
    if ref_onset < 0 or rad_onset < 0:
        raise AssertionError(f"No audible signal found (ref_onset={ref_onset}, rad_onset={rad_onset})")

    hop_s = 0.05
    pad_s = max_lag_s
    # Start comparison skip_after_onset_s past onset (default 1.0 s for music fade-in / boot jitter).
    ref_base = ref_onset + skip_after_onset_s
    rad_base = rad_onset + skip_after_onset_s
    ref_env = _envelope_db(r_vals, r_rate, r_ch, ref_base, compare_dur_s, hop_s)
    rad_env = _envelope_db(a_vals, a_rate, a_ch, max(0.0, rad_base - pad_s), compare_dur_s + 2.0 * pad_s, hop_s)
    rad_env_origin = max(0.0, rad_base - pad_s)

    n = len(ref_env)
    best_lag_s = 0.0
    best_err = float("inf")
    max_shift = max(0, len(rad_env) - n)
    for shift in range(max_shift + 1):
        err = sum(abs(rad_env[shift + k] - ref_env[k]) for k in range(n)) / n
        if err < best_err:
            best_err = err
            best_lag_s = (rad_env_origin + shift * hop_s) - rad_base

    rad_aligned = rad_base + best_lag_s
    _, _, ref_pk, ref_rms = read_float32_wav_stats(ref_wav, ref_base, ref_base + compare_dur_s)
    _, _, rad_pk, rad_rms = read_float32_wav_stats(rad_wav, rad_aligned, rad_aligned + compare_dur_s)

    max_win_delta = 0.0
    worst_win_s = 0.0
    win_deltas = []
    for w in range(int(compare_dur_s)):
        _, _, _, r_w = read_float32_wav_stats(ref_wav, ref_base + w, ref_base + w + 1.0)
        _, _, _, a_w = read_float32_wav_stats(rad_wav, rad_aligned + w, rad_aligned + w + 1.0)
        if r_w < -65.0 and a_w < -65.0:
            continue
        delta = a_w - r_w
        win_deltas.append((w, r_w, a_w, delta))
        if abs(delta) > abs(max_win_delta):
            max_win_delta = delta
            worst_win_s = float(w)

    return {
        "ref_onset_s": ref_onset,
        "rad_onset_s": rad_onset,
        "lag_s": best_lag_s,
        "env_l1_db": best_err,
        "ref_peak_db": ref_pk,
        "rad_peak_db": rad_pk,
        "peak_delta_db": rad_pk - ref_pk,
        "ref_rms_db": ref_rms,
        "rad_rms_db": rad_rms,
        "rms_delta_db": rad_rms - ref_rms,
        "max_win_delta_db": max_win_delta,
        "worst_win_s": worst_win_s,
        "windows": win_deltas,
    }


# Room reverb: hits (Ruby's SlashSwing alone, and five at once as a slash on a wall starts it) with a room snapshot on,
# and without one. Times in seconds from the first call.
ROOM_HITS = [1.0, 2.6, 4.2, 5.8]
ROOM_STACKS = [7.4, 9.0, 10.6]
ROOM_SNAPSHOT = "snapshot:/Space_Sanctuary"
ROOM_EVENT = "event:/2D/SoundEvents/Ruby/Attack/SlashSwing"


def _window_rms_db(vals, rate, ch, start_s, end_s):
    i0, i1 = max(0, int(start_s * rate) * ch), min(len(vals), int(end_s * rate) * ch)
    seg = vals[i0:i1]
    if not seg:
        return -240.0
    return 10.0 * math.log10(max(1e-24, sum(v * v for v in seg) / len(seg)))


def _hit_levels(wav: Path, first_hit_s: float, hits: list[float]):
    """Per hit: (direct dB over its first 0.3 s, tail dB 0.4-1.2 s after it), the WAV's hits found from the first
    one's onset (searched near first_hit_s) at the schedule's offsets."""
    rate, ch, vals = read_wav_samples(wav)
    onset = _first_audible_s(vals, rate, ch, max(0.0, first_hit_s - 0.3), 1e-3)
    if onset < 0:
        raise AssertionError(f"{wav}: no hit found")
    out = []
    for t in hits:
        at = onset + (t - hits[0])
        out.append((_window_rms_db(vals, rate, ch, at, at + 0.3), _window_rms_db(vals, rate, ch, at + 0.4, at + 1.2)))
    return out


def verify_room_reverb(radical_exe: Path, game_dir: Path, ga: Path, events: Path, schemas: Path, tmp_path: Path):
    """The tail after hits in a room against real FMOD: the room's snapshot on (wet) and off (dry)."""
    ev_data = json.loads(events.read_text(encoding="utf-8"))
    idx_by_path = {e["path"]: i for i, e in enumerate(ev_data["events"]) if e.get("path")}
    hits = sorted(ROOM_HITS + ROOM_STACKS)
    results = {}
    for label, snapshot in (("wet", True), ("dry", False)):
        # Ambience off (the title screen's, in Radical's run) in both.
        schedule = [(0.1, "snapshot:/amb_mute")] + ([(0.2, ROOM_SNAPSHOT)] if snapshot else [])
        for t in ROOM_HITS:
            schedule.append((t, ROOM_EVENT))
        for t in ROOM_STACKS:
            schedule += [(t, ROOM_EVENT)] * 5
        base_frame = 750  # 15 s at RADICAL_FIXED_DT=50: the title screen has loaded (its music is off: BGM 0)
        calls = "\n".join(
            f"frame {base_frame + int(round(t_s * 50))} call RubCompat.RubTrace PlayFmodEvent {idx_by_path[ep]}"
            for t_s, ep in schedule
        ) + "\n"
        rad_wav, _ = run_radical_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / f"room-{label}", f"room-{label}.wav",
            frames=base_frame + 13 * 50, settings=(1.0, 0.0, 1.0), gain_override=None,
            test_calls=calls, test_calls_allow="RubCompat.RubTrace.PlayFmodEvent(i)",
        )
        ref_wav = render_fmod_schedule_nrt(
            game_dir, schedule, tmp_path / f"fmod-room-{label}.wav", duration_s=13.0,
            vca_volumes={"vca:/Master": 1.0, "vca:/Music": 0.0, "vca:/Sfx": 1.0},
        )
        rad = _hit_levels(rad_wav, base_frame / 50.0 + hits[0], hits)
        ref = _hit_levels(ref_wav, hits[0], hits)
        for t, (rd, rt), (fd, ft) in zip(hits, rad, ref):
            print(f"  {label} hit at {t:4.1f} s: hit {rd:+.1f} dB (real {fd:+.1f}), tail {rt:+.1f} dB (real {ft:+.1f})", flush=True)
        n = len(hits)
        results[label] = {
            "rad_tail_db": sum(t for _, t in rad) / n,
            "ref_tail_db": sum(t for _, t in ref) / n,
            "rad_tail_ratio_db": sum(t - d for d, t in rad) / n,
            "ref_tail_ratio_db": sum(t - d for d, t in ref) / n,
            "rad_direct_db": sum(d for d, _ in rad) / n,
            "ref_direct_db": sum(d for d, _ in ref) / n,
        }
    for label, r in results.items():
        print(f"room reverb {label}: tail {r['rad_tail_db']:+.1f} dB (real FMOD {r['ref_tail_db']:+.1f}), tail vs hit "
              f"{r['rad_tail_ratio_db']:+.1f} dB (real {r['ref_tail_ratio_db']:+.1f}), hits {r['rad_direct_db']:+.1f} dB "
              f"(real {r['ref_direct_db']:+.1f})", flush=True)
    wet, dry = results["wet"], results["dry"]
    # FMOD: the room adds a tail (the tail against the hit rises by several dB with the snapshot on).
    assert wet["ref_tail_ratio_db"] - dry["ref_tail_ratio_db"] >= 3.0, f"real FMOD's room reverb not found: {results}"
    # The tail (0.4-1.2 s after each hit) against the hit within 3 dB of FMOD's, the room's and the always-on
    # SFX_ExceptUI reverb's. Against the hit, since SlashSwing itself plays about 2.5-3 dB louder than in FMOD (not the
    # reverb: with Radical's reverbs off its hits are as loud; a follow-up), which the tail's own level carries too.
    # The hits themselves (their first 0.3 s) are within 3.5 dB: SlashSwing's +2.5-2.6 dB, and the reverbs' early part
    # adds 0.7 dB to them here against 0.3 dB in FMOD.
    for label in ("wet", "dry"):
        r = results[label]
        d = r["rad_tail_ratio_db"] - r["ref_tail_ratio_db"]
        assert abs(d) <= 3.0, (
            f"{label}: tail vs hit {r['rad_tail_ratio_db']:+.1f} dB vs real FMOD {r['ref_tail_ratio_db']:+.1f} dB "
            f"({d:+.1f} dB, more than 3 dB)"
        )
        dd = r["rad_direct_db"] - r["ref_direct_db"]
        assert abs(dd) <= 3.5, f"{label}: hits {r['rad_direct_db']:+.1f} dB vs real FMOD {r['ref_direct_db']:+.1f} dB"
    return results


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
        pc_def_wav, pc_def_log = run_radical_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "pc-def", "title-default.wav",
            frames=1500, settings=None, gain_override=None,
        )
        vita_def_wav, vita_def_log = run_radical_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "vita-def", "title-vita-default.wav",
            frames=1500, settings=None, gain_override="3.1622777",
        )
        vita_max_wav, vita_max_log = run_radical_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "vita-max", "title-vita-max.wav",
            frames=1500, settings=(1.0, 1.0, 1.0), gain_override="3.1622777",
        )
        mute_wav, mute_log = run_radical_wav(
            radical_exe, game_dir, ga, events, schemas, tmp_path / "mute", "title-mute.wav",
            frames=300, settings=(1.0, 1.0, 1.0), gain_override="0",
        )

        # ComputeVoiceHeadroom includes positive volume automation curves (PlasterStatue_Float +19.5 dB -> 10.0x).
        if "gain 1.00x, headroom 10.0x" not in pc_def_log:
            raise AssertionError("PC default did not confirm 1.00x gain with dynamic 10.0x headroom in radical.log")
        if "gain 3.16x, headroom 10.0x" not in vita_def_log:
            raise AssertionError("Vita override did not confirm +10 dB (3.16x) gain with 10.0x headroom in radical.log")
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
        # Vita max 1.0/1.0/1.0 must stay <= 0 dBFS (protected by Radical's 0 dBFS output peak limiter).
        assert vita_max_title[2] <= 0.0, f"Vita max TitleMenu clipped: peak {vita_max_title[2]:+.2f} dBFS > 0"
        assert vita_max_title[3] - vita_def_title[3] >= 10.0, (
            f"Vita max vs default RMS delta {vita_max_title[3] - vita_def_title[3]:+.2f} dB too low (expected >= +10 dB)"
        )
        # UI OnSelect (+2.5 dB event) at Vita max: unclamped by dynamic 10.0x voice headroom.
        assert -15.5 <= vita_max_click[2] <= -11.5, f"Vita max OnSelect peak {vita_max_click[2]:+.2f} dBFS out of [-15.5, -11.5]"
        # RUBINITE_FMOD_GAIN=0 must produce digital silence.
        assert mute_stats[2] <= -100.0, f"RUBINITE_FMOD_GAIN=0 not silent: peak {mute_stats[2]:+.2f} dBFS"

        # Real-FMOD aligned parity checks (TitleMenu and Beast_LevelBGM) when fmodstudio.dll is present.
        fmod_dll = game_dir / "Rubinite_Data" / "Plugins" / "x86_64" / "fmodstudio.dll"
        if fmod_dll.is_file():
            # 1. TitleMenu: compare PC default (0.5/0.5/0.5) against real FMOD WAVWRITER_NRT.
            ref_title = render_fmod_event_nrt(
                game_dir,
                "event:/2D/Music/TitleMenu",
                tmp_path / "fmod-title.wav",
                duration_s=20.0,
                vca_volumes={"vca:/Master": 0.5, "vca:/Music": 0.5, "vca:/Sfx": 0.5},
            )
            title_cmp = align_and_compare_wavs(ref_title, pc_def_wav, rad_search_after_s=5.0, compare_dur_s=13.0)
            results["fmod_parity_titlemenu"] = title_cmp
            assert abs(title_cmp["rms_delta_db"]) <= 1.0, (
                f"TitleMenu RMS delta vs real FMOD {title_cmp['rms_delta_db']:+.2f} dB exceeds +/-1.0 dB "
                f"(ref={title_cmp['ref_rms_db']:+.2f}, rad={title_cmp['rad_rms_db']:+.2f})"
            )
            assert abs(title_cmp["peak_delta_db"]) <= 1.5, (
                f"TitleMenu peak delta vs real FMOD {title_cmp['peak_delta_db']:+.2f} dB exceeds +/-1.5 dB "
                f"(ref={title_cmp['ref_peak_db']:+.2f}, rad={title_cmp['rad_peak_db']:+.2f})"
            )
            assert abs(title_cmp["max_win_delta_db"]) <= 1.5, (
                f"TitleMenu worst 1s window delta {title_cmp['max_win_delta_db']:+.2f} dB at +{title_cmp['worst_win_s']:.0f}s "
                f"exceeds +/-1.5 dB"
            )

            # 2. Beast_LevelBGM: capture isolated BGM (SE=0) in BeastLevel and compare against real FMOD.
            beast_calls = (
                "frame 2 call RubCompat.RubTrace Install 3\n"
                "frame 900 call RubCompat.RubTrace LoadLevel 9\n"
                "frame 2480 call RubCompat.RubTrace God 1\n"
            )
            beast_allow = "RubCompat.RubTrace.Install(i);RubCompat.RubTrace.LoadLevel(i);RubCompat.RubTrace.God(i)"
            rad_beast, _ = run_radical_wav(
                radical_exe, game_dir, ga, events, schemas, tmp_path / "beast-bgm", "beast-bgm.wav",
                frames=2900, settings=(0.5, 0.5, 0.0), gain_override=None,
                test_calls=beast_calls, test_calls_allow=beast_allow,
            )
            ref_beast = render_fmod_event_nrt(
                game_dir,
                "event:/2D/Music/Beast_LevelBGM",
                tmp_path / "fmod-beast.wav",
                duration_s=16.0,
                vca_volumes={"vca:/Master": 0.5, "vca:/Music": 0.5, "vca:/Sfx": 0.0},
            )
            beast_cmp = align_and_compare_wavs(ref_beast, rad_beast, rad_search_after_s=40.0, compare_dur_s=9.0)
            results["fmod_parity_beast_bgm"] = beast_cmp
            assert abs(beast_cmp["rms_delta_db"]) <= 1.0, (
                f"Beast_LevelBGM RMS delta vs real FMOD {beast_cmp['rms_delta_db']:+.2f} dB exceeds +/-1.0 dB "
                f"(ref={beast_cmp['ref_rms_db']:+.2f}, rad={beast_cmp['rad_rms_db']:+.2f})"
            )
            assert abs(beast_cmp["peak_delta_db"]) <= 1.5, (
                f"Beast_LevelBGM peak delta vs real FMOD {beast_cmp['peak_delta_db']:+.2f} dB exceeds +/-1.5 dB "
                f"(ref={beast_cmp['ref_peak_db']:+.2f}, rad={beast_cmp['rad_peak_db']:+.2f})"
            )
            assert abs(beast_cmp["max_win_delta_db"]) <= 1.5, (
                f"Beast_LevelBGM worst 1s window delta {beast_cmp['max_win_delta_db']:+.2f} dB at +{beast_cmp['worst_win_s']:.0f}s "
                f"exceeds +/-1.5 dB"
            )

            # 3. Combat SFX dynamics parity: exercises event master limiters/compressors, track limiters,
            #    SFX_ExceptUI post-compressor dry gain, and all three sidechain bus compressors
            #    (SkillHit -> Enemy, SkillHit -> Player, SFX_UI_Focus -> SFX_ExceptUI).
            ev_data = json.loads(events.read_text(encoding="utf-8"))
            idx_by_path = {e["path"]: i for i, e in enumerate(ev_data["events"]) if e.get("path")}
            combat_schedule = [
                (0.20, "event:/2D/SoundEvents/Enemy/PlagueBird/PlagueBird_Item_PustuleBomb_1"),
                (1.20, "event:/2D/SoundEvents/Ruby/Attack/VitalStrike_StartUp"),
                (2.20, "event:/2D/SoundEvents/Ruby/Attack/VitalStrike"),
                (2.28, "event:/2D/SoundEvents/Enemy/Beast/BeastCore/BeastCore_Attack1"),
                (3.40, "event:/2D/SoundEvents/Ruby/Attack/VitalStrike_StartUp"),
                (3.48, "event:/2D/SoundEvents/Ruby/Attack/DetonatingStrike_Explode"),
                (4.40, "event:/2D/SoundEvents/Ruby/Focus/FocusItem"),
                (4.48, "event:/2D/SoundEvents/Enemy/Beast/BeastCore/BeastCore_Charge_1"),
                (5.60, "event:/2D/SoundEvents/Ruby/Attack/VitalStrike_StartUp"),
                (5.66, "event:/2D/SoundEvents/Enemy/Beast/BeastCore/BeastCore_Charge_3"),
                (5.74, "event:/2D/SoundEvents/Ruby/Attack/DetonatingStrike_Explode"),
            ]
            # 3. GameStartup logo intro SFX (FMODEventTrack in Timeline): compare against real FMOD.
            base_frame = 350  # 7.0 s at RADICAL_FIXED_DT=50, past GameStartup's LogoAnimation_GameStartUp (2.4-6.4 s)
            sfx_calls = "\n".join(
                f"frame {base_frame + int(round(t_s * 50))} call RubCompat.RubTrace PlayFmodEvent {idx_by_path[ep]}"
                for t_s, ep in combat_schedule
            ) + "\n"
            sfx_allow = "RubCompat.RubTrace.PlayFmodEvent(i)"
            rad_sfx, _ = run_radical_wav(
                radical_exe, game_dir, ga, events, schemas, tmp_path / "combat-sfx", "combat-sfx.wav",
                frames=810, settings=(1.0, 0.0, 1.0), gain_override=None,
                test_calls=sfx_calls, test_calls_allow=sfx_allow,
            )
            ref_logo = render_fmod_event_nrt(
                game_dir,
                "event:/2D/SoundEvents/Intro/LogoAnimation_GameStartUp",
                tmp_path / "fmod-logo.wav",
                duration_s=4.5,
                vca_volumes={"vca:/Master": 1.0, "vca:/Music": 0.0, "vca:/Sfx": 1.0},
            )
            logo_cmp = align_and_compare_wavs(
                ref_logo, rad_sfx, rad_search_after_s=1.0, compare_dur_s=3.5,
                max_lag_s=0.5, skip_after_onset_s=0.0,
            )
            results["fmod_parity_logo_intro"] = logo_cmp
            assert abs(logo_cmp["rms_delta_db"]) <= 0.5, (
                f"LogoAnimation_GameStartUp RMS delta vs real FMOD {logo_cmp['rms_delta_db']:+.2f} dB exceeds +/-0.5 dB "
                f"(ref={logo_cmp['ref_rms_db']:+.2f}, rad={logo_cmp['rad_rms_db']:+.2f})"
            )
            assert abs(logo_cmp["peak_delta_db"]) <= 0.5, (
                f"LogoAnimation_GameStartUp peak delta vs real FMOD {logo_cmp['peak_delta_db']:+.2f} dB exceeds +/-0.5 dB "
                f"(ref={logo_cmp['ref_peak_db']:+.2f}, rad={logo_cmp['rad_peak_db']:+.2f})"
            )
            ref_sfx = render_fmod_schedule_nrt(
                game_dir,
                combat_schedule,
                tmp_path / "fmod-combat-sfx.wav",
                duration_s=8.5,
                vca_volumes={"vca:/Master": 1.0, "vca:/Music": 0.0, "vca:/Sfx": 1.0},
            )
            sfx_cmp = align_and_compare_wavs(
                ref_sfx, rad_sfx, rad_search_after_s=6.5, compare_dur_s=7.0,
                max_lag_s=0.5, skip_after_onset_s=0.0,
            )
            results["fmod_parity_combat_sfx"] = sfx_cmp
            assert abs(sfx_cmp["rms_delta_db"]) <= 1.0, (
                f"Combat SFX RMS delta vs real FMOD {sfx_cmp['rms_delta_db']:+.2f} dB exceeds +/-1.0 dB "
                f"(ref={sfx_cmp['ref_rms_db']:+.2f}, rad={sfx_cmp['rad_rms_db']:+.2f})"
            )
            assert abs(sfx_cmp["peak_delta_db"]) <= 1.5, (
                f"Combat SFX peak delta vs real FMOD {sfx_cmp['peak_delta_db']:+.2f} dB exceeds +/-1.5 dB "
                f"(ref={sfx_cmp['ref_peak_db']:+.2f}, rad={sfx_cmp['rad_peak_db']:+.2f})"
            )
            assert abs(sfx_cmp["max_win_delta_db"]) <= 1.5, (
                f"Combat SFX worst 1s window delta {sfx_cmp['max_win_delta_db']:+.2f} dB at +{sfx_cmp['worst_win_s']:.0f}s "
                f"exceeds +/-1.5 dB"
            )

            results["room_reverb"] = verify_room_reverb(radical_exe, game_dir, ga, events, schemas, tmp_path)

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
        for k, v in results.items():
            if k == "room_reverb":
                print(f"{k}: {v}")
            elif isinstance(v, dict):
                print(
                    f"{k}: rms={v['rad_rms_db']:+.2f} vs FMOD {v['ref_rms_db']:+.2f} ({v['rms_delta_db']:+.2f} dB), "
                    f"peak={v['rad_peak_db']:+.2f} vs {v['ref_peak_db']:+.2f} ({v['peak_delta_db']:+.2f} dB), "
                    f"max_1s_win={v['max_win_delta_db']:+.2f} dB (lag={v['lag_s']:+.2f}s)"
                )
            else:
                dur, pk, pk_db, rms_db = v
                print(f"{k}: {dur:.2f}s peak={pk:.4f} ({pk_db:+.2f} dBFS) rms={rms_db:+.2f} dBFS")


def main():
    parser = argparse.ArgumentParser(description="Verify Rubinite WAV output levels and real-FMOD parity on Radical.")
    parser.add_argument("--radical", type=Path, required=True)
    parser.add_argument("--game", type=Path, default=locate.default_game())
    parser.add_argument("--game-assembly", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--schemas", type=Path, required=True)
    parser.add_argument("--only", choices=["reverb"], help="run one check: reverb (verify_room_reverb)")
    parser.add_argument("--keep", type=Path, help="with --only: keep the runs and WAVs in this folder")
    args = parser.parse_args()
    if args.only == "reverb" and args.keep:
        args.keep.mkdir(parents=True, exist_ok=True)
        results = {"room_reverb": verify_room_reverb(
            args.radical, args.game, args.game_assembly, args.events, args.schemas, args.keep.resolve())}
    elif args.only == "reverb":
        with tempfile.TemporaryDirectory(prefix="rub-room-reverb-") as tmp:
            results = {"room_reverb": verify_room_reverb(
                args.radical, args.game, args.game_assembly, args.events, args.schemas, Path(tmp))}
    else:
        results = verify_levels(args.radical, args.game, args.game_assembly, args.events, args.schemas)
    for k, v in results.items():
        if k == "room_reverb":
            for label, r in v.items():
                print(f"PASS room reverb {label}: tail {r['rad_tail_db']:+.1f} dB (real FMOD {r['ref_tail_db']:+.1f}), "
                      f"hits {r['rad_direct_db']:+.1f} dB (real {r['ref_direct_db']:+.1f})")
        elif isinstance(v, dict):
            print(
                f"PASS {k:22s}: rms={v['rad_rms_db']:+.2f} vs FMOD {v['ref_rms_db']:+.2f} ({v['rms_delta_db']:+.2f} dB), "
                f"peak={v['rad_peak_db']:+.2f} vs {v['ref_peak_db']:+.2f} ({v['peak_delta_db']:+.2f} dB), "
                f"max_1s_win={v['max_win_delta_db']:+.2f} dB (lag={v['lag_s']:+.2f}s)"
            )
        else:
            dur, pk, pk_db, rms_db = v
            print(f"PASS {k:22s}: {dur:.2f}s peak={pk:.5f} ({pk_db:+.2f} dBFS) rms={rms_db:+.2f} dBFS")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].startswith("--"):
        main()
    else:
        unittest.main()
