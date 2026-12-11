// The Vita has one shoulder on each side and horizontal START / SELECT keys.
// Rubinite's ControllerIcon sizes both its Image and pivot from the sprite. Its original
// 9-pixel-wide Share / Options frames cannot hold these labels. Keep the four press
// phases and the game's 40 pixels per unit for SpriteRenderer prompts as well.
using UnityEngine;

namespace RubCompat
{
    public static class VitaPadGlyphs
    {
        static ControlIconData start, select, left, right;

        // Called before ControlIconSetting.GetDataForJoystickController's device switch.
        // Leave the original lookup in charge of all other devices and buttons.
        public static ControlIconData Resolve(string handle)
        {
            if (!Pad.NativeDevice()) return null;
            switch (handle)
            {
                case "Start": case "Options": case "Menu":
                    return start ?? (start = Make("START"));
                case "Select": case "Back": case "Share": case "Create": case "View":
                    return select ?? (select = Make("SELECT"));
                case "Left Bumper": case "Left Trigger": case "L1": case "L2":
                    return left ?? (left = Make("L"));
                case "Right Bumper": case "Right Trigger": case "R1": case "R2":
                    return right ?? (right = Make("R"));
                default: return null;
            }
        }

        // A 3x5 alphabet for the two long keys, and larger shoulder legends.
        static string[] Legend(string label)
        {
            switch (label)
            {
                case "START": return new[] {
                    "### ### .#. ##. ###",
                    "#.. .#. #.# #.# .#.",
                    "### .#. ### ##. .#.",
                    "..# .#. #.# #.# .#.",
                    "### .#. #.# #.# .#." };
                case "SELECT": return new[] {
                    "### ### #.. ### .## ###",
                    "#.. #.. #.. #.. #.. .#.",
                    "### ##. #.. ##. #.. .#.",
                    "..# #.. #.. #.. #.. .#.",
                    "### ### ### ### .## .#." };
                case "L": return new[] { "##...", "##...", "##...", "##...", "##...", "#####" };
                default: return new[] { "####.", "##..#", "##..#", "####.", "##.#.", "##..#" };
            }
        }

        static ControlIconData Make(string label)
        {
            string[] art = Legend(label);
            bool shoulder = label.Length == 1;
            int width = shoulder ? 14 : art[0].Length + 6;
            const int height = 12;
            // Put each frame in its own 16-row strip of one point-filtered texture.
            const int stride = 32;
            var pixels = new Color32[stride * 64];
            for (int frame = 0; frame < 4; ++frame)
            {
                int down = frame == 3 ? 1 : frame;
                int top = frame * 16 + height - 1 - down;
                var rim = new Color32(249, 65, 65, 255);
                var ink = new Color32(255, 232, 232, 255);
                if (frame == 1 || frame == 2)
                {
                    rim = new Color32(181, 36, 36, 255);
                    ink = new Color32(198, 155, 155, 255);
                }
                var face = new Color32(19, 19, 19, 255);
                var edge = new Color32(83, 24, 31, 255);
                // Rounded ends for the small keys, a raised outside corner for L and R.
                for (int y = 0; y < height - down; ++y)
                {
                    int d = Mathf.Min(y, 9 - y);
                    int inset = d <= 0 ? (shoulder ? 1 : 3) : d == 1 ? 1 : 0;
                    for (int x = inset; x < width - inset; ++x)
                    {
                        int outer = label == "L" ? x : width - x - 1;
                        if (shoulder && y == 0 && outer > 5) continue;
                        bool outline = d == 0 || x == inset || x == width - inset - 1 ||
                            (shoulder && y == 1 && outer > 5);
                        pixels[(top - y) * stride + x] = y > 9 ? edge : outline ? rim : face;
                    }
                }
                int x0 = (width - art[0].Length + 1) / 2;
                for (int y = 0; y < art.Length; ++y)
                    for (int x = 0; x < art[y].Length; ++x)
                        if (art[y][x] == '#') pixels[(top - y - 2) * stride + x0 + x] = ink;
            }
            var texture = new Texture2D(stride, 64, TextureFormat.RGBA32, false);
            texture.filterMode = FilterMode.Point;
            texture.SetPixels32(pixels);
            texture.Apply(false, true);
            var sprites = new Sprite[4];
            for (int i = 0; i < sprites.Length; ++i)
                sprites[i] = Sprite.Create(texture, new Rect(0, i * 16, width, height), new Vector2(.5f, .5f), 40f);
            return new ControlIconData { sprite = sprites };
        }
    }
}
