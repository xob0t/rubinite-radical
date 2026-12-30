// A port-level stand-in for UnityEngine.Video.VideoPlayer: the plan keeps H.264/VP8 decoding out of Radical, so the
// game's VideoPlayers run here instead, keeping the API's timing and showing a slideshow of the clip.
//
// - The VideoRedirect pass rewrites every call the game's assemblies make to a VideoPlayer or VideoClip member that
//   this class implements (Play, isPlaying, clip, time, started, loopPointReached...) into a call to the static
//   method named <Type>_<member> here, with the instance as its first argument. Radical's VideoPlayer icalls are
//   stubs, so whatever isn't redirected keeps doing nothing.
// - The timing comes from each clip's length (its frame count over its frame rate) and the player's time update
//   mode (game time, or unscaled), so scripts that poll isPlaying, wait for loopPointReached or count on the length
//   (such as VideoPlayerAudioSync's started callback and the Intro/tutorial players) fire when the real game's would.
// - The picture is the clip's frames, packed at 12 fps into indexed `.rvid` archives by
//   tools/video/video_rules.py at port build time (`videos.tsv` and `<clip>.rvid`, staged with the data, never committed;
//   loose `<clip>/NNN.jpg` stills remain supported for legacy reader compatibility): drawn on the camera's far or
//   near plane (on the first sorting layer at the lowest order, or the last at the highest, so it is behind or in front
//   of everything that camera draws), or blitted into the target RenderTexture, as the VideoPlayer's render mode says.
//   Each player keeps one texture, GPU only (markNonReadable), which every still change decodes into in place.
// - Where each player draws, its first clip, play on awake and looping come from the same table, matched by scene
//   and GameObject path, since Radical doesn't read a VideoPlayer's serialized settings. A player playing on awake
//   starts when its GameObject becomes active and stops when it goes inactive, as Unity's does.
// - The table: RUBINITE_VIDEO (a folder holding videos.tsv), else StreamingAssets/RubVideo. The stager writes it
//   even without ffmpeg (the lengths are the VideoClip assets'); then the clips have no stills and the players keep
//   their timing and draw nothing. Without a table at all the lengths are 0.
using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.Video;

namespace RubCompat
{
    public static class RubVideo
    {
        sealed class ClipInfo
        {
            public string name;
            public double length;
            public double frameRate = 60.0;
            public string archive;      // single indexed .rvid file (preferred)
            public int archiveCount;    // cached frame count once worker opens the archive
            public bool archiveFailed;  // cached open/validation failure so we don't retry every frame
            public string[] stills;     // legacy loose .jpg paths
        }

        // Streams JPEG frames out of one indexed .rvid archive (magic "RVID", uint32 count, count * (offset, size)).
        // Owned exclusively by the background RubVideoWorker thread during playback so FileStream open/seek/read/close
        // never blocks the Unity main thread (e.g. during Vita ux0: SD write stalls).
        internal sealed class ArchiveReader : IDisposable
        {
            internal const int MaxFrameCount = 100000;
            internal const int MaxFrameBytes = 4 * 1024 * 1024;

            FileStream m_Stream;
            uint[] m_Offsets;
            int[] m_Sizes;
            byte[] m_Buffer;
            int m_PrevLength;

            public int Count { get { return m_Offsets != null ? m_Offsets.Length : 0; } }

            public static ArchiveReader Open(string path)
            {
                string error;
                ArchiveReader reader = Open(path, out error);
                if (reader == null && error != null) Debug.LogWarning(error);
                return reader;
            }

            // Opens and validates an RVID archive without calling Unity APIs, safe for background I/O threads.
            public static ArchiveReader Open(string path, out string error)
            {
                error = null;
                FileStream fs = null;
                try
                {
                    fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
                    long fileLen = fs.Length;
                    if (fileLen < 8)
                    {
                        fs.Dispose();
                        error = "RubVideo: truncated RVID header in " + path;
                        return null;
                    }
                    var hdr = new byte[8];
                    if (!ReadExact(fs, hdr, 8))
                    {
                        fs.Dispose();
                        error = "RubVideo: failed reading RVID header in " + path;
                        return null;
                    }
                    if (hdr[0] != (byte)'R' || hdr[1] != (byte)'V' || hdr[2] != (byte)'I' || hdr[3] != (byte)'D')
                    {
                        fs.Dispose();
                        error = "RubVideo: invalid RVID magic in " + path;
                        return null;
                    }
                    uint rawCount = ReadUInt32LE(hdr, 4);
                    if (rawCount == 0 || rawCount > MaxFrameCount)
                    {
                        fs.Dispose();
                        error = "RubVideo: invalid RVID frame count " + rawCount + " in " + path;
                        return null;
                    }
                    int count = (int)rawCount;
                    long payloadStart = 8L + (long)count * 8L;
                    if (payloadStart > fileLen)
                    {
                        fs.Dispose();
                        error = "RubVideo: truncated RVID index in " + path;
                        return null;
                    }
                    var table = new byte[count * 8];
                    if (!ReadExact(fs, table, table.Length))
                    {
                        fs.Dispose();
                        error = "RubVideo: failed reading RVID index in " + path;
                        return null;
                    }
                    var offsets = new uint[count];
                    var sizes = new int[count];
                    for (int i = 0; i < count; i++)
                    {
                        uint off = ReadUInt32LE(table, i * 8);
                        uint sz = ReadUInt32LE(table, i * 8 + 4);
                        if (sz == 0 || sz > MaxFrameBytes || (long)off < payloadStart || (long)off + (long)sz > fileLen)
                        {
                            fs.Dispose();
                            error = "RubVideo: invalid RVID entry " + i + " (off=" + off + " size=" + sz +
                                    " len=" + fileLen + ") in " + path;
                            return null;
                        }
                        offsets[i] = off;
                        sizes[i] = (int)sz;
                    }
                    return new ArchiveReader { m_Stream = fs, m_Offsets = offsets, m_Sizes = sizes };
                }
                catch (Exception e)
                {
                    if (fs != null) fs.Dispose();
                    error = "RubVideo: " + e.Message;
                    return null;
                }
            }

