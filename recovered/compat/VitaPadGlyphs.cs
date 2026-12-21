// Procedural PlayStation Vita button glyphs for ControlIconSetting (face buttons, L/R shoulders,
// START and SELECT). Rubinite's shipped PSControllerIcon sheet is 14x16 point-filtered pixel art
// with 1-texel strokes, which deforms badly under non-integer scaling at the Vita's 960x544
// resolution (0.82-0.90x minified SpriteRenderers drop strokes; 1.28x InteractTip turns Triangle
// into an asymmetric bell).
//
// We rasterize all 8 Vita glyphs x 4 press-animation frames at 2x resolution (80 PPU vs the game's
// 40 PPU) into a single 256x128 RGBA32 bilinear-filtered atlas (128 KiB VRAM, POT/swizzled on GXM,
// mipChain = false because GXM generate_mips is a no-op and 2x hits the bilinear mip-0 sweet spot
// across 0.85x-2.0x display scales). SpriteRenderers scale automatically via pixelsPerUnit = 80f;
// ControllerIcon.SetSprite calls ApplyImageLayout so UI.Image uses logical 40-PPU sizeDelta & pivot.
using UnityEngine;
using UnityEngine.UI;

namespace RubCompat
{
    public static class VitaPadGlyphs
    {
        public const int AtlasWidth = 256;
        public const int AtlasHeight = 128;
        public const int Supersample = 2;
        public const float LogicalPpu = 40f;
        public const float GlyphPpu = LogicalPpu * Supersample; // 80f

        static Texture2D s_Atlas;
        static ControlIconData s_Triangle, s_Circle, s_Cross, s_Square;
        static ControlIconData s_Left, s_Right, s_Start, s_Select;

        struct Rgb
        {
            public float R, G, B;
            public Rgb(float r, float g, float b) { R = r; G = g; B = b; }
        }

        struct Palette
        {
            public Rgb RimHi, SymHi, Bevel, RimLo, SymLo;
            public Palette(Rgb rimHi, Rgb symHi, Rgb bevel, Rgb rimLo, Rgb symLo)
            {
                RimHi = rimHi; SymHi = symHi; Bevel = bevel; RimLo = rimLo; SymLo = symLo;
            }
        }

        // Exact Rubinite PSControllerIcon palettes (bright resting/releasing, dimmed pressing/pressed).
        static readonly Palette PalTriangle = new Palette(
            new Rgb(99f, 171f, 63f), new Rgb(118f, 204f, 78f), new Rgb(18f, 44f, 14f),
            new Rgb(53f, 83f, 38f), new Rgb(68f, 140f, 88f));
        static readonly Palette PalCircle = new Palette(
            new Rgb(249f, 65f, 65f), new Rgb(242f, 74f, 62f), new Rgb(68f, 22f, 24f),
            new Rgb(181f, 36f, 36f), new Rgb(186f, 56f, 74f));
        static readonly Palette PalCross = new Palette(
            new Rgb(58f, 124f, 140f), new Rgb(88f, 188f, 212f), new Rgb(24f, 42f, 62f),
            new Rgb(32f, 67f, 76f), new Rgb(78f, 114f, 145f));
        static readonly Palette PalSquare = new Palette(
            new Rgb(255f, 82f, 119f), new Rgb(255f, 96f, 134f), new Rgb(72f, 22f, 48f),
            new Rgb(158f, 44f, 84f), new Rgb(208f, 56f, 130f));
        static readonly Palette PalRed = new Palette(
            new Rgb(249f, 65f, 65f), new Rgb(255f, 232f, 232f), new Rgb(83f, 24f, 31f),
            new Rgb(181f, 36f, 36f), new Rgb(176f, 124f, 124f));

        static readonly Rgb FaceHi = new Rgb(19f, 19f, 19f);
        static readonly Rgb FaceLo = new Rgb(6f, 6f, 6f);

