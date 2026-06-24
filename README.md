# PASE — a mechanistic cross-protocol restaking cascade stress-tester

PASE is a **deterministic simulator** of how a shock to a restaking position propagates into
**lending-market liquidations**, across the EigenLayer / Symbiotic / Karak ecosystems and the
liquid restaking tokens (LRTs) they issue:

```
slash or depeg  →  LRT NAV / price move  →  lending-market oracle  →  liquidations
                →  collateral fire-sale  →  reflexive further liquidations
```

Given a configuration (operators, LRTs, lending markets, leverage, oracle behaviour) and a
shock, it computes **who gets liquidated, whether the cascade is bounded or total, and how
large**. It is mechanics, not a black box — every step is an explicit equation
([`docs/DESIGN.md` §7](docs/DESIGN.md)).

## Validated against the real ezETH incident

The engine's **price arm reproduces the real ezETH / Gearbox liquidation cascade
(2024-04-24)** — with **nothing tuned to the answer**. The test uses three numbers measured
**independently** from public post-mortems:

| input (public) | value |
|---|---|
| Redstone oracle low (ezETH/ETH) | **~0.93** |
| Gearbox ezETH liquidation threshold (LT) | **~0.88–0.92** (implied by GIP-143's 10× cap) |
| observed liquidation cutoff | **~5–6× leverage** |

The engine's liquidation condition `HF = r·LT/b < 1` predicts a cutoff of **5.5–6.9×** from
the oracle low + LT alone — matching the **independently observed ~5–6×**. The same mechanism
explains why it was **bounded, not total**: the lending oracle bottomed at ~0.93 while DEX
spot hit ~0.27, so only the high-leverage tail crossed liquidation. Had the oracle tracked
spot, ~every leveraged position would have been liquidated.

**Reproduce it:**

```bash
cd python
uv run python -m pase.m4a      # prints the cutoff-consistency test
```

Every input is labelled **PUBLIC vs CHOSEN** at the top of [`pase/m4a.py`](python/pase/m4a.py);
the position distribution is **never** tuned to reproduce the dollar amount (that would be
fitting the answer). Details + sources: [`docs/M4_INGESTION.md`](docs/M4_INGESTION.md).

## What is and isn't validated (scope, stated plainly)

| arm | status |
|---|---|
| **Price arm** — depeg → oracle → liquidation | ✅ **validated** vs ezETH (above) |
| **Slash → NAV security arm** — slash → LRT NAV drop → depeg | ❌ **not validated** — no real slash-driven liquidation incident exists yet |
| **Cross-protocol contagion** | modelled **parametrically, not structurally** (deferred to v2) |
| **Withdrawal-run arm** — panic redemptions → forced unwind | ❌ **deferred to v2** — not modelled |

The **April 2026 Kelp DAO rsETH incident** — a bridge exploit that minted ~$292M of unbacked
rsETH, borrowed ~$236M against it on Aave, and cascaded across ~9 protocols into a large
withdrawal wave — is exactly the **cross-protocol contagion + withdrawal-run** dynamics that
PASE's v2 arms target. **v1 does not model it.** It is flagged here as a motivating future
case, **not** a validated capability (its trigger was an exploit, not a slash).

## The ML layer is DEFERRED — and is NOT a result

PASE contains a GNN-parameterized layer ([`pase/gnn.py`](python/pase/gnn.py)) and an
injected-law module ([`pase/effective.py`](python/pase/effective.py)). **Read this before
drawing any conclusion from them:**

- **The GNN is data-starved and deferred.** On the price-arm incidents we can check, the
  outcome is **fully explained by nominal mechanics** (real spot + real oracle + leverage) —
  there is **no residual for ML to learn**. The arm where ML *would* add value (slash →
  contagion) has **essentially no real incidents yet**.
- **`effective.py` is a planted-signal machinery test, not evidence.** It **injects a known
  synthetic law** into the generator and checks the apparatus can recover it. **Any "GNN beats
  baseline" number is the GNN recovering a signal we injected — it is NOT evidence the GNN
  learns real contagion, and it is not a result.**
- The apparatus is kept as **ready-to-use scaffolding** for when real data supports learning
  (more incidents, or a physics-underdetermined target such as slash probability or
  withdrawal dynamics). See [`docs/STRATEGIC_FINDING.md`](docs/STRATEGIC_FINDING.md).

## Repository

| path | what it is |
|---|---|
| [`python/pase/simulator/`](python/pase/simulator) | the §6 generator + §7 cascade engine (deterministic) |
| [`python/pase/graph/`](python/pase/graph) | event log → snapshot tables (Parquet) → PyG `HeteroData` |
| [`python/pase/m4a.py`](python/pase/m4a.py) | the ezETH validation above |
| [`python/pase/gnn.py`](python/pase/gnn.py), [`effective.py`](python/pase/effective.py) | **deferred ML scaffolding — see above** |
| [`docs/`](docs) | DESIGN (equations), DATA_SCHEMA (the contract), M4_INGESTION (ezETH test + real-data plan), STRATEGIC_FINDING (what's real vs deferred) |

## Running it

Requires **Python 3.11+** and [uv](https://github.com/astral-sh/uv). The simulator core is
**stdlib-only**; the graph builder and ML scaffolding need the optional `graph` extra
(torch / torch-geometric / pyarrow).

```bash
cd python
uv run python -m pase.m4a                                  # ezETH validation
uv run python -m pase.run simulate --preset crisis         # synthetic cascade + schema-valid event log
uv run python -m pase.run demo                             # hand-traceable cascade trace
uv run --extra graph python -m pase.run build data/sim_crisis_42/events.ndjson   # -> snapshot tables + HeteroData
uv run --extra graph --with pytest pytest tests/           # tests
```

## Status & honesty

This is **research code** with **one real-data-validated result (the price arm)** and a
clearly **deferred ML layer**. It is **not audited, not a product**, and makes **no** claim to
predict or prevent live slashing. The name "PASE / Predictive Anti-Slashing Engine" is
aspirational; the validated artifact today is the mechanistic stress-tester described above.

## License

[MIT](LICENSE).
