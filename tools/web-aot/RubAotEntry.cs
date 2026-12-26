// In-browser .NET 11 WebAssembly managed AOT pipeline for Rubinite:
//   Steam Unity 6000.3 Rubinite_Data/Managed/*.dll
//   -> Pre-replacement Cecil passes (9 assemblies referenced by RubCompat/replacements)
//   -> 5 Roslyn replacement assemblies (Unity.Postprocessing.Runtime, RubCompat,
//      Unity.2D.SpriteShape.Runtime, Unity.2D.Animation.Runtime, Coffee.UIParticle)
//   -> Remaining 8 game/middleware assemblies + Cecil passes + forbid/forbid_native + Bind checks
//   -> Transitive non-BCL closure (matching Radical tools/recovered/build.py stage_link)
//   -> RadicalDn2Cpp (C++17 emission into Emscripten MEMFS)
// Zero proprietary or game-specific binary bytes are embedded here.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices.JavaScript;
using System.Runtime.Versioning;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Mono.Cecil;
using Dn2Cpp;
using Dn2Cpp.Radical;

return;

[SupportedOSPlatform("browser")]
public static partial class RubAotExports
{
    static readonly HashSet<string> Dn2CppBclExact = new(StringComparer.OrdinalIgnoreCase)
    {
        "mscorlib",
        "netstandard",
        "System",
        "WindowsBase",
        "Mono.Security",
        "Mono.Posix",
        "Mono.Btls.Interface",
        "Mono.Simd",
        "Mono.WebBrowser",
    };

    static readonly string[] Dn2CppBclPrefixes = new[] { "System.", "Microsoft." };

    static bool IsDn2CppBcl(string asmName) =>
        Dn2CppBclExact.Contains(asmName) ||
        Dn2CppBclPrefixes.Any(p => asmName.StartsWith(p, StringComparison.OrdinalIgnoreCase));

    static readonly string[] PackRootNames = new[]
    {
        "Unity.Postprocessing.Runtime",
        "RubCompat",
        "Unity.2D.SpriteShape.Runtime",
        "Unity.2D.Animation.Runtime",
        "Coffee.UIParticle",
        "Assembly-CSharp",
        "Assembly-CSharp-firstpass",
        "PugTool",
        "RubyTextMeshPro",
        "AllIn1SpriteShaderAssembly",
        "UnityEngine.UI",
        "Unity.InternalAPIEngineBridge.004",
        "Unity.TextMeshPro",
        "UniTask",
        "Cinemachine",
        "FMODUnity",
        "InControl",
        "DOTween",
        "Unity.Timeline",
        "Febucci.TextAnimator.Runtime",
        "Unity.2D.Tilemap.Extras",
        "Sirenix.OdinInspector.Attributes",
    };

    readonly record struct AssemblyPassSpec(
        string Name,
        string[] Passes,
        string[] Forbid,
        string[] ForbidNative);

    readonly record struct ReplacementSpec(
        string Name,
        string SourceSubdir,
        bool AllowUnsafe,
        string[] References,
        string[] BoundBy);

