# Radical vs. Unity 2018.2 on PS Vita (2026-12-12)

Head-to-head real PS Vita comparison (`444/222 MHz`, same console, extended memory `ATTRIBUTE2=12`, sound enabled, real time) between **Radical** (`radical` `905b26b` + `rubinite-radical` `22af3c9`, ARMv7 `dn2cpp`, Steam build `27284952`, 2 runs/scene) and the earlier **Unity 2018.2.19f1** downgrade port (`rubinite-vita` `09874cf`, Steam build `26734516`, 1 run/scene).

## Summary

| Metric | Unity 2018.2 port | Radical |
|---|---:|---:|
| Boss fights (9 arenas), fps | **15.9–37.9** (median 26.8) | **52.6–59.9** (median 59.8) |
| Boss fights, dropped frames / min | 1,326–2,646 | 1–440 (7 of 9 under 100) |
| Boss fights, p99 frame time | 53–160 ms | 17–35 ms (60 ms Nestling, 100 ms Witch fire) |
| Hub (`NamelessChurch`, walking) | 33.7 fps | 59.9 fps |
| Title screen | 59.7 fps (max 118 ms) | 59.8 fps (max 18 ms) |
| Boot to title loaded | 77.4 s | 44.5 s (58%) |
| Scene load into fight | 16.8–29.6 s | 11.1–31.0 s (faster in 8 of 10; `PlagueRootLevel` dropped from 43.9 s -> 13.8 s after scene cuts landed) |
| Free user memory (engine report) | 46–99 MiB LPDDR | 94–125 MiB kernel user |
| Installed size | 1,075 MiB app (511 MB VPK) | ~570 MiB self-contained VPK (~600 MiB installed) |

## Per-Scene Results (120 s Real-Time Fights, 60 s Title)

| Scene | Unity fps | Radical fps (r1 / r2) | Unity / Radical dropped/min | Unity p50 / p95 / p99 ms | Radical p50 / p95 / p99 ms | Unity / Radical load (s) | Unity free LPDDR / CDRAM (MiB) | Radical free user / CDRAM (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `BeastLevel` | **26.8** | **59.8** (59.8 / 59.8) | 1,992 / 6 | 34.9 / 48.6 / 84.4 | 16.7 / 17.1 / 20.4 | 19.6 / 11.2 | 76 / 26.1 | 110 / 26 |
| `GuardianLevel` | **29.1** | **59.8** (59.8 / 59.8) | 1,854 / 7 | 31.2 / 46.4 / 110 | 16.7 / 19.5 / 21.9 | 19.3 / 12.4 | 75 / 29.8 | 113 / 26 |
| `GhostLevel` | **27.2** | **58.5** (59.4 / 57.6) | 1,968 / 84 | 33.5 / 46.6 / 160 | 16.7 / 20.8 / 25.6 | 20.0 / 11.4 | 63 / 14.5 | 109 / 26 |
| `EyesTreeLevel` | **21.2** | **58.6** (58.9 / 58.2) | 2,328 / 82 | 43.8 / 58.7 / 120 | 16.7 / 20.4 / 28.5 | 19.4 / 12.8 | 79 / 34.2 | 115 / 26 |
| `MasterLevel` | **28.0** | **59.8** (59.8 / 59.8) | 1,920 / 6 | 32.6 / 50.3 / 80.8 | 16.7 / 17.0 / 19.9 | 24.5 / 16.1 | 61 / 0.4 | 112 / 10 |
| `NestlingLevel` | **24.0** | **56.9** (59.8 / 53.9) | 2,160 / 184 | 37.7 / 60.9 / 120 | 16.7 / 17.8 / 60.0 | 16.8 / 12.2 | 79 / 32.7 | 114 / 26 |
| `PlagueRootLevel` | **15.9** | **57.5** (57.1 / 58.0) | 2,646 / 142 | 58.0 / 110 / 160 | 16.7 / 20.7 / 34.6 | 28.8 / 43.9\* | 46 / 39.4 | 117 / 42 |
| `QueenLevel` | **37.9** | **59.9** (59.9 / 59.9) | 1,326 / 1 | 25.2 / 33.6 / 53.0 | 16.7 / 16.8 / 17.0 | 19.6 / 11.1 | 71 / 20.7 | 114 / 26 |
| `WitchLevel` | **20.3** | **52.6** (51.3 / 53.9) | 2,382 / 440 | 46.4 / 65.0 / 87.9 | 16.7 / 17.7 / 100 | 25.5 / 16.4 | 49 / 1.1 | 94 / 10 |
| `NamelessChurch` | **33.7** | **59.9** (59.9 / 59.9) | 1,578 / 1 | 27.9 / 33.8 / 110 | 16.7 / 16.8 / 16.9 | 29.6 / 31.0 | 75 / 19.3 | 109 / 42 |
| `TitleMenu` | **59.7** | **59.8** (59.8 / 59.8) | 19 / 7 | 16.7 / 17.8 / 21.2 | 16.7 / 17.2 / 17.4 | — | 99 / 22.0 | 125 / 42 |

\*`PlagueRootLevel` was measured before scene cuts landed; verified scene cuts subsequently cut its load time from 43.9 s to **13.8 s** (115,945 -> 42,033 objects; [vita.md](vita.md#scene-cuts)).

## Methodology & Fidelity Notes

- **Load:** Both sides ran their own god-mode fight bot with boss HP floor for 120 s in real time with sound on (`-rub-autoplay -rub-god -rub-phases` on Unity; `RubFightBench` with `RADICAL_GAME_BENCH_AB=none:120:1` on Radical). Radical's bot dealt more damage and reached `WitchLevel`'s GPU-heavy fire phase (59.7–59.8 fps before fire; 31–37 fps during fire, later improved by cropped/batched flames & shader opts), whereas Unity's 20.3 fps stayed in Phase 1.
- **Visual parity:** Unity's 2018.2 export rendered opaque black distortion rectangles in `GhostLevel` and square particles in `GuardianLevel` and disabled PPv2 completely; Radical rendered both cleanly while keeping PPv2's vignette.
- **Memory metrics differ:** Unity reports `UnityEngine.PSVita.Diagnostics` free LPDDR/CDRAM (`MasterLevel` 0.4 MiB, `WitchLevel` 1.1 MiB free CDRAM); Radical reports `sceKernelGetFreeMemorySize` free user/CDRAM (10 MiB CDRAM free in both).
