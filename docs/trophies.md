# PS Vita Native Trophies (`RUBI00001_00`)

Rubinite's 38 Steam achievements (app `1845250`) are packaged as a native `SceNpTrophy` set (`RUBI00001_00`: 39 trophies = 1 Platinum + 4 Gold + 11 Silver + 23 Bronze = 1,035 pts, Sony `"large"` budget `950–1,050`), wired from `AchievementManager` to `Radical.Trophy`.

> **WARNING — Local offline use only:** Unsigned homebrew trophy packs must **never** be synced to PlayStation Network.

## Console Prerequisite (`NoTrpDrm`)

Real PS Vita firmware verifies retail `TROPCONF.SFM` signatures unless **NoTrpDrm** is enabled under `*main` in `ur0:tai/config.txt`. Without it, Radical logs the failure and disables trophies cleanly with zero gameplay impact. Vita3K needs no plugin. Pass `RADICAL_TROPHIES=0` to disable explicitly.

## Trophy ID Lock (`trophies.lock`)

`trophies.lock` pins the permanent `1..38` -> `Achievement_01..29, 31..39` mapping, grades, and hidden flags so online and `--offline` builds produce byte-identical `TROPCONF.SFM`. **Never renumber IDs.** ID `0` is Platinum (`Rubinite Platinum`, auto-awarded once `1..38` unlock). `AchievementData_30` is an unshipped empty asset in `resources.assets` and intentionally omitted; `Achievement_16` is shared by two chest assets.

## Build, CLI & Browser Integration

`tools/rubinite_trophies.py` builds `work/trophies/TROPHY.TRP` (gitignored) on Radical's `tools/web-builder/trp.py` + Pillow:

```powershell
python -I tools/rubinite_trophies.py fetch          # fetch Steam names/descriptions/icons to work/trophies/cache/
$env:RADICAL_ROOT = "<path to radical>"
python -I tools/rubinite_trophies.py build          # writes work/trophies/TROPHY.TRP + trophies.tsv (--offline supported)
python -I tools/rubinite_trophies.py verify         # structural checks + psp2pubcmd if installed
python -I tools/rubinite_trophies.py dump work/trophies/TROPHY.TRP [--extract <dir>]
```

- **Icons & blank descriptions:** `ICON0.PNG` (320×176) uses pinned Steam store art (`recovered/livearea.json`, crimson fallback offline); `TROP000.PNG` (240×240) is a deterministic Pillow ruby emblem; `TROP001..038.PNG` resize cached Steam icons (grade-framed placeholders offline). Blank Steam descriptions fall back to the trophy's punctuated title (required by `psp2pubcmd`).
- **CLI VPK (`recovered/build.py`):** Automatically builds and forwards `--vita-trophy RUBI00001_00=<trp>` on `--arch armv7` `vpk` builds (`--no-trophies` skips; `--export-trophies` builds standalone).
- **Browser builder (`web/`):** `scripts/vita/stage_web.py` stages `trophies.json` + same-origin `trophy_icons.zip` into `web/base/` (`--offline-trophies` / `--trophies-cache` supported); `web/builder.py` packs `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` locally in Pyodide without contacting Steam.

## Runtime Wiring & Testing

- **`recovered/compat/RubTrophies.cs`:** Maps all 38 Steam IDs 1:1 with `trophies.lock` (`-1` for unknown/`Achievement_30`), wraps `Radical.Trophy.Unlock(int)` / `Available()`, and implements `SyncAchievement(AchievementData)` (respecting `ChallengeSave.IsActive && !data.canUnlockInChallengeSave`).
- **`recovered/passes/Platform.cs`:** Patches `AchievementManager.UnlockAchievement` (`SteamManager.get_Initialized` -> `RubTrophies.Available()`, `SetAchievement` -> `RubTrophies.Unlock`), `AchievementManager.RegisterAllAchievements` (save-load catch-up via `SyncAchievement`), and `TitleMenu.ReissueSteamAchievementsAcrossAllSaves` (`Available()`). Radical's Vita worker seeds its bitmask from `sceNpTrophyGetTrophyUnlockState`, preventing duplicate toasts.
- **Verification:** `python -I -m unittest discover -s recovered/tests -p test_trophies.py -v`, `tools/rubinite_trophies.py verify`, and PC smoke test with `RADICAL_TROPHIES_TEST=1` (logs `trophy: unlock id=... (pc stub)`).
