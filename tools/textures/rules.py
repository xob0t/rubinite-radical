"""What each of Rubinite's textures becomes on the PS Vita: its stored size, format and mips (docs/vita.md, "Textures").

Reused, with their measurements, from the earlier Unity 2018.2 Vita port of the same game, xob0t/rubinite-vita (MIT,
(c) 2026 xob0t; the files as of its commit ab4b882, before its builder moved out), whose console runs set them; its docs/performance.md, "Memory", has why each is there:
- tools/downgrade/asset_rules.py: VITA_MAX_TEXTURE (1024 on the longer side for bilinear textures),
  VITA_MAX_POINT_TEXTURE (2048 for point-filtered pixel-art sprites, promoted to 4096 when the longer side is
  >= 3200 px and never 4096x4096), VITA_MAX_ALPHA8 (2048), the cap on the witch's water splash (1024), and
  vita_texture()'s order;
- tools/builder/textures.py: target_size() (the aspect kept, then the nearest power of two on a log scale on each
  side when the texture is compressed, or biased upward for medium point-filtered sheets up to 512 px when an axis
  exceeds 1.25x the lower power of two so pixel rows aren't discarded) and resample() (Lanczos on premultiplied alpha);
- tools/downgrade/perf_rules.py: smooth_factor() (each texture made 2, 4 and 8 times smaller and drawn back with its
  own filter; the largest factor whose 99.5th percentile difference stays within 4/255 and mean within 1/255; at 4
  or 8 stored uncompressed) and binary_alpha() (at most 0.1% of visible texels of partial alpha: DXT1 with one-bit
  alpha, RUB_DXT1A), and font_atlas_caps()'s results (at least 1024 for NotJamOldStyle11, Butler_Black and the three
  SILVER atlases; the Chinese and Korean fallbacks at VITA_MAX_ALPHA8);
- tools/builder/bc1a.py: DXT1 with one-bit alpha (Radical's tools/texture-subst/subst.py carries the encoder).

What differs, because this is substitution at run time and not a Unity project build:
- Colour-grading lookup tables (a width the square of the height, 16 to 64) are stored as RGBA8 at their own size:
  DXT1 on one shifted every colour of the title (its amp_light_red, measured on PC).
- Point-filtered pixel-art sprite sheets (unmipped, up to 4096 on each side) use GXM hardware paletted formats
  (Radical's texture_subst API 3) at exact native NPOT dimensions with zero resampling:
  - P4_ABGR (0.5 B/px, 16-color RGBA8 palette) for <= 16 unique colors (lossless, inf dB), plus tiny 2-color mipped
    Point sprites (<= 256x256 px, non-Repeat, e.g. WhiteLine) emitted as 1-mip P4_ABGR;
  - P8_ABGR (1.0 B/px, 256-color RGBA8 palette) for 17..256 unique colors (lossless, inf dB), and PSNR-gated
    deterministic median-cut quantized P8_ABGR (`p8-quant`) for > 256 unique colors whenever `psnr_p8 >= 42.0 dB`
    and `psnr_p8 >= psnr_dxt + 3.0 dB` (full RGBA8 PSNR with alpha==0 normalized to (0, 0, 0, 0)), keeping painted /
    photographic CGs on POT DXT while upgrading crisp pixel-art UI, logos, and boss sheets at 1 B/px.
  - Lossless P4/P8 is checked *before* smooth_factor on Point textures so low-color pixel-art emission/dash masks stay
    lossless instead of being 2x-8x downscaled.
  This includes pixel-art UI/controller glyph & icon sheets and small point-filtered sprites, which shrink 4-8x vs
  RGBA8 while staying pixel-identical.
  GXM hardware wrap constraint: P4_ABGR (all sizes) and NPOT or < 8x8 P8_ABGR use `InitLinearStrided`, which forces
  Clamp wrap, whereas POT >= 8x8 P8_ABGR uses `InitSwizzled` and supports Repeat wrap. Non-Sprite Point textures that
  genuinely rely on Repeat wrap (`wrap_repeat=True`, e.g. WaterShader caustics, AxisMove/Tentacle scrolling textures)
  only emit P8_ABGR when already POT >= 8x8 and otherwise fall back to swizzled POT DXT.
- Point-filtered textures that still need resizing (e.g. water-splash 512 cap, 1024 painted backdrops / memory
  screenshots, > 4096, or POT DXT fallback) use NEAREST resampling instead of Lanczos so pixel edges and palettes
  stay sharp.
- Formats: Alpha8 assets stay A8 (R8 ones R8); eligible Point pixel-art sheets use P4_ABGR/P8_ABGR;
  everything else is DXT1 (no texel below 255 alpha), DXT1A (binary alpha) or DXT5, or RGBA8 at a smooth factor of 4
  or 8 (2018.2's RGBA32/RGB24, which Radical stores as RGBA8).
- Uncompressed and paletted textures keep sides that aren't powers of two; a DXT texture is resampled to powers of two
  (Radical's GXM path samples DXT only at those sides).
- Fonts by language (rubinite-vita's font_rules: cut glyph sets, English only) change the TextMeshPro font assets'
  glyph tables, which a texture substitution can't: the atlases are scaled whole here, and their glyphs' UVs still
  hold.
- Readable textures are substituted only when tools/textures/readable_allowlist.json approves them (build_pack.py):
  Radical then creates them not readable and drops the stored texels after the upload, where a readable texture's
  pixels would stay on the CPU (BeastLevel's 168 MiB of readable sheets).
"""