            // Reads frame `index` into a caller-owned reusable buffer (for double-buffered worker handoff). Because
            // RubCompat compiles with C# 5 (csc -langversion:5), ReadOnlySpan<byte> is unavailable; zeroing any tail
            // left by a larger previous frame ensures ImageConversion.LoadImage(tex, byte[], true) stops at the frame's
            // EOI and never reads stale bytes from earlier frames, with zero per-still steady-state allocations.
            public bool ReadFrameInto(int index, ref byte[] buffer, ref int prevLength, out int size)
            {
                size = 0;
                if (m_Stream == null || m_Offsets == null || index < 0 || index >= m_Offsets.Length) return false;
                int sz = m_Sizes[index];
                if (sz <= 0 || sz > MaxFrameBytes) return false;
                if (buffer == null || buffer.Length < sz)
                {
                    buffer = new byte[sz];
                    prevLength = 0;
                }
                m_Stream.Seek(m_Offsets[index], SeekOrigin.Begin);
                if (!ReadExact(m_Stream, buffer, sz))
                {
                    if (prevLength > 0) Array.Clear(buffer, 0, Math.Min(prevLength, buffer.Length));
                    prevLength = 0;
                    return false;
                }
                if (prevLength > sz) Array.Clear(buffer, sz, prevLength - sz);
                prevLength = sz;
                size = sz;
                return true;
            }

            public byte[] ReadFrame(int index)
            {
                int size;
                return ReadFrameInto(index, ref m_Buffer, ref m_PrevLength, out size) ? m_Buffer : null;
            }

            static uint ReadUInt32LE(byte[] b, int o)
            {
                return (uint)b[o] | ((uint)b[o + 1] << 8) | ((uint)b[o + 2] << 16) | ((uint)b[o + 3] << 24);
            }

            internal static bool ReadExact(Stream s, byte[] buf, int count)
            {
                int got = 0;
                while (got < count)
                {
                    int n = s.Read(buf, got, count - got);
                    if (n <= 0) return false;
                    got += n;
                }
                return true;
            }

            public void Dispose()
            {
                if (m_Stream != null) { m_Stream.Dispose(); m_Stream = null; }
                m_Offsets = null;
                m_Sizes = null;
                m_Buffer = null;
                m_PrevLength = 0;
            }
        }

        // Single-owner ping-pong JPEG buffer passed between RubVideoWorker and the Unity main thread so
        // ImageConversion.LoadImage never races with worker reads while avoiding per-frame allocations.
        sealed class FrameBuf
        {
            public byte[] data;
            public int prevLen;
        }

        sealed class IoRequest
        {
            public int stateId;
            public long gen;
            public string clipName;
            public bool isArchive;
            public string path;
            public int index;
        }

        sealed class IoResult
        {
            public int stateId;
            public long gen;
            public string clipName;
            public int index;
            public int archiveCount;
            public bool archiveFailed;
            public FrameBuf buf;
            public int size;
            public string warning;
        }

        sealed class WorkerReader : IDisposable
        {
            public string path;
            public ArchiveReader archive;
            public FrameBuf workBuf;

            public void Dispose()
            {
                if (archive != null) { archive.Dispose(); archive = null; }
                path = null;
                workBuf = null;
            }
        }

        internal sealed class Config
        {
            public int buildIndex;
            public string path;
            public string clip;
            public int renderMode;
            public string targetTexture;
            public string targetCamera;
            public bool playOnAwake;
            public bool looping;
            public int timeUpdateMode;
            public float playbackSpeed;
            public bool skipOnDrop = true;
        }

        internal sealed class State
        {
            public int stateId;
            public VideoPlayer player;
            public Config config;
            public VideoClip clipObject;
            public string clipName;
            public bool playing, paused, prepared, startPending, wasActive, warnedCamera;
            public double time;
            public bool looping;
            public bool skipOnDrop = true;
            public float speed = 1f;
            public VideoPlayer.EventHandler started, loopPointReached, prepareCompleted;
            public int shownStill = -1;
            public long requestGen;
            public string requestedClip;
            public int requestedStill = -1;
            public long requestedGen = -1;
            public Texture2D texture;
            public Sprite sprite;
            public GameObject plane;
        }

        static readonly Dictionary<int, State> s_States = new Dictionary<int, State>();
        static readonly Dictionary<string, ClipInfo> s_Clips = new Dictionary<string, ClipInfo>(StringComparer.Ordinal);
        static readonly List<Config> s_Configs = new List<Config>();
        static readonly Dictionary<string, VideoClip> s_ClipObjects = new Dictionary<string, VideoClip>(StringComparer.Ordinal);
        static readonly Dictionary<string, RenderTexture> s_Targets = new Dictionary<string, RenderTexture>(StringComparer.Ordinal);
        static readonly object s_ioLock = new object();
        static readonly Dictionary<int, IoRequest> s_pendingByPlayer = new Dictionary<int, IoRequest>();
        static readonly Queue<int> s_pendingOrder = new Queue<int>();
        static readonly HashSet<int> s_queuedOrderIds = new HashSet<int>();
        static readonly Dictionary<int, IoResult> s_readyByPlayer = new Dictionary<int, IoResult>();
        static readonly Dictionary<int, FrameBuf> s_returnedBufByPlayer = new Dictionary<int, FrameBuf>();
        static readonly Dictionary<int, long> s_latestGenByPlayer = new Dictionary<int, long>();
        static readonly HashSet<int> s_closeIds = new HashSet<int>();
        static Thread s_ioThread;
        static long s_workerGen;
        static bool s_ioQuitting;
        static int s_NextStateId;
        internal static Action<string> OnBeforeIoForTests;
        static string s_Folder;
        static double s_Step = 2.0;
        static bool s_Installed;

