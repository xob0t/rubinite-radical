"""Build a standalone PS Vita ARMv7 dn2cpp microbenchmark VPK (RUBI00002).

Compiles RubCompat (RubFixes.cs + RubBench.cs) against the repaired PugTool.dll
(with ElideMainThreadLocks applied by RubiniteFixes), transpiles with dn2cpp
(--trim-reflection --no-root-all), and builds a safe extended-memory VPK via
Radical's tools/recovered/vita.py so Track D0 gate 3 microbenchmarks can run
directly on physical PS Vita hardware with RADICAL_BENCH_ENTRY.

Requires `recovered/build.py --arch armv7 recover repair link`
to have been run first so work/recovered/rewind/assemblies and
work/recovered/armv7-release-dn2cpp/linked exist.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

CSC_PATHS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

SKIP_UNITY_MODULES = {
    "UnityEngine.UI.dll",
    "UnityEngine.UIElementsModule.dll",
    "UnityEngine.PropertiesModule.dll",
}


def find_csc():
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    if found:
        return Path(found)
    sys.exit("csc.exe not found")


def find_dotnet(radical):
    env = os.environ.get("RADICAL_DOTNET")
    if env and Path(env).is_file():
        return Path(env).resolve()
    exe = "dotnet.exe" if os.name == "nt" else "dotnet"
    for base in (radical, *radical.parents):
        for cand in (
            base / "work" / "dotnet11" / exe,
            base / "projects" / "radical" / "work" / "dotnet11" / exe,
        ):
            if cand.is_file():
                return cand.resolve()
    found = shutil.which("dotnet")
    if found:
        return Path(found).resolve()
    sys.exit("dotnet 11 not found (set RADICAL_DOTNET)")


def find_dn2cpp(radical):
    env = os.environ.get("RADICAL_DN2CPP_ROOT")
    if env and Path(env).is_dir():
        return Path(env).resolve()
    cand = radical / "work" / "dn2cpp"
    if cand.is_dir():
        return cand.resolve()
    sys.exit("dn2cpp checkout not found (set RADICAL_DN2CPP_ROOT)")


def find_fx_version(dotnet):
    shared = dotnet.parent / "shared" / "Microsoft.NETCore.App"
    if not shared.is_dir():
        sys.exit(f"no {shared}")
    cands = sorted(p.name for p in shared.iterdir() if p.is_dir() and p.name.startswith("11."))
    if not cands:
        sys.exit(f"no .NET 11 runtime under {shared}")
    return cands[-1]


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, env=None):
    res = subprocess.run(cmd, env=env)
    if res.returncode != 0:
        sys.exit(f"command failed ({res.returncode}): {' '.join(str(c) for c in cmd)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", default=str(REPO / "work" / "vita-bench-pkg"))
    ap.add_argument("--heap-mb", type=int, default=64)
    ap.add_argument("--opt", default="-O2")
    ap.add_argument("--host", help="the Vita host (ssh name) that builds the VPK (default: RADICAL_VITA_HOST, else "
                                   "the local config's vita_host.ssh; Radical's docs/local-config.md)")
    ap.add_argument("--skip-vpk", action="store_true", help="only transpile and package, do not build VPK on the Vita host")
    args = ap.parse_args(argv)

    radical = locate.radical(needs=("pipeline", "vita_target"))
    csc = find_csc()
    dotnet = find_dotnet(radical)
    dn2cpp = find_dn2cpp(radical)
    fx = find_fx_version(dotnet)

    rewind = REPO / "work" / "recovered" / "rewind" / "assemblies"
    linked = REPO / "work" / "recovered" / "armv7-release-dn2cpp" / "linked"
    if not (linked / "PugTool.dll").is_file() or not (rewind / "mscorlib.dll").is_file():
        sys.exit("missing repaired assemblies; run recovered/build.py --arch armv7 recover repair link first")

    work = Path(args.work).resolve()
    if work.exists():
        shutil.rmtree(work)
    pkg = work / "pkg"
    cpp = pkg / "cpp"
    cpp.mkdir(parents=True)

    compat_dir = REPO / "recovered" / "compat"
    bench_compat = work / "RubCompat.dll"
    run([
        str(csc), "/nologo", "/nostdlib+", "/noconfig", "/target:library",
        "/langversion:5", "/optimize+", "/warnaserror+",
        f"/r:{rewind / 'mscorlib.dll'}",
        f"/r:{rewind / 'netstandard.dll'}",
        f"/r:{rewind / 'System.dll'}",
        f"/r:{rewind / 'System.Core.dll'}",
        f"/r:{rewind / 'UnityEngine.CoreModule.dll'}",
        f"/r:{rewind / 'UnityEngine.Physics2DModule.dll'}",
        f"/r:{rewind / 'PugTool.dll'}",
        f"/out:{bench_compat}",
        str(compat_dir / "RubFixes.cs"),
        str(compat_dir / "RubBench.cs"),
    ])

    clean_env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "dotnet_root")}
    clean_env["DOTNET_ROOT"] = str(dotnet.parent)

    proj = radical / "tools" / "dn2cpp-radical" / "RadicalDn2Cpp.csproj"
    run([str(dotnet), "build", str(proj), "-c", "Release", f"-p:Dn2CppRoot={dn2cpp}"], env=clean_env)
    cli = proj.parent / "bin" / "Release" / "net11.0" / "dn2cpp.dll"

    refs = [linked / "PugTool.dll"] + sorted(
        f for f in linked.glob("UnityEngine.*Module.dll") if f.name not in SKIP_UNITY_MODULES
    )
    if (linked / "UnityEngine.dll").is_file():
        refs.append(linked / "UnityEngine.dll")

    preserve = REPO / "recovered" / "bench-preserve.txt"
    cmd = [
        str(dotnet), "--fx-version", fx, str(cli), str(bench_compat),
        "-o", str(cpp), "--auto-ref", "--no-ildiet", "--trim-reflection", "--no-root-all",
        "--preserve-list", str(preserve),
    ]
    for r in refs:
        cmd += ["-r", str(r)]
    run(cmd, env=clean_env)

    (pkg / "radical-game.txt").write_text(
        "title_id RUBI00002\n"
        "title Rubinite Bench\n"
        "short_title RubBench\n"
        "data ux0:radical-data/rubinite/Data\n"
        "platform WindowsPlayer\n",
        encoding="utf-8",
    )
    outputs = {}
    for f in sorted(pkg.rglob("*")):
        if f.is_file():
            outputs[f.relative_to(pkg).as_posix()] = sha256_file(f)
    (pkg / "provenance.json").write_text(
        json.dumps({
            "format": 1,
            "stage": "package",
            "arch": "armv7",
            "config": "Release",
            "backend": "dn2cpp",
            "outputs": outputs,
        }, indent=2),
        encoding="utf-8",
    )
    print(f"bench package ready: {pkg} ({len(outputs)} files)")
    if args.skip_vpk:
        return 0

    vpk_out = work / "vpk"
    run([
        sys.executable, "-I", str(radical / "tools" / "recovered" / "vita.py"),
        "--backend", "dn2cpp",
        "--dn2cpp", str(dn2cpp),
        "--package", str(pkg),
        "--out", str(vpk_out),
        *(["--host", args.host] if args.host else []),
        "--heap-mb", str(args.heap_mb),
        "--gc-time-slice-ms", "0",
        f"--opt={args.opt}",
    ])
    print(f"bench VPK: {vpk_out / 'radical_vita_game.vpk'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
