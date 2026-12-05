// Coffee.UIParticle replacement for Rubinite on Radical: the serialized classes of mob-sakai's UIParticle 4.x (MIT,
// "Particle Effect For UGUI"), as Rubinite ships them, drawing their particle systems in the canvas as the real one does.
//
// Rubinite's UIParticles are all in menus (the collection book, the skill upgrade menu, the save slots' boss icons,
// item frames, a talisman). Like the real component, this one turns its particle systems' own renderers off and, every
// frame, bakes them with ParticleSystemRenderer.BakeMesh into one mesh on its CanvasRenderer (a submesh and material
// per system), so they draw in canvas order, clipped and faded with the UI:
// - the systems are m_Particles (all of them below the component when the list is empty);
// - each system's quads are scaled by m_Scale3D about the system's position (times the root canvas's scale unless
//   m_IgnoreCanvasScaler), then put in the component's space;
// - AutoScalingMode.Transform keeps the component's world scale at 1, as the real one does, so the systems simulate
//   at world size whatever the canvas scale.
// Not done: trails (Radical doesn't simulate them), mesh sharing and groups, the absolute position mode's particle
// moves, custom views, animatable properties, the time scale multiplier, linear-space colour conversion, stencil masks
// (Mask components; RectMask2D clipping works). Like the real one, it is never a raycast target.
//
// The field lists and their order match the shipped classes; the data is read by them.
using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;

#pragma warning disable 0169, 0414, 0649

namespace Coffee.UIExtensions
{
    [Serializable]
    public class AnimatableProperty
    {
        public enum ShaderPropertyType
        {
            Color,
            Vector,
            Float,
            Range,
            Texture
        }

        [SerializeField] private string m_Name = "";
        [SerializeField] private ShaderPropertyType m_Type;
    }

    [RequireComponent(typeof(RectTransform))]
    [RequireComponent(typeof(CanvasRenderer))]
    public class UIParticle : MaskableGraphic
    {
        public enum MeshSharing
        {
            None,
            Auto,
            Primary,
            PrimarySimulator,
            Replica
        }

        public enum PositionMode
        {
            Relative,
            Absolute
        }

        public enum AutoScalingMode
        {
            None,
            UIParticle,
            Transform
        }

        [SerializeField] private bool m_IsTrail;
        [SerializeField] private bool m_IgnoreCanvasScaler = true;
        [SerializeField] private bool m_AbsoluteMode;
        [SerializeField] private Vector3 m_Scale3D = new Vector3(10, 10, 10);
        [SerializeField] private AnimatableProperty[] m_AnimatableProperties = new AnimatableProperty[0];
        [SerializeField] private List<ParticleSystem> m_Particles = new List<ParticleSystem>();
        [SerializeField] private MeshSharing m_MeshSharing;
        [SerializeField] private int m_GroupId;
        [SerializeField] private int m_GroupMaxId;
        [SerializeField] private PositionMode m_PositionMode;
        [SerializeField] private bool m_AutoScaling;
        [SerializeField] private AutoScalingMode m_AutoScalingMode = AutoScalingMode.Transform;
        [SerializeField] private bool m_UseCustomView;
        [SerializeField] private float m_CustomViewSize = 10;
        [SerializeField] private float m_TimeScaleMultiplier = 1;

        private static readonly List<Vector3> s_Positions = new List<Vector3>();
        private static readonly List<Color32> s_Colors = new List<Color32>();
        private static readonly List<Vector2> s_Uvs = new List<Vector2>();
        private static Camera s_BakeCamera;

        private readonly List<ParticleSystem> _systems = new List<ParticleSystem>();
        private readonly List<ParticleSystemRenderer> _renderers = new List<ParticleSystemRenderer>();
        private readonly List<Material> _materials = new List<Material>();
        private readonly List<Vector3> _positions = new List<Vector3>();
        private readonly List<Color32> _colors = new List<Color32>();
        private readonly List<Vector2> _uvs = new List<Vector2>();
        private readonly List<List<int>> _triangles = new List<List<int>>();
        private Mesh _bakeMesh;
        private Mesh _mesh;

        // As the shipped class: never a raycast target, whatever m_RaycastTarget says (it's 1 on the save slots' boss
        // icons, over their buttons), so it blocks no clicks.
        public override bool raycastTarget
        {
            get { return false; }
            set { }
        }

        protected override void OnEnable()
        {
            base.OnEnable();
            CollectSystems();
            UpdateTransformScale();
        }

        protected override void OnDestroy()
        {
            base.OnDestroy();
            if (_bakeMesh) Destroy(_bakeMesh);
            if (_mesh) Destroy(_mesh);
        }

        // The systems it draws, their renderers turned off (the real component draws them itself and turns them off in
        // UIParticleRenderer.Set).
        private void CollectSystems()
        {
            _systems.Clear();
            _renderers.Clear();
            if (m_Particles != null && m_Particles.Count > 0)
                _systems.AddRange(m_Particles);
            else
                GetComponentsInChildren(true, _systems);
            for (int i = _systems.Count - 1; i >= 0; i--)
            {
                ParticleSystem ps = _systems[i];
                ParticleSystemRenderer r = ps ? ps.GetComponent<ParticleSystemRenderer>() : null;
                if (!r)
                {
                    _systems.RemoveAt(i);
                    continue;
                }
                r.enabled = false;
            }
            for (int i = 0; i < _systems.Count; i++) _renderers.Add(_systems[i].GetComponent<ParticleSystemRenderer>());
        }

