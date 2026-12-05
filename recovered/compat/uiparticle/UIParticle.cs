// Coffee.UIParticle replacement for Rubinite on Radical: the serialized classes of mob-sakai's UIParticle 4.x (MIT,
// "Particle Effect For UGUI"), as Rubinite ships them, without the particle baking.
//
// Rubinite's UIParticles are all in menus (the collection book, the skill upgrade menu, the save slots' boss icons,
// item frames, a talisman). The real component bakes its particle systems into the canvas every frame through
// ParticleSystemRenderer.BakeMesh, which Radical doesn't have. This one is an honest no-op: it loads with its
// serialized fields (so the menus' 226 components are no longer missing scripts), draws nothing, and turns its
// particle systems' own renderers off as the real one does, so they don't draw as world particles at canvas-pixel
// positions. The menus show without their particle effects. Like the real one, it is never a raycast target.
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

        private static readonly List<ParticleSystem> s_Systems = new List<ParticleSystem>();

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
            HideParticleRenderers();
        }

        // The real component draws its particle systems itself and turns their renderers off (UIParticleRenderer.Set);
        // with nothing to draw them here, they stay off.
        private void HideParticleRenderers()
        {
            s_Systems.Clear();
            if (m_Particles != null && m_Particles.Count > 0)
                s_Systems.AddRange(m_Particles);
            else
                GetComponentsInChildren(true, s_Systems);
            for (int i = 0; i < s_Systems.Count; i++)
            {
                ParticleSystem ps = s_Systems[i];
                if (!ps) continue;
                ParticleSystemRenderer r = ps.GetComponent<ParticleSystemRenderer>();
                if (r) r.enabled = false;
            }
            s_Systems.Clear();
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
