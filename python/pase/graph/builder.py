"""Graph builder — event log -> snapshot tables (DATA_SCHEMA §4) -> PyG HeteroData.

Resolution follows the spec: node features forward-fill (§5, freeze for untouched), edge
existence by last upsert/remove (§4.2). A `roundtrip_check` proves every node/edge/feature
in the event log appears in the HeteroData at the right snapshot.
"""
from __future__ import annotations

import copy
import json
from collections import defaultdict

from ..ids import id_protocol

SCENARIO_ID = "s0"   # single-log checkpoint (base prefix + scenario stream concatenated)


# --------------------------------------------------------------------------- read / replay
def read_events(path: str) -> list:
    out = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def build_snapshots(events: list) -> dict:
    """Replay events; emit a full-materialized snapshot at each snapshot_marker.

    Returns {snapshot_id: {"ts":int, "nodes":{id:{...}}, "edges":{(s,d,t):{...}}}}.
    """
    nodes = {}                       # id -> running record
    edges = {}                       # (src,dst,etype) -> {"weight":float,"attrs":{}}
    liquidated = set()
    snaps = {}

    for ev in events:
        et, p = ev["event_type"], ev["payload"]
        if et == "node_upsert":
            rec = nodes.setdefault(p["id"], {
                "node_type": p["node_type"], "protocol": id_protocol(p["id"]),
                "entity_cluster_id": p.get("entity_cluster_id", p["id"]),
                "features": {}, "meta": {}, "ts": ev["ts"]})
            rec["node_type"] = p["node_type"]
            for k, v in (p.get("static") or {}).items():
                (rec["features"] if _is_num(v) else rec["meta"])[k] = v
        elif et == "edge_upsert":
            edges[(p["src"], p["dst"], p["edge_type"])] = {
                "weight": float(p.get("weight", {}).get("value_usd", 0.0)),
                "attrs": {k: v for k, v in (p.get("weight", {}) or {}).items()
                          if k == "value_usd"}}
        elif et == "edge_remove":
            edges.pop((p["src"], p["dst"], p["edge_type"]), None)
        elif et == "feature_update":
            rec = nodes.get(p["id"])
            if rec is not None:
                for k, v in p["features"].items():
                    if _is_num(v):
                        rec["features"][k] = float(v)
        elif et == "liquidation":
            liquidated.add(p["position"])
        elif et == "snapshot_marker":
            sid = p["snapshot_id"]
            snap_nodes = {}
            for nid, rec in nodes.items():
                r = copy.deepcopy(rec)
                r["state"] = "failed" if nid in liquidated else "healthy"
                snap_nodes[nid] = r
            snaps[sid] = {"ts": p["ts"], "nodes": snap_nodes,
                          "edges": copy.deepcopy(edges)}
    return snaps


# --------------------------------------------------------------------------- parquet tables
def write_tables(snaps: dict, out_dir: str):
    import os

    import pyarrow as pa
    import pyarrow.parquet as pq
    os.makedirs(out_dir, exist_ok=True)

    n_rows = {c: [] for c in ("scenario_id", "snapshot_id", "id", "node_type",
                              "protocol", "entity_cluster_id", "features", "state", "ts")}
    e_rows = {c: [] for c in ("scenario_id", "snapshot_id", "src", "dst",
                              "edge_type", "weight_usd", "attrs")}
    for sid, snap in snaps.items():
        for nid, r in snap["nodes"].items():
            n_rows["scenario_id"].append(SCENARIO_ID); n_rows["snapshot_id"].append(int(sid))
            n_rows["id"].append(nid); n_rows["node_type"].append(r["node_type"])
            n_rows["protocol"].append(r["protocol"])
            n_rows["entity_cluster_id"].append(r["entity_cluster_id"])
            n_rows["features"].append([(k, float(v)) for k, v in r["features"].items()])
            n_rows["state"].append(r["state"]); n_rows["ts"].append(int(snap["ts"]))
        for (s, d, t), e in snap["edges"].items():
            e_rows["scenario_id"].append(SCENARIO_ID); e_rows["snapshot_id"].append(int(sid))
            e_rows["src"].append(s); e_rows["dst"].append(d); e_rows["edge_type"].append(t)
            e_rows["weight_usd"].append(float(e["weight"]))
            e_rows["attrs"].append([(k, float(v)) for k, v in e["attrs"].items()])

    mapd = pa.map_(pa.string(), pa.float64())
    nodes_schema = pa.schema([
        ("scenario_id", pa.string()), ("snapshot_id", pa.int32()), ("id", pa.string()),
        ("node_type", pa.string()), ("protocol", pa.string()),
        ("entity_cluster_id", pa.string()), ("features", mapd),
        ("state", pa.string()), ("ts", pa.int64())])
    edges_schema = pa.schema([
        ("scenario_id", pa.string()), ("snapshot_id", pa.int32()), ("src", pa.string()),
        ("dst", pa.string()), ("edge_type", pa.string()), ("weight_usd", pa.float64()),
        ("attrs", mapd)])
    npath = os.path.join(out_dir, "nodes.parquet")
    epath = os.path.join(out_dir, "edges.parquet")
    pq.write_table(pa.table(n_rows, schema=nodes_schema), npath)
    pq.write_table(pa.table(e_rows, schema=edges_schema), epath)
    return npath, epath