        // Vector stroke segments in normalized [0..1] x [0..1] (y down) for crisp L, R, S, T, A, E, C.
        // Kept in a nested class so PC builds (which call ApplyImageLayout -> s_Atlas == null) never
        // allocate stroke arrays during static type initialization.
        static class StrokeData
        {
            public static readonly float[] SegL = { 0.16f, 0.05f, 0.16f, 0.95f, 0.16f, 0.95f, 0.88f, 0.95f };
            public static readonly float[] SegR = {
                0.14f, 0.05f, 0.14f, 0.95f, 0.14f, 0.05f, 0.62f, 0.05f,
                0.62f, 0.05f, 0.86f, 0.19f, 0.86f, 0.19f, 0.86f, 0.38f,
                0.86f, 0.38f, 0.62f, 0.52f, 0.14f, 0.52f, 0.62f, 0.52f,
                0.50f, 0.52f, 0.88f, 0.95f
            };
            public static readonly float[] SegS = {
                0.86f, 0.14f, 0.68f, 0.05f, 0.68f, 0.05f, 0.28f, 0.05f,
                0.28f, 0.05f, 0.12f, 0.18f, 0.12f, 0.18f, 0.12f, 0.36f,
                0.12f, 0.36f, 0.28f, 0.48f, 0.28f, 0.48f, 0.72f, 0.52f,
                0.72f, 0.52f, 0.88f, 0.64f, 0.88f, 0.64f, 0.88f, 0.82f,
                0.88f, 0.82f, 0.70f, 0.95f, 0.70f, 0.95f, 0.26f, 0.95f,
                0.26f, 0.95f, 0.10f, 0.85f
            };
            public static readonly float[] SegT = { 0.04f, 0.05f, 0.96f, 0.05f, 0.50f, 0.05f, 0.50f, 0.95f };
            public static readonly float[] SegA = {
                0.08f, 0.95f, 0.50f, 0.05f, 0.50f, 0.05f, 0.92f, 0.95f,
                0.22f, 0.64f, 0.78f, 0.64f
            };
            public static readonly float[] SegE = {
                0.86f, 0.05f, 0.14f, 0.05f, 0.14f, 0.05f, 0.14f, 0.95f,
                0.14f, 0.95f, 0.88f, 0.95f, 0.14f, 0.50f, 0.76f, 0.50f
            };
            public static readonly float[] SegC = {
                0.88f, 0.16f, 0.68f, 0.05f, 0.68f, 0.05f, 0.30f, 0.05f,
                0.30f, 0.05f, 0.12f, 0.22f, 0.12f, 0.22f, 0.12f, 0.78f,
                0.12f, 0.78f, 0.30f, 0.95f, 0.30f, 0.95f, 0.68f, 0.95f,
                0.68f, 0.95f, 0.88f, 0.84f
            };
        }

        // Called before ControlIconSetting.GetDataForJoystickController's device switch.
        // Leave the original lookup in charge on PC and for sticks / D-pad / unknown handles.
        public static ControlIconData Resolve(string handle)
        {
            if (!Pad.NativeDevice() || string.IsNullOrEmpty(handle)) return null;
            switch (handle)
            {
                case "Triangle": case "Action4": case "Y":
                    EnsureAtlas();
                    return s_Triangle;
                case "Circle": case "Action2": case "B":
                    EnsureAtlas();
                    return s_Circle;
                case "Cross": case "Action1": case "A":
                    EnsureAtlas();
                    return s_Cross;
                case "Square": case "Action3": case "X":
                    EnsureAtlas();
                    return s_Square;
                case "Left Bumper": case "Left Trigger": case "L1": case "L2":
                    EnsureAtlas();
                    return s_Left;
                case "Right Bumper": case "Right Trigger": case "R1": case "R2":
                    EnsureAtlas();
                    return s_Right;
                case "Start": case "Options": case "Menu":
                    EnsureAtlas();
                    return s_Start;
                case "Select": case "Back": case "Share": case "Create": case "View":
                    EnsureAtlas();
                    return s_Select;
                default:
                    return null;
            }
        }