import math
import re
import sys

import numpy as np

# The browser worker supplies a zero-copy block encoder (web/dxt.js).
rubinite_dxt = None
if sys.platform == 'emscripten':
    try:
        import rubinite_dxt
    except ImportError:
        pass

# rubinite-vita asset_rules.py (POINT sprite cap is 2048 by default, promoted to GXM's 4096 max for
# wide/tall pixel-art sprite sheets >= 2560 px where 2048 would crush frames below 0.80x, while never
# emitting 4096x4096 = 8-16 MiB single textures).
VITA_MAX_TEXTURE = 1024
VITA_MAX_POINT_TEXTURE = 2048
VITA_MAX_POINT_HUGE_TEXTURE = 4096
VITA_POINT_4096_MIN_SIDE = 2560
VITA_MAX_ALPHA8 = 2048
VITA_TEXTURE_CAPS = [
    # 114 translucent splash VFX frames (76 in WitchLevel = 20.82 MiB at 1024px, 37 in resources.assets = 7.63 MiB):
    # halving to 512px cuts CDRAM by ~21.6 MiB (15.14 MiB in WitchLevel + 5.72 MiB in resources.assets + 0.75 MiB in
    # PlagueRootLevel) with negligible visual difference in motion on 960x544.
    ('water-splash', re.compile(r'^T_Water_Splash_', re.IGNORECASE), 512),
    # Verified pure painted arena backdrops / sketches / skies / shadows (imported Point + partial alpha, 2-4 MiB each,
    # audited against Rubinite_Data to confirm zero OUTBASEPIXELPERF_ON / pixel-outline shaders and zero crisp UI /
    # character sub-sprites): capping at 1024 matches VITA_MAX_TEXTURE for painted artwork and saves 20.5 MiB across
    # arenas (8 MiB in WitchLevel alone) while keeping UI sheets, character/boss sheets, and defeat masks untouched.
    ('painted-backdrop', re.compile(
        r'^(?:ThroneRoom_(?:Curtain|Sketch|Ground)|Sanctuary_WitchLevel|QueenLevel_Sketch'
        r'|PrinceLevel_Sky_FarView_Extention_|Corridor_2|Garden_Sketch'
        r'|EyeTreeLevel_Shadow|NestlingLevel_(?:Foreground|Sketch)|Memory_AlcinaInWoods_FrontView)$'
    ), 1024),
    # Full-screen 1080p memory screenshots (21 are already bilinear->1024x512; the remaining 28 were imported Point
    # and bloated 4x to 2048x1024 = 1 MiB each): cap uniformly at 1024 (1024x512 DXT1 = 0.25 MiB, -21 MiB total,
    # including -4.5 MiB in MasterLevel).
    ('memory-screenshot', re.compile(r'^MemoryScreenshot_'), 1024),
]
# Smooth bilinear radial glow textures (*light_fade*): cap to 256x256 and generate full mipmaps so
# heavily minified fire/lantern lights (3.6:1 up to 131:1 in Garden MiddleMaze3) don't thrash SGX543's texture cache.
VITA_LIGHT_FADE_CAP = 256
LIGHT_FADE_PATTERNS = re.compile(r'light_fade', re.IGNORECASE)
# Pixel-art UI/controller/input glyph and icon sheets (PSControllerIcon, XboxControllerIcon,
# SwitchControllerIcon, KeyboardIcon_*, MouseIcon, SkillsTreeIcon*, ItemsIcon, TalismansIcon, etc.):
# non-POT Lanczos resampling + 3-color DXT1A destroys 1 px outlines and button glyphs. Keep them
# lossless at their exact native size (GXM samples non-POT linear RGBA8 directly).
LOSSLESS_ICON_PATTERNS = re.compile(r'(?:Icon|Controller|Keyboard|Mouse|Glyph)', re.IGNORECASE)
LOSSLESS_ICON_MAX_PIXELS = 512 * 512
# Small point-filtered pixel-art sprites (small HUD/UI/character elements, <= 96x96 px / <= 36 KiB each):
# keep lossless native RGBA8 instead of distorting non-POT aspect ratios and compressing with DXT1A.
LOSSLESS_SMALL_POINT_PIXELS = 96 * 96
# Medium point-filtered pixel-art sheets (<= 1024 px): round an axis up to the next power of two when
# rounding down would discard > 20% of pixel rows/columns (side > 1.25 * lower_pot, e.g. Beast_Idle
# 507x338 -> 512x512, King 856x684 -> 1024x1024, while 260x260 stays 256x256 instead of quadrupling).
POINT_CEIL_POT_MAX_SIDE = 1024
POINT_CEIL_POT_RATIO = 1.25
# rubinite-vita perf_rules.font_atlas_caps, raised to at least 1024 so serif/pixel SDF atlases
# (NotJamOldStyle11, Butler_Black) avoid thin-stroke chipping.
FONT_ATLAS_CAPS = [
    (re.compile(r'^NotJamOldStyle11 SDF Atlas$'), 1024),
    (re.compile(r'^Butler_Black SDF Atlas$'), 1024),
    (re.compile(r'^SILVER SDF( - Latin_CyrillicFallback| BossName)? Atlas$'), 1024),
]
# rubinite-vita perf_rules.py
SMOOTH_P995 = 4.0
SMOOTH_MEAN = 1.0
SMOOTH_FACTORS = (2, 4, 8)
SMOOTH_MIN_SIDE = 32
BINARY_PARTIAL = 0.001

