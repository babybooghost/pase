"""PLANTED-SIGNAL MACHINERY TEST — NOT A RESULT.  (Deferred ML scaffolding.)

================================================================================
⚠  This module INJECTS a known synthetic law into the generator so the GNN apparatus
   (pase/gnn.py) can be exercised end to end. It exists ONLY to check that the plumbing
   can recover a signal we planted.

   It is NOT evidence that the GNN learns real contagion. ANY "GNN beats baseline" number
   produced with this module is the GNN RECOVERING A SIGNAL WE INJECTED — a machinery test,
   not a result. Do not cite its outputs as validation of anything.

   The GNN is data-starved and deferred: real price-arm incidents are explained by nominal
   mechanics (no residual to learn), and the slash-contagion arm has no real incidents yet.
   See docs/STRATEGIC_FINDING.md.
================================================================================

Hidden effective-behavior law (v1 modeling scaffold for the GNN apparatus).

The §7 mechanics are NOMINAL. Real effective behavior deviates from nominal in
feature-dependent, REGIME-INVARIANT ways — exactly the quantities you'd still have to
learn from incidents at M4. The simulator applies the TRUE multipliers when generating
labels; the mechanistic baseline assumes nominal (all = 1.0); the GNN must recover the
law's EFFECT from failure outcomes.

Each multiplier is a genuinely uncertain real-world quantity (see module docstring of the
GNN unit). The coefficients below are FIXED across regimes — only the feature distributions
shift per regime, so a GNN that learns the law transfers out-of-regime; one that memorizes
base rates does not.
"""
from __future__ import annotations

import math

from .model import Graph
from .rng import RNG

# regime-invariant law coefficients — GENTLE, feature-dependent modulation of nominal
# (the baseline should be mostly right; the GNN learns the residual). Multipliers ~ [0.8,1.2].
R0 = 0.10             # reference nominal liquidity ratio (dex_liq / B_L)
ORAC_BY_FLAVOR = {"eigen": 1.00, "symb": 0.92, "karak": 1.09}  # m_orac scales nav_dev δ_max (effective oracle deviation)
FRAG_C = 0.035         # fragility per unit looping_depth above d0
D0 = 2.5               # centered near the typical looping_depth so mean m_frag ~ 1
NOISE = 0.035          # idiosyncratic (irreducible) noise — caps achievable skill


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def true_multipliers(g: Graph, seed: int) -> dict:
    """Ground-truth effective multipliers from the regime-invariant law + noise."""
    rng = RNG(seed ^ 0x2545F491)
    m_liq, m_orac, m_frag = {}, {}, {}
    for lrt in g.by_type("lrt"):
        B = lrt.static.get("B_L", 0.0) or 1.0
        ratio = lrt.features.get("dex_liquidity_usd", 0.0) / B
        # lower nominal liquidity-ratio -> modestly thinner EFFECTIVE depth (centered 1.0 at R0)
        base = 0.90 + 0.20 / (1.0 + math.exp(-8.0 * (ratio - R0)))
        m_liq[lrt.id] = _clip(base * math.exp(rng.normal(0, NOISE)), 0.82, 1.18)
    for m in g.by_type("market"):
        f = ORAC_BY_FLAVOR.get(m.flavor, 1.0)
        m_orac[m.id] = _clip(f * math.exp(rng.normal(0, NOISE)), 0.82, 1.18)
    for p in g.by_type("position"):
        depth = p.features.get("looping_depth", 1.0)
        m_frag[p.id] = _clip(1.0 + FRAG_C * (depth - D0) + rng.normal(0, NOISE), 0.85, 1.15)
    return {"m_liq": m_liq, "m_orac": m_orac, "m_frag": m_frag}


def nominal_multipliers(g: Graph) -> dict:
    """What the mechanistic baseline assumes — nominal effective behavior (all 1.0)."""
    return {"m_liq": {l.id: 1.0 for l in g.by_type("lrt")},
            "m_orac": {m.id: 1.0 for m in g.by_type("market")},
            "m_frag": {p.id: 1.0 for p in g.by_type("position")}}