        public static void Install()
        {
            if (s_Installed) return;
            s_Installed = true;
            LoadTable();
            var host = new GameObject("RubVideo");
            UnityEngine.Object.DontDestroyOnLoad(host);
            host.AddComponent<RubVideoDriver>();
            SceneManager.sceneLoaded += (scene, mode) =>
            {
                if (!string.Equals(scene.name, "SceneTransition", StringComparison.OrdinalIgnoreCase))
                    RubVideoDriver.rescan = true;
            };
        }

        static void LoadTable()
        {
            string folder = VitaEnv.Get("RUBINITE_VIDEO", "RADICAL_GAME_VIDEO");
            if (string.IsNullOrEmpty(folder) || !File.Exists(System.IO.Path.Combine(folder, "videos.tsv")))
                folder = System.IO.Path.Combine(Application.streamingAssetsPath, "RubVideo");
            string table = System.IO.Path.Combine(folder, "videos.tsv");
            if (!File.Exists(table))
            {
                Debug.Log("RubVideo: no videos.tsv: VideoPlayers have no clip lengths and draw nothing");
                return;
            }
            s_Folder = folder;
            foreach (string line in File.ReadAllLines(table))
            {
                string[] f = line.Split('\t');
                if (f.Length >= 2 && f[0] == "step")
                {
                    s_Step = ParseDouble(f[1]);
                }
                else if (f.Length >= 4 && f[0] == "clip")
                {
                    string[] list = f[3].Length > 0 ? f[3].Split(',') : new string[0];
                    string archive = (list.Length == 1 && list[0].EndsWith(".rvid", StringComparison.OrdinalIgnoreCase)) ? list[0] : null;
                    s_Clips[f[1]] = new ClipInfo {
                        name = f[1], length = ParseDouble(f[2]),
                        archive = archive,
                        stills = archive != null ? new string[0] : list,
                        frameRate = f.Length >= 5 ? ParseDouble(f[4]) : 60.0 };
                }
                else if (f.Length >= 11 && f[0] == "player")
                {
                    s_Configs.Add(new Config {
                        buildIndex = int.Parse(f[1]), path = f[2], clip = f[3] == "-" ? null : f[3],
                        renderMode = int.Parse(f[4]), targetTexture = f[5] == "-" ? null : f[5],
                        targetCamera = f[6] == "-" ? null : f[6], playOnAwake = f[7] == "1", looping = f[8] == "1",
                        timeUpdateMode = int.Parse(f[9]), playbackSpeed = (float)ParseDouble(f[10]),
                        skipOnDrop = f.Length < 12 || f[11] == "1" });
                }
            }
            Debug.Log("RubVideo: " + s_Clips.Count + " clips, " + s_Configs.Count + " players from " + table);
        }

        static double ParseDouble(string s)
        {
            return double.Parse(s, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture);
        }

        // ---- the player's state ----------------------------------------------------------------------------------

        internal static IEnumerable<State> States { get { return s_States.Values; } }

        internal static State Get(VideoPlayer player)
        {
            if (player == null) return null;
            State s;
            int id = player.GetInstanceID();
            if (s_States.TryGetValue(id, out s)) return s;
            s = new State { stateId = ++s_NextStateId, player = player };
            s.config = Find(player);
            if (s.config != null)
            {
                s.clipName = s.config.clip;
                s.looping = s.config.looping;
                s.skipOnDrop = s.config.skipOnDrop;
                s.speed = s.config.playbackSpeed;
            }
            s_States[id] = s;
            return s;
        }

        // Drops the players that were destroyed (a scene unloaded), with their pictures.
        internal static void ForgetDestroyed()
        {
            var gone = new List<int>();
            foreach (var kv in s_States)
                if (kv.Value.player == null)
                {
                    HidePicture(kv.Value);
                    InvalidatePlayer(kv.Value, true, true);
                    gone.Add(kv.Key);
                }
            foreach (int id in gone) s_States.Remove(id);
        }

        static string PathOf(Transform t)
        {
            var parts = new List<string>();
            for (; t != null; t = t.parent)
            {
                string n = t.name;
                if (n.EndsWith("(Clone)", StringComparison.Ordinal)) n = n.Substring(0, n.Length - 7);
                parts.Add(n);
            }
            parts.Reverse();
            return string.Join("/", parts.ToArray());
        }

        // The table's entry for this player: its scene's (by build index) at this path, else a prefab's (build index -1)
        // whose path ends this one's or is ended by it (a prefab's root is parented once instantiated).
        static Config Find(VideoPlayer player)
        {
            string path = PathOf(player.transform);
            int build = player.gameObject.scene.buildIndex;
            Config suffix = null;
            foreach (Config c in s_Configs)
            {
                if (c.buildIndex == build && c.path == path) return c;
                if (suffix == null && (c.buildIndex == -1 || c.buildIndex == build) &&
                    (path.EndsWith("/" + c.path, StringComparison.Ordinal) || c.path.EndsWith("/" + path, StringComparison.Ordinal) || c.path == path))
                    suffix = c;
            }
            return suffix;
        }