    // Non-replacement assemblies referenced by replacements: repaired first to match stage_repair ordering.
    static readonly AssemblyPassSpec[] PreReplSpecs = new[]
    {
        new AssemblyPassSpec(
            "Assembly-CSharp",
            new[]
            {
                "Platform", "RubiniteFixes", "VideoRedirect", "VitaInput", "VitaPerf",
                "VitaSwitchCuts", "VitaScriptCuts", "VitaRenderCuts", "VitaLowCuts",
                "VitaQuality", "VitaFontAtlases", "VitaStaticCosmetics",
                "VitaHotScriptCuts", "VitaBossScriptCuts", "VitaArenaScriptCuts",
            },
            new[]
            {
                "Newtonsoft.Json", "com.rlabrecque.steamworks.net", "Mixpanel", "DiscordWebhook",
                "Coffee.UIParticle", "Unity.Burst", "Unity.Collections", "Unity.Mathematics",
                "Unity.2D.SpriteShape.Runtime", "Unity.2D.Animation.Runtime",
            },
            new[]
            {
                "steam_api64", "fmodstudio", "kernel32", "InControlNative",
                "XInputInterface", "lib_burst_generated",
            }),
        new AssemblyPassSpec(
            "Assembly-CSharp-firstpass",
            new[]
            {
                "Platform", "VideoRedirect", "VitaScriptCuts", "VitaRenderCuts",
                "VitaLowCuts", "VitaStaticCosmetics", "VitaArenaScriptCuts", "VitaChainBones",
            },
            Array.Empty<string>(),
            new[] { "steam_api64", "fmodstudio", "kernel32", "lib_burst_generated" }),
        new AssemblyPassSpec(
            "PugTool",
            new[] { "RubiniteFixes", "VitaLowCuts" },
            Array.Empty<string>(),
            Array.Empty<string>()),
        new AssemblyPassSpec(
            "UnityEngine.UI",
            Array.Empty<string>(),
            Array.Empty<string>(),
            Array.Empty<string>()),
        new AssemblyPassSpec(
            "Unity.TextMeshPro",
            new[] { "VitaFontAtlases" },
            Array.Empty<string>(),
            Array.Empty<string>()),
        new AssemblyPassSpec(
            "Cinemachine",
            new[] { "RubiniteFixes", "VitaSwitchCuts", "VitaArenaScriptCuts" },
            new[] { "Unity.Postprocessing.Runtime", "Unity.2D.PixelPerfect" },
            Array.Empty<string>()),
        new AssemblyPassSpec(
            "FMODUnity",
            new[] { "FmodRedirect", "VitaHotScriptCuts" },
            Array.Empty<string>(),
            new[] { "fmodstudio" }),
        new AssemblyPassSpec(
            "InControl",
            new[] { "Platform", "RubiniteFixes", "VitaInput", "VitaScriptCuts", "VitaHotScriptCuts" },
            Array.Empty<string>(),
            new[] { "InControlNative", "XInputInterface" }),
        new AssemblyPassSpec(
            "Unity.Timeline",
            Array.Empty<string>(),
            Array.Empty<string>(),
            Array.Empty<string>()),
    };

    static readonly ReplacementSpec[] ReplacementSpecs = new[]
    {
        new ReplacementSpec(
            "Unity.Postprocessing.Runtime",
            "postprocessing",
            false,
            new[]
            {
                "mscorlib.dll", "netstandard.dll", "System.dll",
                "UnityEngine.CoreModule.dll", "UnityEngine.PhysicsModule.dll",
            },
            new[] { "Assembly-CSharp" }),
        new ReplacementSpec(
            "RubCompat",
            "compat",
            true,
            new[]
            {
                "mscorlib.dll", "netstandard.dll", "System.dll", "System.Core.dll",
                "UnityEngine.CoreModule.dll", "UnityEngine.AudioModule.dll",
                "UnityEngine.PhysicsModule.dll", "UnityEngine.Physics2DModule.dll",
                "PugTool.dll", "Assembly-CSharp.dll", "Assembly-CSharp-firstpass.dll",
                "Cinemachine.dll", "FMODUnity.dll", "Unity.Timeline.dll",
                "UnityEngine.DirectorModule.dll", "Unity.Postprocessing.Runtime.dll",
                "UnityEngine.VideoModule.dll", "UnityEngine.ImageConversionModule.dll",
                "UnityEngine.InputLegacyModule.dll", "UnityEngine.AnimationModule.dll",
                "UnityEngine.ParticleSystemModule.dll", "UnityEngine.SpriteMaskModule.dll",
                "UnityEngine.UIModule.dll", "UnityEngine.UI.dll",
                "Unity.TextMeshPro.dll", "InControl.dll",
            },
            new[]
            {
                "Unity.2D.Animation.Runtime", "Assembly-CSharp", "Assembly-CSharp-firstpass",
                "PugTool", "Unity.TextMeshPro", "UniTask", "Cinemachine", "FMODUnity", "InControl",
            }),
        new ReplacementSpec(
            "Unity.2D.SpriteShape.Runtime",
            "compat/spriteshape",
            false,
            new[]
            {
                "mscorlib.dll", "netstandard.dll",
                "UnityEngine.CoreModule.dll", "UnityEngine.SpriteShapeModule.dll",
            },
            Array.Empty<string>()),
        new ReplacementSpec(
            "Unity.2D.Animation.Runtime",
            "compat/spriteskin",
            true,
            new[]
            {
                "mscorlib.dll", "netstandard.dll", "System.dll",
                "UnityEngine.CoreModule.dll", "RubCompat.dll",
            },
            Array.Empty<string>()),
        new ReplacementSpec(
            "Coffee.UIParticle",
            "compat/uiparticle",
            false,
            new[]
            {
                "mscorlib.dll", "netstandard.dll",
                "UnityEngine.CoreModule.dll", "UnityEngine.UIModule.dll",
                "UnityEngine.ParticleSystemModule.dll", "UnityEngine.UI.dll",
            },
            Array.Empty<string>()),
    };

