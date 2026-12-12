# Rubinite's fights: what the bench, the scoreboard and the gate cover

Every scene of the game (Steam build `27284952`, 51 scenes) that has a fight, how the story reaches it, and how
the tests reach it. Read from the scenes' `MonoBehaviour`s (boss cores, `LevelManager`, `MapPoint`,
`OnEnableLoadLevel`, `ChallengeLevelPoint`), the `LevelData` assets and the game's code (`TitleMenu`'s progression
states, `BasicEnemyCore`).

## The fights

The **story** column follows the scenes' level references: a `Map` point, or the `OnEnableLoadLevel` that loads
the scene, and where the scene goes after the win. **Bench** is how `RubFightBench`
(`RADICAL_GAME_BENCH_SCENE=<scene>`, `recovered/compat/RubFightBench.cs`) starts the fight: on its own (a cutscene the
bench pages with Start and Cross, then the fight), a pad script in `tools/reference-capture/routes/bench/` for the
benches' walk into the arena's trigger, or the bench's own walk-in. **Win route** is the `RADICAL_FIXED_DT=50` route
in `tools/reference-capture/routes/` that ends the fight; its boss death frame is the baseline in
[reference-capture.md](reference-capture.md) and in Radical's `tools/gate/games.json` (full tier).

| Scene (build index) | Boss core(s) | Story | Bench | Win route (death frame) |
|---|---|---|---|---|
| `BeastLevel` (9) | `BeastCore` | Map point (and challenge mode's `ChallengeSetupBeast`) → `NamelessChurch` | on its own | `beast-win` (2766) |
| `GuardianLevel` (10) | `GuardianCore` (+ `ShieldCore`, `GuardianWeaponCore`) | Map point | on its own | `guardian-win` (7643) |
| `PlagueLevel` (18) | `PlagueBirdCore` (the Gravekeeper; 3 more are its spawned shadows) | Map point → `KingdomDoor` | on its own | `plague-win` (5277) |
| `GhostLevel` (19) | `GhostCore`, `GhostPuppetCore` | Map point → `BedRoom` / `NamelessChurch` | pad: `bench/GhostLevel.txt` | `ghost-win` (9339) |
| `EyesTreeLevel` (20) | `EyesTreeCore`, `EyesTreeKernalCore` | Map point, or from `WitchRoom` → `NamelessChurch` or `WitchRoom` | on its own | `eyes-tree-win` (2970) |
| `MasterLevel` (21) | `MasterCore` | Map point → `MasterMemoryAndExecution` or `DarkRubyLevel` | pad: `bench/MasterLevel.txt` | `master-win` (6513) |
| `NestlingLevel` (22) | `NestlingCore` (+ 12 `ShellCore`) | Map point → `KingdomDoor` | on its own | `nestling-win` (6540) |
| `PlagueRootLevel` (23) | `PlagueRootCore` (5 worms) | Map point → `KingdomDoor` | pad: `bench/PlagueRootLevel.txt` | `plague-root-win` (6375) |
| `CultLevel` (24) | `PriestCore` (the level boss; `ApostleCore` mirrors its HP) | Map point → `KingdomDoor` | bench walk-in | `cult-win` (5955) |
| `GuardianLevel2` (25) | `GuardianCore` (+ `ShieldCore`, `GuardianWeaponCore`) | Map point → `NamelessChurch` | on its own | `guardian2-win` (7146) |
| `QueenLevel` (26) | `QueenCore`, `KingCore` (+ 2 `KingArmCore`) | Map point → `BloodSea` | pad: `bench/QueenLevel.txt` | `queen-win` (6192) |
| `WitchLevel` (27) | `WitchCore` | second run's last fight, from `QueenSceneCamp` → `EndingSea` | on its own | `witch-win` (6249) |
| `Witch_FirstRunLevel` (29) | `WitchCore` | first run's last fight (Map point) → `FirstRunEnding` | on its own | `witch-first-run-win` (6816) |
| `DarkRubyLevel` (44) | `DarkRubyCore` (1 HP: a one-hit duel) | second run, after `MasterLevel` is won and before `QueenLevel` → `MasterSceneCamp` | bench walk-in | `dark-ruby-win` (5253) |

The scoreboard's other scenes (`NamelessChurch`, `TutorialLevel`, `Map`, `TitleMenu`) aren't fights; `docs/vita.md`
gives their protocol.

### The bench in the five new arenas

- `PlagueLevel`, `GuardianLevel2` and `Witch_FirstRunLevel` need no input: the bench pages the opening cutscene and
  fights.
- `CultLevel` and `DarkRubyLevel` start at a trigger. The bench walks there itself (`RubFightBench.WalkIns`): a
  left-stick path counted in game seconds from the first frame the player can move, paused while a cutscene plays, until
  the level boss is active. A pad script can't do it reliably in `DarkRubyLevel`: the bench pages the opening
  dialogue with a Cross press every 0.5 s of wall clock, so the walk would start at a different frame on PC (frame
  ~1,770) than on the Vita. The bench's sensor warp doesn't help either: `PickTarget` returns the inactive level boss,
  so the warp never runs in a boss level (that's why the four older trigger arenas have pad scripts).
- Dark Ruby has 1 HP, so the bench's first hit would end the duel before a segment is measured. The bench gives a
  1-HP boss 300 HP once (`RUB_BENCH_FIGHT one-hit boss`), and its usual floor (back to 55% under 25%) keeps the fight
  going.

### The pad scripts

`bench/PlagueRootLevel.txt`, `MasterLevel.txt`, `QueenLevel.txt` and `GhostLevel.txt` are the walk-ins benches #1–#4
used, rebuilt from their description in `docs/vita.md` (the scripts themselves weren't kept). The console takes them
as `--input`. On PC, add `frame -1 connect joystick1 "PS Vita"` first.

## The bosses' phases

Benches #1–#6 measured a window from the start of each fight, so a phase later in a fight was never measured:
`WitchLevel`'s fire phase (under 490 of 660 HP) runs at 8–12 fps on the console for long stretches and the
scoreboard said 59.7 fps. The phase-complete bench (`RADICAL_GAME_BENCH_PHASES`, `recovered/compat/RubFightPhases.cs`;
[vita.md](vita.md), "Phase-complete fight bench") drives every fight through all of its phases.

A boss's phases are what its own code switches on, read from the running boss when its fight starts, so a game update
that moves a threshold moves the bench with it:
- The HP thresholds its behaviour tree's conditions compare against: `CompareHp`, `CompareHpAndRandom`, the Witch's
  `PhaseCondition`, the Priest's `SummonApostleCondition`, EyesTree's `LevelCompare` (its `LevelType` values are HP),
  Guardian's `StageTwoCondition` (60% of its HP in the first battle, 50% in the second). Sub-trees are followed.
- The constants condition classes hold in code: Beast's `AngryCondition` (half its HP), Ghost's `IsFinalCondition`
  (180) and `IntoPuppetCondition` (190), Nestling's `ToFinalCondition` (200), Master's `MaskOutCondition` (its second HP
  bar; `MasterCore.Hurt` holds the HP there until the mask is out), EyesTree's kernel (180).
- The HP bar's segments (`EnemyAttr.hpBarMaxValue`).

The HP between two thresholds is one phase (thresholds closer than 3% of the HP are one). For each phase in turn the
bench sets the boss's HP just under its upper threshold (the game's conditions poll HP, as they do after a hit) and
holds it inside the phase with a floor while its bot fights. A threshold from a condition that switches the boss's own
state (`*` below) ends its transition only when the state has switched: Ghost polls `IsFinalCondition` only between
attacks, about 30 s after its HP is under 180 in the PC runs. Queen and King share their HP (`KingCore.Update` takes
the King's loss off the Queen), so both are set.

`PlagueRootLevel` has no HP phases: its phases are the worms. The big worm (stage 3) splits into a stage-2 worm and a
stage-1 one when it dies (`SpawnChildren_3`), the stage-2 worm into two more stage-1 ones (`SpawnChildren_2`). The bench
kills the worms of the stage it leaves (their own `Hurt`, so the game's death and split run) and holds the rest above
30% of their HP.

A fight with one phase runs it for twice the phase time, so its attacks on timers and dice come round
(`PlagueBirdCore`'s shadows, lunges and third attack each wait 5 s and then a 30% roll).

| Fight | Phases (HP cuts; `*`: the boss's state switches) | The boss's state in each phase |
|---|---|---|
| `BeastLevel` | 200 > 100\* > 0 | `StageOne`, `StageTwo` (angry) |
| `GuardianLevel` | 200 > 120\* > 0 | `StageOne`, `StageTwo` |
| `PlagueLevel` | 300 > 0 (one phase, 60 s) | - |
| `GhostLevel` | 360 > 180\* > 0 | `First`, `Final` |
| `EyesTreeLevel` | 400 > 180\* > 90\* > 0 | `First`, `LazerTime`, `Final` |
| `MasterLevel` | 500 > 250\* > 0 | `First`, `Final` (mask out) |
| `NestlingLevel` | 400 > 200\* > 0 | `First`, `Final` |
| `PlagueRootLevel` | worm stages 3 > 2 > 1 | one worm (s3), two (s2 + s1), three (s1 ×3) |
| `CultLevel` | 300 > 270\* > 0 | the Priest alone, with the Apostle |
| `GuardianLevel2` | 460 > 230\* > 150 > 0 | `StageOne`, `StageTwo`, `StageTwo` under 150 (`CompareHpAndRandom`) |
| `QueenLevel` | 420 > 210 > 0 (the King's HP bar) | - (`QueenCore.phase` is never set) |
| `WitchLevel` | 660 > 490\* > 250\* > 200 > 0 | `First`, `Second` (the fire), `Final`, `Final` under 200 (`CompareHp`) |
| `Witch_FirstRunLevel` | 520 > 270\* > 0 | `First`, `Second` |
| `DarkRubyLevel` | 300 > 0 (the bench's duel HP; one phase, 60 s) | - |

## Scenes that aren't fights

- **`Witch2Level` (28)** has `WitchCore` and a `BeastCore`, but the game never loads it: no `LevelData` names it, and no
  scene or script loads it. Its art is in `WitchLevel` and `EndingSea` (`Witch2Level_Art`), and the Challenge Area's
  "Witch2" point is `WitchLevel`. A warp straight in throws `NullReferenceException`s from `LevelManager.Awake`
  (survey-2026-12.md). Not covered.
- **`ChallengeArea` (45)** is the challenge-mode hub: 13 `ChallengeLevelPoint`s that load the boss levels above
  (`OnEnableSetChallengeType` sets `GamePlayCore.challengeMode`). **`ChallengeSetupBeast` (12)** and
  **`ChallengeSetupGuardian` (11)**, from the title menu, load `BeastLevel` and `GuardianLevel`. Challenge mode
  replays the same scenes with other player stats (`RealityPlayerAttrChange`, `StoryModePlayerAttrChange`), so the
  rows above cover their rendering and physics.
- **`WitchRoom` (39)** has `MonsterDelessiaCore`, a creature that doesn't attack (`Process` is empty) and dies to
  hits; it leads to `EyesTreeLevel`.
- **`PrisonCell` (6), `TutorialLevel` (8), `TutorialSpecialAttackLevel` (16), `TutorialShootLevel` (17)** have
  `DimonCore`, the training dummy.
- **`KingdomDoor`, `MasterSceneCamp`, `QueenSceneCamp`, `BloodSea`** are story and hub scenes with no enemy.
- `DemoEnd` is demo-only and left out.

## The second run

Every warp above starts from a fresh save, the first run. After the first ending (`GameSetting.isFirstRunFinished`)
the same scenes play with small changes: `BasicEnemyCore.Hurt` scales the damage a boss takes
(`enemyAttr.secondRunHurtScale`), `GhostPuppetCore` hides the puppets' weapon icons, and the story cutscenes
switch to their `_SecondRun` variants (`DaySet`). No boss gets another behaviour tree, so the fights themselves are
covered. A route that needs the second run (`DarkRubyLevel`'s real entry, `WitchLevel`'s ending) is warped to directly.
