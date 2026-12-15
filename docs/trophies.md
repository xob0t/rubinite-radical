# PS Vita Native Trophies (`RUBI00001_00`)

Rubinite ships 38 achievements on Steam (app `1845250`). On the PS Vita, `rubinite-radical` builds a complete native `SceNpTrophy` pack (`RUBI00001_00`: 39 trophies = 1 Platinum + 4 Gold + 11 Silver + 23 Bronze = 1,035 points, Sony `"large"` policy) and routes Rubinite's `AchievementManager` directly to Radical's native trophy runtime (`Radical.Trophy`).

> **WARNING — Local-only homebrew trophies (PSN caution):**
> Homebrew trophy sets (`RUBI00001_00`, unsigned) are **strictly for local offline use**. Never sync homebrew trophies to a PlayStation Network account (do not open the PlayStation Network sync / online trophy sync with `RUBI00001_00` installed on a PSN-linked console).

## Console Prerequisite (`NoTrpDrm`)

Because Sony signs retail `TROPCONF.SFM` files with a private key, homebrew `TROPHY.TRP` archives carry a placeholder signature comment. On a real PS Vita, the firmware verifies that signature unless the **NoTrpDrm** taiHEN plugin is installed under `*main` in `ur0:tai/config.txt`.

- Without `NoTrpDrm`, Radical's trophy runtime logs the verification failure (or aborts the setup dialog cleanly after its watchdog timeout) and disables trophies for that session — the game itself continues running normally with zero gameplay impact.
- On Vita3K, unsigned `TROPHY.TRP` packs work without `NoTrpDrm`.
- Set `RADICAL_TROPHIES=0` to disable native trophies explicitly on a console.

## Trophy ID Lock (`trophies.lock`)

`trophies.lock` at the repository root pins the permanent mapping from Vita numeric trophy ID (`1..38`) to Rubinite's Steam API name (`Achievement_01`..`Achievement_29`, `Achievement_31`..`Achievement_39`).

- **ID `0`** is reserved for Platinum (`Rubinite Platinum` — `"Unlock every trophy in Rubinite."`), awarded automatically by `SceNpTrophy` once IDs `1..38` are unlocked.
- **Never renumber** existing IDs in `trophies.lock`: the Vita system trophy database keys progress by numeric trophy ID.
- **`Achievement_30` note:** Rubinite's `resources.assets` contains 40 `AchievementData` ScriptableObjects: 38 active Steam IDs (with `Achievement_16` shared by two chest-completion assets, `AchievementData_16_FoundAllTreasureChests` and `AchievementData_16_FoundAllTreasureChests2`) plus one unshipped empty placeholder `AchievementData_30` (zero conditions, zero scene references, absent on Steam). `trophies.lock` maps the 38 real Steam achievements 1:1 to IDs `1..38`.

## Building & Verifying `TROPHY.TRP`

`tools/rubinite_trophies.py` is a clean-room MIT generator built on Radical's `tools/web-builder/trp.py` and Pillow. No Steam achievement text, icons, or `TROPHY.TRP` blobs are committed to git; all fetched/generated files stay under gitignored `work/trophies/`.

```powershell
# 1. Fetch Steam achievement names, descriptions, hidden flags, global unlock %, and icons
python -I tools/rubinite_trophies.py fetch

# 2. Build work/trophies/TROPHY.TRP and work/trophies/trophies.tsv
$env:RADICAL_ROOT = "<path to radical>"
python -I tools/rubinite_trophies.py build

# 3. Verify TRP container, SFM XML, PNG dimensions, point budget, and psp2pubcmd (if installed)
python -I tools/rubinite_trophies.py verify

# Inspect or extract an existing TROPHY.TRP
python -I tools/rubinite_trophies.py dump work/trophies/TROPHY.TRP [--extract work/trophies/dump]
```

### Offline Mode & Icons

