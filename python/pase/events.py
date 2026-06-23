"""Emit a canonical pase.schema/0.5 event log (NDJSON) from a graph + cascade trace.

Unified clock (DESIGN §6.8): 1 block = 1 snapshot. Base (calm) prefix 0..fork, then the
scenario stream fork..fork+n_steps (slash + per-step divergence). Snapshot/label PARQUET
tables are the graph-builder unit (next); this checkpoint validates the EVENT LOG.
"""
from __future__ import annotations

import json

from . import SCHEMA_VERSION
from .ids import id_protocol
from .model import Graph
from .simulator.cascade import CascadeResult

TS0 = 1_750_000_000


def _money(value_usd: float) -> dict:
    return {"value_usd": float(value_usd), "unit": "usd"}


def _ensure_static(node) -> dict:
    s = dict(node.static)
    if node.node_type in ("vault", "strategy", "lrt"):
        s.setdefault("collateral_asset", "eth")
    s.pop("B_L", None)  # internal scratch, not a schema static field
    return s


def build_events(g: Graph, res: CascadeResult, fork: int) -> list:
    ev = []

    def emit(block, etype, protocol, payload):
        ev.append({"schema": SCHEMA_VERSION, "event_type": etype, "ts": TS0 + block * 12,
                   "block": block, "log_index": 0, "protocol": protocol, "payload": payload})

    # ---- base stream (block 0): topology ----
    for nid, node in g.nodes.items():
        emit(0, "node_upsert", id_protocol(nid), {
            "id": nid, "node_type": node.node_type, "entity_cluster_id": nid,
            "static": _ensure_static(node)})
    for e in g.edges:
        emit(0, "edge_upsert", id_protocol(e.src), {
            "src": e.src, "dst": e.dst, "edge_type": e.edge_type,
            "weight": _money(e.weight_usd)})
    # base feature snapshot: emit every node's numeric §5 features so the log is complete
    # (drop cascade-internal scratch that isn't a §5 canonical key).
    drop = {"u_p", "q_p", "leverage"}
    for nid, node in g.nodes.items():
        nums = {k: float(v) for k, v in node.features.items()
                if k not in drop and isinstance(v, (int, float)) and not isinstance(v, bool)}
        if nums:
            emit(0, "feature_update", id_protocol(nid), {"id": nid, "features": nums})

    # base calm markers 0..fork
    for snap in range(0, fork):
        emit(snap, "snapshot_marker", "synth",
             {"snapshot_id": snap, "ts": TS0 + snap * 12, "block": snap, "cadence": "block"})

    # ---- scenario stream: slash at fork, then per-step divergence ----
    op = g.nodes[res.slashed_operator]
    service = next((e.dst for e in g.edges
                    if e.src == res.slashed_operator and e.edge_type == "secure"), None)
    slashed_usd = res.f * op.features.get("slashable_usd", 0.0)
    emit(fork, "slash", op.flavor or "synth", {
        "operator": res.slashed_operator, "service": service,
        "slashed": _money(slashed_usd), "fraction": res.f, "reason": "sim"})

    for step in res.trace:
        block = fork + step["k"]
        for lid, s in step["lrt"].items():
            emit(block, "feature_update", "dex", {"id": lid, "features": {
                "nav": s["nu"], "market_price": s["pi"], "peg_deviation": s["peg_dev"]}})
        for key, o in step["oracle"].items():
            mid = key.split("|", 1)[0]
            emit(block, "feature_update", "lend", {"id": mid, "features": {"oracle_price": o}})
        for lq in step["liquidations"]:
            pid = lq["position"]
            emit(block, "liquidation", "lend", {
                "position": pid, "market": g.nodes[pid].static["market"],
                "collateral_asset": g.nodes[pid].static["lrt"],
                "seized": _money(lq["seized"]), "repaid_usd": float(lq["dd"]),
                "price_impact": float(step["lrt"][g.nodes[pid].static["lrt"]]["peg_dev"])})
        emit(block, "snapshot_marker", "synth",
             {"snapshot_id": block, "ts": TS0 + block * 12, "block": block, "cadence": "block"})

    return ev


def write_ndjson(events: list, path: str) -> None:
    with open(path, "w") as fh:
        for e in events:
            fh.write(json.dumps(e, separators=(",", ":")) + "\n")
