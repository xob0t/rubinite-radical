"""What each of Rubinite's textures becomes on the PS Vita: its stored size, format and mips (docs/vita.md, "Textures").

Reused, with their measurements, from the earlier Unity 2018.2 Vita port of the same game, xob0t/rubinite-vita (MIT,
(c) 2026 xob0t; the files as of its commit ab4b882, before its builder moved out), whose console runs set them; its docs/performance.md, "Memory", has why each is there:
- tools/downgrade/asset_rules.py: VITA_MAX_TEXTURE (1024 on the longer side for bilinear textures),
  VITA_MAX_POINT_TEXTURE (2048 for point-filtered pixel-art sprites, cutscenes and UI), VITA_MAX_ALPHA8 (2048), the
  caps on groups of textures (Ruby's finishing moves and the witch's water splash at 1024), and vita_texture()'s order;
- tools/builder/textures.py: target_size() (the aspect kept, then the nearest power of two on a log scale on each
  side when the texture is compressed) and resample() (Lanczos on premultiplied alpha);
- tools/downgrade/perf_rules.py: smooth_factor() (each texture made 2, 4 and 8 times smaller and drawn back with its
  own filter; the largest factor whose 99.5th percentile difference stays within 4/255 and mean within 1/255; at 4
  or 8 stored uncompressed) and binary_alpha() (at most 0.1% of visible texels of partial alpha: DXT1 with one-bit
  alpha, RUB_DXT1A), and font_atlas_caps()'s results (48 texels to an em), taken here by atlas name because the
  TextMeshPro font assets are MonoBehaviours this tool doesn't read: NotJamOldStyle11 and Butler_Black at 512, the
  three SILVER atlases at 1024, the Chinese and Korean fallbacks at VITA_MAX_ALPHA8;
- tools/builder/bc1a.py: DXT1 with one-bit alpha (Radical's tools/texture-subst/subst.py carries the encoder).

What differs, because this is substitution at run time and not a Unity project build:
- Colour-grading lookup tables (a width the square of the height, 16 to 64) are stored as RGBA8 at their own size:
  DXT1 on one shifted every colour of the title (its amp_light_red, measured on PC).
- Formats: Alpha8 assets stay A8 (R8 ones R8); everything else is DXT1 (no texel below 255 alpha), DXT1A (binary
  alpha) or DXT5, or RGBA8 at a smooth factor of 4 or 8 (2018.2's RGBA32/RGB24, which Radical stores as RGBA8).
- An uncompressed texture keeps sides that aren't powers of two (as the 2018.2 importer did); a DXT one is resampled
  to powers of two (Radical's GXM path samples DXT only at those sides).
- Fonts by language (rubinite-vita's font_rules: cut glyph sets, English only) change the TextMeshPro font assets'
  glyph tables, which a texture substitution can't: the atlases are scaled whole here, and their glyphs' UVs still
  hold.
- Readable textures are substituted only when tools/textures/readable_allowlist.json approves them (build_pack.py):
  Radical then creates them not readable and drops the stored texels after the upload, where a readable texture's
  pixels would stay on the CPU (BeastLevel's 168 MiB of readable sheets).
"""

import math
import re

import numpy as np

# rubinite-vita asset_rules.py (POINT sprite cap and group caps raised now that Vita heap/memory cuts leave >50 MiB
# CDRAM and >100 MiB kernel user memory free: keeps pixel-art character, cutscene and UI sheets sharp).
VITA_MAX_TEXTURE = 1024
VITA_MAX_POINT_TEXTURE = 2048
VITA_MAX_ALPHA8 = 2048
VITA_TEXTURE_CAPS = [
    ('execution', re.compile(r'execution', re.IGNORECASE), 1024),
    ('water-splash', re.compile(r'^T_Water_Splash_', re.IGNORECASE), 1024),
]
# rubinite-vita perf_rules.font_atlas_caps, as measured there (48 texels to the em of each font asset's point size)
FONT_ATLAS_CAPS = [
    (re.compile(r'^NotJamOldStyle11 SDF Atlas$'), 512),
    (re.compile(r'^Butler_Black SDF Atlas$'), 512),
    (re.compile(r'^SILVER SDF( - Latin_CyrillicFallback| BossName)? Atlas$'), 1024),
]
# rubinite-vita perf_rules.py
SMOOTH_P995 = 4.0
SMOOTH_MEAN = 1.0
SMOOTH_FACTORS = (2, 4, 8)
SMOOTH_MIN_SIDE = 32
BINARY_PARTIAL = 0.001

TF_ALPHA8, TF_RGB24, TF_R8 = 1, 3, 63
# Colour-grading lookup tables (AmplifyColor's amp_* and the like): a strip of `side` slices of side x side, which the
# shaders read as data. Any change shifts the whole picture's colours, so they are stored exactly as they are.
LUT_SIDES = (16, 32, 64)
POINT = 0


def nearest_pot(n, limit):
    """The power of two nearest n on a log scale, at most limit (rubinite-vita textures.py)."""
    return min(limit, 1 << max(0, round(math.log2(max(1, n)))))


