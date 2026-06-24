# PASE — Strategic finding (after M0–M4a)

**Status: decision record.** What PASE actually is today, what's validated, and why the GNN
is deferred. See [`DESIGN.md`](./DESIGN.md), [`M4_INGESTION.md`](./M4_INGESTION.md).

---

## The arc, honestly

- **M0–M1** built a fully-specified synthetic **mechanistic cascade engine** (§7 two-price
  model) + **generator** (§6), then a **graph builder** and a **GNN-parameterized** layer.
- The GNN "beat the baseline" result was **circular**: in v1 the mechanistic baseline *is* the
  generator, so there was no honest learnable residual — the only way to make the GNN "win"
  was to **inject a law** (`pase/effective.py`) and have the GNN recover it. That is the
  synthetic-overfitting trap we named as the project's central risk in M0. **It is not a
  result.** `effective.py` is a **machinery-test scaffold (planted signal)**, nothing more.
- **M4a** tested the *mechanistic engine* against the **real ezETH/Gearbox incident
  (2024-04-24)** using only public post-mortem numbers — the first non-circular evidence.

## What is validated (M4a)

Given **public** inputs only — Redstone oracle low **0.93**, DEX spot low **0.27**, Gearbox
ezETH **LT ≈ 0.88–0.92** (implied by GIP-143's 10× cap), observed cutoff **~5–6×** — the §7
two-price **liquidation mechanism independently reproduces the real bounded cascade**, with
no tuning:

- **Cutoff consistency:** `HF = r·LT/b < 1` predicts a liquidation cutoff of **5.5–6.9×** for
  LT ∈ [0.88, 0.92] at oracle = 0.93 → matches the **independently observed ~5–6×**. Three
  separately-measured public numbers (oracle low, LT, cutoff) are mutually consistent under
  the model.
- **Bounding mechanism:** real oracle (0.93) → cutoff ~6× (only the high-leverage tail);
  spot-as-oracle (0.27) → cutoff ~1.3× (essentially everyone). **The spot↔oracle gap is the
  real bounding mechanism**, exactly as the engine claims.

**Refinement (a real finding — now folded):** the gap's *source* was oracle **decoupling**,
not lag — the Redstone feed is a fundamental/multi-source price largely decoupled from the
crashing DEX pool, not a time-smoothed spot. The engine and the whole design have been
reconciled to a **`nav_dev`** oracle: a fundamental/NAV feed that tracks spot only down to a
**bounded deviation floor** `ν − δ_max`, then decouples (DESIGN §7.6b/§7.9/§7.10, DATA_SCHEMA
§3.2; `ema`/`twap`-of-spot retained as counterfactuals). The boundedness demo and the M4a
cutoff-consistency result were unchanged by the re-model. The *core thesis is intact*.

## The defensible artifact today

**A mechanistic cross-protocol cascade stress-tester** (the §7 engine + §6 generator), now
**validated against a real incident** in its price-arm. It answers, for any restaking/LRT +
lending configuration: *given a shock and the real oracle behaviour, who liquidates, is it
bounded, how large?* That is a real, shippable risk tool — and M4a shows its predictions
match reality where we can check them.

## Why the GNN is deferred (data-starved, not wrong)

The GNN adds value only where **real effective behaviour departs from nominal mechanics in
learnable, transferable ways**. With available data it **cannot be validated**:

1. The real **price-arm** incidents we have (ezETH, similar LRT depegs) are **explained by
   nominal mechanics** (real spot + real oracle + leverage) → **no residual to learn**. M4a
   is a win for the *deterministic engine*, not the ML.
2. The **slash → contagion** arm, where the GNN *would* add value, has **essentially no real
   incidents yet** (slashing is barely live).
3. Validating a *transferable* effective-behaviour law needs **multiple** incidents where
   nominal mechanics systematically miss a feature-predictable residual (train on some, test
   on a held-out one). That dataset does not exist today.

**Conclusion:** the GNN is **premature**. The `pase/gnn.py` apparatus (GraphSAGE encoder →
multiplier heads → differentiable soft cascade → regime split → leakage-safe eval) is built
and works end-to-end — keep it as **ready-to-use scaffolding**, not a result.

## When the GNN becomes justifiable

- **v2 — incident accumulation:** once enough real depeg/liquidation incidents exist to train
  on some and test transfer on a held-out one, *and* a residual over the mechanistic engine is
  demonstrable.
- **Repoint at a physics-underdetermined target:** where mechanics *don't* pin the outcome —
  **operator-slash probability**, **behavioural withdrawal/run dynamics**, **contagion
  timing/sequencing** — learning can add value the deterministic engine can't. The apparatus
  transfers directly to these.

## Bottom line

PASE v1 = a **validated mechanistic cross-protocol cascade stress-tester**. The GNN is sound
plumbing held in reserve for when there's an honest signal to learn. We did **not** ship a
GNN result, and we will not until real data supports one.