        // AutoScalingMode.Transform: the component's world scale stays (1, 1, 1).
        private void UpdateTransformScale()
        {
            if (m_AutoScalingMode != AutoScalingMode.Transform) return;
            Transform parent = transform.parent;
            Vector3 s = Inverse(parent ? parent.lossyScale : Vector3.one);
            if (transform.localScale != s) transform.localScale = s;
        }

        private void LateUpdate()
        {
            UpdateTransformScale();
            SetVerticesDirty();
        }

        // A disabled orthographic camera at the origin looking down +z: the view the quads are baked to face.
        private static Camera BakeCamera()
        {
            if (s_BakeCamera) return s_BakeCamera;
            var go = new GameObject("[UIParticle BakeCamera]");
            go.hideFlags = HideFlags.HideAndDontSave;
            DontDestroyOnLoad(go);
            s_BakeCamera = go.AddComponent<Camera>();
            s_BakeCamera.enabled = false;
            s_BakeCamera.orthographic = true;
            return s_BakeCamera;
        }

        protected override void UpdateGeometry()
        {
            if (!_mesh)
            {
                _mesh = new Mesh();
                _mesh.hideFlags = HideFlags.HideAndDontSave;
                _mesh.MarkDynamic();
                _bakeMesh = new Mesh();
                _bakeMesh.hideFlags = HideFlags.HideAndDontSave;
            }
            _positions.Clear();
            _colors.Clear();
            _uvs.Clear();
            _materials.Clear();
            int submeshes = 0;
            Transform root = transform;
            Matrix4x4 toRoot = Matrix4x4.Rotate(root.rotation).inverse * Matrix4x4.Scale(Inverse(root.lossyScale));
            Vector3 scale = m_Scale3D;
            if (!m_IgnoreCanvasScaler && canvas) scale = Vector3.Scale(canvas.rootCanvas.transform.localScale, scale);
            Camera camera = BakeCamera();
            for (int i = 0; i < _systems.Count; i++)
            {
                ParticleSystem ps = _systems[i];
                ParticleSystemRenderer r = _renderers[i];
                if (!ps || !r || !ps.gameObject.activeInHierarchy || ps.particleCount == 0) continue;
                Material mat = r.sharedMaterial;
                if (!mat) continue;
                r.BakeMesh(_bakeMesh, camera, ParticleSystemBakeMeshOptions.BakeRotationAndScale);
                int n = _bakeMesh.vertexCount;
                if (n == 0) continue;
                _bakeMesh.GetVertices(s_Positions);
                _bakeMesh.GetColors(s_Colors);
                _bakeMesh.GetUVs(0, s_Uvs);
                // Scaled about the system's position, then into the component's space.
                Vector3 offset = ps.transform.position - root.position;
                int baseVertex = _positions.Count;
                for (int v = 0; v < n; v++)
                    _positions.Add(toRoot.MultiplyVector(offset + Vector3.Scale(scale, s_Positions[v])));
                for (int v = 0; v < n; v++) _colors.Add(v < s_Colors.Count ? s_Colors[v] : new Color32(255, 255, 255, 255));
                for (int v = 0; v < n; v++) _uvs.Add(v < s_Uvs.Count ? s_Uvs[v] : Vector2.zero);
                if (_triangles.Count <= submeshes) _triangles.Add(new List<int>());
                List<int> tris = _triangles[submeshes];
                tris.Clear();
                for (int q = 0; q + 3 < n; q += 4)
                {
                    int b = baseVertex + q;
                    tris.Add(b);
                    tris.Add(b + 1);
                    tris.Add(b + 2);
                    tris.Add(b);
                    tris.Add(b + 2);
                    tris.Add(b + 3);
                }
                _materials.Add(mat);
                submeshes++;
            }
            _mesh.Clear();
            if (submeshes > 0)
            {
                _mesh.SetVertices(_positions);
                _mesh.SetColors(_colors);
                _mesh.SetUVs(0, _uvs);
                _mesh.subMeshCount = submeshes;
                for (int i = 0; i < submeshes; i++) _mesh.SetTriangles(_triangles[i], i, false);
                _mesh.RecalculateBounds();
            }
            ApplyMaterials();
            canvasRenderer.SetMesh(_mesh);
        }

        protected override void UpdateMaterial()
        {
            ApplyMaterials();
        }

        // A material per submesh, and no texture of the CanvasRenderer's own, so each material draws its _MainTex.
        private void ApplyMaterials()
        {
            if (!IsActive()) return;
            canvasRenderer.materialCount = Mathf.Max(1, _materials.Count);
            for (int i = 0; i < _materials.Count; i++) canvasRenderer.SetMaterial(_materials[i], i);
            canvasRenderer.SetTexture(null);
        }

        private static Vector3 Inverse(Vector3 v)
        {
            return new Vector3(v.x != 0 ? 1 / v.x : 1, v.y != 0 ? 1 / v.y : 1, v.z != 0 ? 1 / v.z : 1);
        }

        protected override void OnPopulateMesh(VertexHelper vh)
        {
            vh.Clear();
        }
    }

    public class UIParticleAttractor : MonoBehaviour
    {
        public enum Movement
        {
            Linear,
            Smooth,
            Sphere
        }

        public enum UpdateMode
        {
            Normal,
            UnscaledTime
        }

        [SerializeField] private ParticleSystem m_ParticleSystem;
        [SerializeField] private List<ParticleSystem> m_ParticleSystems = new List<ParticleSystem>();
        [SerializeField] private float m_DestinationRadius = 1;
        [SerializeField] private float m_DelayRate;
        [SerializeField] private float m_MaxSpeed = 1;
        [SerializeField] private Movement m_Movement;
        [SerializeField] private UpdateMode m_UpdateMode;
        [SerializeField] private UnityEvent m_OnAttracted = new UnityEvent();
    }
}
