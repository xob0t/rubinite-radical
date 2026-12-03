// Microbenchmark for Track D0 gate 3 on PC and PS Vita (dn2cpp AOT).
// Adapted from xob0t/rubinite-vita (MIT, (c) 2026 xob0t):
//   - tools/downgrade/compat/FrameCosts.cs (Bench.Measure timing harness and call kernels)
//   - tools/downgrade/compat/Locks.cs (ElideMainThreadLocks verification)
// Stripped of all rubinite-vita diagnostic/flag dependencies.
//
// Invoked via Radical's generic RADICAL_BENCH_ENTRY=RubCompat.RubBench::Run hook
// (optional RADICAL_BENCH_ITERS=<N>, default 20000 to match rubinite-vita).

using System;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Text;
using System.Threading;
using PugTool.Unity.Singleton;
using UnityEngine;
using Stopwatch = System.Diagnostics.Stopwatch;

namespace RubCompat
{
    public static class RubBench
    {
        const int DefaultIters = 20000;
        const int WarmupIters = 64;

        static readonly object gate = new object();
        static int counter;
        static volatile int keepAliveSink;

        interface IBenchCallee
        {
            int Call(int x);
        }

        class BaseCallee : IBenchCallee
        {
            public virtual int Call(int x) { return x + 1; }
        }

        sealed class SubCallee : BaseCallee
        {
            public override int Call(int x) { return x + 3; }
        }

        struct StructCallee : IBenchCallee
        {
            public int Bias;
            public int Call(int x) { return x + Bias; }
        }

        sealed class GenericBox<T>
        {
            public T Value;
            [MethodImpl(MethodImplOptions.NoInlining)]
            public T Get() { return Value; }
        }

        sealed class BenchBehaviour : MonoBehaviour
        {
        }

        sealed class BenchSingleton : Singleton<BenchSingleton>
        {
        }

