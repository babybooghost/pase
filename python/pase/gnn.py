"""GNN-parameterized cascade (DESIGN §8.3) — DEFERRED ML scaffolding, NOT a result.

⚠  This is apparatus, not evidence. It is exercised against an INJECTED synthetic law
   (pase/effective.py); any "GNN beats baseline" number here is recovery of that planted
   signal, NOT evidence the GNN learns real contagion. The GNN is data-starved and deferred
   (no real residual to learn on the price arm; no real incidents on the slash arm). The
   "OUT-OF-REGIME" metric below is the overfitting GUARD on the apparatus, not a validated
   result. See docs/STRATEGIC_FINDING.md. Do not cite outputs of this module as validation.

GraphSAGE encoder over the pre-shock graph -> per-edge/per-node parameters
(here: effective-behavior multipliers m_liq/m_orac/m_frag + regularized toward 1)
-> differentiable SOFT §7 cascade -> per-position failure probability, trained on the
simulator's labels (true-multiplier discrete cascade). Metric is OUT-OF-REGIME
(train on calm/fragile-style regimes, test on crisis) — the synthetic-overfitting guard.

The GRU temporal encoder is intentionally minimal: v1 freezes untouched nodes and the
pre-fork baseline is calm, so the temporal signal is negligible — the v1 result is
primarily the spatial GraphSAGE (the accepted caveat).
"""
from __future__ import annotations

import dataclasses
import math

from .config import crisis as crisis_preset
from .effective import nominal_multipliers, true_multipliers
from .metrics import auc_pr, brier, spearman
from .rng import RNG
from .simulator import generate, pick_trigger, run_cascade

FLAVORS = ("eigen", "symb", "karak")
K_SOFT = 50            # soft-cascade unroll steps
TEMP = 18.0            # soft liquidation sharpness


# ----------------------------------------------------------------------------- regimes
def make_regimes():
    """S-C headline: train on two moderate regimes, test on a crisis regime whose feature
    distributions (deeper loops, thinner liquidity, more karak, wider oracle deviation) lie
    OUTSIDE the train range -> tests extrapolation of the regime-invariant effective law.
    S-A probe: oracle_dev_cap + lev_med vary across the split."""
    base = dataclasses.replace(crisis_preset(), n_operators=40)
    train = {
        "train_A": dataclasses.replace(base, oracle_dev_cap=0.10, lev_med=3.0,
                                       protocol_mean=(0.6, 0.3, 0.1)),
        "train_B": dataclasses.replace(base, oracle_dev_cap=0.13, lev_med=3.4,
                                       protocol_mean=(0.55, 0.32, 0.13)),
    }
    test = {
        "crisis_OOR": dataclasses.replace(base, oracle_dev_cap=0.18, lev_med=4.5,
                                          protocol_mean=(0.45, 0.3, 0.25)),
    }
    return train, test


def _f_for(knobs, g, op, seed):
    r = RNG(seed ^ 0xABCDEF)
    mult = knobs.slash_severity_mult.get(g.nodes[op].flavor, 1.0)
    return min(0.99, r.lognormal(knobs.slash_sev_log_median, knobs.slash_sev_log_sigma) * mult)