- **Pinned grades & hidden flags (`trophies.lock`):** Grades (`4G + 11S + 23B = 1,035` pts within Sony's `"large"` budget `950–1,050`) and hidden flags are pinned alongside permanent IDs in `trophies.lock` so cached online builds and offline fallback builds produce byte-identical `TROPCONF.SFM`. `fit_grades()` is retained as a deterministic maintainer tool for fitting grades from Steam global unlock percentages.
- **`ICON0.PNG` (320×176 RGBA):** Composed from Rubinite's SHA-256-pinned Steam store art (`recovered/livearea.json`, reusing `work/livearea-store/capsule.jpg` or `hero.jpg` + `logo_2x.png` when present), with a deterministic Pillow crimson/ruby fallback banner offline.
- **`TROP000.PNG` (240×240 RGBA):** Deterministically drawn Platinum ruby emblem with Pillow.
- **`TROP001.PNG`..`TROP038.PNG` (240×240 RGBA):** Resized with Lanczos resampling from cached Steam icons (`work/trophies/cache/icons/`), falling back cleanly to deterministic grade-framed Pillow placeholders when running `--offline` with no cache.
- **Blank Steam descriptions:** Rubinite leaves Steam's description field blank (`" "`) on 24 boss/story achievements whose title states the condition. Because Sony's `psp2pubcmd` rejects blank `<detail>` strings, `rubinite_trophies.py` falls back to the trophy's title (punctuated) when Steam's description is empty.

## CLI VPK Build Integration (`recovered/build.py`)

For `--arch armv7` builds running the `vpk` stage, `recovered/build.py` automatically builds `work/trophies/TROPHY.TRP` and forwards `--vita-trophy RUBI00001_00=<path>` to Radical's `tools/recovered/build.py` (which injects `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` into the VPK stored uncompressed).

- Pass `--no-trophies` to omit trophies from a Vita VPK build.
- Pass `--vita-trophy RUBI00001_00=<custom.trp>` to supply a custom TRP file.
- Run `python -I recovered/build.py --export-trophies` to generate `work/trophies/TROPHY.TRP` standalone.

## Browser VPK Builder Integration (`web/`)

The browser never contacts Steam:
- At staging time, `scripts/vita/stage_web.py` runs `rubinite_trophies.export_meta(...)` to stage `trophies.json` and same-origin `trophy_icons.zip` into `web/base/` (pinned by SHA-256 in `base-manifest.json`; pass `--offline-trophies` or `--trophies-cache <dir>` to stage offline).
- `stage_web.py` also bundles `tools/rubinite_trophies.py` and Radical's `tools/web-builder/trp.py` into `web/py/`.
- In Pyodide, `web/builder.py`'s `make_trophies()` calls `rubinite_trophies.build_trp_from_web_base()` using `/base/trophies.json`, `/base/trophy_icons.zip`, and `/base/store/` (for `ICON0.PNG`), emitting `sce_sys/trophy/RUBI00001_00/TROPHY.TRP` directly into the streamed VPK.

## Runtime Wiring (`Platform.cs` & `RubTrophies.cs`)

- **`recovered/compat/RubTrophies.cs`** declares the `Radical.Trophy` internal calls (`Unlock(int)` and `Available()`) and `RubCompat.RubTrophies`:
  - `MapSteamId(string)` maps all 38 Steam achievement keys 1:1 with `trophies.lock` (`1..38`, returning `-1` for null/unknown/unshipped keys such as `Achievement_30`).
  - `Unlock(string)` calls `Radical.Trophy.Unlock(id)` inside a guarded `try/catch`.
  - `Available()` calls `Radical.Trophy.Available()` inside a guarded `try/catch` (`true` on Vita when trophies are active, or on PC with `RADICAL_TROPHIES_TEST=1`; `false` on normal PC runs).
  - `SyncAchievement(AchievementData)` enforces `ChallengeSave.IsActive && !data.canUnlockInChallengeSave` (matching `AchievementManager.UnlockAchievement`) and unlocks any trophy whose `isUnlockedFlag` is already set or whose `AllConditionsMet()` is true when `Available()` is true (without mutating save flags).
- **`recovered/passes/Platform.cs`** patches three sites in `Assembly-CSharp.dll`:
  1. `AchievementManager.UnlockAchievement(AchievementData)`: replaces the stubbed `SteamManager.get_Initialized()` guard with `RubCompat.RubTrophies.Available()` (so normal PC runs stay untouched while Vita and `RADICAL_TROPHIES_TEST=1` fire) and rewires `SteamUserStats.SetAchievement(string)` to `RubCompat.RubTrophies.Unlock(string)`.
  2. `AchievementManager.RegisterAllAchievements()`: calls `RubCompat.RubTrophies.SyncAchievement(data)` before registering each achievement so loaded saves catch up missed Vita trophies.
  3. `TitleMenu.ReissueSteamAchievementsAcrossAllSaves()`: replaces `SteamManager.get_Initialized()` with `RubCompat.RubTrophies.Available()`, so existing multi-slot saves catch up missed trophies on TitleMenu on Vita (and `RADICAL_TROPHIES_TEST=1` PC runs) while staying zero-overhead on normal PC runs.
- Radical's native Vita worker seeds its unlock bitmask from `sceNpTrophyGetTrophyUnlockState` before draining unlock requests, so catch-up sync never re-toasts already-earned trophies.

## Testing Checklist

1. **Unit & parity tests:** `python -I -m unittest discover -s recovered/tests -v` (checks `trophies.lock` <-> `RubTrophies.cs` 1:1 parity, `fit_grades` budget/determinism, TRP pack/unpack/verify, `Platform.cs` IL rewrites, `recovered/build.py` wrapper flags, and web builder staging/packing).
2. **TRP validation:** `RADICAL_ROOT=<radical> python -I tools/rubinite_trophies.py verify` (passes structural checks + `psp2pubcmd.exe file_verify --iformat psp2_trp` with only the expected `TROPCONF.SFM: Not signed.` diagnostic).
3. **PC smoke test:** Run `RADICAL_TROPHIES_TEST=1 RADICAL_WINDOW=hidden RADICAL_AUDIO=null <radical>/build/radical.exe --game "<Rubinite>" --game-assembly work/recovered-build/x64-dn2cpp/GameAssembly.dll --schemas <radical>/work/typetrees --frames 120` and confirm clean boot with zero missing icalls and `trophy: unlock id=... (pc stub)` when an achievement fires.
4. **Console/Vita3K manual check (user):** Install VPK on a Vita with `NoTrpDrm` enabled (keep PSN offline / never sync!), confirm the trophy setup dialog completes on first launch, confirm `Rubinite` appears in the Vita Trophies app with `ICON0.PNG` and all 39 trophies, trigger an early story trophy (`Achievement_19` -> ID `19`), and verify save-load catch-up on an existing save.