        // Called from ControllerIcon.SetSprite right after targetImage.sprite is assigned.
        // Returns true when it handled a supersampled Vita glyph (setting logical 40-PPU sizeDelta
        // and normalized pivot); returns false for all other sprites so PC / non-Vita sprites stay on
        // the original code path untouched.
        public static bool ApplyImageLayout(Image targetImage)
        {
            if (s_Atlas == null || targetImage == null) return false;
            Sprite sprite = targetImage.sprite;
            if (sprite == null || !ReferenceEquals(sprite.texture, s_Atlas)) return false;
            RectTransform rt = targetImage.rectTransform;
            if (rt == null) return true;
            Vector2 rectSize = sprite.rect.size;
            Vector2 pivot = sprite.pivot;
            float ppu = sprite.pixelsPerUnit;
            float invScale = ppu > 0f ? (LogicalPpu / ppu) : 1f;
            rt.sizeDelta = new Vector2(rectSize.x * invScale, rectSize.y * invScale);
            if (rectSize.x > 0f && rectSize.y > 0f)
                rt.pivot = new Vector2(pivot.x / rectSize.x, pivot.y / rectSize.y);
            return true;
        }

        static void EnsureAtlas()
        {
            if (s_Atlas != null) return;

            var pixels = new Color32[AtlasWidth * AtlasHeight];
            // Atlas packing (256x128 = 128 KiB RGBA32, all 32 sprites preserving exact baseline
            // logical dimensions: Face 14x16, L/R 14x12, START 25x12, SELECT 29x12):
            //   Left  (x=0..114):  4 face rows x 4 frames of 28x32 at x=f*29, y=row*32
            //                      (1px horizontal gap between columns; internal transparent outer borders)
            //   Right (x=116..253): 5 strips of 24px height at y=1+strip*25 (1px gap between strips/cols):
            //     strips 0..3: SELECT[f](116,58)  START[f](175,50)  L[f](226,28)
            //     strip 4:     R[0](116,28) R[1](146,28) R[2](176,28) R[3](206,28)
            var triRects = new Rect[4];
            var cirRects = new Rect[4];
            var crsRects = new Rect[4];
            var sqrRects = new Rect[4];
            for (int f = 0; f < 4; ++f)
            {
                int rx = f * 29;
                triRects[f] = new Rect(rx, 0, 28, 32);
                cirRects[f] = new Rect(rx, 32, 28, 32);
                crsRects[f] = new Rect(rx, 64, 28, 32);
                sqrRects[f] = new Rect(rx, 96, 28, 32);
                DrawFace(pixels, rx, 0, 0, PalTriangle, f);
                DrawFace(pixels, rx, 32, 1, PalCircle, f);
                DrawFace(pixels, rx, 64, 2, PalCross, f);
                DrawFace(pixels, rx, 96, 3, PalSquare, f);
            }

            var selectRects = new Rect[]
            {
                new Rect(116, 1, 58, 24),
                new Rect(116, 26, 58, 24),
                new Rect(116, 51, 58, 24),
                new Rect(116, 76, 58, 24),
            };
            var startRects = new Rect[]
            {
                new Rect(175, 1, 50, 24),
                new Rect(175, 26, 50, 24),
                new Rect(175, 51, 50, 24),
                new Rect(175, 76, 50, 24),
            };
            var leftRects = new Rect[]
            {
                new Rect(226, 1, 28, 24),
                new Rect(226, 26, 28, 24),
                new Rect(226, 51, 28, 24),
                new Rect(226, 76, 28, 24),
            };
            var rightRects = new Rect[]
            {
                new Rect(116, 101, 28, 24),
                new Rect(146, 101, 28, 24),
                new Rect(176, 101, 28, 24),
                new Rect(206, 101, 28, 24),
            };

            for (int f = 0; f < 4; ++f)
            {
                DrawPill(pixels, (int)startRects[f].x, (int)startRects[f].y, "START", 25f, f);
                DrawPill(pixels, (int)selectRects[f].x, (int)selectRects[f].y, "SELECT", 29f, f);
                DrawShoulder(pixels, (int)leftRects[f].x, (int)leftRects[f].y, true, f);
                DrawShoulder(pixels, (int)rightRects[f].x, (int)rightRects[f].y, false, f);
            }

            var texture = new Texture2D(AtlasWidth, AtlasHeight, TextureFormat.RGBA32, false);
            texture.name = "VitaPadGlyphsAtlas";
            texture.hideFlags = HideFlags.HideAndDontSave;
            texture.filterMode = FilterMode.Bilinear;
            texture.wrapMode = TextureWrapMode.Clamp;
            texture.anisoLevel = 0;
            texture.SetPixels32(pixels);
            texture.Apply(false, true);
            s_Atlas = texture;

            s_Triangle = BuildIconData(texture, triRects, "VitaGlyph_Triangle");
            s_Circle = BuildIconData(texture, cirRects, "VitaGlyph_Circle");
            s_Cross = BuildIconData(texture, crsRects, "VitaGlyph_Cross");
            s_Square = BuildIconData(texture, sqrRects, "VitaGlyph_Square");
            s_Left = BuildIconData(texture, leftRects, "VitaGlyph_L");
            s_Right = BuildIconData(texture, rightRects, "VitaGlyph_R");
            s_Start = BuildIconData(texture, startRects, "VitaGlyph_START");
            s_Select = BuildIconData(texture, selectRects, "VitaGlyph_SELECT");
        }