        static double Length(State s)
        {
            ClipInfo c;
            return s.clipName != null && s_Clips.TryGetValue(s.clipName, out c) ? c.length : 0.0;
        }

        static VideoClip ClipObject(string name)
        {
            if (name == null) return null;
            VideoClip clip;
            if (s_ClipObjects.TryGetValue(name, out clip) && clip != null) return clip;
            foreach (VideoClip c in Resources.FindObjectsOfTypeAll<VideoClip>())
                if (c != null && c.name == name) { s_ClipObjects[name] = c; return c; }
            return null;
        }

        // ---- playback, stepped by RubVideoDriver once a frame ----------------------------------------------------

        static void Start(State s)
        {
            if (s.clipName == null) return;  // Unity's Play() with no clip does nothing: no prepare, no started
            if (!s.prepared)
            {
                s.prepared = true;
                if (s.prepareCompleted != null) s.prepareCompleted(s.player);
            }
            if (!s.playing || s.paused) s.startPending = true;
            s.playing = true;
            s.paused = false;
        }

        internal static void Step(State s)
        {
            if (!s.playing || s.paused) return;
            if (s.startPending)
            {
                // The first frame is up: started, as Unity's fires it once the picture begins.
                s.startPending = false;
                ShowStill(s);
                if (s.started != null) s.started(s.player);
                return;
            }
            bool unscaled = s.config == null || s.config.timeUpdateMode != 1;
            double dt = (unscaled ? Time.unscaledDeltaTime : Time.deltaTime) * s.speed;
            if (!s.skipOnDrop)
            {
                // With skipOnDrop=false, Unity never skips video frames: each rendered game frame advances playback
                // by at most one clip frame (1 / frameRate), so a 60 fps clip at a 50 fps game clock plays at 50/60x.
                double fps = FrameRate(s.clipName);
                if (fps > 0.0 && dt > 1.0 / fps) dt = 1.0 / fps;
            }
            s.time += dt;
            double length = Length(s);
            if (length > 0 && s.time >= length)
            {
                if (s.looping)
                {
                    s.time %= length;
                }
                else
                {
                    s.time = 0;
                    s.playing = false;
                }
                if (s.loopPointReached != null) s.loopPointReached(s.player);
                if (!s.playing)
                {
                    HidePicture(s);
                    return;
                }
            }
            ShowStill(s);
        }

        // ---- background still/archive I/O worker ------------------------------------------------------------------

        static void SubmitIoRequest(State s, string clipName, bool isArchive, string path, int index)
        {
            var req = new IoRequest
            {
                stateId = s.stateId,
                gen = s.requestGen,
                clipName = clipName,
                isArchive = isArchive,
                path = path,
                index = index,
            };
            s.requestedClip = clipName;
            s.requestedStill = index;
            s.requestedGen = s.requestGen;
            lock (s_ioLock)
            {
                if (s_ioQuitting) return;
                s_latestGenByPlayer[s.stateId] = s.requestGen;
                s_closeIds.Remove(s.stateId);
                if (s_queuedOrderIds.Add(s.stateId))
                    s_pendingOrder.Enqueue(s.stateId);
                s_pendingByPlayer[s.stateId] = req;
                if (s_ioThread == null)
                {
                    long myGen = s_workerGen;
                    s_ioThread = new Thread(delegate() { IoWorkerLoop(myGen); });
                    s_ioThread.IsBackground = true;
                    s_ioThread.Name = "RubVideoWorker";
                    s_ioThread.Start();
                }
                Monitor.PulseAll(s_ioLock);
            }
        }

        static bool TryTakeResult(int stateId, out IoResult result)
        {
            lock (s_ioLock)
            {
                if (s_readyByPlayer.TryGetValue(stateId, out result))
                {
                    s_readyByPlayer.Remove(stateId);
                    return true;
                }
            }
            result = null;
            return false;
        }

        static void ReturnBuf(int stateId, FrameBuf buf)
        {
            if (buf == null) return;
            lock (s_ioLock)
            {
                if (!s_ioQuitting && s_latestGenByPlayer.ContainsKey(stateId) && !s_closeIds.Contains(stateId))
                    s_returnedBufByPlayer[stateId] = buf;
            }
        }

        static void InvalidatePlayer(State s, bool closeReader, bool destroyed)
        {
            s.shownStill = -1;
            s.requestedClip = null;
            s.requestedStill = -1;
            s.requestedGen = -1;
            lock (s_ioLock)
            {
                s.requestGen++;
                if (destroyed)
                    s_latestGenByPlayer.Remove(s.stateId);
                else
                    s_latestGenByPlayer[s.stateId] = s.requestGen;
                s_pendingByPlayer.Remove(s.stateId);
                IoResult staleRes;
                if (s_readyByPlayer.TryGetValue(s.stateId, out staleRes))
                {
                    s_readyByPlayer.Remove(s.stateId);
                    if (!closeReader && !destroyed && staleRes.buf != null)
                        s_returnedBufByPlayer[s.stateId] = staleRes.buf;
                }
                if (closeReader || destroyed)
                {
                    s_returnedBufByPlayer.Remove(s.stateId);
                    if (s_ioThread != null)
                    {
                        s_closeIds.Add(s.stateId);
                        Monitor.PulseAll(s_ioLock);
                    }
                }
            }
        }

        internal static void ShutdownWorker(bool quitting)
        {
            Thread t;
            lock (s_ioLock)
            {
                if (quitting) s_ioQuitting = true;
                s_workerGen++;
                s_pendingByPlayer.Clear();
                s_pendingOrder.Clear();
                s_queuedOrderIds.Clear();
                s_readyByPlayer.Clear();
                s_returnedBufByPlayer.Clear();
                s_closeIds.Clear();
                t = s_ioThread;
                s_ioThread = null;
                Monitor.PulseAll(s_ioLock);
            }
            if (t != null && t != Thread.CurrentThread)
                t.Join(500);
        }

