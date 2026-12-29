"""Register Radical's texture_fallback as etcpak and texture2ddecoder in Pyodide.

The shared module implements etcpak's scalar BC1/BC3 encoders (ProcessDxtc.cpp,
etcpak 0.9.15, BSD-3-Clause, (c) Bartosz Taudul) and Unity Crunch decoding
adapted from Radical's runtime/render/crunch.cpp (MIT).
"""

import sys
import types

import texture_fallback
from texture_fallback import CrunchError, unpack_unity_crunch

# The browser worker supplies a zero-copy block encoder (web/dxt.js). The CLI,
# tests and standalone Pyodide callers still use the pure-NumPy implementation.
rubinite_dxt = None
if sys.platform == "emscripten":
    try:
        import rubinite_dxt
    except ImportError:
        pass


def compress_bc1(data, width, height):
    return texture_fallback.compress_bc1(data, width, height, dxt=rubinite_dxt)


def compress_bc3(data, width, height):
    return texture_fallback.compress_bc3(data, width, height, dxt=rubinite_dxt)


def install():
    """Registers the stand-ins as `etcpak`, `texture2ddecoder` and `astc_encoder` (a Python without the native
    modules: Pyodide). Returns the names it put in."""
    put = []
    for name, attrs in (("etcpak", {"compress_bc1": compress_bc1, "compress_bc3": compress_bc3}),
                        ("texture2ddecoder", {"unpack_unity_crunch": unpack_unity_crunch}),
                        ("astc_encoder", {}), ("fmod_toolkit", {})):
        if name in sys.modules and sys.modules[name] is not None:
            continue
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        mod.__doc__ = f"tools/textures/texture_codecs.py stand-in for {name}"
        sys.modules[name] = mod
        put.append(name)
    return put


__all__ = ["compress_bc1", "compress_bc3", "unpack_unity_crunch", "install", "CrunchError"]
