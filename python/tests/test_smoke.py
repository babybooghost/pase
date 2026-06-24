"""M1 non-ML checkpoint smoke tests — assert the four acceptance conditions hold."""
from __future__ import annotations

import math
import os
import tempfile

from pase.config import get_preset
from pase.events import build_events, write_ndjson
from pase.ids import make_id
from pase.run import build_demo_graph
from pase.schema_validate import validate_file
from pase.simulator import generate, pick_trigger, run_cascade


def test_end_to_end_and_schema():
    """(1) runs end-to-end; (3) emits valid pase.schema/0.6."""
    knobs = get_preset("crisis")
    g = generate(knobs, seed=42)
    op = pick_trigger(g, knobs, seed=42)
    res = run_cascade(g, knobs, op, f=0.15, seed=42, collect_trace=True)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "events.ndjson")
        write_ndjson(build_events(g, res, fork=knobs.fork_min), path)
        n_ok, errs = validate_file(path)
    assert n_ok > 0 and not errs, errs[:5]


def test_demo_matches_section7_equations():
    """(2) cascade is hand-traceable: first-step values equal the §7 equations."""
    knobs = get_preset("crisis")
    g = build_demo_graph(knobs, dex_liq=1.5e6, u_list=[0.4, 0.55, 0.7, 0.8, 0.88, 0.95])
    res = run_cascade(g, knobs, make_id("eigen", "operator", "O1"), f=0.06,
                      seed=1, collect_trace=True)
    s0 = res.trace[0]["lrt"][res.affected_lrts[0]]
    assert abs(s0["nu"] - 0.94) < 1e-9                  # nu = 1 - f*w/B_L
    assert abs(s0["Q"] - 0.06 * 1e7) < 1.0              # Q0 = phi*loss_attr
    assert abs(s0["D"] - (1 - math.exp(-0.4))) < 1e-6   # D = 1-exp(-Q/lambda)
    assert abs(s0["pi"] - 0.94 * math.exp(-0.4)) < 1e-6 # pi = nu*(1-D)
    seed = res.trace[0]["seed"][0]
    assert abs(seed["p_e"] - (1 - math.exp(-3.0))) < 1e-6  # p_e = 1-exp(-alpha*w/W_v)
    assert abs(seed["s_v"] - 0.12) < 1e-9                  # s_v = (w/C_v)*f, C_v = 0.5*tvl


def test_boundedness_not_all_or_nothing():
    """(4) DECOUPLED oracle (small bounded deviation, nav_dev) -> only the high-u_p tail
    liquidates (NOT all-or-nothing); a large deviation (oracle tracks spot) -> all-or-nothing
    (the load-bearing spot/oracle distinction)."""
    import dataclasses
    base = get_preset("crisis")
    u_list = [0.4, 0.55, 0.7, 0.8, 0.88, 0.95]

    bounded = dataclasses.replace(base, oracle_dev_cap=0.15, k_max=100)
    g = build_demo_graph(bounded, dex_liq=1.5e6, u_list=u_list)
    r = run_cascade(g, bounded, make_id("eigen", "operator", "O1"), 0.06, 1)
    liq = [u for (_, u, f) in r.exposed_positions if f]
    surv = [u for (_, u, f) in r.exposed_positions if not f]
    assert 0 < len(liq) < len(u_list)                       # bounded
    assert min(liq) >= max(surv)                            # clean high-u_p tail

    coupled = dataclasses.replace(base, oracle_dev_cap=1.0, k_max=100)   # oracle tracks spot
    g2 = build_demo_graph(coupled, dex_liq=1.5e6, u_list=u_list)
    r2 = run_cascade(g2, coupled, make_id("eigen", "operator", "O1"), 0.06, 1)
    assert all(f for (_, _, f) in r2.exposed_positions)     # all-or-nothing
