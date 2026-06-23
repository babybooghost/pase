"""Canonical ID grammar (DATA_SCHEMA.md §1).

  <protocol>:<type>:<local_id>   — split on the FIRST TWO colons only.
"""
from __future__ import annotations

NODE_TYPES = {"staker", "vault", "strategy", "operator", "service", "lrt", "market", "position"}
ID_PROTOCOLS = {"eigen", "symb", "karak", "lend", "dex", "synth"}


def make_id(protocol: str, type_: str, local: str) -> str:
    return f"{protocol}:{type_}:{local}"


def parse_id(s: str):
    parts = s.split(":", 2)
    if len(parts) != 3:
        raise ValueError(f"bad id {s!r}")
    return parts[0], parts[1], parts[2]


def id_protocol(s: str) -> str:
    return s.split(":", 2)[0]