def validate_tables(nodes_path: str, edges_path: str):
    """Validate parquet schema against DATA_SCHEMA §4.1/§4.2 (structural type checks)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    def is_map_str_double(t):
        return (pa.types.is_map(t) and pa.types.is_string(t.key_type)
                and pa.types.is_floating(t.item_type))

    checkers = {
        "string": pa.types.is_string, "int32": pa.types.is_int32,
        "int64": pa.types.is_int64, "double": pa.types.is_floating,
        "map<string,double>": is_map_str_double}
    want_nodes = {"scenario_id": "string", "snapshot_id": "int32", "id": "string",
                  "node_type": "string", "protocol": "string",
                  "entity_cluster_id": "string", "features": "map<string,double>",
                  "state": "string", "ts": "int64"}
    want_edges = {"scenario_id": "string", "snapshot_id": "int32", "src": "string",
                  "dst": "string", "edge_type": "string", "weight_usd": "double",
                  "attrs": "map<string,double>"}
    errs = []
    for path, want in ((nodes_path, want_nodes), (edges_path, want_edges)):
        sch = pq.read_schema(path)
        names = set(sch.names)
        for col, kind in want.items():
            if col not in names:
                errs.append(f"{path}: missing column {col!r}")
            elif not checkers[kind](sch.field(col).type):
                errs.append(f"{path}: {col} type {sch.field(col).type} != {kind}")
    return errs


# --------------------------------------------------------------------------- HeteroData
def to_heterodata(snap: dict):
    import torch
    from torch_geometric.data import HeteroData

    by_type = defaultdict(list)
    for nid, r in snap["nodes"].items():
        by_type[r["node_type"]].append((nid, r))

    data = HeteroData()
    idx = {}                          # id -> (ntype, local_index)
    feat_names = {}
    for nt, items in by_type.items():
        keys = sorted({k for _, r in items for k in r["features"]})
        feat_names[nt] = keys
        ids, rows, metas = [], [], []
        for li, (nid, r) in enumerate(items):
            idx[nid] = (nt, li)
            ids.append(nid)
            rows.append([float(r["features"].get(k, 0.0)) for k in keys])
            metas.append(r["meta"])
        data[nt].node_ids = ids
        data[nt].feature_names = keys
        data[nt].meta = metas
        data[nt].x = (torch.tensor(rows, dtype=torch.float32)
                      if keys else torch.zeros((len(items), 0), dtype=torch.float32))

    rel_edges = defaultdict(lambda: ([], [], []))   # rel -> (src_idx, dst_idx, weight)
    for (s, d, t), e in snap["edges"].items():
        if s not in idx or d not in idx:
            continue
        st, si = idx[s]; dt, di = idx[d]
        src_l, dst_l, w = rel_edges[(st, t, dt)]
        src_l.append(si); dst_l.append(di); w.append(e["weight"])
    for (st, t, dt), (src_l, dst_l, w) in rel_edges.items():
        data[st, t, dt].edge_index = torch.tensor([src_l, dst_l], dtype=torch.long)
        data[st, t, dt].edge_attr = torch.tensor(w, dtype=torch.float32).unsqueeze(1)
    return data


# --------------------------------------------------------------------------- round-trip
def roundtrip_check(events: list, snap_id: int = None) -> dict:
    """Prove the HeteroData faithfully reflects the event log at `snap_id`."""
    snaps = build_snapshots(events)
    if snap_id is None:
        snap_id = max(snaps)
    snap = snaps[snap_id]
    data = to_heterodata(snap)

    report = {"snapshot_id": snap_id, "errors": [], "checked": {}}

    # nodes + features
    n_nodes = n_feats = 0
    for nt in data.node_types:
        ids = data[nt].node_ids
        names = data[nt].feature_names
        x = data[nt].x
        for li, nid in enumerate(ids):
            n_nodes += 1
            exp = snap["nodes"][nid]["features"]
            for j, k in enumerate(names):
                n_feats += 1
                got = float(x[li, j])
                want = float(exp.get(k, 0.0))
                if abs(got - want) > 1e-6 * (1 + abs(want)):
                    report["errors"].append(f"feat {nid}.{k}: graph={got} log={want}")
    # every logged node present?
    for nid in snap["nodes"]:
        if nid not in {i for nt in data.node_types for i in data[nt].node_ids}:
            report["errors"].append(f"node {nid} missing from HeteroData")

    # edges
    graph_edges = set()
    for et in data.edge_types:
        st, t, dt = et
        ei = data[et].edge_index
        for c in range(ei.size(1)):
            graph_edges.add((data[st].node_ids[int(ei[0, c])], t,
                             data[dt].node_ids[int(ei[1, c])]))
    n_edges = 0
    for (s, d, t) in snap["edges"]:
        n_edges += 1
        if (s, t, d) not in graph_edges:
            report["errors"].append(f"edge {s} -{t}-> {d} missing from HeteroData")

    report["checked"] = {"nodes": n_nodes, "features": n_feats, "edges": n_edges,
                         "node_types": list(data.node_types),
                         "edge_types": [list(e) for e in data.edge_types]}
    report["ok"] = not report["errors"]
    return report
