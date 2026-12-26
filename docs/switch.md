# Preparing and staging Rubinite for Switch

This experimental workflow builds a static homebrew application using your own PC install.
Keep the generated C++, NRO and staged files private. The two commands share a default output
directory of `work/switch` and both check the install against the [game pack](../recovered/game-pack.json).
You can set `RUBINITE_GAME` or pass `--game` to select the install. The Windows default is the Steam library.

## Prepare the managed code on Windows

Use a Radical checkout with the `switch-arm64` pipeline and libnx host. Put it beside this checkout
or set `RADICAL_ROOT`. Install Radical's dn2cpp build prerequisites, including the patched dn2cpp
source tree, the Windows .NET 11 SDK and .NET Framework `csc`. The Switch runtime requires
the Windows CoreLib for its native imports. From the port root, run

```powershell
python -I -m pip install -r requirements-dev.txt
python -I scripts/switch/build.py prepare --game "<folder containing Rubinite_Data>" --cecil "<path to Mono.Cecil.dll>"
```

Use Mono.Cecil 0.10.0-beta6. You can omit `--cecil` if `MONO_CECIL` points to the DLL or the
port locator can find it in a read-only `rubinite-vita` checkout. Use `--dn2cpp` and `--dotnet`
to override Radical's tool discovery. The wrapper runs the Mono repair passes and dn2cpp
transpiler through the package stage. It leaves existing PC and Vita build outputs alone.

## Cross-compile on Linux

Make the whole `work/switch/recovered-build/switch-arm64-dn2cpp` directory available as
`$PACKAGE` on the Linux build host. It contains `cpp/`. In the `devkitpro/devkita64` image
with libnx, set `RADICAL_ROOT` to the engine source directory and `DN2CPP_ROOT`
to the same patched dn2cpp sources used for preparation. Use absolute paths visible inside
the build environment. For graphics, follow Radical's `docs/switch-dxvk.md` and set
`DXVK_PREFIX` to the resulting prefix.

```sh
cmake -S "$RADICAL_ROOT" -B work/switch/native -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$DEVKITPRO/cmake/Switch.cmake" -DCMAKE_BUILD_TYPE=Release \
  -DRADICAL_SWITCH_GAME="$PACKAGE" -DRADICAL_SWITCH_ID=rubinite \
  -DDN2CPP_ROOT="$DN2CPP_ROOT" -DRADICAL_SWITCH_DXVK_DIR="$DXVK_PREFIX"
cmake --build work/switch/native --target radical_switch_nro
```

Omitting the graphics prefix selects the null device. The game ID sets the SD card directory.
Copy `work/switch/native/radical_switch.nro` back to the same relative path on the Windows host for staging.

## Stage the SD card files locally

Run on the machine with the PC install. Install ffmpeg on PATH to include tutorial video frames.
Without it the port exports clip timing only and warns during staging.

```powershell
python -I scripts/switch/build.py stage --game "<folder containing Rubinite_Data>" --nro work/switch/native/radical_switch.nro
```

The command generates the Unity schema with Radical's generator. To reuse a generated schema,
pass `--schemas /path/to/typetrees`. The finished tree is

```text
work/switch/sdmc/switch/rubinite/
  radical.nro
  schemas/6000.3.23f1.bin
  Data/
    radical-first-use.txt
    StreamingAssets/
      *.bank
      FmodData/events.json
      RubSpriteSkin/skins.tsv
      RubVideo/videos.tsv
      RubVideo/*.rvid
```

`Data/` also contains the original Unity scenes, resource streams, built-in resources and
configuration files. Staging keeps full-resolution assets and all 17 FMOD banks. It skips
Managed, Plugins, desktop executables, Vita texture packs and scene cuts. Each run generates
the port tables from the selected install. A failed export leaves the destination unpublished.
Use a fresh `--work` directory to stage again. The tool refuses to overwrite an existing tree.

Copy the contents of `sdmc/` to the SD root, preserving existing saves. The host reads
`/switch/rubinite/Data` and `schemas` directly and creates `run/` and `save/` alongside them.
For a bounded diagnostic run, a `run.txt` containing `--frames 300` selects `run/sandbox/`
for saves and preferences. No Steam client or Vita launch configuration is needed.

## Runtime assumptions

The Switch host exposes the Windows XInput layout through Unity's legacy joystick API.
Rubinite's platform pass disables native InControl backends. The regular
`UnityInputDeviceManager` path expects a Windows player and the joystick name
`Controller (Xbox One For Windows)`. Face buttons map by position, so Xbox A/B/X/Y prompts
correspond to Switch B/A/Y/X. Leave `RUBINITE_VITA_PAD` unset. This mapping needs gameplay verification.

With `Radical.Runtime.Target()` returning `switch`, the Vita performance and save overrides
stay off. Saves are synchronous by default. The current `PostFx.Install` enables its profiles
only for `pc` and `vita`, so managed post-processing defaults to off on Switch.

Run the offline CLI tests with `python -I tools/run_tests.py --ci -k switch_build`.