        internal static void ResetForTests()
        {
            ShutdownWorker(false);
            lock (s_ioLock)
            {
                s_latestGenByPlayer.Clear();
                s_ioQuitting = false;
            }
            OnBeforeIoForTests = null;
            s_States.Clear();
            s_Clips.Clear();
            s_Configs.Clear();
            s_ClipObjects.Clear();
            s_Targets.Clear();
            s_NextStateId = 0;
            s_Folder = null;
            s_Step = 2.0;
            s_Installed = false;
        }

        static void IoWorkerLoop(long myGen)
        {
            var readers = new Dictionary<int, WorkerReader>();
            var closeBatch = new List<int>();
            try
            {
                while (true)
                {
                    IoRequest req = null;
                    FrameBuf returnedBuf = null;
                    closeBatch.Clear();
                    lock (s_ioLock)
                    {
                        while (s_workerGen == myGen && !s_ioQuitting && s_closeIds.Count == 0 && s_pendingOrder.Count == 0)
                            Monitor.Wait(s_ioLock);
                        if (s_workerGen != myGen || s_ioQuitting) break;
                        if (s_closeIds.Count > 0)
                        {
                            foreach (int cid in s_closeIds) closeBatch.Add(cid);
                            s_closeIds.Clear();
                        }
                        while (s_pendingOrder.Count > 0)
                        {
                            int pid = s_pendingOrder.Dequeue();
                            s_queuedOrderIds.Remove(pid);
                            IoRequest cand;
                            if (!s_pendingByPlayer.TryGetValue(pid, out cand)) continue;
                            s_pendingByPlayer.Remove(pid);
                            long latest;
                            if (!s_latestGenByPlayer.TryGetValue(pid, out latest) || cand.gen < latest)
                                continue;
                            req = cand;
                            if (s_returnedBufByPlayer.TryGetValue(pid, out returnedBuf))
                                s_returnedBufByPlayer.Remove(pid);
                            break;
                        }
                    }

                    // Dispose closed players' readers outside the lock so FileStream.Dispose never stalls main thread.
                    for (int i = 0; i < closeBatch.Count; i++)
                    {
                        int cid = closeBatch[i];
                        WorkerReader wr;
                        if (readers.TryGetValue(cid, out wr))
                        {
                            wr.Dispose();
                            readers.Remove(cid);
                        }
                    }

                    if (req == null) continue;

                    Action<string> hook = OnBeforeIoForTests;
                    if (hook != null) hook(req.path);

                    WorkerReader reader;
                    if (!readers.TryGetValue(req.stateId, out reader))
                    {
                        reader = new WorkerReader();
                        readers[req.stateId] = reader;
                    }
                    if (returnedBuf != null) reader.workBuf = returnedBuf;

                    IoResult res = ExecuteIoRequest(reader, req);

                    lock (s_ioLock)
                    {
                        long latest;
                        bool current = s_workerGen == myGen
                                       && !s_ioQuitting
                                       && !s_closeIds.Contains(req.stateId)
                                       && s_latestGenByPlayer.TryGetValue(req.stateId, out latest)
                                       && req.gen == latest;
                        if (!current)
                        {
                            if (res.buf != null) reader.workBuf = res.buf;
                        }
                        else
                        {
                            IoResult prev;
                            if (s_readyByPlayer.TryGetValue(req.stateId, out prev) && prev.buf != null)
                                reader.workBuf = prev.buf;
                            s_readyByPlayer[req.stateId] = res;
                        }
                    }
                }
            }
            finally
            {
                foreach (WorkerReader wr in readers.Values) wr.Dispose();
                readers.Clear();
                lock (s_ioLock)
                {
                    if (s_workerGen == myGen && s_ioThread == Thread.CurrentThread)
                        s_ioThread = null;
                    Monitor.PulseAll(s_ioLock);
                }
            }
        }