        static ControlIconData BuildIconData(Texture2D atlas, Rect[] rects, string prefix)
        {
            var sprites = new Sprite[4];
            var pivot = new Vector2(0.5f, 0.5f);
            for (int i = 0; i < 4; ++i)
            {
                Sprite sp = Sprite.Create(atlas, rects[i], pivot, GlyphPpu);
                sp.name = prefix + "_" + i;
                sp.hideFlags = HideFlags.HideAndDontSave;
                sprites[i] = sp;
            }
            return new ControlIconData { sprite = sprites };
        }

        static float Clamp(float v, float lo, float hi)
        {
            return v < lo ? lo : (v > hi ? hi : v);
        }

        static float SmoothStep(float e0, float e1, float x)
        {
            float t = Clamp((x - e0) / (e1 - e0), 0f, 1f);
            return t * t * (3f - 2f * t);
        }

        static Rgb Blend(Rgb dst, Rgb src, float a)
        {
            float inv = 1f - a;
            return new Rgb(dst.R * inv + src.R * a, dst.G * inv + src.G * a, dst.B * inv + src.B * a);
        }

        static byte ToByte(float v)
        {
            int n = (int)(v + 0.5f);
            return n <= 0 ? (byte)0 : (n >= 255 ? (byte)255 : (byte)n);
        }

        static Color32 PackColor(Rgb c, float alpha)
        {
            return new Color32(ToByte(c.R), ToByte(c.G), ToByte(c.B), ToByte(alpha * 255f));
        }

        static float Hypot(float x, float y)
        {
            return Mathf.Sqrt(x * x + y * y);
        }

        static float SdRoundedBox(float px, float py, float cx, float cy, float hx, float hy, float r)
        {
            float qx = Mathf.Abs(px - cx) - (hx - r);
            float qy = Mathf.Abs(py - cy) - (hy - r);
            float mx = qx > 0f ? qx : 0f;
            float my = qy > 0f ? qy : 0f;
            float inner = qx > qy ? qx : qy;
            return Hypot(mx, my) + (inner < 0f ? inner : 0f) - r;
        }

        static float SdSegment(float px, float py, float ax, float ay, float bx, float by)
        {
            float pax = px - ax, pay = py - ay;
            float bax = bx - ax, bay = by - ay;
            float denom = bax * bax + bay * bay;
            float h = denom > 0f ? Clamp((pax * bax + pay * bay) / denom, 0f, 1f) : 0f;
            return Hypot(pax - bax * h, pay - bay * h);
        }