# Pixel-art sprites used with UV-warping/scrolling shaders (2DxFX/Standard/Liquid on Tiled Magma2_Texture)
# need swizzled POT Repeat addressing even though they have same-file Sprite sub-assets.
SWIZZLED_REPEAT_PATTERNS = re.compile(r'^Magma2_Texture$')
# Hardware paletted pixel-art formats (Radical's texture_subst API 3, docs/texture-subst.md):
# P4_ABGR (0.5 B/px, <= 16 colors) and P8_ABGR (1.0 B/px, 17..256 colors) are lossless at exact native NPOT sizes.
# Unmipped > 256-color Point sheets within the GXM P8 budget use PSNR-gated deterministic median-cut quantized
# P8_ABGR ('p8-quant') when full RGBA8 PSNR >= 42.0 dB AND >= POT DXT PSNR + 3.0 dB (with alpha==0 normalized to
# (0, 0, 0, 0)), keeping photographic/painterly CGs on POT DXT while upgrading pixel-art UI/logos/boss sheets.
# Cap single paletted textures strictly below GxmHeap::needs_own_block (8.00 MiB dedicated-kernel-block threshold):
# - P4_ABGR <= 8 Mi pixels (4.00 MiB at 0.5 B/px);
# - lossless <= 256-color P8_ABGR <= 8.1M px (~7.75 MiB worst-case linear-strided at 1 B/px, strictly < 8.00 MiB),
#   upgrading giant <= 256-color pixel-art boss/character sheets (Alcina_Execution_First_Witch_2,
#   Memory5_CutScene_Execution_01_AlcinaAndDaniel, Nestling_Derived_Grip, compacted DragonBreath_UpperJaw, plus
#   uncompacted Master_OpeningBattle_*, Guardian_Attack2, PB_Execution_PlagueBird, Beast_Execution, DragonBreath_Tongue)
#   to lossless 1.00x native P8_ABGR (inf dB) while keeping DragonBreath_Base (8.48M px / 8.10 MiB) on DXT1A;
# - quantized > 256-color p8-quant <= 4.6M px (4.39 MiB, keeping CupDogGamesLogo_OpenAni 4.45M on p8-quant while
#   leaving painted backdrops/CGs/maps untouched).
# On GXM, only POT >= 8x8 P8_ABGR is swizzled and supports hardware Repeat wrap.
P4_MAX_COLORS = 16
P8_MAX_COLORS = 256
P8_QUANT_MIN_PSNR = 42.0
P8_QUANT_MIN_GAIN_DB = 3.0
P4_MIP_DROP_MAX_COLORS = 2
P4_MIP_DROP_MAX_PIXELS = 256 * 256
PALETTED_MAX_SIDE = 4096
P4_MAX_PIXELS = 8 * 1024 * 1024
P8_LOSSLESS_MAX_PIXELS = 8_100_000
P8_QUANT_MAX_PIXELS = 4_600_000
P8_MAX_PIXELS = P8_QUANT_MAX_PIXELS
P8_SWIZZLED_MIN_SIDE = 8