# ----------------------------------------------------------------------------- dataset
def build_scenario(regime_id, knobs, seed):
    """One scenario -> tensors for the soft cascade + GNN. None if no exposed positions."""
    g = generate(knobs, seed)
    op = pick_trigger(g, knobs, seed)
    f = _f_for(knobs, g, op, seed)
    res = run_cascade(g, knobs, op, f, seed, eff=true_multipliers(g, seed))  # TRUE labels
    if not res.affected_lrts:
        return None

    lrt_idx = {lid: i for i, lid in enumerate(res.affected_lrts)}
    nu, lam_nom, Q0, lrt_feat, liq_ratio = [], [], [], [], []
    for lid in res.affected_lrts:
        L = g.nodes[lid]; B = L.static.get("B_L", 1.0) or 1.0
        nu_l = res.lrt_final[lid]["nu"]; dexliq = L.features.get("dex_liquidity_usd", 1.0)
        loss_attr = (1.0 - nu_l) * B
        nu.append(nu_l); lam_nom.append(knobs.eta * dexliq); Q0.append(knobs.phi_impulse * loss_attr)
        r = dexliq / B; liq_ratio.append(r)
        lrt_feat.append([nu_l, r, math.log10(B + 1), math.log10(dexliq + 1),
                         math.log10(loss_attr + 1)])

    # oracle units = unique (market, lrt) among exposed positions
    units = {}; unit_dev_cap = []; unit_lrt = []; unit_mkt_feat = []; unit_morac_key = []
    pos_u, pos_seizecap, pos_label, pos_unit, pos_lrtidx, pos_feat = [], [], [], [], [], []
    for p in g.by_type("position"):
        lid = p.static["lrt"]
        if lid not in lrt_idx:
            continue
        mid = p.static["market"]; m = g.nodes[mid]
        key = (mid, lid)
        if key not in units:
            units[key] = len(unit_dev_cap)
            devc = m.static["oracle"]["dev_cap"]
            fl = [1.0 if m.flavor == x else 0.0 for x in FLAVORS]
            unit_dev_cap.append(devc); unit_lrt.append(lrt_idx[lid])
            unit_mkt_feat.append(fl + [devc]); unit_morac_key.append(mid)
        u = p.features["u_p"]; coll = p.features["collateral_usd"]; debt = p.features["debt_usd"]
        bonus = m.static["liquidation_bonus"]; depth = p.features["looping_depth"]
        seize = min(debt * (1.0 + bonus), coll)
        li = lrt_idx[lid]
        flv = [1.0 if m.flavor == x else 0.0 for x in FLAVORS]
        pos_feat.append([u, 1.0 / u, depth, math.log10(coll + 1), math.log10(debt + 1),
                         nu[li], liq_ratio[li]] + flv + [Q0[li] / (g.nodes[lid].static["B_L"] + 1)])
        pos_u.append(u); pos_seizecap.append(seize)
        pos_label.append(1.0 if res.labels[p.id]["failed"] else 0.0)
        pos_unit.append(units[key]); pos_lrtidx.append(li)

    if not pos_u:
        return None
    return {
        "regime_id": regime_id, "scenario_id": f"{regime_id}#{seed}", "seed": seed,
        "params": {"oracle_dev_cap": knobs.oracle_dev_cap, "lev_med": knobs.lev_med},
        "nu": nu, "lam_nom": lam_nom, "Q0": Q0, "lrt_feat": lrt_feat,
        "unit_dev_cap": unit_dev_cap, "unit_lrt": unit_lrt, "unit_mkt_feat": unit_mkt_feat,
        "pos_u": pos_u, "pos_seizecap": pos_seizecap, "pos_label": pos_label,
        "pos_unit": pos_unit, "pos_lrtidx": pos_lrtidx, "pos_feat": pos_feat,
    }


def make_dataset(regimes, seeds):
    out = []
    for rid, knobs in regimes.items():
        for s in seeds:
            sc = build_scenario(rid, knobs, s)
            if sc is not None:
                out.append(sc)
    return out