        static float SdTriangleOutline(float px, float py, float cx, float cy, float r)
        {
            const float yShift = 0.30f;
            float ax = cx, ay = cy - r * 1.08f + yShift;
            float bx = cx - r * 0.96f, by = cy + r * 0.68f + yShift;
            float dx = cx + r * 0.96f, dy = by;
            float d1 = SdSegment(px, py, ax, ay, bx, by);
            float d2 = SdSegment(px, py, bx, by, dx, dy);
            float d3 = SdSegment(px, py, dx, dy, ax, ay);
            float m = d1 < d2 ? d1 : d2;
            return m < d3 ? m : d3;
        }

        static float SdSquareOutline(float px, float py, float cx, float cy, float r)
        {
            float dx = Mathf.Abs(px - cx) - r;
            float dy = Mathf.Abs(py - cy) - r;
            float mx = dx > 0f ? dx : 0f;
            float my = dy > 0f ? dy : 0f;
            float inner = dx > dy ? dx : dy;
            return Mathf.Abs(Hypot(mx, my) + (inner < 0f ? inner : 0f));
        }

        static float[] LetterSegments(char ch)
        {
            switch (ch)
            {
                case 'L': return StrokeData.SegL;
                case 'R': return StrokeData.SegR;
                case 'S': return StrokeData.SegS;
                case 'T': return StrokeData.SegT;
                case 'A': return StrokeData.SegA;
                case 'E': return StrokeData.SegE;
                default: return StrokeData.SegC;
            }
        }

        static float SdLetter(float px, float py, char ch, float x0, float y0, float w, float h)
        {
            float[] segs = LetterSegments(ch);
            float best = 1e9f;
            for (int i = 0; i < segs.Length; i += 4)
            {
                float d = SdSegment(px, py, x0 + segs[i] * w, y0 + segs[i + 1] * h,
                    x0 + segs[i + 2] * w, y0 + segs[i + 3] * h);
                if (d < best) best = d;
            }
            return best;
        }

        static float SdShoulder(float px, float py, bool isLeft, float w, float yTop, float yBot)
        {
            float yStep = yTop + 1.5f;
            float dMain = SdRoundedBox(px, py, w * 0.5f, (yStep + yBot) * 0.5f, w * 0.5f - 0.6f, (yBot - yStep) * 0.5f, 2.0f);
            const float tabW = 5.4f;
            float cxTab = isLeft ? (0.6f + tabW * 0.5f) : (w - 0.6f - tabW * 0.5f);
            float tabBot = yBot - 1.2f;
            float dTab = SdRoundedBox(px, py, cxTab, (yTop + tabBot) * 0.5f, tabW * 0.5f, (tabBot - yTop) * 0.5f, 1.4f);
            return dMain < dTab ? dMain : dTab;
        }