        static IoResult ExecuteIoRequest(WorkerReader reader, IoRequest req)
        {
            var res = new IoResult
            {
                stateId = req.stateId,
                gen = req.gen,
                clipName = req.clipName,
                index = req.index,
            };
            FrameBuf buf = reader.workBuf;
            reader.workBuf = null;
            if (buf == null) buf = new FrameBuf();

            if (req.isArchive)
            {
                if (reader.archive == null || !string.Equals(reader.path, req.path, StringComparison.Ordinal))
                {
                    if (reader.archive != null) { reader.archive.Dispose(); reader.archive = null; }
                    reader.path = null;
                    string err;
                    ArchiveReader ar = ArchiveReader.Open(req.path, out err);
                    if (ar == null)
                    {
                        reader.workBuf = buf;
                        res.archiveFailed = true;
                        res.warning = err;
                        return res;
                    }
                    reader.archive = ar;
                    reader.path = req.path;
                }
                int count = reader.archive.Count;
                res.archiveCount = count;
                if (count <= 0)
                {
                    reader.workBuf = buf;
                    return res;
                }
                int clamped = req.index;
                if (clamped < 0) clamped = 0;
                if (clamped >= count) clamped = count - 1;
                res.index = clamped;
                int size;
                try
                {
                    if (reader.archive.ReadFrameInto(clamped, ref buf.data, ref buf.prevLen, out size))
                    {
                        res.buf = buf;
                        res.size = size;
                        return res;
                    }
                }
                catch (Exception e)
                {
                    res.warning = "RubVideo: " + e.Message;
                }
                // Drop the open archive handle on read failure (e.g. stale FD after Vita sleep/resume) so the
                // next frame transparently reopens it; archiveFailed stays scoped to ArchiveReader.Open errors.
                if (reader.archive != null) { reader.archive.Dispose(); reader.archive = null; }
                reader.path = null;
                reader.workBuf = buf;
                return res;
            }

            // Legacy loose .jpg still read off the main thread.
            if (reader.archive != null)
            {
                reader.archive.Dispose();
                reader.archive = null;
                reader.path = null;
            }
            FileStream fs = null;
            try
            {
                fs = new FileStream(req.path, FileMode.Open, FileAccess.Read, FileShare.Read);
                long len = fs.Length;
                if (len <= 0 || len > ArchiveReader.MaxFrameBytes)
                {
                    reader.workBuf = buf;
                    return res;
                }
                int sz = (int)len;
                if (buf.data == null || buf.data.Length < sz)
                {
                    buf.data = new byte[sz];
                    buf.prevLen = 0;
                }
                if (!ArchiveReader.ReadExact(fs, buf.data, sz))
                {
                    if (buf.prevLen > 0) Array.Clear(buf.data, 0, Math.Min(buf.prevLen, buf.data.Length));
                    buf.prevLen = 0;
                    reader.workBuf = buf;
                    return res;
                }
                if (buf.prevLen > sz) Array.Clear(buf.data, sz, buf.prevLen - sz);
                buf.prevLen = sz;
                res.buf = buf;
                res.size = sz;
                return res;
            }
            catch (Exception e)
            {
                res.warning = "RubVideo: " + e.Message;
                reader.workBuf = buf;
                return res;
            }
            finally
            {
                if (fs != null) fs.Dispose();
            }
        }

        // ---- the picture ------------------------------------------------------------------------------------------

        static void DrainResult(State s)
        {
            IoResult res;
            if (!TryTakeResult(s.stateId, out res)) return;
            try
            {
                if (res.warning != null) Debug.LogWarning(res.warning);
                if (res.gen != s.requestGen || res.clipName != s.clipName) return;
                ClipInfo clip = null;
                if (s.clipName != null && s_Clips.TryGetValue(s.clipName, out clip))
                {
                    if (res.archiveFailed) { clip.archiveFailed = true; return; }
                    if (res.archiveCount > 0) clip.archiveCount = res.archiveCount;
                }
                if (res.buf == null || res.size <= 0 || res.buf.data == null) return;
                ApplyStill(s, res.buf.data, res.index);
                if (clip != null && clip.archiveCount > 0 && s.requestedStill >= clip.archiveCount)
                    s.requestedStill = res.index;
            }
            finally
            {
                if (res.buf != null) ReturnBuf(s.stateId, res.buf);
            }
        }

        static void ApplyStill(State s, byte[] bytes, int index)
        {
            // One texture a player: each still decodes into it in place (the old picture's GPU texture goes as the new
            // one is made), and markNonReadable drops the decoded CPU copy once it is uploaded.
            bool fresh = s.texture == null;
            if (fresh) s.texture = new Texture2D(2, 2, TextureFormat.RGB24, false);
            int w = s.texture.width, h = s.texture.height;
            if (!ImageConversion.LoadImage(s.texture, bytes, true))
            {
                if (fresh) { UnityEngine.Object.Destroy(s.texture); s.texture = null; }
                return;
            }
            if (!fresh && (s.texture.width != w || s.texture.height != h) && s.sprite != null)
            {
                UnityEngine.Object.Destroy(s.sprite);
                s.sprite = null;
            }
            s.shownStill = index;
            switch (s.config.renderMode)
            {
                case 0: case 1: ShowOnCamera(s); break;
                case 2: Blit(s); break;
            }
        }

        static void ShowStill(State s)
        {
            if (s_Folder == null || s.config == null || s.clipName == null) return;
            DrainResult(s);
            ClipInfo clip;
            if (!s_Clips.TryGetValue(s.clipName, out clip)) return;
            int count;
            if (clip.archive != null)
            {
                if (clip.archiveFailed) return;
                count = clip.archiveCount;
            }
            else
            {
                count = clip.stills.Length;
                if (count <= 0) return;
            }
            // Still i is the frame at i * step seconds (video_rules.py), shown until the next one's time.
            int index = s_Step > 0 ? (int)Math.Floor(s.time / s_Step) : 0;
            if (index < 0) index = 0;
            if (count > 0 && index >= count) index = count - 1;
            if (index == s.shownStill && s.texture != null) { KeepPlane(s); return; }
            if (s.requestedClip == clip.name && s.requestedStill == index && s.requestedGen == s.requestGen)
            {
                KeepPlane(s);
                return;
            }
            string path = System.IO.Path.Combine(s_Folder, clip.archive != null ? clip.archive : clip.stills[index]);
            SubmitIoRequest(s, clip.name, clip.archive != null, path, index);
            KeepPlane(s);
        }

        static void Blit(State s)
        {
            RenderTexture rt = Target(s.config.targetTexture);
            if (rt != null) Graphics.Blit(s.texture, rt);
        }

        static RenderTexture Target(string name)
        {
            if (name == null) return null;
            RenderTexture rt;
            if (s_Targets.TryGetValue(name, out rt) && rt != null) return rt;
            foreach (RenderTexture r in Resources.FindObjectsOfTypeAll<RenderTexture>())
                if (r != null && r.name == name) { s_Targets[name] = r; return r; }
            return null;
        }

