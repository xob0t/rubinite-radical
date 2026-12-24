// Post-confiner Game Over camera synchronization (xob0t/rubinite-radical#210).
//
// GameOverEffect.LateUpdate runs at execution order 0 (before CinemachineBrain at 100 and
// CameraConfinerPostClamp at 10000), copying Camera.main's previous-frame position into EffectCamera and
// PlayerCam_followCamPos. EffectCamera also runs its own CinemachineBrain at eo=100 without a
// CameraConfinerPostClamp, so near arena walls Main Camera gets clamped/damped while EffectCamera (and its
// child MaskCamera / FailedEffectSprite) stays unclamped, and on lethal hits / camera shakes / zooms
// PlayerCamera lags Main Camera by 1 frame and never copies rotation.
//
// Keeping GameOverEffect.LateUpdate at eo=0 preserves followPlayerObjects tracking before CinemachineBrain;
// this hook runs unconditionally (PC and Vita, SR=0 and SR=1) from CameraSizeSetFromMain.LateUpdate at
// eo=10900 (strictly after CameraConfinerPostClamp at 10000) to lock EffectCamera, PlayerCam_followCamPos,
// and GameOver-owned CameraSizeSetFromMain cameras (PlayerCamera and MaskCamera) to Camera.main's final
// post-confiner position, rotation, and lens — including on frame 0 of death before CameraSizeSetFromMain's
// lazy camera acquisition would otherwise skip the frame.

using UnityEngine;

namespace RubCompat
{
    public static class GameOverCameraSync
    {
        sealed class Cache
        {
            public bool Resolved;
            public GameOverEffect Owner;
            public Camera EffectCam;
            public Transform EffectCamTr;
            public GameObject PlayerCamGo;
            public Transform PlayerCamTr;
            public Camera PlayerCam;
            public Camera SelfCam;
            public Transform SelfCamTr;
        }

        static int s_LastSyncedFrame = -1;
        static GameOverEffect s_LastSyncedOwner;

        public static void Reset()
        {
            s_LastSyncedFrame = -1;
            s_LastSyncedOwner = null;
        }

        static bool Vec3Exact(Vector3 a, Vector3 b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z;
        }

        static bool QuatExact(Quaternion a, Quaternion b)
        {
            return a.x == b.x && a.y == b.y && a.z == b.z && a.w == b.w;
        }

        static void SyncLens(Camera cam, bool mainOrtho, float mainOrthoSize, float mainFov)
        {
            if (mainOrtho)
            {
                if (cam.orthographicSize != mainOrthoSize)
                    cam.orthographicSize = mainOrthoSize;
            }
            else
            {
                if (cam.fieldOfView != mainFov)
                    cam.fieldOfView = mainFov;
            }
        }

        public static bool TrySyncGameOver(
            CameraSizeSetFromMain self,
            ref Camera camField,
            ref object cacheObj)
        {
            var c = cacheObj as Cache;
            if (c == null)
            {
                c = new Cache();
                cacheObj = c;
            }
            if (!c.Resolved)
            {
                c.Resolved = true;
                c.Owner = self.GetComponentInParent<GameOverEffect>();
            }
            GameOverEffect goe = c.Owner;
            if (goe == null) return false;

            Camera effectCam = goe.camera;
            if (effectCam == null || !effectCam.isActiveAndEnabled) return false;

            Transform mainTr;
            Camera main = FrameClock.MainCamera(out mainTr);
            if (main == null || mainTr == null)
            {
                if (camField == null)
                    camField = self.GetComponent<Camera>();
                return true;
            }

            bool mainOrtho = main.orthographic;
            float mainOrthoSize = mainOrtho ? main.orthographicSize : 0f;
            float mainFov = mainOrtho ? 0f : main.fieldOfView;

            int frame = FrameClock.Count;
            if (frame != s_LastSyncedFrame || !ReferenceEquals(goe, s_LastSyncedOwner))
            {
                s_LastSyncedFrame = frame;
                s_LastSyncedOwner = goe;

                Vector3 mainPos = mainTr.position;
                Quaternion mainRot = mainTr.rotation;

                if (!ReferenceEquals(effectCam, main))
                {
                    if (!ReferenceEquals(effectCam, c.EffectCam) || c.EffectCamTr == null)
                    {
                        c.EffectCam = effectCam;
                        c.EffectCamTr = effectCam.transform;
                    }
                    if (!Vec3Exact(c.EffectCamTr.position, mainPos))
                        c.EffectCamTr.position = mainPos;
                    if (!QuatExact(c.EffectCamTr.rotation, mainRot))
                        c.EffectCamTr.rotation = mainRot;
                    SyncLens(effectCam, mainOrtho, mainOrthoSize, mainFov);
                }

                GameObject playerCamGo = goe.PlayerCam_followCamPos;
                if (playerCamGo != null)
                {
                    if (!ReferenceEquals(playerCamGo, c.PlayerCamGo) || c.PlayerCamTr == null)
                    {
                        c.PlayerCamGo = playerCamGo;
                        c.PlayerCamTr = playerCamGo.transform;
                        c.PlayerCam = playerCamGo.GetComponent<Camera>();
                    }
                    if (!Vec3Exact(c.PlayerCamTr.position, mainPos))
                        c.PlayerCamTr.position = mainPos;
                    if (!QuatExact(c.PlayerCamTr.rotation, mainRot))
                        c.PlayerCamTr.rotation = mainRot;
                    if (c.PlayerCam != null && !ReferenceEquals(c.PlayerCam, main))
                        SyncLens(c.PlayerCam, mainOrtho, mainOrthoSize, mainFov);
                }
            }

            // Ensure this GameOver-owned CameraSizeSetFromMain (PlayerCamera or EffectCamera/AimingEffectCore/MaskCamera)
            // has its Camera acquired and lens synced immediately, including on frame 0 of death.
            if (camField == null)
                camField = self.GetComponent<Camera>();
            if (camField != null && !ReferenceEquals(camField, main))
            {
                SyncLens(camField, mainOrtho, mainOrthoSize, mainFov);
                if (self.setPosition)
                {
                    if (!ReferenceEquals(camField, c.SelfCam) || c.SelfCamTr == null)
                    {
                        c.SelfCam = camField;
                        c.SelfCamTr = camField.transform;
                    }
                    Vector3 mainPos = mainTr.position;
                    if (!Vec3Exact(c.SelfCamTr.position, mainPos))
                        c.SelfCamTr.position = mainPos;
                }
            }

            return true;
        }
    }
}
