# rubinite-radical

[Rubinite](https://store.steampowered.com/app/1845250/) on [Radical](https://github.com/xob0t/radical), for PC and the PS Vita.

Rubinite ships on **Unity 6000.3.23f1 (Mono, Built-in Render Pipeline)** with **FMOD Studio 2.3.8**. The earlier Unity 2018.2 downgrade port (`xob0t/rubinite-vita`, MIT) runs all boss fights on the PS Vita, but hits a hard CPU wall on Unity 2018.2's runtime (18.8–39.3 fps in fights due to 50 µs IL2CPP locks, UniTask runner overhead, `GetComponent` cost, Animator/Director, and 2018.2's render thread).

`rubinite-radical` runs Rubinite's own shipped Mono IL compiled cleanly to C++17 via Radical's clean-room zero-Unity `dn2cpp` AOT backend and open C++ engine — reusing the proven MIT FMOD Studio shim, gameplay fixes, Vita performance presets, and boss-fight autoplay harness from `rubinite-vita`, with zero Unity 2018.2 downgrade and zero Sony SDK.

**Status:** Planning & M0 bootstrap. See [docs/plan.md](docs/plan.md) for the full technical audit, engine delta, and milestone roadmap (M0–M4).

There are no game files in this repository. You bring your own copy of Rubinite, and the pipeline only reads it.

## Licence

MIT ([LICENSE](LICENSE)). See [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES) for MIT attributions to [rubinite-vita](https://github.com/xob0t/rubinite-vita).