        // CameraFarPlane / CameraNearPlane: a sprite filling the camera's view just inside that plane, behind (or in
        // front of) everything else the camera draws.
        static void ShowOnCamera(State s)
        {
            Camera cam = TargetCamera(s);
            if (cam == null)
            {
                if (!s.warnedCamera) Debug.LogWarning("RubVideo: " + s.player.name + ": no camera " + s.config.targetCamera);
                s.warnedCamera = true;
                return;
            }
            if (s.plane == null)
            {
                s.plane = new GameObject("RubVideo " + s.player.name);
                s.plane.AddComponent<SpriteRenderer>();
            }
            var sr = s.plane.GetComponent<SpriteRenderer>();
            bool far = s.config.renderMode == 0;
            float distance = far ? cam.farClipPlane * 0.98f : cam.nearClipPlane * 1.02f;
            float height = cam.orthographic ? cam.orthographicSize * 2f
                                            : 2f * distance * Mathf.Tan(cam.fieldOfView * 0.5f * Mathf.Deg2Rad);
            float ppu = s.texture.height / height;
            if (s.sprite == null || !Mathf.Approximately(s.sprite.pixelsPerUnit, ppu))
            {
                if (s.sprite != null) UnityEngine.Object.Destroy(s.sprite);
                s.sprite = Sprite.Create(s.texture, new Rect(0, 0, s.texture.width, s.texture.height), new Vector2(0.5f, 0.5f), ppu);
            }
            sr.sprite = s.sprite;
            sr.sortingLayerID = EdgeSortingLayer(!far);
            sr.sortingOrder = far ? short.MinValue : short.MaxValue;
            s.plane.layer = FirstLayer(cam.cullingMask);
            s.plane.transform.SetParent(cam.transform, false);
            s.plane.transform.localPosition = new Vector3(0, 0, distance);
            s.plane.transform.localRotation = Quaternion.identity;
            s.plane.transform.localScale = Vector3.one;
            s.plane.SetActive(true);
        }

