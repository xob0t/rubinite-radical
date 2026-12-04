// UnityDoorstop 4 entry point of the reference capture (docs/reference-capture.md).
//
// capture.py starts the real Rubinite with `--doorstop-enabled true --doorstop-target-assembly <this dll>` and
// RUBINITE_REFCAP=<config file> in its environment. Doorstop calls Start() once, in the game's Mono domain, before
// Unity loads the first scene. From here everything runs on Unity's main thread (Harmony patches, the sceneLoaded
// callback and the Driver component).
using System;
using System.IO;
using System.Reflection;

namespace Doorstop
{
    public static class Entrypoint
    {
        public static void Start()
        {
            string dir = System.IO.Path.GetDirectoryName(typeof(Entrypoint).Assembly.Location);
            // 0Harmony.dll sits next to this assembly, not in the game's Managed folder.
            AppDomain.CurrentDomain.AssemblyResolve += (sender, args) =>
            {
                string name = new AssemblyName(args.Name).Name;
                string path = System.IO.Path.Combine(dir, name + ".dll");
                return File.Exists(path) ? Assembly.LoadFrom(path) : null;
            };
            RefCapture.Capture.Boot();
        }
    }
}