# ----------------------------------------------------------------------------- torch model
def _build_torch():
    import torch
    import torch.nn as nn

    class SoftCascade:
        """Differentiable §7 forward pass (soft) parameterized by multipliers."""
        @staticmethod
        def run(sc, m_liq, m_orac, m_frag, t):
            nu = t.tensor(sc["nu"]); lam = t.tensor(sc["lam_nom"]) * m_liq
            Q0 = t.tensor(sc["Q0"])
            u = t.tensor(sc["pos_u"]); seize = t.tensor(sc["pos_seizecap"])
            p_lrt = t.tensor(sc["pos_lrtidx"], dtype=t.long)
            p_unit = t.tensor(sc["pos_unit"], dtype=t.long)
            u_lrt = t.tensor(sc["unit_lrt"], dtype=t.long)
            dev_cap = t.tensor(sc["unit_dev_cap"]) * m_orac   # nav_dev: m_orac scales the deviation cap
            liqfrac = t.zeros(u.shape[0])
            for _ in range(K_SOFT):
                Q = Q0.clone()
                Q = Q.index_add(0, p_lrt, liqfrac * seize)
                D = 1.0 - t.exp(-Q / lam)
                pi = (nu * (1.0 - D)).clamp(min=1e-6)
                pi_u = pi[u_lrt]; nu_u = nu[u_lrt]
                O = t.maximum(nu_u - dev_cap, pi_u)           # nav_dev: floor ν−δ_max, then decouple
                underwater = t.sigmoid(TEMP * (u * m_frag - O[p_unit]))
                liqfrac = t.maximum(liqfrac, underwater)
            return liqfrac

    class GNN(nn.Module):
        """GraphSAGE-style: position feats + LRT-aggregated context -> multiplier heads."""
        def __init__(self, fp, fl, fm, h=32, delta=0.25):
            super().__init__()
            self.delta = delta
            self.pos = nn.Sequential(nn.Linear(fp + 3, h), nn.ReLU(), nn.Linear(h, h), nn.ReLU())
            self.lrt = nn.Sequential(nn.Linear(fl + 3, h), nn.ReLU(), nn.Linear(h, h), nn.ReLU())
            self.mkt = nn.Sequential(nn.Linear(fm, h), nn.ReLU(), nn.Linear(h, h), nn.ReLU())
            self.gru = nn.GRUCell(h, h)                 # present but ~inactive in v1 (caveat)
            self.h_frag = nn.Linear(h, 1)
            self.h_liq = nn.Linear(h, 1)
            self.h_orac = nn.Linear(h, 1)

        def forward(self, sc, t, stats):
            pf = _norm(t.tensor(sc["pos_feat"]), stats["pos"])
            lf = _norm(t.tensor(sc["lrt_feat"]), stats["lrt"])
            mf = _norm(t.tensor(sc["unit_mkt_feat"]), stats["mkt"])
            p_lrt = t.tensor(sc["pos_lrtidx"], dtype=t.long)
            nlrt = lf.shape[0]
            # SAGE: aggregate exposed-position context up to each LRT (count, sum seize, mean u)
            ones = t.ones(pf.shape[0])
            cnt = t.zeros(nlrt).index_add(0, p_lrt, ones).clamp(min=1)
            su = t.zeros(nlrt).index_add(0, p_lrt, t.tensor(sc["pos_u"]))
            ss = t.zeros(nlrt).index_add(0, p_lrt, t.tensor(sc["pos_seizecap"]) / 1e6)
            ctx = t.stack([t.log(cnt), ss / cnt, su / cnt], dim=1)
            lrt_emb = self.gru(self.lrt(t.cat([lf, ctx], 1)),
                               t.zeros(nlrt, self.lrt[-2].out_features))
            pos_emb = self.pos(t.cat([pf, ctx[p_lrt]], 1))
            mkt_emb = self.mkt(mf)
            mul = lambda head, e: 1.0 + self.delta * t.tanh(head(e)).squeeze(-1)
            m_frag = mul(self.h_frag, pos_emb)
            m_liq = mul(self.h_liq, lrt_emb)
            m_orac = mul(self.h_orac, mkt_emb)
            reg = (self.h_frag(pos_emb) ** 2).mean() + (self.h_liq(lrt_emb) ** 2).mean() \
                + (self.h_orac(mkt_emb) ** 2).mean()
            return m_liq, m_orac, m_frag, reg

    def _norm(x, st):
        return (x - st[0]) / st[1]

    return torch, nn, SoftCascade, GNN, _norm