TF_ALPHA8, TF_RGB24, TF_R8 = 1, 3, 63
# Colour-grading lookup tables (AmplifyColor's amp_* and the like): a strip of `side` slices of side x side, which the
# shaders read as data. Any change shifts the whole picture's colours, so they are stored exactly as they are.
LUT_SIDES = (16, 32, 64)
POINT = 0
WRAP_REPEAT = 0


def nearest_pot(n, limit):
    """The power of two nearest n on a log scale, at most limit (rubinite-vita textures.py)."""
    return min(limit, 1 << max(0, round(math.log2(max(1, n)))))


def biased_pot(n, limit, ratio=POINT_CEIL_POT_RATIO):
    """Power of two >= n when n exceeds lower_pot * ratio (would lose > 1 - 1/ratio of rows), else lower_pot."""
    if n <= 1:
        return 1
    lo = 1 << (n.bit_length() - 1)
    if lo >= limit:
        return limit
    hi = min(limit, lo * 2)
    return hi if n > lo * ratio else lo


def fit(width, height, size):
    """The size at most `size` on the longer side, keeping the aspect (rubinite-vita target_size)."""
    scale = min(1.0, size / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def pot(width, height, size):
    limit = 1 << int(math.log2(size))
    return nearest_pot(width, limit), nearest_pot(height, limit)


def biased_pot_size(width, height, size):
    limit = 1 << int(math.log2(size))
    return biased_pot(width, limit), biased_pot(height, limit)


def resample(rgba, width, height, point=False):
    """rgba (rows bottom first) at width x height: NEAREST for point-filtered pixel art (preserving crisp edges and
    exact palette colors), else Lanczos on premultiplied alpha (rubinite-vita textures.py)."""
    from PIL import Image

    if rgba.shape[1] == width and rgba.shape[0] == height:
        return rgba
    image = Image.fromarray(np.ascontiguousarray(rgba), 'RGBA')
    if point:
        image = image.resize((width, height), Image.Resampling.NEAREST)
    else:
        image = image.convert('RGBa').resize((width, height), Image.Resampling.LANCZOS).convert('RGBA')
    return np.ascontiguousarray(np.asarray(image))


def _normalize_transparent(rgba):
    """Contiguous (h, w, 4) uint8 array with every alpha == 0 pixel normalized to (0, 0, 0, 0)."""
    a = np.ascontiguousarray(rgba, dtype=np.uint8)
    if (a[..., 3] == 0).any():
        a = a.copy()
        a[a[..., 3] == 0] = 0
    return a


def unique_colors(rgba):
    """Unique RGBA8 colors after normalizing transparent pixels (alpha == 0) to (0, 0, 0, 0), matching Radical's
    subst.count_unique_colors."""
    a = _normalize_transparent(rgba)
    return int(np.unique(a.view('<u4')[..., 0]).size)


def mask_outside_rects(rgba, boxes, margin=1):
    """Zeroes RGBA pixels strictly outside the union of `boxes` [(x0, y0, x1, y1), ...] (in bottom-first Unity pixel
    coordinates, expanded outward by `margin` px and clamped to image bounds). Returns (masked_rgba, dead_visible_count).
    If `boxes` is empty, returns (rgba, 0) untouched."""
    if not boxes:
        return rgba, 0
    h, w = rgba.shape[:2]
    keep = np.zeros((h, w), dtype=bool)
    for x0, y0, x1, y1 in boxes:
        ix0 = max(0, math.floor(x0) - margin)
        iy0 = max(0, math.floor(y0) - margin)
        ix1 = min(w, math.ceil(x1) + margin)
        iy1 = min(h, math.ceil(y1) + margin)
        if ix1 > ix0 and iy1 > iy0:
            keep[iy0:iy1, ix0:ix1] = True
    if not keep.any() or keep.all():
        return rgba, 0
    dead = (~keep) & (rgba[..., 3] > 0)
    dead_count = int(dead.sum())
    if dead_count == 0:
        # Also zero any RGB garbage in alpha==0 dead pixels? Already normalized by unique_colors/encode_paletted;
        # returning rgba avoids an unnecessary copy when no visible dead pixels exist.
        return rgba, 0
    out = rgba.copy()
    out[~keep] = 0
    return out, dead_count


def decode_bc3(data, w, h):
    """Pure-numpy BC3 (DXT5) decoder -> (h, w, 4) uint8 RGBA8, for PSNR evaluation (desktop & Pyodide)."""
    bw, bh = (w + 3) // 4, (h + 3) // 4
    raw = np.frombuffer(data, dtype=np.uint8).reshape(bh, bw, 16)
    a0 = raw[..., 0].astype(np.int32)
    a1 = raw[..., 1].astype(np.int32)
    abits = np.zeros((bh, bw), dtype=np.uint64)
    for k in range(6):
        abits |= raw[..., 2 + k].astype(np.uint64) << np.uint64(8 * k)
    a_idx = ((abits[..., None] >> (3 * np.arange(16, dtype=np.uint64))) & 7).astype(np.int64)
    gt = a0 > a1
    ap = np.empty((bh, bw, 8), dtype=np.int32)
    ap[..., 0] = a0
    ap[..., 1] = a1
    for i in range(1, 7):
        ap[..., i + 1] = np.where(
            gt,
            ((7 - i) * a0 + i * a1) // 7,
            ((5 - i) * a0 + i * a1) // 5 if i <= 4 else (0 if i == 5 else 255),
        )
    alpha = np.take_along_axis(ap, a_idx, axis=2).astype(np.uint8)
    alpha = alpha.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)[:h, :w]

    cblk = np.ascontiguousarray(raw[..., 8:16]).view('<u4').reshape(bh, bw, 2)
    c0, c1 = cblk[..., 0] & 0xFFFF, cblk[..., 0] >> 16
    r0, g0, b0 = (c0 >> 11) & 31, (c0 >> 5) & 63, c0 & 31
    r1, g1, b1 = (c1 >> 11) & 31, (c1 >> 5) & 63, c1 & 31
    e0 = np.stack([(r0 << 3) | (r0 >> 2), (g0 << 2) | (g0 >> 4), (b0 << 3) | (b0 >> 2)], axis=-1).astype(np.int32)
    e1 = np.stack([(r1 << 3) | (r1 >> 2), (g1 << 2) | (g1 >> 4), (b1 << 3) | (b1 >> 2)], axis=-1).astype(np.int32)
    palette = np.stack([e0, e1, (2 * e0 + e1) // 3, (e0 + 2 * e1) // 3], axis=2)
    c_idx = ((cblk[..., 1][..., None] >> (2 * np.arange(16, dtype=np.uint32))) & 3).astype(np.int64)
    rgb = np.take_along_axis(palette, c_idx[..., None], axis=2).astype(np.uint8)
    rgb = rgb.reshape(bh, bw, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 3)[:h, :w]
    return np.concatenate([rgb, alpha[..., None]], axis=2)


def psnr_rgba(ref, test, chunk_rows=128):
    """Full-image RGBA8 PSNR in dB with transparent pixels (alpha == 0) normalized to (0, 0, 0, 0) on both images.
    MSE is averaged across all h * w * 4 channels against peak 255 in `chunk_rows`-row int32 strips to keep peak
    memory bounded on desktop workers and Pyodide; returns inf when bit-identical."""
    ref_a = np.ascontiguousarray(ref, dtype=np.uint8)
    test_a = np.ascontiguousarray(test, dtype=np.uint8)
    if ref_a.shape != test_a.shape:
        raise ValueError(f'psnr_rgba shape mismatch: {ref_a.shape} vs {test_a.shape}')
    total_elems = ref_a.size
    if total_elems == 0:
        return float('inf')
    h = ref_a.shape[0]
    total_sq = 0
    for y0 in range(0, h, chunk_rows):
        r = ref_a[y0:y0 + chunk_rows]
        t = test_a[y0:y0 + chunk_rows]
        if (r[..., 3] == 0).any():
            r = r.copy()
            r[r[..., 3] == 0] = 0
        if (t[..., 3] == 0).any():
            t = t.copy()
            t[t[..., 3] == 0] = 0
        diff = r.astype(np.int32) - t.astype(np.int32)
        total_sq += int((diff * diff).sum(dtype=np.int64))
    if total_sq == 0:
        return float('inf')
    mse = total_sq / float(total_elems)
    return 10.0 * math.log10((255.0 * 255.0) / mse)


def _is_swizzled_p8_size(w, h):
    """POT >= 8x8: the only paletted layout GXM stores swizzled (supporting hardware Repeat wrap)."""
    return (w & (w - 1) == 0) and (h & (h - 1) == 0) and w >= P8_SWIZZLED_MIN_SIDE and h >= P8_SWIZZLED_MIN_SIDE


def _decide_paletted(w, h, source, wrap_repeat, cap_why=None, mips_wanted=False):
    """(format, w, h, 1, why) for a Point texture that fits lossless hardware P4_ABGR / P8_ABGR, else None.
    Mipped Point sprites only drop mips to 1-mip P4_ABGR when tiny (<= P4_MIP_DROP_MAX_PIXELS), non-Repeat,
    and <= P4_MIP_DROP_MAX_COLORS (2 colors, e.g. WhiteLine)."""
    if source is None or max(w, h) > PALETTED_MAX_SIDE or min(w, h) < 4:
        return None
    pixels = w * h
    if mips_wanted:
        if wrap_repeat or pixels > P4_MIP_DROP_MAX_PIXELS:
            return None
        if unique_colors(source) <= P4_MIP_DROP_MAX_COLORS:
            return 'P4_ABGR', w, h, 1, cap_why or 'p4'
        return None
    if pixels > max(P4_MAX_PIXELS, P8_LOSSLESS_MAX_PIXELS):
        return None
    swizzled_ok = _is_swizzled_p8_size(w, h)
    if wrap_repeat and not swizzled_ok:
        return None
    n_colors = unique_colors(source)
    if n_colors <= P4_MAX_COLORS:
        if not wrap_repeat:
            if pixels <= P4_MAX_PIXELS:
                return 'P4_ABGR', w, h, 1, cap_why or 'p4'
            return None
        if pixels <= P8_LOSSLESS_MAX_PIXELS:
            return 'P8_ABGR', w, h, 1, cap_why or 'p8'
        return None
    if pixels > P8_LOSSLESS_MAX_PIXELS:
        return None
    if n_colors <= P8_MAX_COLORS:
        return 'P8_ABGR', w, h, 1, cap_why or 'p8'
    return None


def _eval_p8_quant_vs_dxt(source, width, height, dxt_fmt, pw, ph, p8_cache=None):
    """Encodes `source` with median-cut p8-quant and compares its full-image RGBA8 PSNR against the NEAREST-resampled
    POT DXT fallback. The DXT candidate compresses original un-normalized `source` RGBA (matching what the pack emits
    on fallback), and transparent RGB (alpha == 0) is normalized to (0, 0, 0, 0) only inside `psnr_rgba` when scoring.
    Returns True when psnr_p8 >= P8_QUANT_MIN_PSNR and psnr_p8 >= psnr_dxt + P8_QUANT_MIN_GAIN_DB. Populates `p8_cache`
    (if provided) with PSNR metrics and, when selected at native source dimensions, the already-encoded P8_ABGR bytes
    to avoid encoding twice."""
    import subst

    sh, sw = source.shape[:2]
    p8_bytes = subst.encode_paletted(source, bits=8, quantize=True)
    p8_dec = subst.decode_paletted(p8_bytes, sw, sh, subst.P8_ABGR)
    psnr_p8 = psnr_rgba(source, p8_dec)
    if psnr_p8 < P8_QUANT_MIN_PSNR:
        if p8_cache is not None:
            p8_cache['psnr_p8'] = round(psnr_p8, 2)
        return False

    if (sw, sh) == (width, height):
        dw, dh = pw, ph
    else:
        dw = max(4, (round(pw * sw / max(1, width)) // 4) * 4)
        dh = max(4, (round(ph * sh / max(1, height)) // 4) * 4)
    dxt_in = resample(source, dw, dh, point=True)
    fmt_id = {'DXT1': subst.DXT1, 'DXT1A': subst.DXT1A, 'DXT5': subst.DXT5}[dxt_fmt]
    if rubinite_dxt is not None and dxt_fmt in ('DXT1', 'DXT1A', 'DXT5') and not (dw % 4 or dh % 4):
        dxt_in_c = np.ascontiguousarray(dxt_in, dtype=np.uint8)
        dxt_buf = bytearray(subst.level_bytes(fmt_id, dw, dh))
        rubinite_dxt.encode(memoryview(dxt_in_c), dw, dh, dxt_fmt, memoryview(dxt_buf))
        dxt_bytes = bytes(dxt_buf)
    else:
        dxt_bytes = subst.encode(dxt_in, fmt_id)
    if dxt_fmt in ('DXT1', 'DXT1A'):
        dxt_dec = subst.bc1_decode(dxt_bytes, dw, dh)
    else:
        dxt_dec = decode_bc3(dxt_bytes, dw, dh)
    dxt_back = resample(dxt_dec, sw, sh, point=True)
    psnr_dxt = psnr_rgba(source, dxt_back)

    accepted = (psnr_p8 >= P8_QUANT_MIN_PSNR) and (psnr_p8 >= psnr_dxt + P8_QUANT_MIN_GAIN_DB)
    if p8_cache is not None:
        p8_cache['psnr_p8'] = round(psnr_p8, 2)
        p8_cache['psnr_dxt'] = round(psnr_dxt, 2)
        if accepted and (sw, sh) == (width, height):
            p8_cache['bytes'] = p8_bytes
    return accepted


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


def decide(name, width, height, texture_format, mip_count, filter_mode, rgba_at=None, source=None, wrap_repeat=False,
           p8_cache=None):
    """(stored format name, width, height, mips, why) for a texture. rgba_at(w, h) gives the image resampled to w x h
    (rows bottom first) when a measurement needs it; source is the image at its own size, whose unique color count
    decides P4_ABGR / P8_ABGR for Point textures and whose alpha decides between DXT1, DXT1A and DXT5 (rubinite-vita
    measured binary alpha on the game's own image: resampling makes partial alpha at every edge). Set wrap_repeat=True
    for textures that genuinely rely on hardware Repeat wrap (so NPOT/P4 linear-strided Clamp layouts are avoided).
    Optional `p8_cache` dict receives PSNR metrics and pre-encoded P8_ABGR bytes when `p8-quant` is evaluated."""
    mips_wanted = mip_count > 1
    if SWIZZLED_REPEAT_PATTERNS.search(name):
        wrap_repeat = True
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
    if min(width, height) < 4:
        return 'RGBA8', width, height, _mips(width, height, mips_wanted), 'small'
    if filter_mode == POINT and not wrap_repeat:
        icon_hit = width * height <= LOSSLESS_ICON_MAX_PIXELS and LOSSLESS_ICON_PATTERNS.search(name)
        small_hit = width * height <= LOSSLESS_SMALL_POINT_PIXELS
        if icon_hit or small_hit:
            pal = _decide_paletted(width, height, source, wrap_repeat=False, mips_wanted=mips_wanted)
            if pal is not None:
                return pal
            return 'RGBA8', width, height, _mips(width, height, mips_wanted), 'glyph-icon' if icon_hit else 'small-point'
    if filter_mode == POINT:
        cap_limit = VITA_MAX_POINT_HUGE_TEXTURE if max(width, height) >= VITA_POINT_4096_MIN_SIDE else VITA_MAX_POINT_TEXTURE
    else:
        cap_limit = VITA_MAX_TEXTURE
    is_light_fade = filter_mode != POINT and bool(LIGHT_FADE_PATTERNS.search(name))
    if is_light_fade:
        mips_wanted = True
    size, why = cap_limit, None
    cap_override = None
    if is_light_fade and VITA_LIGHT_FADE_CAP < size:
        size, why = VITA_LIGHT_FADE_CAP, 'light-fade'
        cap_override = VITA_LIGHT_FADE_CAP
    else:
        for cap_name, pattern, cap in VITA_TEXTURE_CAPS:
            if cap < size and pattern.search(name):
                size, why = cap, cap_name
                cap_override = cap
                break
    cap_limit = size
    # Check lossless paletted formats *before* smooth_factor on Point textures so low-color pixel-art emission/dash
    # masks and tiny 2-color mipped Point sprites (WhiteLine) become lossless P4_ABGR/P8_ABGR instead of 2x-8x
    # downscaled DXT/RGBA8.
    if filter_mode == POINT:
        pal_w, pal_h = fit(width, height, cap_override) if cap_override is not None else (width, height)
        pal = _decide_paletted(pal_w, pal_h, source, wrap_repeat=wrap_repeat, cap_why=why, mips_wanted=mips_wanted)
        if pal is not None:
            return pal
    # Measured at the Vita's size (rubinite-vita: the image scaled to the cap, then smooth_factor).
    mw, mh = fit(width, height, size)
    factor = smooth_factor(rgba_at(mw, mh), filter_mode == POINT) if rgba_at is not None else 1
    if factor > 1:
        # The factor is of the measured image, not of the cap: a 256x256 fade at an eighth is 32x32.
        size, why = max(1, max(mw, mh) // factor), f'smooth/{factor}'
    w, h = fit(width, height, size)
    if factor >= 4 and (not wrap_repeat or _is_swizzled_p8_size(w, h)):
        # Stored uncompressed, sides as they come (rubinite-vita: 'raw'), unless Repeat needs swizzled POT.
        return 'RGBA8', w, h, _mips(w, h, mips_wanted), why
    if filter_mode == POINT and factor == 1 and cap_override is None and max(w, h) <= POINT_CEIL_POT_MAX_SIDE:
        pw, ph = biased_pot_size(w, h, cap_limit)
    else:
        pw, ph = pot(w, h, cap_limit)
    if pw == VITA_MAX_POINT_HUGE_TEXTURE and ph == VITA_MAX_POINT_HUGE_TEXTURE:
        # Never emit a 4096x4096 single texture (8 MiB DXT1A / 16 MiB DXT5): step both axes down cleanly.
        pw = ph = VITA_MAX_POINT_TEXTURE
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
    # PSNR-gated p8-quant for unmipped > 256-color Point textures within the GXM P8 budget: upgrade over POT DXT
    # only when median-cut P8_ABGR achieves >= 42.0 dB full-image RGBA8 PSNR and beats POT DXT by >= 3.0 dB.
    if (filter_mode == POINT and factor == 1 and not mips_wanted and cap_override is None and source is not None and
            max(width, height) <= PALETTED_MAX_SIDE and min(width, height) >= 4 and
            width * height <= P8_QUANT_MAX_PIXELS and (not wrap_repeat or _is_swizzled_p8_size(width, height))):
        if _eval_p8_quant_vs_dxt(source, width, height, fmt, pw, ph, p8_cache=p8_cache):
            return 'P8_ABGR', width, height, 1, 'p8-quant'
    return fmt, pw, ph, _mips(pw, ph, mips_wanted), why


def _mips(w, h, wanted):
    if not wanted or w & (w - 1) or h & (h - 1):
        return 1
    return max(w, h).bit_length()
