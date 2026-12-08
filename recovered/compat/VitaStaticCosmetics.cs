// PS Vita static-cosmetic script cuts for Rubinite on Radical (C# 5, zero reflection, Vita-only defaults).
// Keeps gameplay, hitboxes, hazards, attack telegraphs, and PC behavior completely untouched while cutting
// per-frame script dispatch overhead on PS Vita for purely cosmetic behaviours:
//   - BrokenExplosion: parks enabled unbroken props after Start() until Broken() commits, waking only props
//     parked by this pass (never reviving props disabled by the game itself).
//   - ParallaxObject: moves non-InfinityArea layers onto a single Camera.onPreCull hub that skips all work
//     when Camera.main and its position are unchanged and re-evaluates exact parallax positions on any camera
//     movement, camera swap, bounds change, or scene load.
//   - BlendModes.BlendModeEffect: freezes LateUpdate polling only on verified static decorative scene-art
//     SpriteRenderer lights (explicit allowlist + actor/attack/hazard/pool/UI/Animator denylist).
//
// Environment variables (both RUBINITE_* and RADICAL_GAME_* accepted):
//   RUBINITE_STATIC_COSMETICS = 1|0  Master switch (Vita default 1, PC default 0)
//   RUBINITE_STATIC_BROKEN    = 1|0  Park unbroken BrokenExplosion until Broken() commits (default: master)
//   RUBINITE_STATIC_PARALLAX  = 1|0  Drive non-InfinityArea ParallaxObject via Camera.onPreCull hub (default: master)
//   RUBINITE_STATIC_BLENDMODE = 1|0  Freeze verified decorative BlendModeEffect after first LateUpdate (default: master)

