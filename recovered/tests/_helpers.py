"""Shared test helpers for Rubinite Python unit tests."""

import os
import shutil
from pathlib import Path

CSC_PATHS = (
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
)


def find_csc():
    """Return Path to the .NET Framework C# 5 compiler (csc.exe) or csc on PATH, else None."""
    for p in CSC_PATHS:
        if p.is_file():
            return p
    found = shutil.which("csc")
    return Path(found) if found else None


def find_cecil(locate_mod):
    """Return Path to Mono.Cecil.dll from MONO_CECIL or the optional rubinite-vita checkout, else None."""
    env = os.environ.get("MONO_CECIL")
    if env and Path(env).is_file():
        return Path(env)
    port = locate_mod.port(required=False)
    if port is not None:
        cand = port / "tools" / "external" / "mono.cecil-0.10.0-beta6" / "Mono.Cecil.dll"
        if cand.is_file():
            return cand
    return None