    static readonly AssemblyPassSpec[] PostReplSpecs = new[]
    {
        new AssemblyPassSpec("RubyTextMeshPro", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("AllIn1SpriteShaderAssembly", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("Unity.InternalAPIEngineBridge.004", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("UniTask", new[] { "RubiniteFixes", "VitaPerf" }, Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("DOTween", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("Febucci.TextAnimator.Runtime", new[] { "TextAnimatorEffects" }, Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("Unity.2D.Tilemap.Extras", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
        new AssemblyPassSpec("Sirenix.OdinInspector.Attributes", Array.Empty<string>(), Array.Empty<string>(), Array.Empty<string>()),
    };

    static ModuleDefinition ReadModule(string path, string searchDir)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
        if (!string.IsNullOrEmpty(searchDir))
            resolver.AddSearchDirectory(Path.GetFullPath(searchDir));
        return ModuleDefinition.ReadModule(path, new ReaderParameters
        {
            AssemblyResolver = resolver,
            ReadingMode = ReadingMode.Immediate,
            InMemory = true,
        });
    }

    static bool ValidateAssembly(string path, string searchDir, string[] forbid, string[] forbidNative)
    {
        if (forbid.Length == 0 && forbidNative.Length == 0) return true;
        using var written = ReadModule(path, searchDir);
        bool ok = true;
        foreach (string f in forbid)
        {
            var left = AssemblyRefs.Find(written, f, Array.Empty<string>());
            if (left.Total == 0) continue;
            foreach (string o in left.Other) Console.Error.WriteLine($"ERROR {Path.GetFileName(path)} still names {f}: {o}");
            foreach (string m in left.Sites.Keys) Console.Error.WriteLine($"ERROR {Path.GetFileName(path)} still names {f}: {m}");
            ok = false;
        }
        if (forbidNative.Length > 0)
        {
            var pinvokes = AssemblyRefs.PInvokes(written, forbidNative);
            foreach (string o in pinvokes)
                Console.Error.WriteLine($"ERROR {Path.GetFileName(path)} still calls forbidden native module: {o}");
            if (pinvokes.Count > 0) ok = false;
        }
        if (!ok) File.Delete(path);
        return ok;
    }

    static int RepairAssembly(AssemblyPassSpec spec, string ilDir)
    {
        string path = Path.Combine(ilDir, spec.Name + ".dll");
        if (!File.Exists(path))
        {
            Console.Error.WriteLine($"rub-aot-wasm: missing assembly {spec.Name}.dll in {ilDir}");
            return 1;
        }
        if (spec.Passes.Length == 0 && spec.Forbid.Length == 0 && spec.ForbidNative.Length == 0)
            return 0;

        string tmp = path + ".patched";
        using (var module = ReadModule(path, ilDir))
        {
            foreach (string passName in spec.Passes)
            {
                var type = typeof(RubAotExports).Assembly.GetType(passName);
                if (type == null)
                {
                    Console.Error.WriteLine($"rub-aot-wasm: missing Cecil pass type {passName}");
                    return 1;
                }
                var runMethod = type.GetMethod(
                    "Run",
                    BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static,
                    null,
                    new[] { typeof(ModuleDefinition), typeof(List<string>), typeof(List<string>) },
                    null);
                if (runMethod == null || runMethod.ReturnType != typeof(int))
                {
                    Console.Error.WriteLine($"rub-aot-wasm: pass {passName} missing static int Run(ModuleDefinition, List<string>, List<string>)");
                    return 1;
                }
                var log = new List<string>();
                var errors = new List<string>();
                int sites = (int)runMethod.Invoke(null, new object[] { module, log, errors })!;
                foreach (string line in log) Console.WriteLine(line);
                foreach (string err in errors) Console.Error.WriteLine($"ERROR {spec.Name}.{passName}: {err}");
                Console.WriteLine($"pass {spec.Name}.{passName}: {sites} sites");
                if (errors.Count > 0)
                {
                    Console.Error.WriteLine($"pass {spec.Name}.{passName} reported {errors.Count} error(s)");
                    return 1;
                }
            }
            module.Write(tmp);
        }
        if (!ValidateAssembly(tmp, ilDir, spec.Forbid, spec.ForbidNative))
            return 1;
        File.Move(tmp, path, true);
        return 0;
    }

    static int CompileReplacement(ReplacementSpec spec, string srcRootDir, string ilDir)
    {
        string dir = Path.Combine(srcRootDir, spec.SourceSubdir);
        if (!Directory.Exists(dir))
        {
            Console.Error.WriteLine($"rub-aot-wasm: missing replacement source dir {dir}");
            return 1;
        }
        var sources = Directory.GetFiles(dir, "*.cs", SearchOption.TopDirectoryOnly)
            .OrderBy(f => f, StringComparer.Ordinal)
            .ToList();
        if (sources.Count == 0)
        {
            Console.Error.WriteLine($"rub-aot-wasm: no .cs sources in {dir}");
            return 1;
        }
        var parseOpts = new CSharpParseOptions(LanguageVersion.CSharp7_3);
        var trees = sources
            .Select(f => CSharpSyntaxTree.ParseText(File.ReadAllText(f), parseOpts, path: f))
            .ToList();
        var refs = new List<MetadataReference>();
        foreach (string rel in spec.References)
        {
            string full = Path.Combine(ilDir, rel);
            if (!File.Exists(full))
            {
                Console.Error.WriteLine($"rub-aot-wasm: {spec.Name} missing reference {rel} in {ilDir}");
                return 1;
            }
            refs.Add(MetadataReference.CreateFromFile(full));
        }
        var opts = new CSharpCompilationOptions(
            OutputKind.DynamicallyLinkedLibrary,
            optimizationLevel: OptimizationLevel.Release,
            allowUnsafe: spec.AllowUnsafe,
            deterministic: true,
            concurrentBuild: false,
            specificDiagnosticOptions: new Dictionary<string, ReportDiagnostic>
            {
                ["CS0618"] = ReportDiagnostic.Suppress,
                ["CS0612"] = ReportDiagnostic.Suppress,
                ["CS0649"] = ReportDiagnostic.Suppress,
                ["CS0414"] = ReportDiagnostic.Suppress,
                ["CS0169"] = ReportDiagnostic.Suppress,
                ["CS0067"] = ReportDiagnostic.Suppress,
                ["CS1701"] = ReportDiagnostic.Suppress,
                ["CS1702"] = ReportDiagnostic.Suppress,
            });
        var comp = CSharpCompilation.Create(spec.Name, trees, refs, opts);
        string outPath = Path.Combine(ilDir, spec.Name + ".dll");
        string tmpPath = outPath + ".built";
        using (var fs = File.Create(tmpPath))
        {
            var res = comp.Emit(fs);
            if (!res.Success)
            {
                foreach (var d in res.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error))
                    Console.Error.WriteLine($"roslyn {spec.Name}: {d}");
                return 1;
            }
        }
        File.Move(tmpPath, outPath, true);
        Console.WriteLine($"replaced {spec.Name}.dll ({sources.Count} sources, unsafe={spec.AllowUnsafe})");
        return 0;
    }

    static bool ComputeNonBclClosure(string ilDir, string[] rootNames, out List<string> closureDlls)
    {
        closureDlls = new List<string>();
        var seen = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        var missing = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        var pending = new Stack<string>(rootNames);
        while (pending.Count > 0)
        {
            string name = pending.Pop();
            if (seen.Contains(name) || missing.Contains(name)) continue;
            if (IsDn2CppBcl(name)) continue;
            string file = Path.Combine(ilDir, name + ".dll");
            if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || !File.Exists(file))
            {
                missing.Add(name);
                continue;
            }
            seen.Add(name);
            using var mod = ModuleDefinition.ReadModule(file, new ReaderParameters { ReadingMode = ReadingMode.Deferred });
            foreach (AssemblyNameReference r in mod.AssemblyReferences)
                pending.Push(r.Name);
        }
        if (missing.Count > 0)
        {
            Console.Error.WriteLine($"rub-aot-wasm: missing non-BCL closure dependencies: {string.Join(", ", missing)}");
            return false;
        }
        foreach (string n in seen)
            closureDlls.Add(Path.Combine(ilDir, n + ".dll"));
        return true;
    }

    [JSExport]
    public static int RunFullRubManagedPipeline(
        string managedDir,
        string bclDir,
        string replacementSrcDir,
        string workDir,
        string cppOutDir,
        string persistentCallsPath,
        string engineClassesPath,
        bool trimReflection)
    {
        try
        {
            return RunFullRubManagedPipelineCore(
                managedDir, bclDir, replacementSrcDir, workDir, cppOutDir,
                persistentCallsPath, engineClassesPath, trimReflection);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"rub-aot-wasm: fatal error: {ex}");
            return 99;
        }
    }

    static int RunFullRubManagedPipelineCore(
        string managedDir,
        string bclDir,
        string replacementSrcDir,
        string workDir,
        string cppOutDir,
        string persistentCallsPath,
        string engineClassesPath,
        bool trimReflection)
    {
        if (!Directory.Exists(managedDir) || !Directory.Exists(bclDir) || !Directory.Exists(replacementSrcDir))
        {
            Console.Error.WriteLine("rub-aot-wasm: missing input directory");
            return 2;
        }
        string coreLibPath = Path.Combine(bclDir, "System.Private.CoreLib.dll");
        string runtimeShimPath = Path.Combine(bclDir, "Dn2Cpp.Runtime.dll");
        if (!File.Exists(coreLibPath) || !File.Exists(runtimeShimPath))
        {
            Console.Error.WriteLine($"rub-aot-wasm: bclDir {bclDir} must contain System.Private.CoreLib.dll and Dn2Cpp.Runtime.dll");
            return 3;
        }

        var sw = Stopwatch.StartNew();
        string ilDir = Path.Combine(workDir, "il");
        Directory.CreateDirectory(ilDir);
        foreach (string dll in Directory.GetFiles(managedDir, "*.dll"))
            File.Copy(dll, Path.Combine(ilDir, Path.GetFileName(dll)), true);

        // 1. Pre-replacement Cecil passes (9 assemblies referenced by RubCompat / replacements).
        foreach (var spec in PreReplSpecs)
        {
            if (RepairAssembly(spec, ilDir) != 0) return 10;
        }
        Console.WriteLine($"[1/5] Pre-replacement passes done ({sw.Elapsed.TotalSeconds:F2}s)");

        // 2. Compile all 5 replacement assemblies in manifest order.
        foreach (var spec in ReplacementSpecs)
        {
            if (CompileReplacement(spec, replacementSrcDir, ilDir) != 0) return 20;
        }
        Console.WriteLine($"[2/5] Replacement assemblies built ({sw.Elapsed.TotalSeconds:F2}s)");

        // 3. Remaining non-replacement Cecil passes.
        foreach (var spec in PostReplSpecs)
        {
            if (RepairAssembly(spec, ilDir) != 0) return 30;
        }
        Console.WriteLine($"[3/5] Remaining passes done ({sw.Elapsed.TotalSeconds:F2}s)");

        // 4. Bind checks on every replacement's bound_by callers + non-BCL closure.
        foreach (var spec in ReplacementSpecs)
        {
            foreach (string user in spec.BoundBy)
            {
                string userDll = Path.Combine(ilDir, user + ".dll");
                if (Bind.Run(userDll, spec.Name, ilDir) != 0)
                {
                    Console.Error.WriteLine($"rub-aot-wasm: bind check failed for {user} -> {spec.Name}");
                    return 32;
                }
            }
        }
        if (!ComputeNonBclClosure(ilDir, PackRootNames, out var closureDlls))
            return 35;
        Console.WriteLine($"[4/5] Bind checks + closure ({closureDlls.Count} assemblies) done ({sw.Elapsed.TotalSeconds:F2}s)");

        // 5. Run RadicalDn2Cpp -> cppOutDir (matching build.py: Input = PackRootNames[0] + ".dll").
        string inputName = PackRootNames[0] + ".dll";
        string inputDll = Path.Combine(ilDir, inputName);
        var refs = new List<string>();
        foreach (string f in closureDlls)
        {
            if (Path.GetFileName(f).Equals(inputName, StringComparison.OrdinalIgnoreCase)) continue;
            refs.Add(f);
        }
        refs.Add(coreLibPath);
        refs.Add(runtimeShimPath);

        Directory.CreateDirectory(cppOutDir);
        var linkXml = new List<string>();
        List<(string Assembly, string Type)>? persistentArgTypes = null;
        if (!string.IsNullOrEmpty(persistentCallsPath) && File.Exists(persistentCallsPath))
        {
            string? lx = PersistentCalls.WriteLinkXml(persistentCallsPath, refs.Prepend(inputDll), cppOutDir);
            if (lx != null) linkXml.Add(lx);
            persistentArgTypes = PersistentCalls.ReadArgTypes(persistentCallsPath);
        }
        string[]? engineClassList = (!string.IsNullOrEmpty(engineClassesPath) && File.Exists(engineClassesPath))
            ? File.ReadAllLines(engineClassesPath)
                .Select(l => l.Trim())
                .Where(l => l.Length > 0 && !l.StartsWith("#", StringComparison.Ordinal))
                .ToArray()
            : null;

        var options = new TranspileOptions
        {
            Input = inputDll,
            References = refs,
            OutDir = cppOutDir,
            SplitBytes = 1 << 20,
            AutoRef = true,
            DefaultRefDir = bclDir,
            UseILDiet = false,
            StrippingLevel = StrippingLevel.High,
            ReflectionTrimLevel = trimReflection ? ReflectionTrimLevel.Conservative : ReflectionTrimLevel.None,
            FloatSemantics = FloatSemantics.Ieee32,
            LinkXmlFiles = linkXml,
            Backend = new RadicalBackend(
                rootAllAppMethods: true,
                rootAssemblies: PackRootNames,
                preserveListPaths: Array.Empty<string>(),
                trimEngineMetadata: trimReflection,
                invokerUnitDir: cppOutDir,
                stripUiToolkit: true,
                persistentCallArgTypes: persistentArgTypes,
                dataEngineClasses: engineClassList),
        };

        int rc = TranspileDriver.Run(options);
        Console.WriteLine($"[5/5] RadicalDn2Cpp done rc={rc} trim={trimReflection} ({sw.Elapsed.TotalSeconds:F2}s)");
        return rc;
    }
}
