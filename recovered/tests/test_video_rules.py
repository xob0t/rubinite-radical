"""videos.tsv, as tools/video/video_rules.py writes it and recovered/compat/RubVideo.cs reads it."""

import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "recovered" / "tests"))
sys.path.insert(0, str(REPO / "tools" / "video"))
sys.path.insert(0, str(REPO / "scripts" / "vita"))
from _helpers import find_csc  # noqa: E402
import video_rules  # noqa: E402

TABLE = {
    "step": video_rules.DEFAULT_STEP,
    "clips": {
        "IntroClip": {"length": 12.0, "frameRate": 60.0, "stills": ["IntroClip.rvid"], "stillCount": 144},
        "LegacyClip": {"length": 4.0, "frameRate": 60.0, "stills": ["LegacyClip/001.jpg", "LegacyClip/002.jpg"]},
        "NoStills": {"length": 4.5, "frameRate": 30.0, "stills": [], "stillCount": 0},
    },
    "players": [
        {"buildIndex": 2, "path": "VideoPlayer", "clip": "IntroClip", "renderMode": 0, "targetCamera": "MainCamera",
         "playOnAwake": True, "looping": False, "timeUpdateMode": 2, "playbackSpeed": 1.0, "skipOnDrop": False},
        {"buildIndex": -1, "path": "Window/Video", "renderMode": 2, "targetTexture": "FoucsTutorial",
         "playOnAwake": True, "looping": True, "timeUpdateMode": 2, "playbackSpeed": 1.0, "skipOnDrop": True},
    ],
}


