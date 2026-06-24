"""Cascade / contagion engine — DESIGN.md §7 (two-price model).

Mirrors the equations directly so a run is hand-traceable against §7:
  7.5 seed + security arm (deterministic):  loss_attr_L, nu_L
  7.3/7.4 accumulator (stochastic state):   s_v, p_e          (vault failure labels)
  7.6a spot (Option-B amplification):       D_L, pi_L
  7.6b oracle (per-market smoothing):       O_m
  7.6c liquidation (trigger ORACLE / impact SPOT)
  7.6d reflexive close:                     Q_L(k+1)
Freeze (5A): untouched nodes are never read, hence constant.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from ..config import Knobs
from ..model import Graph
from ..rng import RNG


@dataclass
class CascadeResult:
    slashed_operator: str
    f: float
    affected_lrts: list
    labels: dict                       # id -> {"failed": bool, "k_fail": int}
    cascade_size_usd: float
    n_failed_nodes: int
    exposed_positions: list            # [(pid, u_p, liquidated_bool)]
    n_steps: int
    trace: list = field(default_factory=list)
    lrt_final: dict = field(default_factory=dict)   # lid -> {nu, pi, dex_liquidity}


def _indices(g: Graph):
    op_vaults = defaultdict(list)       # operator -> [(vault_id, allocate_w)]
    vault_inbound = defaultdict(float)  # vault -> structural sum of inbound allocate (W_v)
    vault_lrt = {}                      # vault -> lrt
    for e in g.edges:
        if e.edge_type == "allocate":
            op_vaults[e.dst].append((e.src, e.weight_usd))
            vault_inbound[e.src] += e.weight_usd
        elif e.edge_type == "compose":
            vault_lrt[e.src] = e.dst
    positions = g.by_type("position")
    return op_vaults, vault_inbound, vault_lrt, positions


def run_cascade(g: Graph, knobs: Knobs, slashed_operator: str, f: float,
                seed: int = 0, collect_trace: bool = False, eff: dict = None) -> CascadeResult:
    rng = RNG(seed ^ 0x9E3779B1)
    op_vaults, vault_inbound, vault_lrt, positions = _indices(g)
    # effective-behavior multipliers (pase.effective): nominal = 1.0 (baseline);
    # true law (labels) or GNN-predicted otherwise.
    eff = eff or {}
    m_liq = eff.get("m_liq", {}); m_orac = eff.get("m_orac", {}); m_frag = eff.get("m_frag", {})

    # ---- 7.5 seed + security arm (deterministic dollar flow) ----
    psi_O = f
    loss_attr = defaultdict(float)      # lrt -> USD loss attributable
    seed_trace = []
    for (vault_id, w) in op_vaults.get(slashed_operator, []):
        ell_v = f * w                                   # ℓ_v = f * w_{v->O}
        lid = vault_lrt.get(vault_id)
        if lid is None:
            continue
        loss_attr[lid] += ell_v                          # 7.5: loss_attr_L = Σ share·ℓ_v
        # ---- 7.3/7.4 vault accumulator (stochastic failure-STATE; §7.8.1) ----
        v = g.nodes[vault_id]
        C_v = knobs.kappa_vault * max(1e-9, v.features.get("tvl_usd", 0.0))
        W_v = vault_inbound[vault_id]                    # STRUCTURAL (all inbound, static)
        p_e = 1.0 - math.exp(-knobs.alpha_tau * w / W_v) if W_v > 0 else 0.0
        transmitted = rng.bernoulli(p_e)
        if transmitted:
            v.s_v += (w / C_v) * psi_O
        v.state = ("failed" if v.s_v >= knobs.theta_F
                   else "stressed" if v.s_v >= knobs.theta_S else "healthy")
        seed_trace.append({"vault": vault_id, "w": w, "W_v": W_v, "p_e": p_e,
                           "transmitted": transmitted, "s_v": v.s_v, "state": v.state})

    affected = sorted(loss_attr.keys())
    nu = {}
    for lid in affected:
        B = g.nodes[lid].static.get("B_L", 0.0) or 1.0
        nu[lid] = 1.0 - loss_attr[lid] / B                # 7.5: ν_L = 1 − loss_attr/B_L

    # exposed positions = those whose collateral LRT is affected
    exposed = [p for p in positions if p.static.get("lrt") in nu]

    # ---- price-arm state ----
    Q = {lid: knobs.phi_impulse * loss_attr[lid] for lid in affected}     # 7.6a Q_L(0)
    lam = {lid: knobs.eta * g.nodes[lid].features.get("dex_liquidity_usd", 1.0)
           * m_liq.get(lid, 1.0) for lid in affected}                     # effective liquidity
    oracle_prev = {}            # (mid,lid) -> prev O ; init O(-1)=1
    twap_hist = defaultdict(list)
    # position mutable state
    q = {p.id: p.features["q_p"] for p in exposed}
    d = {p.id: p.features["debt_usd"] for p in exposed}
    u = {p.id: p.features["u_p"] for p in exposed}
    pos_lrt = {p.id: p.static["lrt"] for p in exposed}
    pos_mkt = {p.id: p.static["market"] for p in exposed}
    state = {p.id: "healthy" for p in exposed}
    k_fail = {}

    done = set()
    total_seized = 0.0
    n_steps = 0
    trace = []

    for k in range(knobs.k_max + 1):
        n_steps = k
        # ---- 7.6a spot ----  (Q_top = cumulative sell flow driving THIS step's spot)
        D = {}
        pi = {}
        Q_top = {}
        for lid in affected:
            Q_top[lid] = Q[lid]
            D[lid] = 1.0 - math.exp(-Q[lid] / lam[lid]) if lam[lid] > 0 else 0.0
            pi[lid] = max(1e-12, nu[lid] * (1.0 - D[lid]))
        # ---- 7.6b oracle per (market, lrt) touching an affected lrt ----
        O = {}
        max_dO = 0.0
        for p in exposed:
            key = (pos_mkt[p.id], pos_lrt[p.id])
            if key in O:
                continue
            mid, lid = key
            cfg = g.nodes[mid].static["oracle"]
            kind = cfg["kind"]
            prev = oracle_prev.get(key, 1.0)
            # nav_dev (§7.6b): a fundamental/NAV feed that tracks spot only down to a BOUNDED
            # deviation floor ν−δ_max, then DECOUPLES (the real ezETH bounding mechanism).
            dev_cap = cfg.get("dev_cap", 0.10) * m_orac.get(mid, 1.0)   # effective deviation cap
            if kind == "nav_dev":
                o = max(nu[lid] - dev_cap, pi[lid])
            elif kind == "nav":
                o = nu[lid]
            elif kind == "spot":                       # counterfactual: tracks spot → all-or-nothing
                o = pi[lid]
            elif kind == "twap":                       # counterfactual: smoothed spot
                W = cfg.get("window", 50)
                h = twap_hist[key]; h.append(pi[lid]); h[:] = h[-int(round(W)):]
                o = sum(h) / len(h)
            else:  # ema                               # counterfactual: smoothed spot
                W = cfg.get("window", 50)
                beta = 2.0 / (W + 1.0)
                o = beta * pi[lid] + (1.0 - beta) * prev
            if cfg.get("cap_to_nav", True):
                o = min(o, nu[lid])
            max_dO = max(max_dO, abs(o - prev))
            O[key] = o
            oracle_prev[key] = o
        # ---- 7.6c liquidation (trigger ORACLE, impact SPOT) ----
        liqs = []
        new_liq = False
        for p in exposed:
            if p.id in done or d[p.id] <= 1e-6:
                continue
            lid = pos_lrt[p.id]; mid = pos_mkt[p.id]
            mstat = g.nodes[mid].static
            LT = mstat["liquidation_threshold"]; bonus = mstat["liquidation_bonus"]
            cf = mstat["close_factor"]
            O_m = O[(mid, lid)]
            HF = (q[p.id] * O_m * LT) / d[p.id]
            if HF < m_frag.get(p.id, 1.0):        # effective fragility shifts the trigger
                # 7.6c: repay close_factor*debt, seize at SPOT with bonus — but seizure is
                # capped by the collateral the position actually holds (remainder = bad debt).
                intended_repay = cf * d[p.id]
                intended_seize = intended_repay * (1.0 + bonus)
                avail = q[p.id] * pi[lid]
                if intended_seize <= avail:
                    seize_val, repaid = intended_seize, intended_repay
                else:
                    seize_val = avail
                    repaid = avail / (1.0 + bonus)               # collateral-capped
                d[p.id] -= repaid
                q[p.id] -= seize_val / pi[lid]
                Q[lid] += seize_val                              # 7.6d reflexive (next step)
                total_seized += seize_val
                new_liq = True
                if state[p.id] != "failed":
                    state[p.id] = "failed"; k_fail[p.id] = k
                if q[p.id] <= 1e-9 or d[p.id] <= 1e-6:
                    q[p.id] = max(0.0, q[p.id]); d[p.id] = max(0.0, d[p.id])
                    done.add(p.id)
                liqs.append({"position": p.id, "u_p": u[p.id], "HF": HF,
                             "dd": repaid, "seized": seize_val})
        if collect_trace:
            trace.append({
                "k": k,
                "lrt": {lid: {"nu": nu[lid], "Q": Q_top[lid], "D": D[lid],
                              "pi": pi[lid], "peg_dev": pi[lid] - 1.0} for lid in affected},
                "oracle": {f"{mid}|{lid}": O[(mid, lid)] for (mid, lid) in O},
                "liquidations": liqs,
                "seed": seed_trace if k == 0 else [],
            })
        # 7.9 fixed point: settle only when nothing liquidated AND the oracle has
        # converged (it drifts asymptotically, so "no liq this step" alone is transient).
        if not new_liq and max_dO < knobs.oracle_eps and k > 0:
            break

    # ---- labels (DATA_SCHEMA §4.3) ----
    labels = {}
    n_failed = 0
    for p in exposed:
        failed = state[p.id] == "failed"
        labels[p.id] = {"failed": failed, "k_fail": k_fail.get(p.id, -1)}
        if failed:
            n_failed += 1
    for st in seed_trace:
        if st["state"] == "failed":
            labels[st["vault"]] = {"failed": True, "k_fail": 0}
            n_failed += 1
    labels[slashed_operator] = {"failed": True, "k_fail": 0}
    n_failed += 1

    return CascadeResult(
        slashed_operator=slashed_operator, f=f, affected_lrts=affected,
        labels=labels, cascade_size_usd=total_seized, n_failed_nodes=n_failed,
        exposed_positions=[(p.id, u[p.id], state[p.id] == "failed") for p in exposed],
        n_steps=n_steps, trace=trace,
        lrt_final={lid: {"nu": nu[lid], "pi": pi[lid],
                         "dex_liquidity": g.nodes[lid].features.get("dex_liquidity_usd")}
                   for lid in affected},
    )


def pick_trigger(g: Graph, knobs: Knobs, seed: int) -> str:
    """Stratified trigger selection ∝ slashable_usd^tau (DESIGN §6.9)."""
    rng = RNG(seed ^ 0x5BD1E995)
    ops = [o for o in g.by_type("operator") if o.features.get("slashable_usd", 0.0) > 0]
    if not ops:
        raise SystemExit("no operator with positive slashable stake")
    weights = [o.features["slashable_usd"] ** knobs.tau for o in ops]
    return rng.sample_without_replacement_weighted(ops, weights, 1)[0].id