        // kind: 0 = Triangle, 1 = Circle, 2 = Cross, 3 = Square
        static void DrawFace(Color32[] pixels, int rx, int ry, int kind, Palette pal, int frame)
        {
            const int rw = 14 * Supersample;
            const int rh = 16 * Supersample;
            const float invScale = 1f / Supersample;
            const float cx = 7.0f;
            const float rOuter = 6.25f;
            const float rimW = 1.05f;
            const float symHalf = 0.62f;
            const float aa = 0.55f / Supersample;

            bool pressed = frame == 1 || frame == 2;
            Rgb rimCol = pressed ? pal.RimLo : pal.RimHi;
            Rgb symCol = pressed ? pal.SymLo : pal.SymHi;
            Rgb faceCol = pressed ? FaceLo : FaceHi;
            float down = frame == 0 ? 0f : (frame == 2 ? 2f : 1f);
            float cyCap = 6.85f + down;
            const float cyBot = 8.85f;

            for (int py = 0; py < rh; ++py)
            {
                float ly = (py + 0.5f) * invScale;
                float cyClamped = Clamp(ly, cyCap, cyBot);
                int rowOff = (ry + (rh - 1 - py)) * AtlasWidth + rx;
                for (int px = 0; px < rw; ++px)
                {
                    float lx = (px + 0.5f) * invScale;
                    float dBody = Hypot(lx - cx, ly - cyClamped) - rOuter;
                    float dCapIn = Hypot(lx - cx, ly - cyCap) - (rOuter - rimW);
                    float dBodyIn = dBody + rimW;

                    float outerA = 1f - SmoothStep(-aa, aa, dBody);
                    float inBody = 1f - SmoothStep(-aa, aa, dBodyIn);
                    float inCap = 1f - SmoothStep(-aa, aa, dCapIn);

                    Rgb interior = Blend(pal.Bevel, faceCol, inCap);
                    float dSym;
                    if (kind == 0)
                        dSym = SdTriangleOutline(lx, ly, cx, cyCap, 3.35f) - symHalf;
                    else if (kind == 1)
                        dSym = Mathf.Abs(Hypot(lx - cx, ly - cyCap) - 3.05f) - symHalf;
                    else if (kind == 2)
                    {
                        const float cr = 2.70f;
                        float d1 = SdSegment(lx, ly, cx - cr, cyCap - cr, cx + cr, cyCap + cr);
                        float d2 = SdSegment(lx, ly, cx + cr, cyCap - cr, cx - cr, cyCap + cr);
                        dSym = (d1 < d2 ? d1 : d2) - symHalf;
                    }
                    else
                        dSym = SdSquareOutline(lx, ly, cx, cyCap, 2.75f) - symHalf;

                    float symA = (1f - SmoothStep(-aa, aa, dSym)) * inCap;
                    interior = Blend(interior, symCol, symA);
                    // Outside transparent pixels carry rimCol RGB so bilinear never halos dark or white.
                    Rgb col = Blend(rimCol, interior, inBody);
                    pixels[rowOff + px] = PackColor(col, outerA);
                }
            }
        }

        static void DrawShoulder(Color32[] pixels, int rx, int ry, bool isLeft, int frame)
        {
            const float lw = 14f, lh = 12f;
            const int rw = 14 * Supersample;
            const int rh = 12 * Supersample;
            const float invScale = 1f / Supersample;
            const float rimW = 1.00f;
            const float aa = 0.55f / Supersample;

            bool pressed = frame == 1 || frame == 2;
            Rgb rimCol = pressed ? PalRed.RimLo : PalRed.RimHi;
            Rgb inkCol = pressed ? PalRed.SymLo : PalRed.SymHi;
            Rgb faceCol = pressed ? FaceLo : FaceHi;
            float down = frame == 0 ? 0f : (frame == 2 ? 1.5f : 0.75f);

            float yTop = 0.65f + down;
            const float yBot = lh - 0.65f;
            float yCapBot = yBot - (1.4f - down * 0.9f);

            const float chW = 4.0f, chH = 4.4f;
            float x0 = (lw - chW) * 0.5f + (isLeft ? -0.25f : 0.25f);
            float y0 = (yTop + 1.5f + yCapBot) * 0.5f - chH * 0.5f;
            const float strokeHalf = 0.56f;
            char ch = isLeft ? 'L' : 'R';

            for (int py = 0; py < rh; ++py)
            {
                float ly = (py + 0.5f) * invScale;
                int rowOff = (ry + (rh - 1 - py)) * AtlasWidth + rx;
                for (int px = 0; px < rw; ++px)
                {
                    float lx = (px + 0.5f) * invScale;
                    float dBody = SdShoulder(lx, ly, isLeft, lw, yTop, yBot);
                    float dCapIn = SdShoulder(lx, ly, isLeft, lw, yTop, yCapBot) + rimW;
                    float dBodyIn = dBody + rimW;

                    float outerA = 1f - SmoothStep(-aa, aa, dBody);
                    float inBody = 1f - SmoothStep(-aa, aa, dBodyIn);
                    float inCap = 1f - SmoothStep(-aa, aa, dCapIn);

                    Rgb interior = Blend(PalRed.Bevel, faceCol, inCap);
                    float dLet = SdLetter(lx, ly, ch, x0, y0, chW, chH) - strokeHalf;
                    float letA = (1f - SmoothStep(-aa, aa, dLet)) * inCap;
                    interior = Blend(interior, inkCol, letA);
                    Rgb col = Blend(rimCol, interior, inBody);
                    pixels[rowOff + px] = PackColor(col, outerA);
                }
            }
        }

