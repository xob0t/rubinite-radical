# Rubinite's Fights & Phase-Complete Bench

All 14 boss fights in Steam build `27284952` (51 scenes), their story progression, boss phases, `RubFightBench` entry, and `RADICAL_FIXED_DT=50` win routes (`tools/reference-capture/routes/`, included in Radical's gate full tier).

## The 14 Fights

| Scene (build index) | Boss core(s) | Story | Bench entry | Win route (death frame) |
|---|---|---|---|---|
| `BeastLevel` (9) | `BeastCore` | Map / `ChallengeSetupBeast` -> `NamelessChurch` | auto | `beast-win` (2766) |
| `GuardianLevel` (10) | `GuardianCore` (+ `ShieldCore`, `GuardianWeaponCore`) | Map | auto | `guardian-win` (7569) |
| `PlagueLevel` (18) | `PlagueBirdCore` (+ 3 shadows) | Map -> `KingdomDoor` | auto | `plague-win` (5061) |
| `GhostLevel` (19) | `GhostCore`, `GhostPuppetCore` | Map -> `BedRoom` / `NamelessChurch` | `bench/GhostLevel.txt` | `ghost-win` (7527) |
| `EyesTreeLevel` (20) | `EyesTreeCore`, `EyesTreeKernalCore` | Map / `WitchRoom` -> `NamelessChurch` / `WitchRoom` | auto | `eyes-tree-win` (3207) |
| `MasterLevel` (21) | `MasterCore` | Map -> `MasterMemoryAndExecution` / `DarkRubyLevel` | `bench/MasterLevel.txt` | `master-win` (6513) |
| `NestlingLevel` (22) | `NestlingCore` (+ 12 `ShellCore`) | Map -> `KingdomDoor` | auto | `nestling-win` (6540) |
| `PlagueRootLevel` (23) | `PlagueRootCore` (5 worms) | Map -> `KingdomDoor` | `bench/PlagueRootLevel.txt` | `plague-root-win` (5610) |
| `CultLevel` (24) | `PriestCore` (`ApostleCore` mirrors HP) | Map -> `KingdomDoor` | bench walk-in | `cult-win` (6204) |
| `GuardianLevel2` (25) | `GuardianCore` (+ `ShieldCore`, `GuardianWeaponCore`) | Map -> `NamelessChurch` | auto | `guardian2-win` (6573) |
| `QueenLevel` (26) | `QueenCore`, `KingCore` (+ 2 `KingArmCore`) | Map -> `BloodSea` | `bench/QueenLevel.txt` | `queen-win` (6192) |
| `WitchLevel` (27) | `WitchCore` | 2nd run finale, `QueenSceneCamp` -> `EndingSea` | auto | `witch-win` (6507) |
| `Witch_FirstRunLevel` (29) | `WitchCore` | 1st run finale (Map) -> `FirstRunEnding` | auto | `witch-first-run-win` (6819) |
| `DarkRubyLevel` (44) | `DarkRubyCore` (1 HP duel; bench gives 300 HP once) | 2nd run, after `MasterLevel` -> `MasterSceneCamp` | bench walk-in | `dark-ruby-win` (5253) |

- **Trigger arenas:** `GhostLevel`, `MasterLevel`, `PlagueRootLevel`, and `QueenLevel` use walk-in pad scripts (`tools/reference-capture/routes/bench/`, passed via `--input` on console; prepend `frame -1 connect joystick1 "PS Vita"` on PC). `CultLevel` and `DarkRubyLevel` use `RubFightBench.WalkIns` (game-time left-stick path until the boss activates).
- **Non-fight scenes:** `Witch2Level` (28) is unreferenced/unused (Challenge Area "Witch2" loads `WitchLevel`). `ChallengeArea` (45) / `ChallengeSetupBeast` (12) / `ChallengeSetupGuardian` (11) replay the boss scenes above with challenge stats. `WitchRoom` (39) has passive `MonsterDelessiaCore`; `PrisonCell` (6) and the tutorials have training dummy `DimonCore`; `DemoEnd` is out of scope.
- **Second run:** After `GameSetting.isFirstRunFinished`, bosses use `enemyAttr.secondRunHurtScale`, puppets hide weapon icons, and cutscenes switch to `_SecondRun`, with no new boss behaviour trees.

## Boss Phases (`RADICAL_GAME_BENCH_PHASES`)

`RubFightPhases` (`recovered/compat/RubFightPhases.cs`) inspects the live boss's behaviour tree conditions (`CompareHp`, `CompareHpAndRandom`, `PhaseCondition`, `SummonApostleCondition`, `LevelCompare`, `StageTwoCondition`), code constants (`AngryCondition`, `IsFinalCondition`, `IntoPuppetCondition`, `ToFinalCondition`, `MaskOutCondition`), and `EnemyAttr.hpBarMaxValue` at fight start, driving the boss through every phase (holding HP inside each band; splitting worms via `Hurt` in `PlagueRootLevel`; running single-phase fights for 2× duration). `*` marks a boss state transition waited on before the phase window begins:

| Fight | Phases (HP cuts) | Boss state per phase |
|---|---|---|
| `BeastLevel` | 200 > 100\* > 0 | `StageOne`, `StageTwo` |
| `GuardianLevel` | 200 > 120\* > 0 | `StageOne`, `StageTwo` |
| `PlagueLevel` | 300 > 0 (1 phase, 2× time) | - |
| `GhostLevel` | 360 > 180\* > 0 | `First`, `Final` |
| `EyesTreeLevel` | 400 > 180\* > 90\* > 0 | `First`, `LazerTime`, `Final` |
| `MasterLevel` | 500 > 250\* > 0 | `First`, `Final` (mask out) |
| `NestlingLevel` | 400 > 200\* > 0 | `First`, `Final` |
| `PlagueRootLevel` | worm stages 3 > 2 > 1 | s3 (×1), s2+s1 (×2), s1 (×3) |
| `CultLevel` | 300 > 270\* > 0 | Priest alone, with Apostle |
| `GuardianLevel2` | 460 > 230\* > 150 > 0 | `StageOne`, `StageTwo`, `StageTwo` (<150) |
| `QueenLevel` | 420 > 210 > 0 (King HP bar) | - |
| `WitchLevel` | 660 > 490\* > 250\* > 200 > 0 | `First`, `Second` (fire), `Final`, `Final` (<200) |
| `Witch_FirstRunLevel` | 520 > 270\* > 0 | `First`, `Second` |
| `DarkRubyLevel` | 300 > 0 (1 phase, 2× time) | - |

## Full-Kit Bot, Attack Cover & Death Segment (`RubFightKit.cs`)

Enabled by default in phase mode (`RADICAL_GAME_BENCH_KIT=full`, `RADICAL_GAME_BENCH_TALISMANS=all`, `RADICAL_GAME_BENCH_ATTACKS=cover`, `RADICAL_GAME_BENCH_DEATH=30`; pass `basic` / `none` / `natural` / `0` for plain-player loadouts):

- **Full kit (upper-bound stress):** Grants all skills, equips `AllInOneStrikeAction` (Blood Blade, Blood Needle, Detonate Blood) and all 32 talismans (including `BloodFire`), and cycles slashes, Focus aim, critical strike (L1), special attack (Square), charged shot (Circle), and ranged backoff. Forces `CriticalStrikeAction.OnDoEffect` if no strike lands within 12 s.
- **Attack cover:** In each `JudgeNode`, tries unexercised attacks in the current phase up to 6 times against their own real conditions (plus Master's 3-mark setup at 10 s in `Final`), logging `RUB_BENCH_ATTACKS phase=<p>`.
- **Death segment (`kind=death phase=d`):** Kills the boss via `Hurt`, walks to its `*Execution*` interactable, and completes execution prompts.
