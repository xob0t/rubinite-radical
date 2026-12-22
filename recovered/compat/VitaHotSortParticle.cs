// SortOrderSetterParticle.Set optimization helper for VitaHotScriptCuts.
// Partial of VitaHotScriptCuts kept decoupled from scene/game types so unit tests compile and exercise
// the exact production implementation directly (C# 5, zero reflection).

using UnityEngine;

namespace RubCompat
{
    public static partial class VitaHotScriptCuts
    {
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
            var tr = cacheObj as Transform;
            if ((object)tr == null)
            {
                tr = self.transform;
                cacheObj = tr;
            }
            int order = (int)(tr.position.y * -100f) + self.offset;
            if (psr.sortingOrder != order)
                psr.sortingOrder = order;
        }
    }
}