using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public static class VitaStaticCosmetics
    {
        // Public feature flags checked in Cecil-injected IL BEFORE evaluating any arguments,
        // so PC default builds (all false) take the original paths with zero extra probes.
        public static bool s_BrokenOn;
        public static bool s_ParallaxOn;
        public static bool s_BlendModeOn;

        static bool s_Installed;
        static bool s_IsVita;

        // BrokenExplosion instance IDs explicitly parked by this pass (cleared on scene load).
        static readonly HashSet<int> s_ParkedBroken = new HashSet<int>();

        // ParallaxObject central hub state (only active when s_ParallaxOn is true).
        struct ParallaxEntry
        {
            public ParallaxObject Obj;
            public Transform Tr;
        }
        static readonly List<ParallaxEntry> s_Parallax = new List<ParallaxEntry>();
        static readonly HashSet<int> s_ParallaxTrackedIds = new HashSet<int>();
        static readonly HashSet<int> s_InfinityParallaxIds = new HashSet<int>();
        static Camera s_LastCam;
        static Vector3 s_LastCamPos;
        static int s_ParallaxFrame = -1;
        static bool s_ParallaxDirty;

        // BlendModeEffect instances already rejected by the decorative allowlist (avoid re-walking parents).
        static readonly HashSet<int> s_BlendModeRejected = new HashSet<int>();

        static readonly string[] DeniedHierarchyTokens =
        {
            "(clone)",
            "objectpool",
            "pool",
            "enemy",
            "boss",
            "player",
            "attack",
            "atk",
            "hazard",
            "projectile",
            "bullet",
            "hurt",
            "telegraph",
            "warning",
            "mask",
            "trigger",
            "hitbox",
            "damage",
            "phase",
        };

        static string GetEnv(string rubName, string radName)
        {
            string v = Environment.GetEnvironmentVariable(rubName);
            if (!string.IsNullOrEmpty(v)) return v;
            v = Environment.GetEnvironmentVariable(radName);
            return string.IsNullOrEmpty(v) ? null : v;
        }

        static bool ParseBool(string raw, bool def)
        {
            if (string.IsNullOrEmpty(raw)) return def;
            raw = raw.Trim().ToLowerInvariant();
            if (raw == "1" || raw == "true" || raw == "on" || raw == "yes") return true;
            if (raw == "0" || raw == "false" || raw == "off" || raw == "no") return false;
            return def;
        }

        static bool DetectVita()
        {
            try
            {
                return string.Equals(Radical.Runtime.Target(), "vita", StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            s_IsVita = DetectVita();

            bool master = ParseBool(GetEnv("RUBINITE_STATIC_COSMETICS", "RADICAL_GAME_STATIC_COSMETICS"), s_IsVita);
            s_BrokenOn = ParseBool(GetEnv("RUBINITE_STATIC_BROKEN", "RADICAL_GAME_STATIC_BROKEN"), master);
            s_ParallaxOn = ParseBool(GetEnv("RUBINITE_STATIC_PARALLAX", "RADICAL_GAME_STATIC_PARALLAX"), master);
            s_BlendModeOn = ParseBool(GetEnv("RUBINITE_STATIC_BLENDMODE", "RADICAL_GAME_STATIC_BLENDMODE"), master);

            if (!s_BrokenOn && !s_ParallaxOn && !s_BlendModeOn)
                return;

            SceneManager.sceneLoaded += OnSceneLoaded;
            if (s_ParallaxOn)
                Camera.onPreCull += OnParallaxPreCull;

            Debug.Log("RUB_STATIC_COSMETICS target=" + (s_IsVita ? "vita" : "pc") +
                      " broken=" + (s_BrokenOn ? 1 : 0) +
                      " parallax=" + (s_ParallaxOn ? 1 : 0) +
                      " blendmode=" + (s_BlendModeOn ? 1 : 0));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (s_ParkedBroken.Count > 0)
                s_ParkedBroken.Clear();
            if (s_BlendModeRejected.Count > 0)
                s_BlendModeRejected.Clear();
            if (s_ParallaxOn)
            {
                for (int i = s_Parallax.Count - 1; i >= 0; i--)
                {
                    if (s_Parallax[i].Obj == null)
                    {
                        int last = s_Parallax.Count - 1;
                        s_Parallax[i] = s_Parallax[last];
                        s_Parallax.RemoveAt(last);
                    }
                }
                s_ParallaxTrackedIds.Clear();
                for (int i = 0; i < s_Parallax.Count; i++)
                    s_ParallaxTrackedIds.Add(s_Parallax[i].Obj.GetInstanceID());
                s_InfinityParallaxIds.Clear();
                s_LastCam = null;
                s_ParallaxDirty = true;
            }
        }

        // BrokenExplosion.Start(): park enabled unbroken props until Broken(Vector2) commits.
        // If Broken() already ran before Start() (isBroken == true), or the game itself disabled
        // the component (self.enabled == false), leave it untouched and unrecorded.
        public static void OnBrokenStart(Behaviour self, bool isBroken, GameObject brokenPartsPoint)
        {
            if (!s_BrokenOn || self == null || !self.enabled || isBroken) return;
            if (brokenPartsPoint != null && brokenPartsPoint.activeSelf) return;
            s_ParkedBroken.Add(self.GetInstanceID());
            self.enabled = false;
        }

        // BrokenExplosion.Broken(Vector2) post-commit epilogue: wake ONLY props that this pass parked.
        // Never revives props disabled by the game itself, and never runs on the early `if (isBroken) return`.
        public static void OnBrokenCommitted(Behaviour self)
        {
            if (!s_BrokenOn || self == null) return;
            if (s_ParkedBroken.Remove(self.GetInstanceID()) && !self.enabled)
                self.enabled = true;
        }

        // ParallaxObject.LateUpdate(): move non-InfinityArea layers onto the single Camera.onPreCull hub.
        // InfinityArea layers stay on their own LateUpdate because InfinityArea mutates originPos/pivot directly.
        public static void RegisterParallax(ParallaxObject self)
        {
            if (!s_ParallaxOn || self == null || !self.enabled) return;
            int id = self.GetInstanceID();
            if (s_InfinityParallaxIds.Contains(id)) return;
            if (self.GetComponentInParent<InfinityArea>() != null)
            {
                s_InfinityParallaxIds.Add(id);
                return;
            }
            if (s_ParallaxTrackedIds.Add(id))
            {
                s_Parallax.Add(new ParallaxEntry { Obj = self, Tr = self.transform });
                s_ParallaxDirty = true;
            }
            self.enabled = false;
        }

        static void OnParallaxPreCull(Camera cam)
        {
            if (!s_ParallaxOn || s_Parallax.Count == 0) return;
            int frame = Time.frameCount;
            if (frame == s_ParallaxFrame) return;
            s_ParallaxFrame = frame;

            Camera main = Camera.main;
            if (main == null) return;
            Vector3 camPos = main.transform.position;
            if (!s_ParallaxDirty && main == s_LastCam && camPos == s_LastCamPos)
                return;

            s_LastCam = main;
            s_LastCamPos = camPos;
            s_ParallaxDirty = false;

            for (int i = s_Parallax.Count - 1; i >= 0; i--)
            {
                ParallaxEntry e = s_Parallax[i];
                ParallaxObject p = e.Obj;
                if (p == null)
                {
                    int last = s_Parallax.Count - 1;
                    s_Parallax[i] = s_Parallax[last];
                    s_Parallax.RemoveAt(last);
                    continue;
                }
                Vector3 v1 = camPos;
                if (p.useCameraMaxY && camPos.y > p.cameraMaxY)
                    v1.y = p.cameraMaxY;
                Vector3 v2 = (v1 - p.pivot) * p.z / 10f;
                Vector3 pos;
                if ((double)(10f - p.parallaxScale.x * p.z) < 0.01)
                    pos = p.originPos + new Vector3(camPos.x, p.parallaxScale.y * v2.y, v2.z);
                else
                    pos = p.originPos + new Vector3(p.parallaxScale.x * v2.x, p.parallaxScale.y * v2.y, v2.z);
                e.Tr.position = new Vector3(pos.x, pos.y, p.z) + p.offset;
            }
        }

        static bool ContainsIgnoreCase(string text, string part)
        {
            return !string.IsNullOrEmpty(text) && text.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        static bool HasDeniedToken(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            for (int i = 0; i < DeniedHierarchyTokens.Length; i++)
            {
                if (name.IndexOf(DeniedHierarchyTokens[i], StringComparison.OrdinalIgnoreCase) >= 0)
                    return true;
            }
            return false;
        }

        static bool IsDecorativeLightName(string name)
        {
            return ContainsIgnoreCase(name, "light") ||
                   ContainsIgnoreCase(name, "glow") ||
                   ContainsIgnoreCase(name, "rainbow") ||
                   ContainsIgnoreCase(name, "stainedglass") ||
                   ContainsIgnoreCase(name, "waterwave");
        }

        static bool IsStaticDecorativeBlendMode(Behaviour self)
        {
            GameObject go = self.gameObject;
            if (go.layer == 5) return false; // UI layer
            SpriteRenderer sr = self.GetComponent<SpriteRenderer>();
            if (sr == null) return false;
            string sl = sr.sortingLayerName;
            if (sl != "Near" && sl != "Background" && sl != "Far") return false;
            if (self.GetComponentInChildren<Collider2D>(true) != null) return false;

            bool hasArtAncestor = false;
            bool hasLightGroup = false;
            bool selfLightNamed = IsDecorativeLightName(go.name);

            for (Transform t = self.transform; t != null; t = t.parent)
            {
                if (t.GetComponent<Collider2D>() != null ||
                    t.GetComponent<Animator>() != null ||
                    t.GetComponent<Canvas>() != null ||
                    t.GetComponent<Camera>() != null ||
                    t.GetComponent<EnemyCoreBase>() != null ||
                    t.GetComponent<PlayerCore>() != null ||
                    t.GetComponent<HurtFxGrabApplier>() != null ||
                    t.GetComponent<Combustion_Debuff>() != null)
                    return false;

                string n = t.name;
                bool isArtRoot = !string.IsNullOrEmpty(n) && n.EndsWith("_Art", StringComparison.OrdinalIgnoreCase);
                if (isArtRoot)
                {
                    hasArtAncestor = true;
                }
                else
                {
                    if (HasDeniedToken(n)) return false;
                    if (string.Equals(n, "Lights", StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(n, "Light", StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(n, "Window", StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(n, "Sombra", StringComparison.OrdinalIgnoreCase))
                        hasLightGroup = true;
                }
            }

            return hasArtAncestor && (hasLightGroup || selfLightNamed);
        }

        // BlendModes.BlendModeEffect.LateUpdate(): freeze LateUpdate polling only on verified
        // static decorative scene-art SpriteRenderer lights (never actors, attacks, hazards,
        // projectiles, pooled FX, animated objects, or UI graphics).
        public static void AfterBlendModeLateUpdate(Behaviour self, bool skippingRender, bool isUiGraphic)
        {
            if (!s_BlendModeOn || self == null || !self.enabled || skippingRender || isUiGraphic) return;
            int id = self.GetInstanceID();
            if (s_BlendModeRejected.Contains(id)) return;
            if (!IsStaticDecorativeBlendMode(self))
            {
                s_BlendModeRejected.Add(id);
                return;
            }
            self.enabled = false;
        }
    }
}
