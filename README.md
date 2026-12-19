# rubinite-radical

[Rubinite](https://store.steampowered.com/app/1845250/) on [Radical](https://github.com/xob0t/radical), for PC and the PS Vita.

> **Play on PS Vita — [Open the Browser VPK Builder](https://xob0t.github.io/rubinite-radical/)**
>
> Build a self-contained `Rubinite.vpk` directly in your browser from your own Steam PC copy — no compiler, no Unity editor, and no uploads.

Rubinite ships on **Unity 6000.3.23f1 (Mono, Built-in Render Pipeline)** with **FMOD Studio 2.3.8**. The earlier Unity 2018.2 downgrade port (`xob0t/rubinite-vita`, MIT) runs all boss fights on the PS Vita, but hits a hard CPU wall on Unity 2018.2's runtime (18.8–39.3 fps in fights due to 50 µs IL2CPP locks, UniTask runner overhead, `GetComponent` cost, Animator/Director, and 2018.2's render thread).

`rubinite-radical` runs Rubinite's own shipped Mono IL compiled cleanly to C++17 via Radical's clean-room zero-Unity `dn2cpp` AOT backend and open C++ engine — reusing the proven MIT FMOD Studio shim, gameplay fixes, Vita performance presets, and boss-fight autoplay harness from `rubinite-vita`, with zero Unity 2018.2 downgrade and zero Sony SDK.

## Browser VPK Builder (PS Vita)

**[https://xob0t.github.io/rubinite-radical/](https://xob0t.github.io/rubinite-radical/)**

Build a self-contained `Rubinite.vpk` directly in desktop Chrome, Edge, or another Chromium browser from your own Steam PC copy — no compiler, no Unity editor, and no uploads:

- Everything runs locally in your browser via Pyodide Web Workers, `WORKERFS`, and the File System Access API. **Nothing leaves your computer.**
- Game-derived base files (`eboot.bin`, `cg-jobs.bin` or a legacy shader cache, `plan.json`, and `first-use.txt`) are served encrypted and decrypted locally with a key derived from your shipped Steam `Managed/*.dll` files (`recovered/game-pack.json`).
- Rebuilds the texture substitution pack, cuts inline texels, generates FMOD/SpriteSkin/video tables, composes LiveArea art and `TROPHY.TRP`, and writes `Rubinite.vpk`.
- Copy `Rubinite.vpk` to `ux0:VPK/` over USB or FTP and install it in VitaShell (~1.2 GB free while installing, ~600 MB installed). Check the builder message after saving. For first-launch compilation install `libshacccg.suprx` in `ur0:data/` or `ur0:data/external/`. Earlier builds with precompiled shaders skip that step. No `kubridge` or `FdFix` is required.

GitHub Pages fetches and SHA-256/manifest-verifies `rubinite-web-base.tar.gz` from [GitHub Releases](https://github.com/xob0t/rubinite-radical/releases) at deploy time (pinned by `web/base-release.txt`). See [docs/web-builder.md](docs/web-builder.md) to stage a local site (`python -I scripts/vita/stage_web.py --serve`) or produce a release base bundle (`--bundle`).

**Status:** Fully playable on PS Vita and PC — title menu, story/tutorial, church hub, memory sequences, and all fourteen boss fights ([docs/fights.md](docs/fights.md)), with Cg shaders, whole-texture substitution, native Vita pad input, LiveArea, and 39 native PS Vita trophies (1 Platinum + 38 Steam achievements; [docs/trophies.md](docs/trophies.md)).

## PS Vita performance

On real PS Vita hardware, Rubinite is fully playable at or near **60 fps** through menus, the church hub, exploration, and most boss fights, with a few fights dipping fps briefly in certain heavy moments.

In head-to-head testing on the same PS Vita against the earlier Unity 2018.2 downgrade port ([docs/vs-unity.md](docs/vs-unity.md)):

- **Boss fights (9 arenas):** **52.6–59.9 fps** (median **59.8 fps**) vs **15.9–37.9 fps** on Unity 2018.2 (**~2.2× faster**, with `p99` frame times of 17–35 ms vs 53–160 ms)
- **Church hub (`NamelessChurch`):** **59.9 fps** vs **33.7 fps**
- **Boot & loads:** **44.5 s** to title vs **77.4 s** (58% of the time), faster loads in 8 of 10 arenas, and more free memory (94–125 MiB free kernel user memory vs 46–99 MiB)

Full per-phase console telemetry is tracked in [docs/vita.md](docs/vita.md#vita-60-fps-scoreboard). See [docs/plan.md](docs/plan.md) for the technical audit and roadmap.

There are no game files in this repository. You bring your own copy of Rubinite, and the pipeline only reads it.

## Licence

MIT ([LICENSE](LICENSE)). See [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES) for MIT attributions to [rubinite-vita](https://github.com/xob0t/rubinite-vita).
