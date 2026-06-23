"""Graph-builder acceptance: HeteroData round-trips the event log; tables validate (§4)."""
from __future__ import annotations

from pase.config import get_preset
from pase.events import build_events, write_ndjson
from pase.graph import (build_snapshots, read_events, roundtrip_check,
                        to_heterodata, validate_tables, write_tables)
from pase.ids import make_id
from pase.run import build_demo_graph
from pase.simulator import run_cascade


def _demo_log(tmp_path):
    knobs = get_preset("crisis")
    g = build_demo_graph(knobs, dex_liq=1.5e6, u_list=[0.4, 0.55, 0.7, 0.8, 0.88, 0.95])
    res = run_cascade(g, knobs, make_id("eigen", "operator", "O1"), 0.06, 1, collect_trace=True)
    p = tmp_path / "events.ndjson"
    write_ndjson(build_events(g, res, fork=knobs.fork_min), str(p))
    return str(p)


def test_snapshot_tables_validate(tmp_path):
    events = read_events(_demo_log(tmp_path))
    snaps = build_snapshots(events)
    np_, ep_ = write_tables(snaps, str(tmp_path / "tables"))
    assert not validate_tables(np_, ep_)


def test_heterodata_roundtrips(tmp_path):
    events = read_events(_demo_log(tmp_path))
    snaps = build_snapshots(events)
    rep = roundtrip_check(events, max(snaps))
    assert rep["ok"], rep["errors"][:5]
    assert rep["checked"]["features"] > 0 and rep["checked"]["edges"] > 0


def test_forward_fill_and_generator_equations(tmp_path):
    """Hand-checkable: p_05 (u=0.95) debt=collateral*LT*u, HF=1/u; LRT peg forward-fills."""
    events = read_events(_demo_log(tmp_path))
    snaps = build_snapshots(events)
    hd = to_heterodata(snaps[max(snaps)])
    i = hd["position"].node_ids.index("lend:position:p_05")
    feats = dict(zip(hd["position"].feature_names, hd["position"].x[i].tolist()))
    assert abs(feats["debt_usd"] - 1e6 * 0.85 * 0.95) < 1.0
    assert abs(feats["health_factor"] - 1 / 0.95) < 1e-4
    # forward-fill: LRT market_price starts at peg (1.0) and diverges later
    assert abs(snaps[0]["nodes"]["dex:lrt:L1"]["features"]["market_price"] - 1.0) < 1e-9
    assert snaps[max(snaps)]["nodes"]["dex:lrt:L1"]["features"]["market_price"] < 0.5