# ----------------------------------------------------------------------------- train / eval
def _focal_bce(p, y, t, gamma=2.0):
    p = p.clamp(1e-6, 1 - 1e-6)
    w = (1 - p) ** gamma * y + p ** gamma * (1 - y)
    return -(w * (y * t.log(p) + (1 - y) * t.log(1 - p))).mean()


def _stats(scs, key, t):
    rows = [r for sc in scs for r in sc[key]]
    X = t.tensor(rows)
    mu = X.mean(0); sd = X.std(0).clamp(min=1e-6)
    return (mu, sd)


def _eval(scs, predict, t):
    scores, labels, true_sizes, pred_sizes = [], [], [], []
    for sc in scs:
        fp = predict(sc)
        scores += fp.tolist(); labels += sc["pos_label"]
        seize = t.tensor(sc["pos_seizecap"])
        true_sizes.append(sum(l * s for l, s in zip(sc["pos_label"], sc["pos_seizecap"])))
        pred_sizes.append(float((fp * seize).sum()))
    return {"auc_pr": auc_pr(scores, labels), "brier": brier(scores, labels),
            "spearman_size": spearman(pred_sizes, true_sizes),
            "n": len(labels), "pos_rate": sum(labels) / max(1, len(labels))}


def train_and_eval(seeds_train=40, seeds_eval=14, epochs=40, lr=5e-3, seed=0, verbose=True):
    torch, nn, SoftCascade, GNN, _norm = _build_torch()
    torch.manual_seed(seed)
    train_regimes, test_regimes = make_regimes()

    tr_seeds = list(range(seeds_train))
    inreg_seeds = list(range(seeds_train, seeds_train + seeds_eval))
    oor_seeds = list(range(seeds_eval))

    train = make_dataset(train_regimes, tr_seeds)
    inreg = make_dataset(train_regimes, inreg_seeds)
    oor = make_dataset(test_regimes, oor_seeds)

    # ---- leakage assertions ----
    leak = []
    tr_reg = set(train_regimes); te_reg = set(test_regimes)
    if tr_reg & te_reg:
        leak.append(f"regime overlap: {tr_reg & te_reg}")
    tr_ids = {s["scenario_id"] for s in train}
    in_ids = {s["scenario_id"] for s in inreg}
    oor_ids = {s["scenario_id"] for s in oor}
    if tr_ids & in_ids or tr_ids & oor_ids or in_ids & oor_ids:
        leak.append("scenario_id overlap across splits")
    tr_param_vals = {(s["params"]["oracle_dev_cap"], s["params"]["lev_med"]) for s in train}
    oor_param_vals = {(s["params"]["oracle_dev_cap"], s["params"]["lev_med"]) for s in oor}
    if tr_param_vals & oor_param_vals:
        leak.append(f"held-out params appear in train: {tr_param_vals & oor_param_vals}")

    stats = {"pos": _stats(train, "pos_feat", torch), "lrt": _stats(train, "lrt_feat", torch),
             "mkt": _stats(train, "unit_mkt_feat", torch)}

    model = GNN(len(train[0]["pos_feat"][0]), len(train[0]["lrt_feat"][0]),
                len(train[0]["unit_mkt_feat"][0]))
    opt = torch.optim.Adam(model.parameters(), lr=lr)

    def gnn_predict(sc):
        m_liq, m_orac, m_frag, _ = model(sc, torch, stats)
        return SoftCascade.run(sc, m_liq, m_orac, m_frag, torch)

    def baseline_predict(sc):
        n_l = len(sc["nu"]); n_u = len(sc["unit_dev_cap"]); n_p = len(sc["pos_u"])
        return SoftCascade.run(sc, torch.ones(n_l), torch.ones(n_u), torch.ones(n_p), torch)

    for ep in range(epochs):
        model.train(); total = 0.0
        for sc in train:
            opt.zero_grad()
            m_liq, m_orac, m_frag, reg = model(sc, torch, stats)
            fp = SoftCascade.run(sc, m_liq, m_orac, m_frag, torch)
            y = torch.tensor(sc["pos_label"])
            loss = _focal_bce(fp, y, torch) + 0.02 * reg
            loss.backward(); opt.step(); total += float(loss.detach())
        if verbose and (ep % 10 == 0 or ep == epochs - 1):
            print(f"  epoch {ep:>3} loss={total/len(train):.4f}")

    model.eval()
    with torch.no_grad():
        rep = {
            "leakage": leak,
            "in_regime": {"gnn": _eval(inreg, gnn_predict, torch),
                          "baseline": _eval(inreg, baseline_predict, torch)},
            "out_of_regime": {"gnn": _eval(oor, gnn_predict, torch),
                              "baseline": _eval(oor, baseline_predict, torch)},
            "counts": {"train": len(train), "in_regime": len(inreg), "out_of_regime": len(oor)},
        }
    return rep


