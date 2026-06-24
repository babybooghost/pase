"""Synthetic graph generator — DESIGN.md §6 (size-latent hierarchical PA).

Produces a stock-flow-consistent, weighted, multipartite graph. Every quantity the
cascade (§7) consumes is generated here. Validity rules from §6.7 are applied inline
(every LRT seeded with >=1 vault so B_L>0; selection is without-replacement ∝ size).
"""
from __future__ import annotations

import math
from collections import defaultdict

from ..config import PROTOCOLS, Knobs
from ..ids import make_id
from ..model import Edge, Graph, Node
from ..rng import RNG


def _count(rng: RNG, ratio: float, n: int, sigma: float) -> int:
    r = ratio if sigma <= 0 else rng.lognormal(math.log(ratio), sigma)
    return max(1, round(r * n))


def generate(knobs: Knobs, seed: int) -> Graph:
    rng = RNG(seed)
    g = Graph()
    n = knobs.n_operators

    n_op = n
    n_svc = _count(rng, knobs.r_svc, n, knobs.sigma_count)
    n_vault = _count(rng, knobs.r_vault, n, knobs.sigma_count)
    n_staker = _count(rng, knobs.r_staker, n, knobs.sigma_count)
    n_lrt = _count(rng, knobs.r_lrt, n, knobs.sigma_count)
    n_mkt = _count(rng, knobs.r_mkt, n, knobs.sigma_count)

    # protocol mix for this scenario (§6.4): Dirichlet(c * mean)
    pmix = rng.dirichlet([knobs.protocol_c * p for p in knobs.protocol_mean])

    def flavor() -> str:
        return PROTOCOLS[rng.categorical(pmix)]

    def new_node(prefix, type_, i, fl):
        nid = make_id(prefix, type_, f"{type_[:3]}_{i:05d}")
        node = Node(id=nid, node_type=type_, protocol=prefix, flavor=fl,
                    size=rng.pareto(knobs.alpha_size))
        return g.add(node)

    operators = [new_node(f := flavor(), "operator", i, f) for i in range(n_op)]
    services = [new_node(f := flavor(), "service", i, f) for i in range(n_svc)]
    vaults = [new_node(f := flavor(), "vault", i, f) for i in range(n_vault)]
    stakers = [new_node(f := flavor(), "staker", i, f) for i in range(n_staker)]
    lrts = [new_node("dex", "lrt", i, flavor()) for i in range(n_lrt)]
    markets = [new_node("lend", "market", i, flavor()) for i in range(n_mkt)]

    sz = lambda ns: [x.size for x in ns]

    # 1. delegate: staker -> m_del vaults (prop size); weight = stake split prop size.
    for s in stakers:
        s_usd = s.size * knobs.usd_per_size
        s.features["deposited_usd"] = s_usd
        targets = rng.sample_without_replacement_weighted(vaults, sz(vaults), knobs.m_del)
        wsum = sum(t.size for t in targets) or 1.0
        for t in targets:
            w = s_usd * t.size / wsum
            g.add_edge(Edge(s.id, t.id, "delegate", w))
            t.features["tvl_usd"] = t.features.get("tvl_usd", 0.0) + w

    # 2. allocate: vault -> m_alloc operators (prop size). operator.delegated/slashable.
    for v in vaults:
        tvl = v.features.get("tvl_usd", 0.0)
        if tvl <= 0:
            continue
        budget = knobs.alloc_frac * tvl
        targets = rng.sample_without_replacement_weighted(operators, sz(operators), knobs.m_alloc)
        wsum = sum(t.size for t in targets) or 1.0
        for t in targets:
            w = budget * t.size / wsum
            g.add_edge(Edge(v.id, t.id, "allocate", w))
            t.features["delegated_usd"] = t.features.get("delegated_usd", 0.0) + w
    for op in operators:
        d = op.features.get("delegated_usd", 0.0)
        op.features["slashable_usd"] = d * knobs.sigma_slashable

    # 3. secure: operator -> m_sec services (prop size); weight = slashable / m_sec.
    for op in operators:
        sl = op.features.get("slashable_usd", 0.0)
        targets = rng.sample_without_replacement_weighted(services, sz(services), knobs.m_sec)
        share = sl / max(1, len(targets))
        for t in targets:
            g.add_edge(Edge(op.id, t.id, "secure", share))

    # 4. compose (overlap): each vault -> ONE lrt. Seed every LRT with >=1 vault first
    #    (validity #1, guarantees B_L>0). Remaining vaults: w.p. overlap -> largest LRT,
    #    else prop size.
    largest_lrt = max(lrts, key=lambda x: x.size)
    vault_to_lrt = {}
    assigned_vaults = set()
    shuffled = list(vaults)
    rng.r.shuffle(shuffled)
    for lrt, v in zip(lrts, shuffled):          # seed one vault per LRT
        vault_to_lrt[v.id] = lrt.id
        assigned_vaults.add(v.id)
    for v in vaults:
        if v.id in assigned_vaults:
            continue
        if rng.bernoulli(knobs.overlap):
            lrt = largest_lrt
        else:
            lrt = rng.sample_without_replacement_weighted(lrts, sz(lrts), 1)[0]
        vault_to_lrt[v.id] = lrt.id
    lrt_backing = defaultdict(float)
    for v in vaults:
        lid = vault_to_lrt[v.id]
        tvl = v.features.get("tvl_usd", 0.0)
        lrt_backing[lid] += tvl
    for lrt in lrts:
        B = lrt_backing[lrt.id]
        lrt.static["B_L"] = B
        lrt.static["collateral_asset"] = "eth"
        # share_{L,v} = tvl_v / B_L ; emit compose edges
    for v in vaults:
        lid = vault_to_lrt[v.id]
        B = lrt_backing[lid] or 1.0
        tvl = v.features.get("tvl_usd", 0.0)
        g.add_edge(Edge(v.id, lid, "compose", tvl, {"share": tvl / B}))

    # 5. collateralize listing (overlap): each LRT listed in m_coll markets (prop size).
    m_coll = 1 + round(knobs.overlap * (len(markets) - 1))
    lrt_to_markets = {}
    for lrt in lrts:
        mk = rng.sample_without_replacement_weighted(markets, sz(markets), m_coll)
        lrt_to_markets[lrt.id] = [m.id for m in mk]

    # market static params (§6.6): per market, optionally flavored.
    for m in markets:
        kind = knobs.oracle_kind_by_flavor.get(m.flavor, "nav_dev")
        # mild per-flavor variance (karak wider) per §6.4 overlay spirit
        bonus = knobs.bonus_m * (1.0 + (0.4 if m.flavor == "karak" else 0.0) * rng.uniform(-1, 1))
        dev = knobs.oracle_dev_cap * (1.0 + (0.3 if m.flavor == "karak" else 0.0) * rng.uniform(-1, 1))
        m.static.update({
            "liquidation_threshold": knobs.LT_m,
            "liquidation_bonus": max(0.01, bonus),
            "close_factor": knobs.close_factor_m,
            "oracle": {"kind": kind, "dev_cap": max(0.0, dev),
                       "cap_to_nav": knobs.oracle_cap_to_nav},
        })

    # 6. looping positions / borrow (§6.5, §6.6). Each looper -> position on its vault's LRT.
    pos_idx = 0
    for s in stakers:
        if not rng.bernoulli(knobs.p_loop):
            continue
        # the staker's collateral LRT = LRT its (first) vault composed into
        outs = [e for e in g.edges if e.src == s.id and e.edge_type == "delegate"]
        if not outs:
            continue
        vault_id = outs[0].dst
        lid = vault_to_lrt[vault_id]
        cand_markets = lrt_to_markets[lid]
        if not cand_markets:
            continue
        mks = [g.nodes[mid] for mid in cand_markets]
        m = rng.sample_without_replacement_weighted(mks, sz(mks), 1)[0]
        LT = m.static["liquidation_threshold"]

        L_p = rng.lognormal(math.log(knobs.lev_med), knobs.sigma_lev)     # leverage (6.5)
        equity = s.features["deposited_usd"]
        collateral = equity * L_p
        mu = knobs.mu_u0 + knobs.rho_u * (L_p / knobs.lev_med - 1.0)       # 6.6 coupling
        mu = min(max(mu, 0.05), 0.95)
        u_p = rng.beta_mean_conc(mu, knobs.phi_u)
        u_p = min(max(u_p, 0.05), 0.95)
        debt = collateral * LT * u_p
        hf0 = 1.0 / u_p
        q = collateral / 1.0                                              # peg price = 1
        depth = max(0, round(math.log(max(L_p, 1.0)) / math.log(1.3)))

        pid = make_id("lend", "position", f"p_{pos_idx:06d}")
        pos = Node(id=pid, node_type="position", protocol="lend", flavor=m.flavor,
                   static={"collateral_asset": lid, "market": m.id, "lrt": lid})
        pos.features.update({"collateral_usd": collateral, "debt_usd": debt,
                             "health_factor": hf0, "looping_depth": float(depth),
                             "u_p": u_p, "q_p": q, "leverage": L_p})
        g.add(pos)
        g.add_edge(Edge(pid, m.id, "borrow", debt, {"health_factor": hf0}))
        # collateralize weight accumulates collateral on (lrt -> market)
        m.features["total_collateral_usd"] = m.features.get("total_collateral_usd", 0.0) + collateral
        pos_idx += 1

    # 7. fill collateralize edges (lrt -> market) with summed position collateral.
    coll = defaultdict(float)
    for p in g.by_type("position"):
        coll[(p.static["lrt"], p.static["market"])] += p.features["collateral_usd"]
    for (lid, mid), w in coll.items():
        g.add_edge(Edge(lid, mid, "collateralize", w))

    # baseline dynamics (§6.7): dispersed DEX liquidity per LRT, scaled to backing B_L
    # (deeper LRTs have deeper liquidity -> price impact is scale-invariant), near-peg spot.
    for lrt in lrts:
        B = lrt.static.get("B_L", 0.0) or knobs.liq_scale
        lrt.features["dex_liquidity_usd"] = max(
            1.0, knobs.liq_frac * B * math.exp(rng.normal(0.0, knobs.sigma_liq)))
        lrt.features["nav"] = 1.0
        lrt.features["market_price"] = 1.0      # fork-time spot (peg); §7.6a takes over at fork
        lrt.features["peg_deviation"] = 0.0

    return g
