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
| `DarkRubyLevel` (44) | `DarkRubyCore` (1 HP: a one-hit duel) | second run, after `MasterLevel` is won and before `QueenLevel` → `MasterSceneCamp` | bench walk-in | `dark-ruby-win` (5160) |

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