        sealed class GcNode
        {
            public GcNode Left;
            public GcNode Right;
            public byte[] Payload;
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static BaseCallee MakeBaseCallee(bool sub)
        {
            return sub ? (BaseCallee)new SubCallee() : new BaseCallee();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static IBenchCallee MakeIfaceCallee(bool sub)
        {
            return sub ? (IBenchCallee)new SubCallee() : new BaseCallee();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static Type TypeOf<T>() { return typeof(T); }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static T GenericEcho<T>(T value) { return value; }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static int CallConstrained<T>(T callee, int x) where T : IBenchCallee
        {
            return callee.Call(x);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static int CallConstrainedStruct<T>(ref T callee, int x) where T : struct, IBenchCallee
        {
            return callee.Call(x);
        }

        static int ReadIters()
        {
            string raw = Environment.GetEnvironmentVariable("RADICAL_BENCH_ITERS");
            int n;
            if (!string.IsNullOrEmpty(raw) &&
                int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) &&
                n >= 100 && n <= 10000000)
                return n;
            return DefaultIters;
        }

        static double TimeNsPerCall(Stopwatch clock, double perTickNs, int iters, Action warmup, Action body)
        {
            if (warmup != null) warmup();
            long t0 = clock.ElapsedTicks;
            body();
            long dt = clock.ElapsedTicks - t0;
            return dt * perTickNs / iters;
        }

        static string Fmt(double v, string spec)
        {
            return v.ToString(spec, CultureInfo.InvariantCulture);
        }

        static double Median3(double a, double b, double c)
        {
            if (a > b) { double t = a; a = b; b = t; }
            if (b > c) { double t = b; b = c; c = t; }
            if (a > b) { double t = a; a = b; b = t; }
            return b;
        }

        static GcNode[] BuildLiveGraph(int nodeCount, int payloadBytes)
        {
            var nodes = new GcNode[nodeCount];
            for (int i = 0; i < nodeCount; i++)
            {
                nodes[i] = new GcNode
                {
                    Payload = payloadBytes > 0 ? new byte[payloadBytes] : null
                };
            }
            for (int i = 0; i < nodeCount; i++)
            {
                nodes[i].Left = nodes[(i * 2 + 1) % nodeCount];
                nodes[i].Right = nodes[(i * 2 + 2) % nodeCount];
            }
            return nodes;
        }

        static void MeasureGcPhase(Stopwatch clock, double perTickMs, string label, int liveNodes, int payloadBytes, int garbageAllocs)
        {
            GcNode[] live = liveNodes > 0 ? BuildLiveGraph(liveNodes, payloadBytes) : null;
            if (live != null) keepAliveSink ^= live.Length;

            // Warmup one collection so heap state settles.
            GC.Collect();

            double[] runs = new double[3];
            long memBefore = GC.GetTotalMemory(false);
            for (int r = 0; r < runs.Length; r++)
            {
                if (garbageAllocs > 0)
                {
                    int acc = 0;
                    for (int i = 0; i < garbageAllocs; i++)
                    {
                        var tmp = new byte[256];
                        acc += tmp.Length;
                    }
                    keepAliveSink ^= acc;
                }
                long t0 = clock.ElapsedTicks;
                GC.Collect();
                long dt = clock.ElapsedTicks - t0;
                runs[r] = dt * perTickMs;
            }
            long memAfter = GC.GetTotalMemory(false);
            if (live != null) keepAliveSink ^= live[0].GetHashCode();

            double min = Math.Min(runs[0], Math.Min(runs[1], runs[2]));
            double med = Median3(runs[0], runs[1], runs[2]);
            double max = Math.Max(runs[0], Math.Max(runs[1], runs[2]));
            Debug.Log("RUB_BENCH gc " + label +
                      ": med=" + Fmt(med, "F3") + "ms" +
                      " min=" + Fmt(min, "F3") + "ms" +
                      " max=" + Fmt(max, "F3") + "ms" +
                      " runs=[" + Fmt(runs[0], "F3") + "," + Fmt(runs[1], "F3") + "," + Fmt(runs[2], "F3") + "]" +
                      " heap=" + (memBefore / 1024) + "->" + (memAfter / 1024) + "KiB");

            live = null;
            GC.Collect();
        }

        public static void Run()
        {
            int N = ReadIters();
            var clock = Stopwatch.StartNew();
            double freq = Stopwatch.Frequency;
            double perTickNs = 1e9 / freq;
            double perTickMs = 1e3 / freq;
            int sink = 0;
            bool checksOk = true;

            Debug.Log("RUB_BENCH start N=" + N + " freq=" + Stopwatch.Frequency + "Hz isHighRes=" + Stopwatch.IsHighResolution);

            // 1. Self-checks for ElideMainThreadLocks (helper + real rewritten PugTool Singleton<T>.Instance).
            Locks.MarkMainThread(false);
            bool takenOff = false;
            Locks.Enter(gate, ref takenOff);
            if (takenOff) Monitor.Exit(gate);

            Locks.MarkMainThread(true);
            bool takenOn = false;
            Locks.Enter(gate, ref takenOn);
            if (takenOn) Monitor.Exit(gate);

            // Check that a worker thread still takes the lock even when elideEnabled == true.
            string offMainStatus = "skip";
            try
            {
                bool workerTaken = false;
                bool workerRan = false;
                var worker = new Thread(() =>
                {
                    bool lt = false;
                    try
                    {
                        Locks.Enter(gate, ref lt);
                        workerTaken = lt;
                        workerRan = true;
                    }
                    finally
                    {
                        if (lt) Monitor.Exit(gate);
                    }
                });
                worker.Start();
                worker.Join();
                offMainStatus = workerRan && workerTaken ? "PASS" : "FAIL(ran=" + workerRan + ",taken=" + workerTaken + ")";
                if (!workerRan || !workerTaken) checksOk = false;
            }
            catch (Exception e)
            {
                offMainStatus = "EX(" + e.GetType().Name + ")";
            }

            // Initialize real rewritten PugTool.Unity.Singleton.Singleton<BenchSingleton>.Instance.
            Locks.MarkMainThread(false);
            BenchSingleton instTaken = BenchSingleton.Instance;
            Locks.MarkMainThread(true);
            BenchSingleton instElided = BenchSingleton.Instance;
            bool singletonSame = instTaken != null && object.ReferenceEquals(instTaken, instElided);

            if (!takenOff || takenOn || !singletonSame) checksOk = false;
            Debug.Log("RUB_BENCH check_locks: helperTakenOff=" + takenOff +
                      " helperTakenOn=" + takenOn +
                      " offMainThread=" + offMainStatus +
                      " singletonSame=" + singletonSame);

            // 2. Locks & core timing (same names as rubinite-vita FrameCosts.Bench for direct comparison).
            var lockLine = new StringBuilder("RUB_BENCH ns per call:");
            double nsLoop = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += i; },
                () => { for (int i = 0; i < N; i++) sink += i; });
            double nsStopwatch = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += (int)clock.ElapsedTicks; },
                () => { for (int i = 0; i < N; i++) sink += (int)clock.ElapsedTicks; });
            double nsThread = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += Thread.CurrentThread.ManagedThreadId; },
                () => { for (int i = 0; i < N; i++) sink += Thread.CurrentThread.ManagedThreadId; });
            double nsLock = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) { lock (gate) { counter++; } } },
                () => { for (int i = 0; i < N; i++) { lock (gate) { counter++; } } });
            double nsLockNested = TimeNsPerCall(clock, perTickNs, N,
                () => { lock (gate) { for (int i = 0; i < WarmupIters; i++) { lock (gate) { counter++; } } } },
                () => { lock (gate) { for (int i = 0; i < N; i++) { lock (gate) { counter++; } } } });

            Locks.MarkMainThread(false);
            double nsLockHelperTaken = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) { bool lt = false; try { Locks.Enter(gate, ref lt); counter++; } finally { if (lt) Monitor.Exit(gate); } } },
                () => { for (int i = 0; i < N; i++) { bool lt = false; try { Locks.Enter(gate, ref lt); counter++; } finally { if (lt) Monitor.Exit(gate); } } });

            Locks.MarkMainThread(true);
            double nsLockElided = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) { bool lt = false; try { Locks.Enter(gate, ref lt); counter++; } finally { if (lt) Monitor.Exit(gate); } } },
                () => { for (int i = 0; i < N; i++) { bool lt = false; try { Locks.Enter(gate, ref lt); counter++; } finally { if (lt) Monitor.Exit(gate); } } });

            Locks.MarkMainThread(false);
            double nsSingletonTaken = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += BenchSingleton.Instance != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += BenchSingleton.Instance != null ? 1 : 0; });

            Locks.MarkMainThread(true);
            double nsSingletonElided = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += BenchSingleton.Instance != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += BenchSingleton.Instance != null ? 1 : 0; });

            lockLine.Append(" loop=").Append(Fmt(nsLoop, "F0"))
                    .Append(" stopwatch=").Append(Fmt(nsStopwatch, "F0"))
                    .Append(" Thread.CurrentThread=").Append(Fmt(nsThread, "F0"))
                    .Append(" lock=").Append(Fmt(nsLock, "F0"))
                    .Append(" lockNested=").Append(Fmt(nsLockNested, "F0"))
                    .Append(" lockHelperTaken=").Append(Fmt(nsLockHelperTaken, "F0"))
                    .Append(" lockElided=").Append(Fmt(nsLockElided, "F0"))
                    .Append(" singletonTaken=").Append(Fmt(nsSingletonTaken, "F0"))
                    .Append(" singletonElided=").Append(Fmt(nsSingletonElided, "F0"));
            Debug.Log(lockLine.ToString());

            // 3. Dispatch: virtual, interface, delegate, generic methods & constrained generics.
            BaseCallee vCallee = MakeBaseCallee(true);
            IBenchCallee iCallee = MakeIfaceCallee(true);
            Func<int, int> del = x => x + 1;
            var sCallee = new StructCallee { Bias = 5 };
            var gBox = new GenericBox<BaseCallee> { Value = vCallee };

            double nsVirtual = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = vCallee.Call(sink); },
                () => { for (int i = 0; i < N; i++) sink = vCallee.Call(sink); });
            double nsInterface = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = iCallee.Call(sink); },
                () => { for (int i = 0; i < N; i++) sink = iCallee.Call(sink); });
            double nsDelegate = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = del(sink); },
                () => { for (int i = 0; i < N; i++) sink = del(sink); });
            double nsGenericRef = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += GenericEcho(vCallee) != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += GenericEcho(vCallee) != null ? 1 : 0; });
            double nsGenericVal = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = GenericEcho(sink + 1); },
                () => { for (int i = 0; i < N; i++) sink = GenericEcho(sink + 1); });
            double nsGenericIfaceRef = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = CallConstrained(vCallee, sink); },
                () => { for (int i = 0; i < N; i++) sink = CallConstrained(vCallee, sink); });
            double nsGenericIfaceStruct = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink = CallConstrainedStruct(ref sCallee, sink); },
                () => { for (int i = 0; i < N; i++) sink = CallConstrainedStruct(ref sCallee, sink); });
            double nsGenericClass = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += gBox.Get() != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += gBox.Get() != null ? 1 : 0; });

            var dispLine = new StringBuilder("RUB_BENCH dispatch ns per call:");
            dispLine.Append(" virtual=").Append(Fmt(nsVirtual, "F0"))
                    .Append(" interface=").Append(Fmt(nsInterface, "F0"))
                    .Append(" delegate=").Append(Fmt(nsDelegate, "F0"))
                    .Append(" genericMethodRef=").Append(Fmt(nsGenericRef, "F0"))
                    .Append(" genericMethodVal=").Append(Fmt(nsGenericVal, "F0"))
                    .Append(" genericIfaceRef=").Append(Fmt(nsGenericIfaceRef, "F0"))
                    .Append(" genericIfaceStruct=").Append(Fmt(nsGenericIfaceStruct, "F0"))
                    .Append(" genericClass=").Append(Fmt(nsGenericClass, "F0"));
            Debug.Log(dispLine.ToString());

            // 4. Engine & GetComponent calls.
            var go = new GameObject("RubBenchObj");
            Camera cam = go.AddComponent<Camera>();
            BenchBehaviour beh = go.AddComponent<BenchBehaviour>();
            Transform t = go.transform;
            Type camType = typeof(Camera);
            Type behType = typeof(BenchBehaviour);

            bool gcCamOk = t.GetComponent<Camera>() == cam && t.GetComponent(camType) == cam;
            bool gcBehOk = t.GetComponent<BenchBehaviour>() == beh && t.GetComponent(behType) == beh;
            if (!gcCamOk || !gcBehOk) checksOk = false;
            Debug.Log("RUB_BENCH check_engine: cam=" + (cam != null) + " beh=" + (beh != null) +
                      " getCompCam=" + gcCamOk + " getCompBeh=" + gcBehOk);

            double nsPos = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += (int)t.position.x; },
                () => { for (int i = 0; i < N; i++) sink += (int)t.position.x; });
            double nsDeltaTime = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += (int)Time.deltaTime; },
                () => { for (int i = 0; i < N; i++) sink += (int)Time.deltaTime; });
            double nsObjNull = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t == null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t == null ? 1 : 0; });
            double nsGameObj = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t.gameObject != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t.gameObject != null ? 1 : 0; });
            double nsTypeOf = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += TypeOf<Camera>() != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += TypeOf<Camera>() != null ? 1 : 0; });
            double nsGetCompCamGeneric = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t.GetComponent<Camera>() != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t.GetComponent<Camera>() != null ? 1 : 0; });
            double nsGetCompCamType = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t.GetComponent(camType) != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t.GetComponent(camType) != null ? 1 : 0; });
            double nsGetCompBehGeneric = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t.GetComponent<BenchBehaviour>() != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t.GetComponent<BenchBehaviour>() != null ? 1 : 0; });
            double nsGetCompBehType = TimeNsPerCall(clock, perTickNs, N,
                () => { for (int i = 0; i < WarmupIters; i++) sink += t.GetComponent(behType) != null ? 1 : 0; },
                () => { for (int i = 0; i < N; i++) sink += t.GetComponent(behType) != null ? 1 : 0; });

            var engLine = new StringBuilder("RUB_BENCH engine ns per call:");
            engLine.Append(" transform.position=").Append(Fmt(nsPos, "F0"))
                   .Append(" Time.deltaTime=").Append(Fmt(nsDeltaTime, "F0"))
                   .Append(" unityObject==null=").Append(Fmt(nsObjNull, "F0"))
                   .Append(" gameObject=").Append(Fmt(nsGameObj, "F0"))
                   .Append(" typeof=").Append(Fmt(nsTypeOf, "F0"))
                   .Append(" GetComponent<Camera>=").Append(Fmt(nsGetCompCamGeneric, "F0"))
                   .Append(" GetComponent(Camera)=").Append(Fmt(nsGetCompCamType, "F0"))
                   .Append(" GetComponent<MonoBehaviour>=").Append(Fmt(nsGetCompBehGeneric, "F0"))
                   .Append(" GetComponent(MonoBehaviour)=").Append(Fmt(nsGetCompBehType, "F0"));
            Debug.Log(engLine.ToString());

            // 5. GC pause measurement across baseline, live reference graphs, and transient garbage.
            MeasureGcPhase(clock, perTickMs, "empty", 0, 0, 0);
            MeasureGcPhase(clock, perTickMs, "live_2m", 8192, 256, 0);
            MeasureGcPhase(clock, perTickMs, "live_8m", 32768, 256, 0);
            MeasureGcPhase(clock, perTickMs, "garbage_4m", 0, 0, 16384);

            // 6. Summary.
            double lockSpeedup = nsLockElided > 0.1 ? nsLock / nsLockElided : 0.0;
            double singletonSpeedup = nsSingletonElided > 0.1 ? nsSingletonTaken / nsSingletonElided : 0.0;
            keepAliveSink ^= sink ^ counter;
            Debug.Log("RUB_BENCH_SUMMARY lockSpeedup=" + Fmt(lockSpeedup, "F2") + "x" +
                      " singletonSpeedup=" + Fmt(singletonSpeedup, "F2") + "x" +
                      " (sink " + (keepAliveSink & 1) + ")");
            Debug.Log("RUB_BENCH_DONE checks=" + (checksOk ? "PASS" : "FAIL"));
            if (!checksOk)
                throw new InvalidOperationException("RubBench self-checks failed");
        }
    }
}
