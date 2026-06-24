"""PASE M1 non-ML pipeline CLI.

  pase simulate --preset crisis --seed 42 [--inspect] [--out DIR]
  pase validate <events.ndjson>
  pase demo [--preset crisis] [--devcap δ_max] [--kmax N] [--liq USD] [--f FRAC]
"""
from __future__ import annotations

import argparse
import math
import os

from .config import get_preset
from .events import build_events, write_ndjson
from .ids import make_id
from .model import Edge, Graph, Node
from .rng import RNG
from .schema_validate import validate_file
from .simulator import generate, pick_trigger, run_cascade


# ----------------------------------------------------------------------------- trace
def print_trace(res, every: int = 1) -> None:
    print("\n=== CASCADE TRACE (DESIGN §7) ===")
    if res.trace and res.trace[0]["seed"]:
        print("seed / security arm (§7.5) + vault accumulator (§7.3/7.4):")
        for s in res.trace[0]["seed"]:
            print(f"  vault {s['vault'].split(':')[-1]:>10}  w={s['w']:.3e}  W_v={s['W_v']:.3e}"
                  f"  p_e={s['p_e']:.3f}  transmit={int(s['transmitted'])}"
                  f"  s_v={s['s_v']:.3f}  -> {s['state']}")
    print(f"\n{'k':>4} | {'nu_L':>6} {'Q_L':>10} {'D_L':>6} {'pi_L(spot)':>10} {'peg':>8}"
          f" | {'O_m(oracle)':>11} | liquidations")
    for step in res.trace:
        k = step["k"]
        if k % every != 0 and not step["liquidations"] and k != res.n_steps:
            continue
        lid = res.affected_lrts[0]
        L = step["lrt"][lid]
        okey = next(iter(step["oracle"]), None)
        O = step["oracle"][okey] if okey else float("nan")
        liq = step["liquidations"]
        liqs = ("none" if not liq else
                ", ".join(f"{l['position'].split('_')[-1]}(u={l['u_p']:.2f},HF={l['HF']:.3f})"
                          for l in liq))
        print(f"{k:>4} | {L['nu']:>6.3f} {L['Q']:>10.3e} {L['D']:>6.3f} {L['pi']:>10.4f}"
              f" {L['peg_dev']*100:>7.1f}% | {O:>11.4f} | {liqs}")


def boundedness_summary(res) -> None:
    exp = res.exposed_positions
    if not exp:
        print("\n[boundedness] no exposed positions (empty cascade — valid negative).")
        return
    liq = sorted(u for (_, u, f) in exp if f)
    surv = sorted(u for (_, u, f) in exp if not f)
    n, nl = len(exp), len(liq)
    print(f"\n=== BOUNDEDNESS (ezETH check) ===")
    print(f"  exposed positions : {n}")
    print(f"  liquidated        : {nl}  ({100*nl/n:.1f}% of exposed)")
    print(f"  survived          : {len(surv)}")
    if liq:
        print(f"  liquidated u_p range : [{min(liq):.2f}, {max(liq):.2f}]")
    if surv:
        print(f"  survived  u_p range : [{min(surv):.2f}, {max(surv):.2f}]")
    if res.affected_lrts:
        lf = res.lrt_final[res.affected_lrts[0]]
        depeg = (lf["pi"] - 1.0) * 100
        print(f"  spot depeg (1 LRT)  : {depeg:.1f}%   (nu={lf['nu']:.3f})")
    if liq and surv:
        mean_liq = sum(liq) / len(liq)
        mean_surv = sum(surv) / len(surv)
        clean = min(liq) >= max(surv) - 1e-9
        skew = mean_liq > mean_surv
        print(f"  mean u_p liquidated : {mean_liq:.3f}   vs survived : {mean_surv:.3f}"
              f"   (high-u_p skew: {skew})")
        print(f"  cutoff clean (liq u_p >= surv u_p): {clean}")
        if 0 < nl < n and skew:
            print("  -> BOUNDED — liquidation concentrated in the high-u_p tail (ezETH pattern)")
        else:
            print("  -> check tuning")
    elif nl == 0:
        print("  -> no liquidations (oracle fully protected; benign)")
    elif nl == n:
        print("  -> ALL-OR-NOTHING (everyone liquidated) — FAILS the bound")
    print(f"  cascade_size_usd    : {res.cascade_size_usd:.3e}")


