"""Unit tests for RubCompat.GameOverCameraSync (xob0t/rubinite-radical#210).

Compiles the production recovered/compat/GameOverCameraSync.cs directly with C# 5
(/langversion:5 /optimize+ /warnaserror+) against minimal Unity/game stubs and verifies:
  1. RC1 + RC2: unclamped EffectCamera + 1-frame lagged PlayerCamera + 6D-shaken/rotated
     and zoomed Main Camera all lock bit-for-bit on position, rotation, and orthographicSize.
  2. Frame-0 death activation: when CameraSizeSetFromMain.camera starts null on both
     PlayerCamera and MaskCamera, TrySyncGameOver initializes camField and syncs all
     three cameras immediately on frame 0 (no 1-frame orthoSize/position lag).
  3. Perspective Main Camera (orthographic == false): syncs fieldOfView instead of orthographicSize.
  4. Per-frame deduplication across sibling CameraSizeSetFromMain components (PlayerCamera + MaskCamera)
     under the same GameOverEffect while still syncing each component's own Camera lens.
  5. Exact write-on-change: steady frames perform 0 transform/lens writes.
  6. Current-value comparison (port#153 rule): external mutations (CinemachineBrain on EffectCamera
     or GameOverEffect.LateUpdate at eo=0 on PlayerCamera) are always corrected even when Main Camera
     is stationary.
  7. Non-GameOver CameraSizeSetFromMain instances return false (cached once with 0 subsequent
     GetComponentInParent calls) and leave all cameras untouched.
  8. Inactive/disabled or null GameOverEffect.camera returns false without mutating transforms.
  9. Parent-wrapper PlayerCam_followCamPos + self.setPosition=true edge cases.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROD_CS = REPO / "recovered" / "compat" / "GameOverCameraSync.cs"
sys.path.insert(0, str(REPO / "recovered" / "tests"))
from _helpers import find_csc  # noqa: E402

DRIVER_CS = r"""
using System;
using System.Collections.Generic;
using UnityEngine;
using RubCompat;

namespace UnityEngine
{
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
    }

    public struct Quaternion
    {
        public float x, y, z, w;
        public Quaternion(float x, float y, float z, float w) { this.x = x; this.y = y; this.z = z; this.w = w; }
        public static Quaternion identity { get { return new Quaternion(0f, 0f, 0f, 1f); } }
    }

    public class Object
    {
        public bool Destroyed;
        public static bool operator ==(Object a, Object b)
        {
            bool aNull = ReferenceEquals(a, null) || a.Destroyed;
            bool bNull = ReferenceEquals(b, null) || b.Destroyed;
            if (aNull && bNull) return true;
            if (aNull || bNull) return false;
            return ReferenceEquals(a, b);
        }
        public static bool operator !=(Object a, Object b) { return !(a == b); }
        public override bool Equals(object obj) { return ReferenceEquals(this, obj); }
        public override int GetHashCode() { return base.GetHashCode(); }
    }

    public class GameObject : Object
    {
        public Transform transform;
        public readonly List<Component> Components = new List<Component>();
        public GameObject()
        {
            transform = new Transform { gameObject = this };
            transform.transform = transform;
            Components.Add(transform);
        }
        public T AddComponent<T>() where T : Component, new()
        {
            var c = new T { gameObject = this, transform = this.transform };
            Components.Add(c);
            return c;
        }
        public T GetComponent<T>() where T : class
        {
            for (int i = 0; i < Components.Count; i++)
            {
                var t = Components[i] as T;
                if (t != null) return t;
            }
            return null;
        }
    }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform;
        public int GetComponentCalls;
        public int GetComponentInParentCalls;

        public T GetComponent<T>() where T : class
        {
            GetComponentCalls++;
            return gameObject != null ? gameObject.GetComponent<T>() : null;
        }

        public T GetComponentInParent<T>() where T : class
        {
            GetComponentInParentCalls++;
            Transform cur = transform;
            while (cur != null)
            {
                T found = cur.gameObject != null ? cur.gameObject.GetComponent<T>() : null;
                if (found != null) return found;
                cur = cur.parent;
            }
            return null;
        }
    }

    public class Transform : Component
    {
        public Transform parent;
        Vector3 m_Pos;
        Quaternion m_Rot = Quaternion.identity;
        public int PosWrites;
        public int RotWrites;
        public int PosReads;
        public int RotReads;

        public Vector3 position
        {
            get { PosReads++; return m_Pos; }
            set { m_Pos = value; PosWrites++; }
        }

        public Quaternion rotation
        {
            get { RotReads++; return m_Rot; }
            set { m_Rot = value; RotWrites++; }
        }

        public void SetRaw(Vector3 p, Quaternion r)
        {
            m_Pos = p;
            m_Rot = r;
        }
    }

    public class Behaviour : Component
    {
        public bool enabled = true;
        public bool activeInHierarchy = true;
        public bool isActiveAndEnabled { get { return enabled && activeInHierarchy && !Destroyed; } }
    }

    public class MonoBehaviour : Behaviour { }

    public class Camera : Behaviour
    {
        public bool orthographic = true;
        float m_OrthoSize = 5f;
        float m_Fov = 60f;
        public int OrthoWrites;
        public int FovWrites;

        public float orthographicSize
        {
            get { return m_OrthoSize; }
            set { m_OrthoSize = value; OrthoWrites++; }
        }

        public float fieldOfView
        {
            get { return m_Fov; }
            set { m_Fov = value; FovWrites++; }
        }

        public void SetRawLens(float ortho, float fov)
        {
            m_OrthoSize = ortho;
            m_Fov = fov;
        }
    }
}

