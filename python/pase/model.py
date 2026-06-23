"""In-memory graph data structures."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Node:
    id: str
    node_type: str
    protocol: str                      # ID-prefix protocol (eigen/symb/karak/dex/lend) — authoritative
    flavor: str = ""                   # restaking flavor for overlays (eigen/symb/karak)
    static: dict = field(default_factory=dict)
    features: dict = field(default_factory=dict)
    size: float = 1.0
    # cascade scratch (reset per scenario):
    state: str = "healthy"             # healthy | stressed | failed
    s_v: float = 0.0


@dataclass
class Edge:
    src: str
    dst: str
    edge_type: str                     # delegate | allocate | secure | compose | collateralize | borrow
    weight_usd: float = 0.0
    attrs: dict = field(default_factory=dict)


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)     # id -> Node
    edges: list = field(default_factory=list)     # list[Edge]

    def add(self, node: Node) -> Node:
        self.nodes[node.id] = node
        return node

    def add_edge(self, e: Edge) -> Edge:
        self.edges.append(e)
        return e

    def by_type(self, t: str):
        return [n for n in self.nodes.values() if n.node_type == t]