def fit(width, height, size):
    """The size at most `size` on the longer side, keeping the aspect (rubinite-vita target_size)."""
    scale = min(1.0, size / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def pot(width, height, size):
    limit = 1 << int(math.log2(size))
    return nearest_pot(width, limit), nearest_pot(height, limit)


def resample(rgba, width, height, point=False):
    """rgba (rows bottom first) at width x height: Lanczos on premultiplied alpha (rubinite-vita textures.py)."""
    from PIL import Image

    if rgba.shape[1] == width and rgba.shape[0] == height:
        return rgba
    image = Image.fromarray(np.ascontiguousarray(rgba), 'RGBA').convert('RGBa')
    image = image.resize((width, height), Image.Resampling.LANCZOS).convert('RGBA')
    return np.ascontiguousarray(np.asarray(image))


def smooth_factor(rgba, point):
    """rubinite-vita perf_rules._measure_smooth on an image already at the Vita's size: the largest of SMOOTH_FACTORS
    whose round trip stays within the thresholds, else 1."""
    from PIL import Image

    base = Image.fromarray(np.ascontiguousarray(rgba), 'RGBA').convert('RGBa')
    w, h = base.size
    a = np.asarray(base).astype(np.int16)
    best = 1
    for factor in SMOOTH_FACTORS:
        if min(w, h) // factor < SMOOTH_MIN_SIDE:
            break
        small = base.resize((w // factor, h // factor), Image.Resampling.LANCZOS)
        back = small.resize((w, h), Image.Resampling.NEAREST if point else Image.Resampling.BILINEAR)
        b = np.asarray(back).astype(np.int16)
        mask = (a[..., 3] > 4) | (b[..., 3] > 4)
        if mask.any():
            d = np.abs(a - b).max(axis=2)[mask]
            if np.percentile(d, 99.5) > SMOOTH_P995 or d.mean() > SMOOTH_MEAN:
                break
        best = factor
    return best


def alpha_kind(rgba):
    """'opaque' (every texel 255), 'binary' (rubinite-vita binary_alpha) or 'partial'."""
    a = rgba[..., 3]
    if (a == 255).all():
        return 'opaque'
    visible = int((a > 0).sum())
    if visible and int(((a > 0) & (a < 255)).sum()) <= BINARY_PARTIAL * visible:
        return 'binary'
    return 'partial'


def decide(name, width, height, texture_format, mip_count, filter_mode, rgba_at=None, source=None):
    """(stored format name, width, height, mips, why) for a texture. rgba_at(w, h) gives the image resampled to w x h
    (rows bottom first) when a measurement needs it; source is the image at its own size, whose alpha decides
    between DXT1, DXT1A and DXT5 (rubinite-vita measured binary alpha on the game's own image: resampling makes
    partial alpha at every edge)."""
    mips_wanted = mip_count > 1
    if height in LUT_SIDES and width == height * height and texture_format not in (TF_ALPHA8, TF_R8):
        return 'RGBA8', width, height, 1, 'lut'
    if texture_format in (TF_ALPHA8, TF_R8):
        size, why = VITA_MAX_ALPHA8, None
        for pattern, cap in FONT_ATLAS_CAPS:
            if pattern.match(name) and cap < size:
                size, why = cap, 'font'
        w, h = fit(width, height, size)
        if (w, h) != (width, height) and why is None:
            why = 'alpha8-cap'
        fmt = 'A8' if texture_format == TF_ALPHA8 else 'R8'
        return fmt, w, h, _mips(w, h, mips_wanted), why
    cap_limit = VITA_MAX_POINT_TEXTURE if filter_mode == POINT else VITA_MAX_TEXTURE
    size, why = cap_limit, None
    for cap_name, pattern, cap in VITA_TEXTURE_CAPS:
        if cap < size and pattern.search(name):
            size, why = cap, cap_name
            break
    cap_limit = size
    # Measured at the Vita's size (rubinite-vita: the image scaled to the cap, then smooth_factor).
    mw, mh = fit(width, height, size)
    factor = smooth_factor(rgba_at(mw, mh), filter_mode == POINT) if rgba_at is not None else 1
    if factor > 1:
        # The factor is of the measured image, not of the cap: a 256x256 fade at an eighth is 32x32.
        size, why = max(1, max(mw, mh) // factor), f'smooth/{factor}'
    w, h = fit(width, height, size)
    if factor >= 4:
        # Stored uncompressed, sides as they come (rubinite-vita: 'raw').
        return 'RGBA8', w, h, _mips(w, h, mips_wanted), why
    pw, ph = pot(w, h, cap_limit)
    if min(pw, ph) < 4:
        # Smaller than a 4x4 block on a side (White1px, palette strips): D3D11 makes block textures only of whole
        # blocks, and the bytes are few anyway.
        return 'RGBA8', w, h, _mips(w, h, mips_wanted), why or 'small'
    if (pw, ph) != (width, height) and why is None:
        why = 'cap' if max(width, height) > cap_limit else 'pot'
    if texture_format == TF_RGB24:
        kind = 'opaque'
    else:
        kind = alpha_kind(source) if source is not None else 'partial'
    fmt = {'opaque': 'DXT1', 'binary': 'DXT1A', 'partial': 'DXT5'}[kind]
    return fmt, pw, ph, _mips(pw, ph, mips_wanted), why


def _mips(w, h, wanted):
    if not wanted or w & (w - 1) or h & (h - 1):
        return 1
    return max(w, h).bit_length()