class VideosTsvTest(unittest.TestCase):
    def setUp(self):
        self.lines = [line.split("\t") for line in video_rules.tsv(TABLE).splitlines()]

    def test_defaults_are_dense_tutorial_rate(self):
        """Tutorial loops default to ~12 fps at Vita's 360px display width (not the old 0.5 fps slideshow)."""
        self.assertLessEqual(video_rules.DEFAULT_STEP, 0.1)
        self.assertGreater(video_rules.DEFAULT_STEP, 0.05)
        self.assertEqual(video_rules.DEFAULT_WIDTH, 360)

    def test_records(self):
        self.assertEqual(self.lines[0], ["step", str(round(video_rules.DEFAULT_STEP, 6))])
        clips = {f[1]: f for f in self.lines if f[0] == "clip"}
        self.assertEqual(clips["IntroClip"], ["clip", "IntroClip", "12.0", "IntroClip.rvid", "60.0"])
        self.assertEqual(clips["LegacyClip"], ["clip", "LegacyClip", "4.0", "LegacyClip/001.jpg,LegacyClip/002.jpg", "60.0"])
        # A clip without stills (no ffmpeg) keeps its length and frame rate: RubVideo's timing needs those.
        self.assertEqual(clips["NoStills"], ["clip", "NoStills", "4.5", "", "30.0"])
        players = [f for f in self.lines if f[0] == "player"]
        self.assertEqual(players[0], ["player", "2", "VideoPlayer", "IntroClip", "0", "-", "MainCamera", "1", "0", "2",
                                      "1.0", "0"])
        self.assertEqual(players[1], ["player", "-1", "Window/Video", "-", "2", "FoucsTutorial", "-", "1", "1", "2",
                                      "1.0", "1"])

    def test_pack_rvid_roundtrip(self):
        """pack_rvid writes the RVID header, offset/size table, and exact frame payloads."""
        frames = [b"\xff\xd8frame0\xff\xd9", b"\xff\xd8frame1-longer\xff\xd9", b"\xff\xd8f2\xff\xd9"]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            paths = []
            for i, data in enumerate(frames):
                f = p / f"{i + 1:05d}.jpg"
                f.write_bytes(data)
                paths.append(f)
            archive = p / "clip.rvid"
            self.assertEqual(video_rules.pack_rvid(paths, archive), len(frames))
            raw = archive.read_bytes()
            magic, count = struct.unpack_from("<4sI", raw, 0)
            self.assertEqual(magic, b"RVID")
            self.assertEqual(count, len(frames))
            for i, expected in enumerate(frames):
                off, size = struct.unpack_from("<II", raw, 8 + i * 8)
                self.assertEqual(raw[off:off + size], expected)

    def test_demo_scene_skipped(self):
        """DemoEnd (build index 13) and its launch trailer are demo-only and excluded from export."""
        self.assertIn(13, video_rules.SKIP_BUILD_INDICES)
        self.assertNotIn(2, video_rules.SKIP_BUILD_INDICES)
        self.assertIn("Rubinite_Official Launch Trailer", video_rules.SKIP_CLIP_NAMES)

    def test_first_frame_aligned_to_time_zero(self):
        """extract_frames samples at 0, step, 2*step... so still 0 is source frame 0 (never leading time 0)."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not installed")
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            src = p / "src"
            src.mkdir()
            # 12 frames at 60 fps (0.20 s): distinct grayscale luma per frame (frame 0 = 10, frame 5 = 110, frame 10 = 210)
            for i in range(12):
                v = 10 + i * 20
                Image.new("RGB", (32, 32), (v, v, v)).save(src / f"{i:04d}.png")
            movie = p / "clip.webm"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-framerate", "60", "-i", str(src / "%04d.png"),
                            "-c:v", "libvpx", "-b:v", "2M", str(movie)], check=True)
            data_dir = p / "data"
            data_dir.mkdir()
            res = data_dir / "test.resource"
            raw_webm = movie.read_bytes()
            res.write_bytes(raw_webm)
            out_dir = p / "out"
            out_dir.mkdir()
            clip = {"name": "SyncTest", "frameRate": 60.0, "frameCount": 12,
                    "source": res.name, "offset": 0, "size": len(raw_webm)}
            _, stills, count = video_rules.extract_frames(data_dir, clip, out_dir,
                                                          video_rules.DEFAULT_STEP, 32, 2, ffmpeg)
            self.assertEqual(stills, ["SyncTest.rvid"])
            self.assertGreaterEqual(count, 2)
            raw = (out_dir / "SyncTest.rvid").read_bytes()
            off0, sz0 = struct.unpack_from("<II", raw, 8)
            off1, sz1 = struct.unpack_from("<II", raw, 16)
            import io
            f0 = Image.open(io.BytesIO(raw[off0:off0 + sz0])).getpixel((16, 16))[0]
            f1 = Image.open(io.BytesIO(raw[off1:off1 + sz1])).getpixel((16, 16))[0]
            # Source frame 0 has luma 10 (old round=down gave frame 4/5 = luma 90..110); frame 5 has luma 110.
            self.assertLess(abs(f0 - 10), 20, f"expected still 0 to be source frame 0 (luma ~10), got {f0}")
            self.assertLess(abs(f1 - 110), 25, f"expected still 1 to be source frame 5 (luma ~110), got {f1}")

    def test_stage_video_stills_ignores_unreferenced_stale_files(self):
        """stage_data.video_stills stages only videos.tsv and files referenced by its clip records."""
        import stage_data
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "LiveClip.rvid").write_bytes(b"RVID")
            (p / "StaleClip.rvid").write_bytes(b"RVID")
            stale_dir = p / "OldLoose"
            stale_dir.mkdir()
            (stale_dir / "001.jpg").write_bytes(b"\xff\xd8")
            tsv = video_rules.tsv({
                "step": video_rules.DEFAULT_STEP,
                "clips": {
                    "LiveClip": {"length": 2.0, "frameRate": 60.0, "stills": ["LiveClip.rvid"]},
                    "FailedClip": {"length": 2.0, "frameRate": 60.0, "stills": []},
                },
                "players": [],
            })
            (p / "videos.tsv").write_text(tsv, encoding="utf-8")
            staged = [name for _, name in stage_data.video_stills(p)]
            self.assertEqual(staged, [
                f"{stage_data.VIDEO_STILLS_NAME}/videos.tsv",
                f"{stage_data.VIDEO_STILLS_NAME}/LiveClip.rvid",
            ])

    def test_field_counts_match_rubvideo(self):
        """RubVideo.LoadTable reads a record only with at least as many fields as these."""
        src = (REPO / "recovered" / "compat" / "RubVideo.cs").read_text(encoding="utf-8")
        need = {kind: int(n) for n, kind in re.findall(r'f\.Length >= (\d+) && f\[0\] == "(\w+)"', src)}
        self.assertEqual(set(need), {"step", "clip", "player"})
        for f in self.lines:
            self.assertGreaterEqual(len(f), need[f[0]], f)
            self.assertEqual(len(f), {"step": 2, "clip": 5, "player": 12}[f[0]], f)

    def test_collect_streams_files_and_resolves_cross_file_pptrs(self):
        """collect() disposes each UnityPy env before loading the next and resolves cross-file VideoClip/RT/Camera."""
        from types import SimpleNamespace
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            for name in ("level0", "level1", "sharedassets0.assets", "resources.assets"):
                (data_dir / name).write_bytes(b"fake")

            open_now = set()
            peak_open = 0

            def _obj(pid, type_name, tt):
                return SimpleNamespace(path_id=pid, type=SimpleNamespace(name=type_name), read_typetree=lambda: tt)

            files_data = {
                "level0": (
                    {
                        1: _obj(1, "GameObject", {"m_Name": "PlayerGO", "m_Component": [{"component": {"m_PathID": 2}}]}),
                        2: _obj(2, "Transform", {"m_Father": {"m_PathID": 0}, "m_GameObject": {"m_PathID": 1}}),
                        3: _obj(3, "VideoPlayer", {
                            "m_GameObject": {"m_PathID": 1},
                            "m_RenderMode": 2,
                            "m_PlayOnAwake": True,
                            "m_Looping": True,
                            "m_TimeUpdateMode": 2,
                            "m_PlaybackSpeed": 1.0,
                            "m_SkipOnDrop": True,
                            "m_VideoClip": {"m_FileID": 1, "m_PathID": 10},
                            "m_TargetTexture": {"m_FileID": 2, "m_PathID": 20},
                            "m_TargetCamera": {"m_FileID": 1, "m_PathID": 30},
                        }),
                    },
                    ["sharedassets0.assets", "resources.assets"],
                ),
                "level1": ({}, []),
                "sharedassets0.assets": (
                    {
                        10: _obj(10, "VideoClip", {
                            "m_Name": "Clip0",
                            "m_FrameRate": 60.0,
                            "m_FrameCount": 120,
                            "Width": 1280,
                            "Height": 720,
                            "m_ExternalResources": {"m_Source": "sharedassets0.resource", "m_Offset": 16, "m_Size": 512},
                        }),
                        30: _obj(30, "Camera", {"m_GameObject": {"m_PathID": 31}}),
                        31: _obj(31, "GameObject", {"m_Name": "MainCam", "m_Component": [{"component": {"m_PathID": 32}}]}),
                        32: _obj(32, "Transform", {"m_Father": {"m_PathID": 0}, "m_GameObject": {"m_PathID": 31}}),
                    },
                    [],
                ),
                "resources.assets": (
                    {20: _obj(20, "RenderTexture", {"m_Name": "TutorialRT"})},
                    [],
                ),
            }

            def fake_load(path_str):
                nonlocal peak_open
                fname = Path(path_str).name
                open_now.add(fname)
                peak_open = max(peak_open, len(open_now))
                objs, exts = files_data[fname]
                sf = SimpleNamespace(
                    objects=objs,
                    externals=[SimpleNamespace(path=e) for e in exts],
                    reader=SimpleNamespace(dispose=lambda n=fname: open_now.discard(n)),
                )
                return SimpleNamespace(files={fname: sf})

            with mock.patch("UnityPy.load", side_effect=fake_load):
                clips, players = video_rules.collect(data_dir)

            self.assertEqual(peak_open, 1)
            self.assertEqual(open_now, set())
            self.assertEqual(list(clips.keys()), [("sharedassets0.assets", 10)])
            self.assertEqual(len(players), 1)
            self.assertEqual(players[0]["path"], "PlayerGO")
            self.assertEqual(players[0]["clipKey"], ("sharedassets0.assets", 10))
            self.assertEqual(players[0]["targetTexture"], "TutorialRT")
            self.assertEqual(players[0]["targetCamera"], "MainCam")

    def test_collect_populates_metadata_for_external_only_videoclip(self):
        """Pass 2 populates full VideoClip metadata for external files outside serialized_files() so export() succeeds."""
        from types import SimpleNamespace
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            game_dir = Path(tmp)
            data_dir = game_dir / "Rubinite_Data"
            data_dir.mkdir()
            (data_dir / "level0").write_bytes(b"fake")
            (data_dir / "extra.assets").write_bytes(b"fake")
            out_dir = game_dir / "out"

            def _obj(pid, type_name, tt):
                return SimpleNamespace(path_id=pid, type=SimpleNamespace(name=type_name), read_typetree=lambda: tt)

            files_data = {
                "level0": (
                    {
                        1: _obj(1, "GameObject", {"m_Name": "ExtPlayer", "m_Component": [{"component": {"m_PathID": 2}}]}),
                        2: _obj(2, "Transform", {"m_Father": {"m_PathID": 0}, "m_GameObject": {"m_PathID": 1}}),
                        3: _obj(3, "VideoPlayer", {
                            "m_GameObject": {"m_PathID": 1},
                            "m_RenderMode": 2,
                            "m_PlayOnAwake": True,
                            "m_Looping": False,
                            "m_TimeUpdateMode": 2,
                            "m_PlaybackSpeed": 1.0,
                            "m_SkipOnDrop": True,
                            "m_VideoClip": {"m_FileID": 1, "m_PathID": 99},
                            "m_TargetTexture": {"m_FileID": 0, "m_PathID": 0},
                            "m_TargetCamera": {"m_FileID": 0, "m_PathID": 0},
                        }),
                    },
                    ["extra.assets"],
                ),
                "extra.assets": (
                    {
                        99: _obj(99, "VideoClip", {
                            "m_Name": "ExternalClip",
                            "m_FrameRate": 30.0,
                            "m_FrameCount": 60,
                            "Width": 640,
                            "Height": 360,
                            "m_ExternalResources": {"m_Source": "extra.resource", "m_Offset": 0, "m_Size": 256},
                        }),
                    },
                    [],
                ),
            }

            def fake_load(path_str):
                fname = Path(path_str).name
                objs, exts = files_data[fname]
                sf = SimpleNamespace(
                    objects=objs,
                    externals=[SimpleNamespace(path=e) for e in exts],
                    reader=SimpleNamespace(dispose=lambda: None),
                )
                return SimpleNamespace(files={fname: sf})

            with mock.patch("UnityPy.load", side_effect=fake_load):
                clips, players = video_rules.collect(data_dir)
                self.assertIn(("extra.assets", 99), clips)
                self.assertEqual(clips[("extra.assets", 99)]["name"], "ExternalClip")
                self.assertEqual(players[0]["clipKey"], ("extra.assets", 99))
                table = video_rules.export(game_dir, out_dir, ffmpeg=None)

            self.assertIn("ExternalClip", table["clips"])
            self.assertEqual(table["players"][0]["clip"], "ExternalClip")


_RUBVIDEO_CS_HARNESS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.Video;
using RubCompat;

namespace Radical
{
    public static class Runtime
    {
        public static string Target() { return "vita"; }
    }
}

namespace UnityEngine
{
    public enum TextureFormat { RGB24 = 3 }
    public enum FindObjectsInactive { Exclude = 0, Include = 1 }
    public enum FindObjectsSortMode { None = 0 }

    public struct Vector2 { public float x, y; public Vector2(float x, float y) { this.x = x; this.y = y; } }
    public struct Vector3
    {
        public float x, y, z;
        public static readonly Vector3 one = new Vector3(1, 1, 1);
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
    }
    public struct Quaternion { public static readonly Quaternion identity = new Quaternion(); }
    public struct Rect { public float x, y, width, height; public Rect(float x, float y, float w, float h) { this.x = x; this.y = y; width = w; height = h; } }
    public struct SortingLayer { public int id; public int value; public static SortingLayer[] layers = new SortingLayer[0]; }

    public static class Mathf
    {
        public const float Deg2Rad = (float)(Math.PI / 180.0);
        public static int Clamp(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }
        public static float Tan(float f) { return (float)Math.Tan(f); }
        public static bool Approximately(float a, float b) { return Math.Abs(a - b) < 1e-5f; }
    }

    public static class Time
    {
        public static float deltaTime = 0.02f;
        public static float unscaledDeltaTime = 0.02f;
    }

    public static class Application
    {
        public static string streamingAssetsPath = "";
    }

    public static class Debug
    {
        public static int MainThreadId;
        public static readonly List<string> Warnings = new List<string>();
        public static readonly List<string> ThreadViolations = new List<string>();
        public static void Log(object msg) { }
        public static void LogWarning(object msg)
        {
            if (MainThreadId != 0 && Thread.CurrentThread.ManagedThreadId != MainThreadId)
                ThreadViolations.Add("Debug.LogWarning off main thread: " + msg);
            Warnings.Add(msg != null ? msg.ToString() : "");
        }
    }

    public class Object
    {
        static int s_NextId = 100;
        readonly int m_Id = ++s_NextId;
        public string name = "";
        public int GetInstanceID() { return m_Id; }
        public static void DontDestroyOnLoad(Object o) { }
        public static void Destroy(Object o) { }
        public static T[] FindObjectsByType<T>(FindObjectsInactive i, FindObjectsSortMode s) where T : Object
        {
            return new T[0];
        }
    }

    public class Texture : Object { public int width = 2; public int height = 2; }
    public class Texture2D : Texture
    {
        public Texture2D(int w, int h, TextureFormat f, bool mip) { width = w; height = h; }
    }
    public class RenderTexture : Texture { }
    public class Sprite : Object
    {
        public float pixelsPerUnit;
        public static Sprite Create(Texture2D t, Rect r, Vector2 p, float ppu) { return new Sprite { pixelsPerUnit = ppu }; }
    }

    public static class ImageConversion
    {
        public static int MainThreadId;
        public static readonly List<byte[]> Decoded = new List<byte[]>();
        public static bool LoadImage(Texture2D tex, byte[] data, bool markNonReadable)
        {
            if (MainThreadId != 0 && Thread.CurrentThread.ManagedThreadId != MainThreadId)
                Debug.ThreadViolations.Add("ImageConversion.LoadImage off main thread");
            var copy = new byte[data.Length];
            Buffer.BlockCopy(data, 0, copy, 0, data.Length);
            Decoded.Add(copy);
            tex.width = 360;
            tex.height = 202;
            return true;
        }
    }

    public static class Graphics
    {
        public static int MainThreadId;
        public static int BlitCount;
        public static void Blit(Texture src, RenderTexture dst)
        {
            if (MainThreadId != 0 && Thread.CurrentThread.ManagedThreadId != MainThreadId)
                Debug.ThreadViolations.Add("Graphics.Blit off main thread");
            BlitCount++;
        }
    }

    public static class Resources
    {
        public static RenderTexture[] RenderTextures = new RenderTexture[0];
        public static VideoClip[] VideoClips = new VideoClip[0];
        public static T[] FindObjectsOfTypeAll<T>() where T : Object
        {
            if (typeof(T) == typeof(RenderTexture)) return (T[])(object)RenderTextures;
            if (typeof(T) == typeof(VideoClip)) return (T[])(object)VideoClips;
            return new T[0];
        }
    }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform { get { return gameObject != null ? gameObject.transform : null; } }
    }

    public class Behaviour : Component { }
    public class MonoBehaviour : Behaviour { }

    public class Transform : Component
    {
        public Transform parent;
        public Vector3 localPosition;
        public Quaternion localRotation;
        public Vector3 localScale;
        public void SetParent(Transform p, bool world) { parent = p; }
    }

    public class GameObject : Object
    {
        public Transform transform;
        public Scene scene;
        public int layer;
        public bool activeSelf = true;
        public bool activeInHierarchy = true;
        readonly List<Component> m_Comps = new List<Component>();
        public GameObject(string n)
        {
            name = n;
            transform = new Transform { name = n, gameObject = this };
            scene = new Scene { buildIndex = -1, name = "WitchRoom" };
        }
        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { name = name, gameObject = this };
            m_Comps.Add(c);
            return c;
        }
        public T GetComponent<T>() where T : Component
        {
            for (int i = 0; i < m_Comps.Count; i++)
                if (m_Comps[i] is T) return (T)m_Comps[i];
            return null;
        }
        public void SetActive(bool v) { activeSelf = v; activeInHierarchy = v; }
    }

    public class SpriteRenderer : Component
    {
        public Sprite sprite;
        public int sortingLayerID;
        public int sortingOrder;
    }

    public class Camera : Component
    {
        public static Camera main;
        public float farClipPlane = 100f;
        public float nearClipPlane = 0.1f;
        public bool orthographic = true;
        public float orthographicSize = 5f;
        public float fieldOfView = 60f;
        public int cullingMask = 1;
    }
}

namespace UnityEngine.SceneManagement
{
    public struct Scene { public int buildIndex; public string name; }
    public enum LoadSceneMode { Single = 0, Additive = 1 }
    public static class SceneManager
    {
        public static event Action<Scene, LoadSceneMode> sceneLoaded;
        public static void FireLoaded(Scene s, LoadSceneMode m) { if (sceneLoaded != null) sceneLoaded(s, m); }
    }
}

namespace UnityEngine.Video
{
    public class VideoClip : UnityEngine.Object { }
    public class VideoPlayer : UnityEngine.Behaviour
    {
        public delegate void EventHandler(VideoPlayer source);
    }
}

static class RubVideoTestDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static void WriteU32(Stream s, uint v)
    {
        s.WriteByte((byte)(v & 0xff));
        s.WriteByte((byte)((v >> 8) & 0xff));
        s.WriteByte((byte)((v >> 16) & 0xff));
        s.WriteByte((byte)((v >> 24) & 0xff));
    }

    static void WriteRvid(string path, byte[][] frames)
    {
        using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write))
        {
            fs.Write(Encoding.ASCII.GetBytes("RVID"), 0, 4);
            WriteU32(fs, (uint)frames.Length);
            uint off = (uint)(8 + frames.Length * 8);
            for (int i = 0; i < frames.Length; i++)
            {
                WriteU32(fs, off);
                WriteU32(fs, (uint)frames[i].Length);
                off += (uint)frames[i].Length;
            }
            for (int i = 0; i < frames.Length; i++)
                fs.Write(frames[i], 0, frames[i].Length);
        }
    }

    static bool StartsWith(byte[] buf, byte[] prefix)
    {
        if (buf == null || buf.Length < prefix.Length) return false;
        for (int i = 0; i < prefix.Length; i++)
            if (buf[i] != prefix[i]) return false;
        return true;
    }

    static bool TailZero(byte[] buf, int from)
    {
        for (int i = from; i < buf.Length; i++)
            if (buf[i] != 0) return false;
        return true;
    }

    static void WaitForDecodedCount(RubVideo.State st, int wantCount)
    {
        int deadline = Environment.TickCount + 5000;
        while (ImageConversion.Decoded.Count < wantCount && Environment.TickCount < deadline)
        {
            Time.unscaledDeltaTime = 0f;
            RubVideo.Step(st);
            if (ImageConversion.Decoded.Count < wantCount) Thread.Sleep(5);
        }
        Assert(ImageConversion.Decoded.Count >= wantCount,
               "timed out waiting for decoded count " + wantCount + " (got " + ImageConversion.Decoded.Count + ")");
    }

    static int Main(string[] args)
    {
        string dir = args[0];
        int mainId = Thread.CurrentThread.ManagedThreadId;
        Debug.MainThreadId = mainId;
        ImageConversion.MainThreadId = mainId;
        Graphics.MainThreadId = mainId;

        byte[] fA0 = Encoding.ASCII.GetBytes("FRAME_A0_LONGER_PAYLOAD_0123456789");
        byte[] fA1 = Encoding.ASCII.GetBytes("FRAME_A1_SHORT");
        byte[] fB0 = Encoding.ASCII.GetBytes("FRAME_B0");
        byte[] fC0 = Encoding.ASCII.GetBytes("FRAME_C0_FINAL");
        byte[] fLoose0 = Encoding.ASCII.GetBytes("LOOSE_JPG_0");

        string rvidA = Path.Combine(dir, "ClipA.rvid");
        string rvidB = Path.Combine(dir, "ClipB.rvid");
        string rvidC = Path.Combine(dir, "ClipC.rvid");
        string rvidSlowMulti = Path.Combine(dir, "SlowMulti.rvid");
        string rvidSlowOne = Path.Combine(dir, "SlowOne.rvid");
        string rvidBad = Path.Combine(dir, "BadClip.rvid");
        string looseDir = Path.Combine(dir, "Loose");
        Directory.CreateDirectory(looseDir);
        string looseJpg = Path.Combine(looseDir, "001.jpg");

        WriteRvid(rvidA, new byte[][] { fA0, fA1 });
        WriteRvid(rvidB, new byte[][] { fB0 });
        WriteRvid(rvidC, new byte[][] { fC0 });
        WriteRvid(rvidSlowMulti, new byte[][] {
            Encoding.ASCII.GetBytes("SLOW_M0"),
            Encoding.ASCII.GetBytes("SLOW_M1"),
            Encoding.ASCII.GetBytes("SLOW_M2"),
            Encoding.ASCII.GetBytes("SLOW_M3"),
            Encoding.ASCII.GetBytes("SLOW_M4"),
            Encoding.ASCII.GetBytes("SLOW_M5"),
        });
        WriteRvid(rvidSlowOne, new byte[][] { Encoding.ASCII.GetBytes("SLOW_ONE_0") });
        File.WriteAllBytes(rvidBad, Encoding.ASCII.GetBytes("NOPE0000"));
        string rvidTrunc = Path.Combine(dir, "Trunc.rvid");
        File.WriteAllBytes(rvidTrunc, Encoding.ASCII.GetBytes("RVID"));
        File.WriteAllBytes(looseJpg, fLoose0);

        // 1. Direct ArchiveReader validation & tail-zero check
        string err;
        Assert(RubVideo.ArchiveReader.Open(rvidTrunc, out err) == null && err != null && err.Contains("truncated RVID header"),
               "truncated header should fail cleanly with error string");
        Assert(RubVideo.ArchiveReader.Open(rvidBad, out err) == null && err != null && err.Contains("invalid RVID magic"),
               "invalid magic should fail cleanly with error string");
        using (var ar = RubVideo.ArchiveReader.Open(rvidA, out err))
        {
            Assert(ar != null && err == null && ar.Count == 2, "valid RVID open");
            byte[] b0 = ar.ReadFrame(0);
            Assert(StartsWith(b0, fA0), "frame 0 bytes");
            byte[] b1 = ar.ReadFrame(1);
            Assert(StartsWith(b1, fA1) && TailZero(b1, fA1.Length), "frame 1 bytes + tail zeroed");
        }

        // Write videos.tsv with all clips and one RenderTexture VideoPlayer
        string tsv = string.Join("\n", new string[] {
            "step\t0.083333",
            "clip\tClipA\t2.0\tClipA.rvid\t60.0",
            "clip\tClipB\t2.0\tClipB.rvid\t60.0",
            "clip\tClipC\t2.0\tClipC.rvid\t60.0",
            "clip\tSlowMulti\t0.5\tSlowMulti.rvid\t60.0",
            "clip\tSlowOne\t0.5\tSlowOne.rvid\t60.0",
            "clip\tNoStills\t2.0\t\t60.0",
            "clip\tBadClip\t2.0\tBadClip.rvid\t60.0",
            "clip\tMissingClip\t2.0\tMissing.rvid\t60.0",
            "clip\tLooseClip\t2.0\tLoose/001.jpg\t60.0",
            "player\t-1\tSkillBook/Video Player\tClipA\t2\tFoucsTutorial\t-\t1\t1\t2\t1.0\t1",
        });
        File.WriteAllText(Path.Combine(dir, "videos.tsv"), tsv);
        Environment.SetEnvironmentVariable("RUBINITE_VIDEO", dir);
        Resources.RenderTextures = new RenderTexture[] { new RenderTexture { name = "FoucsTutorial" } };

        RubVideo.ResetForTests();
        RubVideo.Install();

        var go = new GameObject("SkillBook");
        var child = new GameObject("Video Player");
        child.transform.SetParent(go.transform, false);
        var vp = child.AddComponent<VideoPlayer>();
        var st = RubVideo.Get(vp);
        Assert(st != null && st.config != null && st.clipName == "ClipA", "player config matched");

        // 2. Async frame 0 -> frame 1 delivery + tail-zeroing on main thread
        RubVideo.VideoPlayer_Play(vp);
        RubVideo.Step(st); // fires startPending and enqueues frame 0 asynchronously
        WaitForDecodedCount(st, 1);
        Assert(StartsWith(ImageConversion.Decoded[0], fA0), "async frame A0 decoded");
        Assert(Graphics.BlitCount == 1, "blit after frame A0");

        Time.unscaledDeltaTime = 0.12f; // advances into still index 1
        RubVideo.Step(st);
        WaitForDecodedCount(st, 2);
        Assert(StartsWith(ImageConversion.Decoded[1], fA1) && TailZero(ImageConversion.Decoded[1], fA1.Length),
               "async frame A1 decoded with zeroed tail");

        // 3. Rapid clip switching during simulated ux0: stall (ClipA -> ClipB -> ClipC)
        var workerEnteredA = new ManualResetEvent(false);
        var releaseWorker = new ManualResetEvent(false);
        var visitedPaths = new List<string>();
        RubVideo.OnBeforeIoForTests = delegate(string p)
        {
            lock (visitedPaths) { visitedPaths.Add(Path.GetFileName(p)); }
            if (p.EndsWith("ClipA.rvid", StringComparison.Ordinal))
            {
                workerEnteredA.Set();
                releaseWorker.WaitOne(5000);
            }
        };

        // Re-trigger ClipA read (from time 0) so worker stalls inside ClipA
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipB" });
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipA" });
        Time.unscaledDeltaTime = 0f;
        RubVideo.Step(st); // submits ClipA
        Assert(workerEnteredA.WaitOne(5000), "worker entered simulated ux0: stall on ClipA");

        // While worker is blocked on ClipA, main thread switches ClipB -> ClipC immediately without blocking
        int decodedBeforeSwitch = ImageConversion.Decoded.Count;
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipB" });
        RubVideo.Step(st);
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipC" });
        RubVideo.Step(st);
        // Release stalled worker; ClipA result must be discarded, ClipB coalesced, ClipC delivered
        releaseWorker.Set();
        WaitForDecodedCount(st, decodedBeforeSwitch + 1);
        RubVideo.OnBeforeIoForTests = null;
        Assert(StartsWith(ImageConversion.Decoded[decodedBeforeSwitch], fC0),
               "rapid clip switch delivered ClipC and discarded stale ClipA/ClipB");
        lock (visitedPaths)
        {
            Assert(!visitedPaths.Contains("ClipB.rvid"), "ClipB should have been coalesced before worker dequeued it");
        }

        // 4. Invalid & missing archives: warning on main thread, cached failure (no retry storm)
        int warnBefore = Debug.Warnings.Count;
        int ioCallsBad = 0;
        RubVideo.OnBeforeIoForTests = delegate(string p) { Interlocked.Increment(ref ioCallsBad); };
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "BadClip" });
        int deadline = Environment.TickCount + 5000;
        while (Debug.Warnings.Count <= warnBefore && Environment.TickCount < deadline)
        {
            Time.unscaledDeltaTime = 0f;
            RubVideo.Step(st);
            if (Debug.Warnings.Count <= warnBefore) Thread.Sleep(5);
        }
        Assert(Debug.Warnings.Count > warnBefore, "bad archive logged warning on main thread");
        int callsAfterFail = ioCallsBad;
        for (int i = 0; i < 10; i++)
        {
            Time.unscaledDeltaTime = 0.05f;
            RubVideo.Step(st);
        }
        Thread.Sleep(30);
        Assert(ioCallsBad == callsAfterFail, "failed archive must not retry every frame");
        RubVideo.OnBeforeIoForTests = null;

        // 5. Legacy loose .jpg still off main thread
        int decodedBeforeLoose = ImageConversion.Decoded.Count;
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "LooseClip" });
        RubVideo.Step(st);
        WaitForDecodedCount(st, decodedBeforeLoose + 1);
        Assert(StartsWith(ImageConversion.Decoded[decodedBeforeLoose], fLoose0), "loose jpg decoded asynchronously");

        // 6. Sustained > s_Step I/O latency (115 ms per I/O at step=83.3 ms) must NOT starve multi-frame playback
        int decodedBeforeSlowMulti = ImageConversion.Decoded.Count;
        RubVideo.OnBeforeIoForTests = delegate(string p) { Thread.Sleep(115); };
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "SlowMulti" });
        for (int i = 0; i < 36; i++)
        {
            Time.unscaledDeltaTime = 0.0167f;
            RubVideo.Step(st);
            Thread.Sleep(17);
        }
        RubVideo.OnBeforeIoForTests = null;
        int slowMultiDecoded = ImageConversion.Decoded.Count - decodedBeforeSlowMulti;
        Assert(slowMultiDecoded >= 2 && st.shownStill >= 0,
               "sustained >s_Step I/O latency starved multi-frame clip (decoded=" + slowMultiDecoded +
               ", shownStill=" + st.shownStill + ")");

        // 7. Sustained > s_Step I/O latency on a 1-frame archive must deliver frame 0 and clamp requestedStill
        int decodedBeforeSlowOne = ImageConversion.Decoded.Count;
        int slowOneIoCount = 0;
        RubVideo.OnBeforeIoForTests = delegate(string p)
        {
            Interlocked.Increment(ref slowOneIoCount);
            Thread.Sleep(115);
        };
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "SlowOne" });
        for (int i = 0; i < 20; i++)
        {
            Time.unscaledDeltaTime = 0.0167f;
            RubVideo.Step(st);
            Thread.Sleep(17);
        }
        RubVideo.OnBeforeIoForTests = null;
        int slowOneDecoded = ImageConversion.Decoded.Count - decodedBeforeSlowOne;
        Assert(slowOneDecoded >= 1 && st.shownStill == 0 && st.requestedStill == 0,
               "sustained >s_Step I/O latency starved 1-frame clip (decoded=" + slowOneDecoded +
               ", shownStill=" + st.shownStill + ", requestedStill=" + st.requestedStill + ")");
        int ioAfterClamp = slowOneIoCount;
        for (int i = 0; i < 6; i++)
        {
            Time.unscaledDeltaTime = 0.05f;
            RubVideo.Step(st);
        }
        Thread.Sleep(30);
        Assert(slowOneIoCount == ioAfterClamp, "1-frame archive should not re-issue I/O once frame 0 is shown");

        // 8. Blocked-worker ShutdownWorker(false) timeout (>500 ms) must not strand subsequent requests
        var stuckWorkerEntered = new ManualResetEvent(false);
        var releaseStuckWorker = new ManualResetEvent(false);
        RubVideo.OnBeforeIoForTests = delegate(string p)
        {
            if (p.EndsWith("ClipB.rvid", StringComparison.Ordinal))
            {
                stuckWorkerEntered.Set();
                releaseStuckWorker.WaitOne(5000);
            }
        };
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipB" });
        Time.unscaledDeltaTime = 0f;
        RubVideo.Step(st);
        Assert(stuckWorkerEntered.WaitOne(5000), "old worker entered blocked I/O");
        // ShutdownWorker(false) times out after 500 ms while old worker is still blocked on ClipB
        RubVideo.ShutdownWorker(false);
        // Fresh playback on ClipC must spawn a new worker and deliver immediately without waiting for old worker
        int decodedAfterTimeout = ImageConversion.Decoded.Count;
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipC" });
        RubVideo.Step(st);
        WaitForDecodedCount(st, decodedAfterTimeout + 1);
        Assert(StartsWith(ImageConversion.Decoded[decodedAfterTimeout], fC0) && st.shownStill == 0,
               "fresh clip after ShutdownWorker timeout must deliver via replacement worker");
        // Now release old worker; it must exit cleanly without publishing stale ClipB or breaking the new worker
        releaseStuckWorker.Set();
        Thread.Sleep(50);
        RubVideo.OnBeforeIoForTests = null;
        int decodedBeforeStillA = ImageConversion.Decoded.Count;
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipA" });
        RubVideo.Step(st);
        WaitForDecodedCount(st, decodedBeforeStillA + 1);
        Assert(StartsWith(ImageConversion.Decoded[decodedBeforeStillA], fA0),
               "replacement worker remains healthy after stale worker exits");

        // 9. Switching from an .rvid clip to a still-less clip closes the previous .rvid FD without Stop()
        int decodedBeforeNoStills = ImageConversion.Decoded.Count;
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "ClipC" });
        RubVideo.Step(st);
        WaitForDecodedCount(st, decodedBeforeNoStills + 1);
        RubVideo.VideoPlayer_set_clip(vp, new VideoClip { name = "NoStills" });
        int delDeadline = Environment.TickCount + 3000;
        bool deletedC = false;
        while (Environment.TickCount < delDeadline)
        {
            try { File.Delete(rvidC); deletedC = true; break; }
            catch (IOException) { Thread.Sleep(10); }
        }
        Assert(deletedC, "switching to still-less clip should close previous .rvid handle on worker");

        // 10. Stop + ShutdownWorker releases all FileStream handles (verified via File.Delete on Windows)
        RubVideo.VideoPlayer_Stop(vp);
        RubVideo.ShutdownWorker(false);
        File.Delete(rvidA);
        File.Delete(rvidB);
        File.Delete(rvidSlowMulti);
        File.Delete(rvidSlowOne);

        Assert(Debug.ThreadViolations.Count == 0,
               "Unity API thread violations: " + string.Join("; ", Debug.ThreadViolations.ToArray()));

        Console.WriteLine("RUBVIDEO_ASYNC_UNIT_OK");
        return 0;
    }
}
"""


class RubVideoAsyncWorkerTest(unittest.TestCase):
    def test_async_worker_rapid_switch_and_disposal(self):
        """Compiles recovered/compat/RubVideo.cs with C# 5 and verifies async I/O, coalescing, and handle disposal."""
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            harness = p / "harness.cs"
            exe = p / "rubvideo_test.exe"
            data_dir = p / "video"
            data_dir.mkdir()
            harness.write_text(_RUBVIDEO_CS_HARNESS, encoding="utf-8")
            rub_video = REPO / "recovered" / "compat" / "RubVideo.cs"
            vita_env = REPO / "recovered" / "compat" / "VitaEnv.cs"
            r = subprocess.run(
                [str(csc), "-nologo", "/langversion:5", "/optimize+", "/warnaserror+",
                 f"-out:{exe}", str(vita_env), str(rub_video), str(harness)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r2 = subprocess.run([str(exe), str(data_dir)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("RUBVIDEO_ASYNC_UNIT_OK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
