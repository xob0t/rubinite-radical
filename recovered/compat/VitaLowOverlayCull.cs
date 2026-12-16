// "overlay-cull" part of the Vita Low preset: prevents screen-space cameras (such as Main Camera) from
// redundantly drawing non-world/non-UI layers that a strictly higher-depth, same-framing overlay camera
// (such as PlayerCamera_1 in Garden Cut3) will draw immediately on top in the same frame.

using UnityEngine;

namespace RubCompat
{
    public static partial class VitaLowCuts
    {
        static bool s_OverlayCullHooked;
        static Camera s_OverlayCullCam;
        static int s_OverlayCullOrigMask;
        static readonly Camera[] s_OverlayCamBuf = new Camera[16];

        static void EnsureOverlayCullHooked()
        {
            if (s_OverlayCullHooked) return;
            s_OverlayCullHooked = true;
            Camera.onPreCull += OnOverlayCullPreCull;
            Camera.onPostRender += OnOverlayCullPostRender;
        }

        static void RestoreOverlayCull()
        {
            if (s_OverlayCullCam != null)
            {
                s_OverlayCullCam.cullingMask = s_OverlayCullOrigMask;
                s_OverlayCullCam = null;
            }
        }

        static void OnOverlayCullPreCull(Camera cam)
        {
            RestoreOverlayCull();
            if (!s_Config.OverlayCull || s_Suspended || cam == null || cam.targetTexture != null || !cam.orthographic)
                return;

            int n = Camera.GetAllCameras(s_OverlayCamBuf);
            if (n <= 1)
            {
                if (n == 1) s_OverlayCamBuf[0] = null;
                return;
            }

            Vector3 cPos = cam.transform.position;
            float cSize = cam.orthographicSize;
            float cDepth = cam.depth;
            int cMask = cam.cullingMask;
            Rect cRect = cam.rect;

            int skipMask = 0;
            for (int i = 0; i < n; i++)
            {
                Camera other = s_OverlayCamBuf[i];
                s_OverlayCamBuf[i] = null;
                if (other == null || other == cam || !other.isActiveAndEnabled) continue;
                if (other.targetTexture != null || !other.orthographic || other.depth <= cDepth) continue;
                bool clearsColor = other.clearFlags == CameraClearFlags.Skybox ||
                                   other.clearFlags == CameraClearFlags.SolidColor;
                Vector3 oPos = other.transform.position;
                Rect oRect = other.rect;
                skipMask |= ComputeCoveredOverlayLayerMask(
                    false, true, cMask, cDepth, cPos.x, cPos.y, cSize, cRect.x, cRect.y, cRect.width, cRect.height,
                    false, true, clearsColor, other.cullingMask, other.depth, oPos.x, oPos.y, other.orthographicSize,
                    oRect.x, oRect.y, oRect.width, oRect.height);
            }

            if (skipMask != 0)
            {
                s_OverlayCullCam = cam;
                s_OverlayCullOrigMask = cMask;
                cam.cullingMask = cMask & ~skipMask;
            }
        }

        static void OnOverlayCullPostRender(Camera cam)
        {
            if (s_OverlayCullCam == cam)
                RestoreOverlayCull();
        }
    }
}