namespace RubCompat
{
    public static class FrameClock
    {
        public static int Count = 1;
        public static Camera CurrentMain;
        public static Camera MainCamera(out Transform camTr)
        {
            camTr = CurrentMain != null ? CurrentMain.transform : null;
            return CurrentMain;
        }
    }
}

public class GameOverEffect : MonoBehaviour
{
    public Camera camera;
    public GameObject PlayerCam_followCamPos;
}

public class CameraSizeSetFromMain : MonoBehaviour
{
    public bool setPosition;
}

static class GameOverCameraSyncDriver
{
    static void Assert(bool cond, string msg)
    {
        if (!cond) throw new Exception("ASSERT FAILED: " + msg);
    }

    static bool VecEq(Vector3 a, Vector3 b) { return a.x == b.x && a.y == b.y && a.z == b.z; }
    static bool QuatEq(Quaternion a, Quaternion b) { return a.x == b.x && a.y == b.y && a.z == b.z && a.w == b.w; }

    public static int Main()
    {
        GameOverCameraSync.Reset();

        // Build scene Main Camera (clamped/damped by CameraConfinerPostClamp + 6D shake rotation + zoomed ortho).
        var mainGo = new GameObject();
        var mainCam = mainGo.AddComponent<Camera>();
        mainCam.orthographic = true;
        mainCam.SetRawLens(4.25f, 40f);
        var shakeRot = new Quaternion(0.01f, -0.02f, 0.08715574f, 0.9959442f);
        var clampedPos = new Vector3(0.281f, -4.835f, -18.0f);
        mainGo.transform.SetRaw(clampedPos, shakeRot);
        FrameClock.CurrentMain = mainCam;

        // Build GameOver hierarchy matching resources.assets:
        //   GameOver [GameOverEffect]
        //     AllGameObject
        //       EffectCamera [Camera = goe.camera]
        //         AimingEffectCore
        //           MaskCamera [Camera, CameraSizeSetFromMain(setPosition=false)]
        //       PlayerCamera [= goe.PlayerCam_followCamPos, Camera, CameraSizeSetFromMain(setPosition=false)]
        var goRoot = new GameObject();
        var goe = goRoot.AddComponent<GameOverEffect>();

        var allObj = new GameObject();
        allObj.transform.parent = goRoot.transform;

        var effectGo = new GameObject();
        effectGo.transform.parent = allObj.transform;
        var effectCam = effectGo.AddComponent<Camera>();
        effectCam.orthographic = true;
        effectCam.SetRawLens(5.0f, 60f);
        // RC1: EffectCamera unclamped by 1.138u in Y and unrotated.
        effectGo.transform.SetRaw(new Vector3(0.281f, -5.973f, -18.0f), Quaternion.identity);

        var aimingGo = new GameObject();
        aimingGo.transform.parent = effectGo.transform;

        var maskGo = new GameObject();
        maskGo.transform.parent = aimingGo.transform;
        var maskCam = maskGo.AddComponent<Camera>();
        maskCam.orthographic = true;
        maskCam.SetRawLens(5.0f, 60f);
        var maskCsm = maskGo.AddComponent<CameraSizeSetFromMain>();
        maskCsm.setPosition = false;

        var playerCamGo = new GameObject();
        playerCamGo.transform.parent = allObj.transform;
        var playerCam = playerCamGo.AddComponent<Camera>();
        playerCam.orthographic = true;
        playerCam.SetRawLens(5.0f, 60f);
        // RC2: PlayerCamera lagged 1 frame behind Main Camera (1.40u separation, unrotated).
        playerCamGo.transform.SetRaw(new Vector3(-1.029f, -4.355f, -18.0f), Quaternion.identity);
        var playerCsm = playerCamGo.AddComponent<CameraSizeSetFromMain>();
        playerCsm.setPosition = false;

        goe.camera = effectCam;
        goe.PlayerCam_followCamPos = playerCamGo;

        // 1. Frame 0 of first death: both CameraSizeSetFromMain.camera fields start NULL.
        //    Running PlayerCamera then MaskCamera must acquire camField AND sync all 3 cameras bit-for-bit.
        FrameClock.Count = 3279;
        Camera playerCamField = null;
        object playerCache = null;
        Camera maskCamField = null;
        object maskCache = null;

        bool handledPlayer = GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache);
        Assert(handledPlayer, "PlayerCamera handled on frame 0");
        Assert(ReferenceEquals(playerCamField, playerCam), "PlayerCamera camField acquired on frame 0");
        Assert(VecEq(effectGo.transform.position, clampedPos), "RC1: EffectCamera position matches Main Camera");
        Assert(QuatEq(effectGo.transform.rotation, shakeRot), "RC1: EffectCamera rotation matches Main Camera");
        Assert(effectCam.orthographicSize == 4.25f, "RC1: EffectCamera orthoSize matches Main Camera");
        Assert(VecEq(playerCamGo.transform.position, clampedPos), "RC2: PlayerCamera position matches Main Camera");
        Assert(QuatEq(playerCamGo.transform.rotation, shakeRot), "RC2: PlayerCamera rotation matches Main Camera");
        Assert(playerCam.orthographicSize == 4.25f, "RC2: PlayerCamera orthoSize matches Main Camera");
        Assert(effectGo.transform.PosWrites == 1 && effectGo.transform.RotWrites == 1 && effectCam.OrthoWrites == 1,
            "EffectCamera written exactly once on frame 0");
        Assert(playerCamGo.transform.PosWrites == 1 && playerCamGo.transform.RotWrites == 1 && playerCam.OrthoWrites == 1,
            "PlayerCamera written exactly once on frame 0");