def run_gnn(args):
    print("=== GNN-parameterized cascade (DESIGN §8.3) — MACHINERY TEST, NOT A RESULT ===")
    print("    Exercised against an INJECTED law (pase/effective.py): the numbers below are")
    print("    recovery of a planted signal, NOT evidence of learning real contagion.")
    rep = train_and_eval(epochs=args.epochs, seed=args.seed)
    print("\n=== LEAKAGE CHECK ===")
    print("  PASS — no leakage" if not rep["leakage"] else f"  FAIL: {rep['leakage']}")
    print(f"  counts: {rep['counts']}")

    def row(name, d):
        return (f"  {name:<26} AUC-PR={d['auc_pr']:.3f}  Brier={d['brier']:.3f}  "
                f"Spearman(size)={d['spearman_size']:.3f}  (n={d['n']}, pos={d['pos_rate']:.2f})")
    for split in ("in_regime", "out_of_regime"):
        print(f"\n=== {split.upper().replace('_',' ')} ===")
        print(row("GNN-parameterized", rep[split]["gnn"]))
        print(row("§7 baseline (nominal)", rep[split]["baseline"]))

    def gain(split, metric):
        return rep[split]["gnn"][metric] - rep[split]["baseline"][metric]
    auc_in, auc_oor = gain("in_regime", "auc_pr"), gain("out_of_regime", "auc_pr")
    sp_in, sp_oor = gain("in_regime", "spearman_size"), gain("out_of_regime", "spearman_size")
    br_oor = rep["out_of_regime"]["baseline"]["brier"] - rep["out_of_regime"]["gnn"]["brier"]
    print(f"\n=== GNN − baseline (headline = AUC-PR + cascade-size Spearman; Brier = calibration) ===")
    print(f"  AUC-PR gain        : in {auc_in:+.3f}   OOR {auc_oor:+.3f}   "
          f"(near-saturated: pos_rate high, mechanistic ranker already strong)")
    print(f"  Spearman(size) gain: in {sp_in:+.3f}   OOR {sp_oor:+.3f}   <-- discriminating headline")
    print(f"  Brier improvement  : OOR {br_oor:+.3f}   (calibration; +=GNN better)")
    print(f"  in->out gap (Spearman): {sp_in - sp_oor:+.3f}   (≈0 => transfers, not overfit)")
    # ships if it clearly beats the baseline OUT-OF-REGIME on a discriminating headline metric
    beats_oor = (sp_oor > 0.02) or (auc_oor > 0.01)
    overfit = (sp_in > 0.05 and sp_oor <= 0.0) or (auc_in > 0.02 and auc_oor <= 0.0)
    if overfit:
        print("  -> OVERFITTING SIGNAL: beats baseline IN-regime but NOT out-of-regime. "
              "STOP and rethink before M3 (do NOT proceed).")
    elif beats_oor:
        print("  -> MACHINERY-TEST PASS: the apparatus recovered the INJECTED law out-of-regime "
              "(a planted signal — NOT a real-contagion result). See docs/STRATEGIC_FINDING.md.")
    else:
        print("  -> No clear out-of-regime edge; investigate before proceeding.")
    return 0 if not rep["leakage"] else 1