        static void DrawPill(Color32[] pixels, int rx, int ry, string label, float lw, int frame)
        {
            const float lh = 12f;
            int rw = (int)lw * Supersample;
            const int rh = 12 * Supersample;
            const float invScale = 1f / Supersample;
            const float rimW = 0.95f;
            const float aa = 0.55f / Supersample;

            bool pressed = frame == 1 || frame == 2;
            Rgb rimCol = pressed ? PalRed.RimLo : PalRed.RimHi;
            Rgb inkCol = pressed ? PalRed.SymLo : PalRed.SymHi;
            Rgb faceCol = pressed ? FaceLo : FaceHi;
            float down = frame == 0 ? 0f : (frame == 2 ? 1.5f : 0.75f);

            float cx = lw * 0.5f;
            float hx = lw * 0.5f - 0.6f;
            float yTop = 0.70f + down;
            const float yBot = lh - 0.65f;
            float yCapBot = yBot - (1.3f - down * 0.85f);
            float cyBody = (yTop + yBot) * 0.5f;
            float hyBody = (yBot - yTop) * 0.5f;
            float cyCap = (yTop + yCapBot) * 0.5f;
            float hyCap = (yCapBot - yTop) * 0.5f;
            float rad = hyCap < 3.6f ? hyCap : 3.6f;

            int n = label.Length;
            float chW = n == 5 ? 3.05f : 2.95f;
            float gap = n == 5 ? 0.90f : 0.85f;
            float totalW = n * chW + (n - 1) * gap;
            float xStart = (lw - totalW) * 0.5f;
            const float chH = 4.4f;
            float yStart = cyCap - chH * 0.5f;
            const float strokeHalf = 0.45f;

            for (int py = 0; py < rh; ++py)
            {
                float ly = (py + 0.5f) * invScale;
                int rowOff = (ry + (rh - 1 - py)) * AtlasWidth + rx;
                for (int px = 0; px < rw; ++px)
                {
                    float lx = (px + 0.5f) * invScale;
                    float dBody = SdRoundedBox(lx, ly, cx, cyBody, hx, hyBody, rad);
                    float dCapIn = SdRoundedBox(lx, ly, cx, cyCap, hx, hyCap, rad) + rimW;
                    float dBodyIn = dBody + rimW;

                    float outerA = 1f - SmoothStep(-aa, aa, dBody);
                    float inBody = 1f - SmoothStep(-aa, aa, dBodyIn);
                    float inCap = 1f - SmoothStep(-aa, aa, dCapIn);

                    Rgb interior = Blend(PalRed.Bevel, faceCol, inCap);
                    float dLet = 1e9f;
                    for (int idx = 0; idx < n; ++idx)
                    {
                        float lx0 = xStart + idx * (chW + gap);
                        if (lx >= lx0 - 1.2f && lx <= lx0 + chW + 1.2f)
                        {
                            float d = SdLetter(lx, ly, label[idx], lx0, yStart, chW, chH);
                            if (d < dLet) dLet = d;
                        }
                    }
                    float letA = (1f - SmoothStep(-aa, aa, dLet - strokeHalf)) * inCap;
                    interior = Blend(interior, inkCol, letA);
                    Rgb col = Blend(rimCol, interior, inBody);
                    pixels[rowOff + px] = PackColor(col, outerA);
                }
            }
        }
    }
}
