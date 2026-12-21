// Shared in-session scene-warp + A-B-B-A toggler harness for Vita cut modules (C# 5, zero reflection).
// Consolidates the identical warp / settle / 4-segment A-B-B-A runner used by VitaLowCuts, VitaQuality,
// VitaRenderCuts, VitaScriptCuts, and VitaSwitchCuts, preserving each module's env var names and log format.

using System;
using System.Globalization;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RubCompat
{
    internal sealed class VitaAbHarness
    {
        public readonly string Prefix;
        public string Mode;
        public float SegSeconds = 10f;
        public string WarpScene;
        public int ScoreboardFrames;

        public bool TitleReached { get { return m_TitleReached; } }
        public string ActiveAbScene { get { return m_AbScene; } }
        public bool HasWork { get { return !string.IsNullOrEmpty(Mode) || !string.IsNullOrEmpty(WarpScene); } }

        bool m_TitleReached;
        int m_TitleFrame;
        bool m_Warped;
        string m_AbScene;
        int m_AbSettleFrame = -1;
        float m_AbStartTime = -1f;
        int m_AbSegment = -1;
        int m_AbSegFrames;
        float m_AbSegStartReal;
        int m_ScoreboardStartFrame = -1;
        float m_ScoreboardStartReal;

        public VitaAbHarness(string prefix)
        {
            Prefix = prefix;
        }

        public void Configure(string abEnvRaw, string warpEnvRaw, float defaultSegSeconds)
        {
            if (!string.IsNullOrEmpty(abEnvRaw))
            {
                string[] parts = abEnvRaw.Split(':');
                Mode = parts[0].Trim().ToLowerInvariant();
                float secs = defaultSegSeconds;
                if (parts.Length >= 2)
                {
                    float parsed;
                    if (float.TryParse(parts[1], NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed >= 3f)
                        secs = parsed;
                }
                SegSeconds = secs;
            }
            WarpScene = warpEnvRaw;
        }

        public void Configure(string abEnvRaw, string warpEnvRaw)
        {
            Configure(abEnvRaw, warpEnvRaw, 10f);
        }

        public void Tick(
            int frame,
            Action<bool, int> applyState,
            Func<bool, string> startExtra,
            Func<string> endExtra,
            Func<bool, string> sideLabel,
            Action<string> onScoreboardStart)
        {
            string active = SceneManager.GetActiveScene().name ?? "";
            if (!m_TitleReached && string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase))
            {
                m_TitleReached = true;
                m_TitleFrame = frame;
            }

            if (!m_Warped && !string.IsNullOrEmpty(WarpScene) && m_TitleReached && frame >= m_TitleFrame + 90)
            {
                m_Warped = true;
                if (!string.Equals(WarpScene, "TitleMenu", StringComparison.OrdinalIgnoreCase))
                {
                    Debug.Log(Prefix + "_WARP loading scene=" + WarpScene + " via ApplicationCore.LoadLevel at frame=" + frame);
                    try
                    {
                        PugTool.Unity.Singleton.SingletonPrefab<ApplicationCore>.Instance.LoadLevel(WarpScene);
                    }
                    catch (Exception e)
                    {
                        Debug.Log(Prefix + "_WARP LoadLevel exception: " + e.Message + "; falling back to SceneManager.LoadScene");
                        SceneManager.LoadScene(WarpScene);
                    }
                }
                return;
            }

            if (m_AbScene == null && !string.IsNullOrEmpty(active))
            {
                bool matchTarget = !string.IsNullOrEmpty(WarpScene)
                    ? string.Equals(active, WarpScene, StringComparison.OrdinalIgnoreCase)
                    : (!string.Equals(active, "GameStartup", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "SceneTransition", StringComparison.OrdinalIgnoreCase) &&
                       !string.Equals(active, "TitleMenu", StringComparison.OrdinalIgnoreCase));
                if (matchTarget && !string.IsNullOrEmpty(Mode))
                {
                    m_AbScene = active;
                    m_AbSettleFrame = frame + 30;
                    m_AbStartTime = -1f;
                    m_AbSegment = -1;
                    m_AbSegFrames = 0;
                    Debug.Log(Prefix + "_AB armed on scene=" + active + " mode=" + Mode +
                        " seg=" + SegSeconds.ToString("0.#", CultureInfo.InvariantCulture) + "s settle_frame=" + m_AbSettleFrame);
                }
                else if (matchTarget && string.IsNullOrEmpty(Mode) && ScoreboardFrames > 0 && m_ScoreboardStartFrame < 0)
                {
                    m_AbScene = active;
                    m_AbSettleFrame = frame + 30;
                    Debug.Log("RUB_SCOREBOARD armed on scene=" + active + " target_frames=" + ScoreboardFrames + " settle_frame=" + m_AbSettleFrame);
                }
            }

            if (string.IsNullOrEmpty(m_AbScene)) return;

            if (string.IsNullOrEmpty(Mode) && ScoreboardFrames > 0)
            {
                if (m_ScoreboardStartFrame < 0)
                {
                    if (m_AbSettleFrame < 0 || frame < m_AbSettleFrame) return;
                    m_ScoreboardStartFrame = frame;
                    m_ScoreboardStartReal = Time.realtimeSinceStartup;
                    Debug.Log("RUB_SCOREBOARD_START scene=" + m_AbScene + " frame=" + m_ScoreboardStartFrame);
                    if (onScoreboardStart != null) onScoreboardStart(m_AbScene);
                    return;
                }
                int elapsedFrames = frame - m_ScoreboardStartFrame;
                if (elapsedFrames >= ScoreboardFrames)
                {
                    float dt = Mathf.Max(0.001f, Time.realtimeSinceStartup - m_ScoreboardStartReal);
                    float avgMs = (dt * 1000f) / (float)elapsedFrames;
                    Debug.Log("RUB_SCOREBOARD_END scene=" + m_AbScene + " start_frame=" + m_ScoreboardStartFrame +
                        " end_frame=" + frame + " frames=" + elapsedFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (elapsedFrames / dt).ToString("0.0", CultureInfo.InvariantCulture));
                    ScoreboardFrames = 0;
                    Application.Quit();
                }
                return;
            }

            if (string.IsNullOrEmpty(Mode)) return;
            float now = Time.realtimeSinceStartup;
            if (m_AbStartTime < 0f)
            {
                if (m_AbSettleFrame < 0 || frame < m_AbSettleFrame) return;
                m_AbStartTime = now;
            }

            int seg = (int)((now - m_AbStartTime) / SegSeconds);
            if (seg != m_AbSegment)
            {
                if (m_AbSegment >= 0 && m_AbSegFrames > 0)
                {
                    float dt = Mathf.Max(0.001f, now - m_AbSegStartReal);
                    float avgMs = (dt * 1000f) / (float)m_AbSegFrames;
                    string extra = endExtra != null ? endExtra() : "";
                    Debug.Log(Prefix + "_AB_END seg=" + m_AbSegment + " scene=" + m_AbScene +
                        " end_frame=" + frame + " frames=" + m_AbSegFrames +
                        " dt=" + dt.ToString("0.00", CultureInfo.InvariantCulture) + "s" +
                        " avg_ms=" + avgMs.ToString("0.00", CultureInfo.InvariantCulture) +
                        " fps=" + (m_AbSegFrames / dt).ToString("0.0", CultureInfo.InvariantCulture) +
                        extra);
                }
                if (seg >= 4)
                {
                    Debug.Log(Prefix + "_AB_DONE scene=" + m_AbScene + " mode=" + Mode + " frame=" + frame);
                    m_AbScene = null;
                    Application.Quit();
                    return;
                }
                m_AbSegment = seg;
                m_AbSegFrames = 0;
                m_AbSegStartReal = now;
                int phase = seg % 4;
                bool isB = (phase == 1 || phase == 2);
                applyState(isB, seg);
                string side = sideLabel != null ? sideLabel(isB) : (isB ? "B(ON)" : "A(OFF)");
                string extraStart = startExtra != null ? startExtra(isB) : "";
                Debug.Log(Prefix + "_AB_START seg=" + seg + " side=" + side +
                    " scene=" + m_AbScene + " frame=" + frame + extraStart);
            }
            m_AbSegFrames++;
        }
    }
}
