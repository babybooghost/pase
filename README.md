# PASE — Predictive Anti-Slashing Engine

Predicts and helps prevent **cascading liquidations** triggered by slashing events across
the **EigenLayer**, **Symbiotic**, and **Karak** restaking ecosystems, by modelling the
shared-security graph as a **dynamic graph** and learning the contagion dynamics with
**temporal graph ML**.

> **Status: M0 — design.** This repo currently contains the design specification only.
> No implementation yet. v1 will run on a synthetic data simulator (no on-chain
> dependencies); real ingestion is added later against the same data contract.

## The idea in one paragraph

Restaking re-hypothecates security: the same capital backs many services across the three
ecosystems, and the resulting liquid restaking tokens (LRTs) are posted as collateral in
lending markets. A single slashing event can therefore reflexively cascade —
depeg → liquidation → fire-sale → more liquidations, while shared operators/collateral
spread stress to seemingly-unrelated services. PASE models this as a propagation process
on a time-evolving graph, learns the per-edge transmission probabilities with a temporal
GNN, and surfaces preemptive risk scores plus counterfactually-validated de-risking actions
with lead time to act.

## Documents

- [`docs/DESIGN.md`](docs/DESIGN.md) — architecture, cascade model, ML model choice, roadmap.
- [`docs/DATA_SCHEMA.md`](docs/DATA_SCHEMA.md) — the canonical graph schema; the contract
  between the TypeScript chain layer and the Python ML core.

## Stack (planned)

- **Python ML core** — PyTorch Geometric, NetworkX, Polars, FastAPI (simulator, graph
  builder, temporal GNN, cascade engine, risk/serving).
- **TypeScript chain layer** — ethers/viem + The Graph subgraphs (real-data ingestion,
  later milestone) emitting the canonical event log.

## Roadmap

| Milestone | Content |
|---|---|
| **M0** | Design docs (this) |
| **M1** | Synthetic simulator + cascade engine + graph builder + baseline temporal GNN |
| **M2** | Upgraded encoder, eval harness, what-if + recommendations |
| **M3** | Continuous-time (TGN) encoder + FastAPI serving |
| **M4** | TS chain layer → real data; backtest on historical incidents |
| **M5** | Dashboard + operator-facing advisory |

See [`docs/DESIGN.md` §12](docs/DESIGN.md#12-roadmap--milestones) for exit criteria.
