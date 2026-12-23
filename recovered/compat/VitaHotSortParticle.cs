// SortOrderSetterParticle.Set optimization helper for VitaHotScriptCuts.
// Partial of VitaHotScriptCuts kept decoupled from scene/game types so unit tests compile and exercise
// the exact production implementation directly (C# 5, zero reflection).

using UnityEngine;

namespace RubCompat
{
    public static partial class VitaHotScriptCuts
    {
        sealed class SortParticleCache
        {
            public Transform Tr;
            public ParticleSystemRenderer LastPsr;
            public float LastY;
            public int LastOffset;
            public bool HasOrder;
        }

        public static void HandleSortOrderSetterParticleSet(
            SortOrderSetterParticle self,
            ref ParticleSystemRenderer psr,
            ref object cacheObj)
        {
            // Match Unity's op_Implicit(Object) check every call so a destroyed ParticleSystemRenderer is
            // cleanly reacquired via GetComponent when replaced, while live renderers take zero GetComponent calls.
            if (!psr)
            {
                ParticleSystem ps = self.GetComponent<ParticleSystem>();
                if ((bool)ps) psr = ps.GetComponent<ParticleSystemRenderer>();
                if (!psr) return;
            }
            if (!psr.enabled) return;
            var c = cacheObj as SortParticleCache;
            if (c == null)
            {
                c = new SortParticleCache { Tr = self.transform };
                cacheObj = c;
            }
            else if ((object)c.Tr == null)
            {
                c.Tr = self.transform;
            }
            float y = c.Tr.position.y;
            int offset = self.offset;
            if (c.HasOrder && ReferenceEquals(psr, c.LastPsr) && y == c.LastY && offset == c.LastOffset)
                return;
            int order = (int)(y * -100f) + offset;
            if (psr.sortingOrder != order)
                psr.sortingOrder = order;
            c.LastPsr = psr;
            c.LastY = y;
            c.LastOffset = offset;
            c.HasOrder = true;
        }
    }
}