# ----------------------------------------------------------------------------- simulate
def cmd_simulate(a) -> int:
    knobs = get_preset(a.preset)
    g = generate(knobs, a.seed)
    op_id = pick_trigger(g, knobs, a.seed)
    op = g.nodes[op_id]
    rng = RNG(a.seed ^ 0xABCDEF)
    mult = knobs.slash_severity_mult.get(op.flavor, 1.0)
    f = min(0.99, rng.lognormal(knobs.slash_sev_log_median, knobs.slash_sev_log_sigma) * mult)
    res = run_cascade(g, knobs, op_id, f, seed=a.seed, collect_trace=True)

    print(f"preset={a.preset} seed={a.seed} | nodes={len(g.nodes)} edges={len(g.edges)}")
    print(f"trigger operator={op_id.split(':')[-1]} flavor={op.flavor} "
          f"slashable=${op.features.get('slashable_usd',0):.3e} f={f:.4f}")
    print(f"affected LRTs={len(res.affected_lrts)} steps={res.n_steps} "
          f"n_failed_nodes={res.n_failed_nodes}")
    if a.inspect:
        print_trace(res, every=max(1, res.n_steps // 25 or 1))
    boundedness_summary(res)

    out = a.out or os.path.join(os.getcwd(), "data", f"sim_{a.preset}_{a.seed}")
    os.makedirs(out, exist_ok=True)
    events = build_events(g, res, fork=knobs.fork_min)
    path = os.path.join(out, "events.ndjson")
    write_ndjson(events, path)
    n_ok, errs = validate_file(path)
    print(f"\n=== SCHEMA VALIDATION (pase.schema/0.6) ===")
    print(f"  wrote {len(events)} events -> {path}")
    print(f"  validated {n_ok} lines: {'PASS — 0 errors' if not errs else f'FAIL — {len(errs)} errors'}")
    for e in errs[:10]:
        print("   ", e)
    return 1 if errs else 0


# ----------------------------------------------------------------------------- validate
def cmd_validate(a) -> int:
    n_ok, errs = validate_file(a.path)
    print(f"validated {n_ok} lines from {a.path}")
    if not errs:
        print("PASS — 0 errors"); return 0
    print(f"FAIL — {len(errs)} errors")
    for e in errs[:30]:
        print("  ", e)
    return 1


# ----------------------------------------------------------------------------- demo
def build_demo_graph(knobs, dex_liq: float, u_list) -> Graph:
    """Tiny deterministic scenario: 1 op -> 1 vault -> 1 LRT -> 1 market -> N positions
    with explicit u_p, so boundedness is verifiable by eye."""
    g = Graph()
    op = g.add(Node(make_id("eigen", "operator", "O1"), "operator", "eigen", "eigen",
                    features={"delegated_usd": 1e7, "slashable_usd": 1e7}))
    svc = g.add(Node(make_id("eigen", "service", "S1"), "service", "eigen", "eigen"))
    vault = g.add(Node(make_id("eigen", "vault", "V1"), "vault", "eigen", "eigen",
                       static={"collateral_asset": "eth"}, features={"tvl_usd": 1e7}))
    lrt = g.add(Node(make_id("dex", "lrt", "L1"), "lrt", "dex", "eigen",
                     static={"collateral_asset": "eth", "B_L": 1e7},
                     features={"dex_liquidity_usd": dex_liq, "nav": 1.0,
                               "market_price": 1.0, "peg_deviation": 0.0}))
    mkt = g.add(Node(make_id("lend", "market", "M1"), "market", "lend", "eigen",
                     static={"liquidation_threshold": knobs.LT_m,
                             "liquidation_bonus": knobs.bonus_m,
                             "close_factor": knobs.close_factor_m,
                             "oracle": {"kind": "nav_dev", "dev_cap": knobs.oracle_dev_cap,
                                        "cap_to_nav": knobs.oracle_cap_to_nav}}))
    g.add_edge(Edge(vault.id, op.id, "allocate", 1e7))
    g.add_edge(Edge(op.id, svc.id, "secure", 1e7))
    g.add_edge(Edge(vault.id, lrt.id, "compose", 1e7, {"share": 1.0}))
    coll = 0.0
    for i, u in enumerate(u_list):
        collateral = 1e6
        debt = collateral * knobs.LT_m * u
        pid = make_id("lend", "position", f"p_{i:02d}")
        g.add(Node(pid, "position", "lend", "eigen",
                   static={"collateral_asset": lrt.id, "market": mkt.id, "lrt": lrt.id},
                   features={"collateral_usd": collateral, "debt_usd": debt,
                             "health_factor": 1.0 / u, "looping_depth": 1.0,
                             "u_p": u, "q_p": collateral, "leverage": 1.0 / (1 - u + 1e-9)}))
        g.add_edge(Edge(pid, mkt.id, "borrow", debt, {"health_factor": 1.0 / u}))
        coll += collateral
    g.add_edge(Edge(lrt.id, mkt.id, "collateralize", coll))
    mkt.features["total_collateral_usd"] = coll
    return g


def cmd_demo(a) -> int:
    import dataclasses
    knobs = dataclasses.replace(get_preset(a.preset),
                                oracle_dev_cap=a.devcap, k_max=a.kmax)
    u_list = [0.40, 0.55, 0.70, 0.80, 0.88, 0.95]
    g = build_demo_graph(knobs, dex_liq=a.liq, u_list=u_list)
    print(f"DEMO  preset={a.preset}  oracle_dev_cap(δ_max)={a.devcap}  k_max={a.kmax}"
          f"  dex_liq=${a.liq:.2e}  f={a.f}")
    print(f"positions u_p = {u_list}")
    res = run_cascade(g, knobs, make_id("eigen", "operator", "O1"), a.f,
                      seed=1, collect_trace=True)
    print_trace(res, every=max(1, a.kmax // 30 or 1))
    boundedness_summary(res)
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, "events.ndjson")
        write_ndjson(build_events(g, res, fork=knobs.fork_min), path)
        n_ok, errs = validate_file(path)
        print(f"\nschema: wrote->{path}; validated {n_ok}: "
              f"{'PASS' if not errs else f'FAIL ({len(errs)})'}")
    return 0


def cmd_build(a) -> int:
    from .graph import (build_snapshots, read_events, roundtrip_check,
                        validate_tables, write_tables)
    events = read_events(a.events)
    snaps = build_snapshots(events)
    print(f"event log: {len(events)} events -> {len(snaps)} snapshots "
          f"[{min(snaps)}..{max(snaps)}]")
    out = a.out or os.path.join(os.path.dirname(a.events) or ".", "tables")
    npath, epath = write_tables(snaps, out)
    errs = validate_tables(npath, epath)
    print(f"\n=== SNAPSHOT TABLES (DATA_SCHEMA §4) ===")
    print(f"  wrote {npath}")
    print(f"  wrote {epath}")
    print(f"  schema validation: {'PASS — 0 errors' if not errs else f'FAIL — {len(errs)}'}")
    for e in errs[:8]:
        print("   ", e)

    snap_id = a.snap if a.snap is not None else max(snaps)
    rep = roundtrip_check(events, snap_id)
    print(f"\n=== ROUND-TRIP (event log -> HeteroData) @ snapshot {rep['snapshot_id']} ===")
    c = rep["checked"]
    print(f"  node types : {c['node_types']}")
    print(f"  edge types : {len(c['edge_types'])} relations")
    print(f"  verified   : {c['nodes']} nodes, {c['features']} feature values, "
          f"{c['edges']} edges")
    print(f"  result     : {'PASS — every node/edge/feature round-trips' if rep['ok'] else 'FAIL'}")
    for e in rep["errors"][:10]:
        print("   ", e)
    return 1 if (errs or not rep["ok"]) else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="pase")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate")
    s.add_argument("--preset", default="crisis")
    s.add_argument("--seed", type=int, default=42)
    s.add_argument("--inspect", action="store_true")
    s.add_argument("--out", default=None)
    s.set_defaults(fn=cmd_simulate)

    v = sub.add_parser("validate")
    v.add_argument("path")
    v.set_defaults(fn=cmd_validate)

    d = sub.add_parser("demo")
    d.add_argument("--preset", default="crisis")
    d.add_argument("--devcap", type=float, default=0.15)   # nav_dev δ_max (bounded deviation)
    d.add_argument("--kmax", type=int, default=100)
    d.add_argument("--liq", type=float, default=1.5e6)
    d.add_argument("--f", type=float, default=0.06)
    d.add_argument("--out", default=None)
    d.set_defaults(fn=cmd_demo)

    b = sub.add_parser("build")
    b.add_argument("events")
    b.add_argument("--out", default=None)
    b.add_argument("--snap", type=int, default=None)
    b.set_defaults(fn=cmd_build)

    gp = sub.add_parser("gnn")
    gp.add_argument("--epochs", type=int, default=40)
    gp.add_argument("--seed", type=int, default=0)
    gp.set_defaults(fn=lambda a: __import__("pase.gnn", fromlist=["run_gnn"]).run_gnn(a))

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
