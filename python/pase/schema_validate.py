"""Pure-Python validator for the pase.schema/0.6 event log (DATA_SCHEMA.md).

Checks envelope, per-event requiredness, enums, ID grammar, and money objects.
Returns (n_ok, errors). Used by acceptance condition (3).
"""
from __future__ import annotations

import json

from . import SCHEMA_VERSION
from .ids import ID_PROTOCOLS, NODE_TYPES

EVENT_TYPES = {"node_upsert", "edge_upsert", "edge_remove", "feature_update",
               "slash", "liquidation", "withdrawal_request", "snapshot_marker"}
EDGE_TYPES = {"delegate", "allocate", "secure", "compose", "collateralize",
              "borrow", "overlap"}
CADENCES = {"block", "step", "epoch", "day"}
MARKET_STATIC_REQ = ("liquidation_threshold", "liquidation_bonus", "close_factor", "oracle")


def _err(errs, line_no, msg):
    errs.append(f"L{line_no}: {msg}")


def _check_id(errs, line_no, s, where):
    if not isinstance(s, str):
        _err(errs, line_no, f"{where}: id not a string: {s!r}"); return
    parts = s.split(":", 2)
    if len(parts) != 3:
        _err(errs, line_no, f"{where}: id {s!r} not <protocol>:<type>:<local>"); return
    proto, typ, _ = parts
    if proto not in ID_PROTOCOLS:
        _err(errs, line_no, f"{where}: bad id protocol {proto!r} in {s!r}")
    if typ not in NODE_TYPES:
        _err(errs, line_no, f"{where}: bad id type {typ!r} in {s!r}")


def _check_money(errs, line_no, m, where):
    if not isinstance(m, dict):
        _err(errs, line_no, f"{where}: money not an object"); return
    if "value_usd" not in m or not isinstance(m["value_usd"], (int, float)):
        _err(errs, line_no, f"{where}: money missing required float value_usd")
    if "amount" in m and not isinstance(m["amount"], str):
        _err(errs, line_no, f"{where}: money.amount must be a decimal string")


def _require(errs, line_no, payload, keys, where):
    for k in keys:
        if k not in payload:
            _err(errs, line_no, f"{where}: missing required field {k!r}")


def validate_line(errs, line_no, obj):
    if not isinstance(obj, dict):
        _err(errs, line_no, "line is not a JSON object"); return
    if obj.get("schema") != SCHEMA_VERSION:
        _err(errs, line_no, f"schema != {SCHEMA_VERSION}: {obj.get('schema')!r}")
    et = obj.get("event_type")
    if et not in EVENT_TYPES:
        _err(errs, line_no, f"bad event_type {et!r}"); return
    for k in ("ts", "block"):
        if not isinstance(obj.get(k), int):
            _err(errs, line_no, f"envelope {k} must be int")
    if "log_index" in obj and not isinstance(obj["log_index"], int):
        _err(errs, line_no, "log_index must be int")
    if obj.get("protocol") not in ID_PROTOCOLS:
        _err(errs, line_no, f"bad envelope protocol {obj.get('protocol')!r}")
    p = obj.get("payload")
    if not isinstance(p, dict):
        _err(errs, line_no, "payload must be an object"); return

    if et == "node_upsert":
        _require(errs, line_no, p, ("id", "node_type"), "node_upsert")
        _check_id(errs, line_no, p.get("id"), "node_upsert")
        if p.get("node_type") not in NODE_TYPES:
            _err(errs, line_no, f"bad node_type {p.get('node_type')!r}")
        static = p.get("static", {})
        nt = p.get("node_type")
        if nt == "market":
            _require(errs, line_no, static, MARKET_STATIC_REQ, "market.static")
            orc = static.get("oracle", {})
            if isinstance(orc, dict) and orc.get("kind") not in {"nav_dev", "nav", "spot", "ema", "twap"}:
                _err(errs, line_no, f"bad market.oracle.kind {orc.get('kind')!r}")
        if nt in ("vault", "strategy", "lrt") and "collateral_asset" not in static:
            _err(errs, line_no, f"{nt}.static missing collateral_asset")
    elif et in ("edge_upsert", "edge_remove"):
        _require(errs, line_no, p, ("src", "dst", "edge_type"), et)
        _check_id(errs, line_no, p.get("src"), f"{et}.src")
        _check_id(errs, line_no, p.get("dst"), f"{et}.dst")
        if p.get("edge_type") not in EDGE_TYPES:
            _err(errs, line_no, f"bad edge_type {p.get('edge_type')!r}")
        if et == "edge_upsert" and "weight" in p:
            _check_money(errs, line_no, p["weight"], "edge.weight")
    elif et == "feature_update":
        _require(errs, line_no, p, ("id", "features"), "feature_update")
        _check_id(errs, line_no, p.get("id"), "feature_update")
        f = p.get("features")
        if not isinstance(f, dict) or not f:
            _err(errs, line_no, "feature_update.features must be a non-empty object")
        elif not all(isinstance(v, (int, float)) for v in f.values()):
            _err(errs, line_no, "feature_update.features values must be floats")
    elif et == "slash":
        _require(errs, line_no, p, ("operator", "service", "slashed", "fraction"), "slash")
        _check_id(errs, line_no, p.get("operator"), "slash.operator")
        if p.get("service") is not None:
            _check_id(errs, line_no, p.get("service"), "slash.service")
        _check_money(errs, line_no, p.get("slashed", {}), "slash.slashed")
        if not isinstance(p.get("fraction"), (int, float)):
            _err(errs, line_no, "slash.fraction must be a number")
    elif et == "liquidation":
        _require(errs, line_no, p, ("position", "market", "collateral_asset",
                                    "seized", "repaid_usd"), "liquidation")
        _check_id(errs, line_no, p.get("position"), "liquidation.position")
        _check_id(errs, line_no, p.get("market"), "liquidation.market")
        _check_money(errs, line_no, p.get("seized", {}), "liquidation.seized")
        if not isinstance(p.get("repaid_usd"), (int, float)):
            _err(errs, line_no, "liquidation.repaid_usd must be a number")
    elif et == "withdrawal_request":
        _require(errs, line_no, p, ("src", "vault", "amount"), "withdrawal_request")
    elif et == "snapshot_marker":
        _require(errs, line_no, p, ("snapshot_id", "ts", "block", "cadence"), "snapshot_marker")
        if p.get("cadence") not in CADENCES:
            _err(errs, line_no, f"bad cadence {p.get('cadence')!r}")


def validate_file(path: str):
    errs = []
    n = 0
    with open(path) as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                _err(errs, i, f"invalid JSON: {exc}"); continue
            validate_line(errs, i, obj)
    return n, errs