        // The player's target camera: the camera at the table's path, in the player's scene if there is one there.
        static Camera TargetCamera(State s)
        {
            if (s.config.targetCamera == null) return Camera.main;
            Camera found = null;
            int build = s.player.gameObject.scene.buildIndex;
            foreach (Camera c in UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
            {
                if (PathOf(c.transform) != s.config.targetCamera) continue;
                if (c.gameObject.scene.buildIndex == build) return c;
                if (found == null) found = c;
            }
            return found ?? Camera.main;
        }

        // The first sorting layer (drawn first) or the last.
        static int EdgeSortingLayer(bool last)
        {
            int best = 0, bestValue = 0;
            bool any = false;
            foreach (SortingLayer l in SortingLayer.layers)
            {
                if (any && (last ? l.value <= bestValue : l.value >= bestValue)) continue;
                best = l.id;
                bestValue = l.value;
                any = true;
            }
            return best;
        }

        static void KeepPlane(State s)
        {
            if (s.plane != null && !s.plane.activeSelf) s.plane.SetActive(true);
        }

        static int FirstLayer(int mask)
        {
            for (int i = 0; i < 32; i++)
                if ((mask & (1 << i)) != 0) return i;
            return 0;
        }

        static void DropTexture(State s)
        {
            InvalidatePlayer(s, true, false);
            if (s.sprite != null) { UnityEngine.Object.Destroy(s.sprite); s.sprite = null; }
            if (s.texture != null) { UnityEngine.Object.Destroy(s.texture); s.texture = null; }
        }

        static void HidePicture(State s)
        {
            if (s.plane != null) UnityEngine.Object.Destroy(s.plane);
            s.plane = null;
            DropTexture(s);
        }

        // ---- the VideoPlayer API the VideoRedirect pass routes here ------------------------------------------------

        public static void VideoPlayer_Play(VideoPlayer self) { State s = Get(self); if (s != null) Start(s); }

        public static void VideoPlayer_Pause(VideoPlayer self)
        {
            State s = Get(self);
            if (s == null) return;
            if (!s.playing) Start(s);
            s.paused = true;
        }

        public static void VideoPlayer_Stop(VideoPlayer self)
        {
            State s = Get(self);
            if (s == null) return;
            s.playing = false;
            s.paused = false;
            s.prepared = false;
            s.time = 0;
            HidePicture(s);
        }

        public static void VideoPlayer_Prepare(VideoPlayer self)
        {
            State s = Get(self);
            if (s == null || s.prepared) return;
            s.prepared = true;
            if (s.prepareCompleted != null) s.prepareCompleted(self);
        }

        public static bool VideoPlayer_get_isPlaying(VideoPlayer self) { State s = Get(self); return s != null && s.playing && !s.paused; }
        public static bool VideoPlayer_get_isPaused(VideoPlayer self) { State s = Get(self); return s != null && s.paused; }
        public static bool VideoPlayer_get_isPrepared(VideoPlayer self) { State s = Get(self); return s != null && s.prepared; }

        public static VideoClip VideoPlayer_get_clip(VideoPlayer self)
        {
            State s = Get(self);
            if (s == null) return null;
            if (s.clipObject == null) s.clipObject = ClipObject(s.clipName);
            return s.clipObject;
        }

        public static void VideoPlayer_set_clip(VideoPlayer self, VideoClip value)
        {
            State s = Get(self);
            if (s == null) return;
            s.clipObject = value;
            string name = value != null ? value.name : null;
            if (name == s.clipName) return;
            s.clipName = name;
            s.time = 0;
            InvalidatePlayer(s, true, false);
            // Unity keeps playing, the new clip from its start (I2 Localize swaps a clip on a language change); a
            // stopped player is unprepared until it plays or prepares again.
            if (s.playing && name == null) VideoPlayer_Stop(self);
            else if (!s.playing) s.prepared = false;
        }

        public static double VideoPlayer_get_time(VideoPlayer self) { State s = Get(self); return s != null ? s.time : 0.0; }

        public static void VideoPlayer_set_time(VideoPlayer self, double value)
        {
            State s = Get(self);
            if (s == null) return;
            double length = Length(s);
            s.time = Math.Max(0.0, length > 0 ? Math.Min(value, length) : value);
        }

        public static long VideoPlayer_get_frame(VideoPlayer self)
        {
            State s = Get(self);
            if (s == null || s.clipName == null) return -1;
            ClipInfo c;
            if (!s_Clips.TryGetValue(s.clipName, out c) || c.length <= 0) return -1;
            return (long)(s.time * FrameRate(s.clipName));
        }

        public static ulong VideoPlayer_get_frameCount(VideoPlayer self)
        {
            State s = Get(self);
            return s != null && s.clipName != null ? (ulong)Math.Round(Length(s) * FrameRate(s.clipName)) : 0UL;
        }

        public static double VideoPlayer_get_length(VideoPlayer self) { State s = Get(self); return s != null ? Length(s) : 0.0; }
        public static bool VideoPlayer_get_isLooping(VideoPlayer self) { State s = Get(self); return s != null && s.looping; }
        public static void VideoPlayer_set_isLooping(VideoPlayer self, bool value) { State s = Get(self); if (s != null) s.looping = value; }
        public static float VideoPlayer_get_playbackSpeed(VideoPlayer self) { State s = Get(self); return s != null ? s.speed : 1f; }
        public static void VideoPlayer_set_playbackSpeed(VideoPlayer self, float value) { State s = Get(self); if (s != null) s.speed = value; }
        public static bool VideoPlayer_get_skipOnDrop(VideoPlayer self) { State s = Get(self); return s == null || s.skipOnDrop; }
        public static void VideoPlayer_set_skipOnDrop(VideoPlayer self, bool value) { State s = Get(self); if (s != null) s.skipOnDrop = value; }

        public static void VideoPlayer_add_started(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.started = (VideoPlayer.EventHandler)Delegate.Combine(s.started, value); }
        public static void VideoPlayer_remove_started(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.started = (VideoPlayer.EventHandler)Delegate.Remove(s.started, value); }
        public static void VideoPlayer_add_loopPointReached(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.loopPointReached = (VideoPlayer.EventHandler)Delegate.Combine(s.loopPointReached, value); }
        public static void VideoPlayer_remove_loopPointReached(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.loopPointReached = (VideoPlayer.EventHandler)Delegate.Remove(s.loopPointReached, value); }
        public static void VideoPlayer_add_prepareCompleted(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.prepareCompleted = (VideoPlayer.EventHandler)Delegate.Combine(s.prepareCompleted, value); }
        public static void VideoPlayer_remove_prepareCompleted(VideoPlayer self, VideoPlayer.EventHandler value)
        { State s = Get(self); if (s != null) s.prepareCompleted = (VideoPlayer.EventHandler)Delegate.Remove(s.prepareCompleted, value); }

        // VideoClip: the length and frame counts from the table (Radical doesn't read a clip's settings either).
        public static double VideoClip_get_length(VideoClip self)
        {
            ClipInfo c;
            return self != null && s_Clips.TryGetValue(self.name, out c) ? c.length : 0.0;
        }

        public static double VideoClip_get_frameRate(VideoClip self) { return self != null ? FrameRate(self.name) : 0.0; }

        public static ulong VideoClip_get_frameCount(VideoClip self)
        {
            return self != null ? (ulong)Math.Round(VideoClip_get_length(self) * FrameRate(self.name)) : 0UL;
        }

        static double FrameRate(string clip)
        {
            ClipInfo c;
            return clip != null && s_Clips.TryGetValue(clip, out c) ? c.frameRate : 0.0;
        }
    }

    // Steps every known VideoPlayer once a frame, starts play-on-awake ones as their GameObject becomes active and
    // stops them as it goes inactive, and forgets destroyed ones. A player is known from the first redirected call on
    // it, and the scene's are looked for after each scene load. Only a play-on-awake player that no script touches and
    // that appears later (an instantiated prefab: the tutorial window) waits for the rescan every 30 frames, up to half
    // a second late; scanning every frame (FindObjectsByType, inactive objects included) costs more than that is worth.
    public sealed class RubVideoDriver : MonoBehaviour
    {
        internal static bool rescan = true;
        int m_Frames;
        readonly List<RubVideo.State> m_Live = new List<RubVideo.State>();

        void Update()
        {
            if (rescan || ++m_Frames >= 30)
            {
                rescan = false;
                m_Frames = 0;
                foreach (VideoPlayer vp in FindObjectsByType<VideoPlayer>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                    RubVideo.Get(vp);
            }
            m_Live.Clear();
            m_Live.AddRange(RubVideo.States);
            bool gone = false;
            foreach (RubVideo.State s in m_Live)
            {
                if (s.player == null) { gone = true; continue; }
                bool active = s.player.gameObject.activeInHierarchy;
                if (active != s.wasActive)
                {
                    s.wasActive = active;
                    if (active && s.config != null && s.config.playOnAwake) RubVideo.VideoPlayer_Play(s.player);
                    else if (!active) RubVideo.VideoPlayer_Stop(s.player);
                }
                if (active) RubVideo.Step(s);
            }
            if (gone) RubVideo.ForgetDestroyed();
        }

        void OnDestroy()
        {
            RubVideo.ShutdownWorker(false);
        }

        void OnApplicationQuit()
        {
            RubVideo.ShutdownWorker(true);
        }
    }
}
