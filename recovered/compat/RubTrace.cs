// RubTrace: a read-only state trace for writing and checking input routes (scripts/input/*.txt).
//
// TEST-ONLY. Nothing calls it from the game: a run turns it on through Radical's RADICAL_TEST_CALLS harness
// (docs/run-harness.md in Radical), e.g. with a calls file containing:
//   frame 1 call RubCompat.RubTrace Install 30
// and RADICAL_TEST_CALLS_ALLOW="RubCompat.RubTrace.Install(i)". Every `interval` frames it logs one line,
//   RUB_TRACE f=<frame> t=<time> rt=<realtimeSinceStartup> scene=<active scene> app=<state> ctl=<controller>
//             player=(x,y) hp=<hp>/<max> st=<state> bottles=<n> cam=(x,y)
//             boss=<name> (x,y) hp=<hp>/<max> dead=<bool> bossnodes=<the boss's behaviour tree's current nodes>
//             dummy=(x,y) hp=<hp> type=<training type> tut=<step type> nodes=<the tutorial tree's current nodes>
//             dialogue=<state> cutscene=<playing controller> current=<ApplicationCore.currentCutScene>
//             titlebuttons=<TitleMenu.buttonActive> option=<MenuCore.enableOption> (on the TitleMenu)
// and a line at each scene change. The trace changes nothing in the game.
//
// RubTrace.LoadLevel(<build index>) (allowlist "RubCompat.RubTrace.LoadLevel(i)") is the one call that does: it
// loads a level through the game's own ApplicationCore.LoadLevel, as a scene warp for a test that skips the
// scenes before it (the earlier port's -rub-scene). A route that uses it says so.
//
// Two more TEST-ONLY calls change the fight, through the game's own fields, so a scripted route can reach a boss's
// win (its victory sequence, reward, save and return to the hub) without a bot that plays well. A route that uses
// them says so:
//   RubTrace.BossHp(<hp>)  (allowlist "RubCompat.RubTrace.BossHp(i)"): the level boss's HP (EnemyCoreBase.HP) set
//                          once to <hp>, so the route's own hits finish it;
//   RubTrace.God(<1|2|0>)  (allowlist "RubCompat.RubTrace.God(i)"): while on, the player's HP (PlayerCore.HP) goes
//                          back to full whenever it falls under half (1) or below full (2: for bosses whose single
//                          hits take more than half, like QueenLevel's King);
//   RubTrace.NearBoss(1)   (allowlist "RubCompat.RubTrace.NearBoss(i)"): once the level boss is dead (now or later),
//                          the player is kept at its ExecutionInteractItem (the player's transform) until a cutscene
//                          plays (the execution), so Execute (E) reaches it wherever and whenever the fight ended (a long fight
//                          doesn't replay to the frame);
//   RubTrace.ToExit(1)     (allowlist "RubCompat.RubTrace.ToExit(i)"): leaves the arena after a boss fight. While
//                          drops are on the ground (DropItemManager.getableItems, which the exit waits for), the
//                          player's center is put on the first one (where it is taken); once the level's exit (the BackPoint InteractItem) is
//                          active and no cutscene plays, at the exit, until a cutscene plays (the way out), so Interact
//                          (E) reaches it wherever the fight ended.
// The trace line says whether that exit is on (exit=on|off) when the level has one.
//
// RUBINITE_TRACE_EXACT=1 adds a RUB_DET line every FixedUpdate and frame: full-precision times, positions, velocities
// and a probe of UnityEngine.Random's state, for tools/determinism.py, and the same lines the real game writes with
// capture.py --exact (tools/reference-capture/det_compare.py lines them up).
// RUBINITE_SEED_ON_LOAD=<scene>:<seed> (with Install) calls UnityEngine.Random.InitState(<seed>) when <scene> first
// loads, as capture.py --seed-on-load does in the real game, whose Random Unity seeds from the clock.
// RUBINITE_FIXED_DT_AT_START=<seconds> (with Install by frame 2) sets Time.fixedDeltaTime in frame 2's Update, as
// capture.py --fixed-dt-at-start does: the fixed steps then keep one phase against the frames from the start, where the
// game's own switch (TimeScaleManager, 0.02 -> 0.016 on the level warp) sets it wherever the warp lands.
using System;
using System.Text;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    public class RubTrace : MonoBehaviour
    {
        static RubTrace instance;
        int interval = 30;
        string lastScene = "";
        PlayerCore.State lastPlayerState;
        int nextLog;
        static bool god, nearBoss, nearBossPlaced, toExit, toExitPlaced;
        static float godBelow = 0.5f;
        static int godRefills;
        static bool s_TraceExact;
        static bool s_TracePoison;
        static string s_SeedOnLoad;
        static string s_FixedDtAtStart;

        public static void Install(int interval)
        {
            if (instance != null) return;
            s_TraceExact = !string.IsNullOrEmpty(VitaEnv.Get("RUBINITE_TRACE_EXACT", "RADICAL_GAME_TRACE_EXACT"));
            s_TracePoison = !string.IsNullOrEmpty(VitaEnv.Get("RUBINITE_TRACE_POISON", "RADICAL_GAME_TRACE_POISON"));
            s_SeedOnLoad = VitaEnv.Get("RUBINITE_SEED_ON_LOAD", "RADICAL_GAME_SEED_ON_LOAD");
            s_FixedDtAtStart = VitaEnv.Get("RUBINITE_FIXED_DT_AT_START", "RADICAL_GAME_FIXED_DT_AT_START");
            var go = new GameObject("RubTrace");
            DontDestroyOnLoad(go);
            instance = go.AddComponent<RubTrace>();
            instance.interval = Math.Max(1, interval);
            SceneManager.sceneLoaded += OnSceneLoaded;
            Debug.Log("RUB_TRACE installed, every " + instance.interval + " frames; layer InteractItem = "
                      + LayerMask.NameToLayer("InteractItem") + ", queriesHitTriggers " + Physics2D.queriesHitTriggers);
        }

        // The build's scenes, by build index (EditorBuildSettings; Radical's log lists them as "settings scene N").
        static readonly string[] LevelNames = {
            "GameStartup", "TitleMenu", "Intro", "Prologue", "NamelessChurch", "Corridor", "PrisonCell", "Map",
            "TutorialLevel", "BeastLevel", "GuardianLevel", "ChallengeSetupGuardian", "ChallengeSetupBeast",
            "DemoEnd", "MasterSceneCamp", "KingdomDoor", "TutorialSpecialAttackLevel", "TutorialShootLevel",
            "PlagueLevel", "GhostLevel", "EyesTreeLevel", "MasterLevel", "NestlingLevel", "PlagueRootLevel",
            "CultLevel", "GuardianLevel2", "QueenLevel", "WitchLevel", "Witch2Level", "Witch_FirstRunLevel", "Hall",
            "Garden", "Corridor2", "Corridor3", "Library", "MirrorRoom", "BedRoom", "Office", "NunRoom", "WitchRoom",
            "Belfry", "FirstRunEnding", "MasterMemoryAndExecution", "WhiteRoom", "DarkRubyLevel", "ChallengeArea",
            "BloodSea", "QueenSceneCamp", "EndingSea", "BadWichiwi", "SceneTransition"
        };

        public static void LoadLevel(int buildIndex)
        {
            if (buildIndex < 0 || buildIndex >= LevelNames.Length)
            {
                Debug.Log("RUB_TRACE LoadLevel: no level at build index " + buildIndex);
                return;
            }
            Debug.Log("RUB_TRACE TEST-ONLY warp: ApplicationCore.LoadLevel(" + LevelNames[buildIndex] + ")");
            PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(LevelNames[buildIndex]);
        }

        // TEST-ONLY: plays one FMOD event by its events.json index (for offline real-FMOD parity checks).
        public static void PlayFmodEvent(int eventIndex)
        {
            RubFmod.FmodNative.PlayOneShotIndex(eventIndex);
        }

        public static void BossHp(int hp)
        {
            LevelManager level = null;
            try { level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null; } catch (Exception) { }
            if (level == null || level.boss == null)
            {
                Debug.Log("RUB_TRACE BossHp: no level boss");
                return;
            }
            if (level.boss is PlagueRootCore)
            {
                int n = 0;
                foreach (var w in FindObjectsByType<PlagueRootBodyManager>(FindObjectsSortMode.None))
                {
                    if (w.isDead) continue;
                    Debug.Log("RUB_TRACE TEST-ONLY boss hp: " + w.name + " " + w.HP.ToString("0.#") + " -> " + hp);
                    w.HP = hp;
                    n++;
                }
                if (n == 0) Debug.Log("RUB_TRACE BossHp: no active PlagueRootBodyManager");
                return;
            }
            Debug.Log("RUB_TRACE TEST-ONLY boss hp: " + level.boss.name + " " + level.boss.HP.ToString("0.#") + " -> " + hp);
            level.boss.HP = hp;
        }

        // Where Execute is reached: the centre of the boss's ExecutionInteractItem collider (it can sit off the boss's
        // own position), else just beside the boss.
        static Vector3 ExecutePoint(EnemyCoreBase boss)
        {
            foreach (var item in boss.GetComponentsInChildren<InteractItem>(true))
                if (item.name == "ExecutionInteractItem")
                {
                    var box = item.GetComponent<Collider2D>();
                    if (box != null && box.enabled && item.gameObject.activeInHierarchy) return box.bounds.center;
                }
            return boss.transform.position + new Vector3(0.3f, -0.3f, 0f);
        }

        // The level's exit after its boss fight: the BackPoint InteractItem, active or not; null when there is none.
        static InteractItem Exit()
        {
            foreach (var item in FindObjectsByType<InteractItem>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                if (item.name == "BackPoint" && item.gameObject.scene.IsValid()) return item;
            return null;
        }

        static bool CutscenePlaying()
        {
            foreach (var c in FindObjectsByType<CutSceneController>(FindObjectsSortMode.None))
                if (c.isPlaying) return true;
            return false;
        }

        public static void ToExit(int on)
        {
            toExit = on != 0;
            Debug.Log("RUB_TRACE TEST-ONLY to exit " + (toExit ? "on" : "off"));
        }

        public static void NearBoss(int on)
        {
            nearBoss = on != 0;
            Debug.Log("RUB_TRACE TEST-ONLY near boss " + (nearBoss ? "on" : "off"));
        }

        public static void God(int on)
        {
            god = on != 0;
            godBelow = on == 2 ? 1f : 0.5f;
            Debug.Log("RUB_TRACE TEST-ONLY god " + (god ? (on == 2 ? "on, below full" : "on") : "off"));
        }

        static bool fixedDtSet;

        void Update()
        {
            if (!fixedDtSet && Time.frameCount >= 2)
            {
                fixedDtSet = true;
                float fdt;
                string v = s_FixedDtAtStart;
                if (v != null && float.TryParse(v, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out fdt) && fdt > 0)
                {
                    Time.fixedDeltaTime = fdt;
                    Debug.Log("RUB_TRACE TEST-ONLY Time.fixedDeltaTime = " + fdt.ToString("R") + " at f=" + Time.frameCount);
                }
            }
            if (toExit)
            {
                PlayerCore pl = null;
                try { pl = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null; } catch (Exception) { }
                InteractItem exit = Exit();
                var drops = GamePlayCore.Instance != null && GamePlayCore.Instance.dropItemManager != null
                    ? GamePlayCore.Instance.dropItemManager.getableItems : null;
                if (pl != null && exit != null && !exit.gameObject.activeInHierarchy && drops != null && drops.Count > 0 &&
                    drops[0] != null && !CutscenePlaying())
                {
                    // A drop is taken within 0.2 of the player's center (IGetableItem.Process): put the center on it.
                    Vector3 c = pl.center != null ? pl.center.position : pl.transform.position;
                    Vector2 gap = (Vector2)(drops[0].transform.position - c);
                    if (gap.magnitude > 0.1f)
                    {
                        Debug.Log("RUB_TRACE TEST-ONLY to exit: the player put on drop " + drops[0].name + " (" + drops.Count + " left) at f=" + Time.frameCount);
                        pl.transform.position += new Vector3(gap.x, gap.y, 0f);
                    }
                }
                if (pl != null && exit != null && exit.gameObject.activeInHierarchy)
                {
                    if (CutscenePlaying())
                    {
                        if (toExitPlaced) { toExit = false; Debug.Log("RUB_TRACE TEST-ONLY to exit off: a cutscene plays at f=" + Time.frameCount); }
                    }
                    else
                    {
                        var box = exit.GetComponent<Collider2D>();
                        Vector3 p = box != null ? box.bounds.center : exit.transform.position;
                        p.z = pl.transform.position.z;
                        if ((pl.transform.position - p).sqrMagnitude > 0.04f)
                        {
                            if (!toExitPlaced) Debug.Log("RUB_TRACE TEST-ONLY to exit: the player put at " + exit.name + " at f=" + Time.frameCount);
                            toExitPlaced = true;
                            pl.transform.position = p;
                        }
                    }
                }
            }
            if (!god && !nearBoss) return;
            PlayerCore player = null;
            try { player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null; } catch (Exception) { }
            if (player == null || player.Attr == null) return;
            if (nearBoss)
            {
                LevelManager level = null;
                try { level = GamePlayCore.Instance.levelManager; } catch (Exception) { }
                if (level != null && level.boss != null && level.boss.isDead)
                {
                    bool playing = false;
                    foreach (var c in FindObjectsByType<CutSceneController>(FindObjectsSortMode.None))
                        if (c.isPlaying) { playing = true; break; }
                    if (playing)
                    {
                        nearBoss = false;
                        Debug.Log("RUB_TRACE TEST-ONLY near boss off: a cutscene plays at f=" + Time.frameCount);
                    }
                    else
                    {
                        Vector3 p = ExecutePoint(level.boss);
                        p.z = player.transform.position.z;
                        if ((player.transform.position - p).sqrMagnitude > 0.04f)
                        {
                            if (!nearBossPlaced) Debug.Log("RUB_TRACE TEST-ONLY near boss: the player put beside " + level.boss.name + " at f=" + Time.frameCount);
                            nearBossPlaced = true;
                            player.transform.position = p;
                        }
                    }
                }
            }
            if (!god) return;
            if (player.poison_Debuff != null) try { player.poison_Debuff.Clear(); } catch (Exception) { }
            float max = player.Attr.maxHP;
            if (max > 0 && player.HP > 0 && player.HP < max * godBelow)
            {
                player.HP = max;
                godRefills++;
                Debug.Log("RUB_TRACE TEST-ONLY god refill " + godRefills + " at f=" + Time.frameCount);
            }
        }

        // RUBINITE_TRACE_EXACT=1 (with Install): every FixedUpdate and frame, a RUB_DET line with the times, the
        // player's and level boss's positions and velocities at full precision, and a probe of UnityEngine.Random's state
        // (drawn and put back), to find where two runs of the same inputs part (tools/determinism.py).
        void FixedUpdate()
        {
            if (!s_TraceExact) return;
            DetLine("fixed");
        }

        static bool seeded;

        // RUBINITE_SEED_ON_LOAD (see the top of the file), and the load's frame for the exact trace.
        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (s_TraceExact)
                Debug.Log("RUB_DET load scene=" + scene.name + " f=" + Time.frameCount + " t=" + Time.time.ToString("R"));
            string spec = s_SeedOnLoad;
            int colon = spec != null ? spec.LastIndexOf(':') : -1;
            if (seeded || colon <= 0 || spec.Substring(0, colon) != scene.name) return;
            int seed;
            if (!int.TryParse(spec.Substring(colon + 1), out seed)) return;
            seeded = true;
            UnityEngine.Random.InitState(seed);
            Debug.Log("RUB_TRACE TEST-ONLY Random.InitState(" + seed + ") at the load of " + scene.name + ", f=" + Time.frameCount);
        }

        static void DetLine(string phase)
        {
            var rs = UnityEngine.Random.state;
            float probe = UnityEngine.Random.value;
            UnityEngine.Random.state = rs;
            var sb = new StringBuilder(256);
            sb.Append("RUB_DET ").Append(phase).Append(" f=").Append(Time.frameCount).Append(" t=").Append(Time.time.ToString("R"))
              .Append(" dt=").Append(Time.deltaTime.ToString("R")).Append(" ut=").Append(Time.unscaledTime.ToString("R"))
              .Append(" td=").Append(Time.timeAsDouble.ToString("R")).Append(" ftd=").Append(Time.fixedTimeAsDouble.ToString("R"))
              .Append(" ft=").Append(Time.fixedTime.ToString("R")).Append(" fdt=").Append(Time.fixedDeltaTime.ToString("R"))
              .Append(" ts=").Append(Time.timeScale.ToString("R")).Append(" rnd=").Append(probe.ToString("R"));
            PlayerCore player = null;
            try { player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null; } catch (Exception) { }
            if (player != null)
            {
                Vector3 p = player.transform.position;
                sb.Append(" pl=").Append(p.x.ToString("R")).Append(',').Append(p.y.ToString("R"));
                var rb = player.GetComponent<Rigidbody2D>();
                if (rb != null) sb.Append(" plv=").Append(rb.linearVelocity.x.ToString("R")).Append(',').Append(rb.linearVelocity.y.ToString("R"));
                sb.Append(" php=").Append(player.HP.ToString("R")).Append(" st=").Append(player.state);
            }
            LevelManager level = null;
            try { level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null; } catch (Exception) { }
            if (level != null && level.boss != null)
            {
                Vector3 b = level.boss.transform.position;
                sb.Append(" boss=").Append(b.x.ToString("R")).Append(',').Append(b.y.ToString("R")).Append(" bhp=").Append(level.boss.HP.ToString("R"));
                var brb = level.boss.GetComponent<Rigidbody2D>();
                if (brb != null) sb.Append(" bv=").Append(brb.linearVelocity.x.ToString("R")).Append(',').Append(brb.linearVelocity.y.ToString("R"));
                var bbt = level.boss.GetComponent<BehaviourTreeComponent>();
                if (bbt != null && bbt.tree != null && bbt.tree.CurrentNodes != null)
                {
                    sb.Append(" node=");
                    foreach (var n in bbt.tree.CurrentNodes) sb.Append(n != null ? n.GetType().Name : "null").Append(';');
                }
            }
            if (phase == "late")
            {
                // Every playing PlayableDirector's time: when a Timeline starts advancing and stops.
                foreach (var d in UnityEngine.Object.FindObjectsByType<UnityEngine.Playables.PlayableDirector>(FindObjectsSortMode.InstanceID))
                    if (d.state == UnityEngine.Playables.PlayState.Playing)
                        sb.Append(" dir:").Append(d.name.Replace(' ', '_')).Append('=').Append(d.time.ToString("R"));
            }
            Debug.Log(sb.ToString());
        }

        static readonly System.Collections.Generic.Dictionary<int, bool> s_PoisonColliderState =
            new System.Collections.Generic.Dictionary<int, bool>();

        static void TracePoisonSmoke()
        {
            PoisonSmoke[] smokes = UnityEngine.Object.FindObjectsByType<PoisonSmoke>(FindObjectsSortMode.None);
            if (smokes == null) return;
            for (int i = 0; i < smokes.Length; i++)
            {
                PoisonSmoke s = smokes[i];
                if (s == null) continue;
                int id = s.GetInstanceID();
                Collider2D col = s.GetComponent<Collider2D>();
                bool on = col != null && col.enabled;
                bool prev;
                if (!s_PoisonColliderState.TryGetValue(id, out prev) || prev != on)
                {
                    s_PoisonColliderState[id] = on;
                    bool playing = s.particleSystem != null && s.particleSystem.isPlaying;
                    Debug.Log("RUB_DET poison_smoke f=" + Time.frameCount + " t=" + Time.time.ToString("R") +
                        " name=" + s.name + " col=" + (on ? "1" : "0") + " ps_playing=" + (playing ? "1" : "0"));
                }
            }
        }

        void LateUpdate()
        {
            if (s_TraceExact) DetLine("late");
            if (s_TracePoison) TracePoisonSmoke();
            string scene = SceneManager.GetActiveScene().name;
            if (scene != lastScene)
            {
                Debug.Log("RUB_TRACE f=" + Time.frameCount + " scene " + lastScene + " -> " + scene);
                lastScene = scene;
            }
            PlayerCore player = null;
            try { player = GamePlayCore.Instance != null ? GamePlayCore.Instance.player : null; } catch (Exception) { }
            bool stateChanged = player != null && player.state != lastPlayerState;
            if (player != null) lastPlayerState = player.state;
            if (Time.frameCount < nextLog && !stateChanged) return;
            if (Time.frameCount >= nextLog) nextLog = Time.frameCount + interval;
            try { Debug.Log(Line(scene, player)); }
            catch (Exception e) { Debug.Log("RUB_TRACE f=" + Time.frameCount + " failed: " + e.GetType().Name + " " + e.Message); }
        }

        // A lesson's counters and check boxes: "<count>/<needed>,..|<box states as 0/1>".
        static void Counts(StringBuilder sb, string label, CheckCount[] counts, CheckBox[] boxes)
        {
            sb.Append(label);
            if (counts != null)
                foreach (var c in counts)
                    if (c != null) sb.Append(c.count).Append('/').Append(c.requirableCount).Append(',');
            sb.Append('|');
            if (boxes != null)
                foreach (var b in boxes)
                    if (b != null) sb.Append(b.state ? '1' : '0');
        }

        static string V(Vector3 v) { return "(" + v.x.ToString("0.00") + "," + v.y.ToString("0.00") + ")"; }

        static string Line(string scene, PlayerCore player)
        {
            var sb = new StringBuilder(256);
            sb.Append("RUB_TRACE f=").Append(Time.frameCount).Append(" t=").Append(Time.time.ToString("0.00"))
              .Append(" rt=").Append(Time.realtimeSinceStartup.ToString("0.00"))
              .Append(" ts=").Append(Time.timeScale.ToString("0.##")).Append(" scene=").Append(scene);
            ApplicationCore app = null;
            try { app = PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance; } catch (Exception) { }
            if (app != null) sb.Append(" app=").Append(app.currentState).Append(" ctl=").Append(app.controllerType);
            if (app != null && app.currentCutScene != null) sb.Append(" current=").Append(app.currentCutScene.name);
            foreach (var t in FindObjectsByType<TitleMenu>(FindObjectsSortMode.None))
            {
                sb.Append(" titlebuttons=").Append(t.buttonActive ? "on" : "off");
                if (MenuCore.Instance != null) sb.Append(" option=").Append(MenuCore.Instance.enableOption ? "on" : "off");
            }
            if (player != null)
            {
                sb.Append(" player=").Append(V(player.transform.position))
                  .Append(" hp=").Append(player.HP.ToString("0.#")).Append('/').Append(player.Attr != null ? player.Attr.maxHP : 0)
                  .Append(" st=").Append(player.state).Append(" bottles=").Append(player.HPBottleCount)
                  .Append(" center=").Append(V(player.center.position)).Append(" dir=").Append(V(player.currentDirection));
                if (player.interactAction != null)
                    sb.Append(" sel=").Append(player.interactAction.selection != null ? player.interactAction.selection.name : "-");
            }
            Camera cam = Camera.main;
            if (cam != null) sb.Append(" cam=").Append(V(cam.transform.position));
            LevelManager level = null;
            try { level = GamePlayCore.Instance != null ? GamePlayCore.Instance.levelManager : null; } catch (Exception) { }
            if (level != null && level.boss != null)
            {
                EnemyCoreBase b = level.boss;
                sb.Append(" boss=").Append(b.name).Append(' ').Append(V(b.transform.position))
                  .Append(" hp=").Append(b.HP.ToString("0.#"))
                  .Append(" dead=").Append(b.isDead).Append(" active=").Append(b.gameObject.activeInHierarchy);
                var bbt = b.GetComponent<BehaviourTreeComponent>();
                if (bbt != null && bbt.tree != null && bbt.tree.CurrentNodes != null)
                {
                    sb.Append(" bossnodes=");
                    foreach (var n in bbt.tree.CurrentNodes) sb.Append(n != null ? n.GetType().Name : "null").Append(';');
                }
                if (b is PlagueRootCore)
                {
                    sb.Append(" worms=");
                    foreach (var w in FindObjectsByType<PlagueRootBodyManager>(FindObjectsSortMode.None))
                    {
                        var pos = w.bodies != null && w.bodies.Count > 0 && w.bodies[0] != null ? w.bodies[0].transform.position : w.transform.position;
                        sb.Append(w.name).Append(':').Append(w.HP.ToString("0.#")).Append(w.isDead ? "(d)" : "").Append('@').Append(V(pos)).Append(',');
                    }
                }
            }
            InteractItem levelExit = Exit();
            if (levelExit != null) sb.Append(" exit=").Append(levelExit.gameObject.activeInHierarchy ? "on" : "off");
            var tuts = FindObjectsByType<TutorialSystem>(FindObjectsSortMode.None); TutorialSystem tut = tuts.Length > 0 ? tuts[0] : null;
            if (tut != null)
            {
                if (tut.trainingDummy != null)
                    sb.Append(" dummy=").Append(V(tut.trainingDummy.transform.position)).Append(" hp=")
                      .Append(tut.trainingDummy.HP.ToString("0.#")).Append(" type=").Append(tut.trainingDummy.trainingType);
                sb.Append(" tut=").Append(tut.tutorialStepType).Append(" end=").Append(tut.isTutorialEnd);
                var m = tut.masterDialogueItem;
                if (m != null)
                {
                    sb.Append(" master=").Append(V(m.transform.position)).Append(m.gameObject.activeInHierarchy ? " on" : " off")
                      .Append(" layer=").Append(m.gameObject.layer);
                    if (!m.gameObject.activeInHierarchy)
                    {
                        sb.Append(" inactive:");
                        for (Transform t = m.transform; t != null; t = t.parent)
                            if (!t.gameObject.activeSelf) sb.Append(' ').Append(t.name);
                    }
                    foreach (var c in m.GetComponentsInChildren<Collider2D>(true))
                        sb.Append(" col=").Append(c.name).Append('@').Append(c.gameObject.layer).Append(c.enabled ? "" : "(off)")
                          .Append(c.isTrigger ? "(trig)" : "").Append(' ').Append(V(c.bounds.min)).Append('-').Append(V(c.bounds.max));
                }
                Counts(sb, " move=", tut.movementTutorialCheckCount, tut.movementTutorialCheckBox);
                Counts(sb, " focus=", tut.focusTutorialCheckCount, tut.focusTutorialCheckBox);
                Counts(sb, " dodge=", tut.perfectDodgeTutorialCheckCount, tut.perfectDodgeTutorialCheckBox);
                Counts(sb, " bottle=", null, tut.useHPBottleCheckBox);
                Counts(sb, " defeat=", null, tut.defeatDummyTutorialCheckBox);
                var btc = tut.GetComponent<BehaviourTreeComponent>();
                if (btc != null && btc.tree != null && btc.tree.CurrentNodes != null)
                {
                    sb.Append(" nodes=");
                    foreach (var n in btc.tree.CurrentNodes) sb.Append(n != null ? n.GetType().Name : "null").Append(';');
                }
            }
            foreach (var d in FindObjectsByType<DialogueSystem>(FindObjectsSortMode.None))
                if (d.state != DialogueSystem.DialogueState.None) sb.Append(" dialogue=").Append(d.name).Append(':').Append(d.state);
            foreach (var c in FindObjectsByType<CutSceneController>(FindObjectsSortMode.None))
                if (c.isPlaying) sb.Append(" cutscene=").Append(c.name);
            return sb.ToString();
        }
    }
}