        // Second GameOver-owned CameraSizeSetFromMain (MaskCamera) in the SAME frame:
        // deduplicates EffectCamera/PlayerCamera sync (0 extra reads/writes), while acquiring & syncing MaskCamera.
        int effectReadsBefore = effectGo.transform.PosReads;
        int playerReadsBefore = playerCamGo.transform.PosReads;
        bool handledMask = GameOverCameraSync.TrySyncGameOver(maskCsm, ref maskCamField, ref maskCache);
        Assert(handledMask, "MaskCamera handled on frame 0");
        Assert(ReferenceEquals(maskCamField, maskCam), "MaskCamera camField acquired on frame 0");
        Assert(maskCam.orthographicSize == 4.25f && maskCam.OrthoWrites == 1, "MaskCamera orthoSize synced on frame 0");
        Assert(effectGo.transform.PosReads == effectReadsBefore && playerCamGo.transform.PosReads == playerReadsBefore,
            "same-frame sibling skips redundant EffectCamera/PlayerCamera sync");

        // 2. Steady frame (next frame, Main Camera unchanged, nothing moved targets): 0 transform/lens writes!
        FrameClock.Count = 3280;
        Assert(GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache), "steady player");
        Assert(GameOverCameraSync.TrySyncGameOver(maskCsm, ref maskCamField, ref maskCache), "steady mask");
        Assert(effectGo.transform.PosWrites == 1 && effectGo.transform.RotWrites == 1 && effectCam.OrthoWrites == 1,
            "steady frame: 0 writes on EffectCamera");
        Assert(playerCamGo.transform.PosWrites == 1 && playerCamGo.transform.RotWrites == 1 && playerCam.OrthoWrites == 1,
            "steady frame: 0 writes on PlayerCamera");
        Assert(maskCam.OrthoWrites == 1, "steady frame: 0 writes on MaskCamera");
        Assert(playerCsm.GetComponentInParentCalls == 1 && maskCsm.GetComponentInParentCalls == 1,
            "GetComponentInParent<GameOverEffect> cached once per instance");

        // 3. Port#153 current-value rule: Main Camera stays stationary, but EffectCamera's CinemachineBrain
        //    pushes EffectCamera unclamped again and GameOverEffect.LateUpdate at eo=0 touches PlayerCamera.
        FrameClock.Count = 3281;
        effectGo.transform.SetRaw(new Vector3(0.281f, -5.973f, -18.0f), Quaternion.identity);
        playerCamGo.transform.SetRaw(new Vector3(0.281f, -4.835f, -18.0f), Quaternion.identity);
        Assert(GameOverCameraSync.TrySyncGameOver(maskCsm, ref maskCamField, ref maskCache), "re-sync from MaskCamera first");
        Assert(GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache), "deduped PlayerCamera second");
        Assert(VecEq(effectGo.transform.position, clampedPos) && QuatEq(effectGo.transform.rotation, shakeRot),
            "EffectCamera re-clamped & re-rotated when externally drifted");
        Assert(QuatEq(playerCamGo.transform.rotation, shakeRot),
            "PlayerCamera rotation restored when externally drifted");
        Assert(playerCamGo.transform.PosWrites == 1,
            "PlayerCamera position not redundantly written when only rotation drifted");

        // 4. Perspective Main Camera: syncs fieldOfView instead of orthographicSize.
        FrameClock.Count = 3282;
        mainCam.orthographic = false;
        mainCam.SetRawLens(4.25f, 52.5f);
        Assert(GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache), "persp player");
        Assert(GameOverCameraSync.TrySyncGameOver(maskCsm, ref maskCamField, ref maskCache), "persp mask");
        Assert(effectCam.fieldOfView == 52.5f && effectCam.FovWrites == 1, "EffectCamera FOV synced");
        Assert(playerCam.fieldOfView == 52.5f && playerCam.FovWrites == 1, "PlayerCamera FOV synced");
        Assert(maskCam.fieldOfView == 52.5f && maskCam.FovWrites == 1, "MaskCamera FOV synced");
        // Steady perspective frame -> 0 FOV writes.
        FrameClock.Count = 3283;
        Assert(GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache), "persp steady player");
        Assert(GameOverCameraSync.TrySyncGameOver(maskCsm, ref maskCamField, ref maskCache), "persp steady mask");
        Assert(effectCam.FovWrites == 1 && playerCam.FovWrites == 1 && maskCam.FovWrites == 1, "steady persp: 0 FOV writes");
        mainCam.orthographic = true;

        // 5. Non-GameOver CameraSizeSetFromMain (e.g., Main Camera/UICamera or LightMaskCamera):
        //    returns false, caches lookup once, never touches cameras.
        var uiGo = new GameObject();
        uiGo.transform.parent = mainGo.transform;
        var uiCam = uiGo.AddComponent<Camera>();
        uiCam.SetRawLens(5.5f, 60f);
        var uiCsm = uiGo.AddComponent<CameraSizeSetFromMain>();
        Camera uiCamField = uiCam;
        object uiCache = null;
        FrameClock.Count = 3284;
        Assert(!GameOverCameraSync.TrySyncGameOver(uiCsm, ref uiCamField, ref uiCache), "non-GameOver returns false");
        FrameClock.Count = 3285;
        Assert(!GameOverCameraSync.TrySyncGameOver(uiCsm, ref uiCamField, ref uiCache), "non-GameOver returns false on next frame");
        Assert(uiCsm.GetComponentInParentCalls == 1, "non-GameOver caches GetComponentInParent once");
        Assert(uiCam.OrthoWrites == 0 && uiGo.transform.PosWrites == 0, "non-GameOver untouched");

        // 6. Inactive/disabled EffectCamera returns false without mutating transforms.
        FrameClock.Count = 3286;
        effectCam.enabled = false;
        var movedPos = new Vector3(5.0f, 6.0f, -18.0f);
        mainGo.transform.SetRaw(movedPos, Quaternion.identity);
        Assert(!GameOverCameraSync.TrySyncGameOver(playerCsm, ref playerCamField, ref playerCache),
            "disabled EffectCamera returns false");
        Assert(VecEq(effectGo.transform.position, clampedPos), "disabled EffectCamera not mutated");
        effectCam.enabled = true;

        // 7. Parent-wrapper PlayerCam_followCamPos + self.setPosition=true edge case.
        var wrapGo = new GameObject();
        wrapGo.transform.parent = allObj.transform;
        var childCamGo = new GameObject();
        childCamGo.transform.parent = wrapGo.transform;
        var childCam = childCamGo.AddComponent<Camera>();
        childCam.SetRawLens(5.0f, 60f);
        var childCsm = childCamGo.AddComponent<CameraSizeSetFromMain>();
        childCsm.setPosition = true;
        goe.PlayerCam_followCamPos = wrapGo;
        mainCam.SetRawLens(6.5f, 60f);
        Camera childCamField = null;
        object childCache = null;
        FrameClock.Count = 3287;
        Assert(GameOverCameraSync.TrySyncGameOver(childCsm, ref childCamField, ref childCache), "wrapper handled");
        Assert(VecEq(wrapGo.transform.position, movedPos), "wrapper parent position synced");
        Assert(VecEq(childCamGo.transform.position, movedPos), "setPosition=true child position synced");
        Assert(childCam.orthographicSize == 6.5f, "wrapper child orthoSize synced on frame 0");

        Console.WriteLine("GAMEOVER_CAMERA_SYNC_UNIT_OK");
        return 0;
    }
}
"""


class GameOverCameraSyncTest(unittest.TestCase):
    def test_production_gameover_camera_sync(self):
        csc = find_csc()
        if csc is None:
            self.skipTest("csc not found")
        with tempfile.TemporaryDirectory() as td:
            driver = Path(td) / "driver.cs"
            exe = Path(td) / "driver.exe"
            driver.write_text(DRIVER_CS, encoding="utf-8")
            res = subprocess.run(
                [
                    str(csc),
                    "/nologo",
                    "/langversion:5",
                    "/optimize+",
                    "/warnaserror+",
                    f"/out:{exe}",
                    str(PROD_CS),
                    str(driver),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"csc failed:\n{res.stdout}\n{res.stderr}")
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, f"driver failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("GAMEOVER_CAMERA_SYNC_UNIT_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
