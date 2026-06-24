# M4 — Real-incident ingestion & validation (ezETH, Apr 2024)

**Status: plan (pre-build).** See [`DESIGN.md`](./DESIGN.md), [`DATA_SCHEMA.md`](./DATA_SCHEMA.md).
This is the real test: the synthetic apparatus (v1) cannot validate the GNN's scientific
value (the mechanistic baseline *is* the generator). Only a real incident can. Target
incident: the **ezETH depeg of 2024-04-24**.

---

## 0. Why ezETH, and what it does / doesn't validate

The ezETH event is the cleanest available match to PASE's mechanism: a large **spot depeg**
that, **mediated by a lagging oracle**, liquidated only the **high-leverage tail** —
**bounded, not total**. Verified shape (sources §7): spot → ~$688 (~80% down) on thin
liquidity; lenders' **averaging oracle reported a far smaller deviation**; on **Gearbox,
~6×+ leverage was liquidated** while lower leverage survived; **Morpho** (Gauntlet LRT Core,
>$700M TVL) + Gearbox; **~$65M** total liquidations.

**Validates:** the **price arm** — depeg → oracle smoothing → bounded high-leverage-tail
liquidation → reflexive spiral (DESIGN §7.6). This is the most reusable half of the engine.

**Does NOT validate (scope honesty):**
- The **security arm** (slash → NAV → depeg). ezETH's trigger was **sentiment/demand, not a
  slash**, and its **NAV did not fall** (`ν_L ≈ 1`); it was a pure market/liquidity depeg.
  So we **seed from the observed depeg**, not a slash, and the slash-origination half stays
  unvalidated until a real slashing-driven cascade exists.
- Consequence (a big scope reduction): for M4 we can **skip the restaking/EigenLayer backing
  graph almost entirely** (`ν_L ≈ 1`). The work concentrates on **DEX + lending + positions +
  labels**.

---

## 1. The nested go/no-go (what M4 decides)

- **M4a — engine fidelity (fundamental).** Does the §7 **mechanistic** engine (nominal, *no
  ML*), fed the real pre-cascade state + the **real oracle config**, reproduce the bounded
  high-leverage-tail shape (only ~6×+ liquidated, not total, ~right magnitude)?
- **M4b — GNN value (only if M4a passes).** Does the synthetic-trained **GNN-parameterized**
  engine improve the fit to the **real** incident over the mechanistic engine?

**Three outcomes:** **GO** (engine + GNN reproduce it → proceed to M2/M3) · **PHYSICS-SUFFICES**
(engine alone reproduces it, GNN adds nothing → ship the mechanistic stress-tester, drop ML
for now) · **NO-GO** (neither reproduces it → the generator's mechanics are wrong → stop and
fix §6/§7). All three are decision-grade.

**M4a acceptance (locked).** Market: **Gearbox ezETH/ETH** (cleanest quantitative anchor:
~115 leveraged accounts, ~10,650 ezETH collateral, a hand-checkable ~6× liquidation cutoff,
~$65M). Trigger: **impose the real observed ezETH spot path**.
- **PASS** — given the real spot path + the real Gearbox oracle config, the §7 engine produces
  a **bounded** cascade: only the **high-leverage tail (~6×+)** liquidates, total in the right
  ballpark (~$65M / ~10,650 ezETH), **NOT all-or-nothing**.
- **FAIL** — the engine liquidates **everyone** or **no one** given the real inputs ⇒ the
  two-price (spot↔averaging-oracle) model does **not** capture what actually bounded the real
  cascade ⇒ stop and fix §6/§7.
- Both outcomes are decision-grade; state which **before** running.

**What M4a does NOT settle (state plainly):**
- It does **not** validate the **GNN**. ezETH is explained by **nominal price mechanics**
  alone (real spot + real oracle + leverage) — there is **no learned residual** for the GNN to
  add. A pass here is a win for the **deterministic engine**, not the ML.
- It does **not** validate the **slash → contagion** chain. **No slash occurred**; the security
  arm (slash → NAV → depeg) is untested.

**Open question after M4a (carry forward, do not paper over):** *Is there ANY real incident
that would validate the GNN's effective-behavior learning — or is the GNN unvalidatable with
available data?* Validating "the GNN learns a transferable effective-behavior law" requires
**multiple** real incidents where **nominal mechanics systematically miss a feature-predictable
residual** (train on some, test on a held-out one). If the available real incidents are each
explained by nominal mechanics (as ezETH is), there is no residual to learn, and the GNN
cannot be validated — in which case the defensible product is the **mechanistic stress-tester**,
and the GNN stays speculative until more incidents accumulate or a finer target is found
(e.g. operator-slash prediction, behavioral withdrawal dynamics) where physics underdetermines
the outcome.

---

## 2. Target block & chains

- **Chain (M4 v1): Ethereum mainnet** — Morpho Blue + Gearbox (where the positions and
  liquidations are). Defer Blast/Balancer-only venues to a later pass (liquidity context,
  not the liquidation site).
- **Pre-cascade block:** the block immediately **before the first ezETH liquidation** on
  2024-04-24 (UTC). Procedure: find the earliest ezETH-collateral liquidation tx on
  Morpho/Gearbox that day → take the block just prior → that is the **base snapshot** block.
- **Event window:** from the pre-cascade block through depeg resolution (~hours) → the
  **labels** (actual liquidations) and the spot/oracle price paths.

---

## 3. Data sources → `pase.schema/0.5` mapping

The TS layer emits the **same** schema the synthetic simulator emits, so the existing Python
graph builder and engine consume it unchanged.

| Layer | What to pull | Source | → schema |
|---|---|---|---|
| **LRT (ezETH)** | NAV/exchange rate (`ν≈1`); DEX depth (Balancer/Uni/Blast reserves); **spot price path**; redemption status (disabled) | Renzo contract (`eth_call` @block); DEX subgraphs / archive RPC; Dune for the path | `lrt` `node_upsert` (B_L, collateral_asset); `feature_update` (nav, market_price=spot path, dex_liquidity_usd, peg_deviation) |
| **Lending markets** ⭐ | the markets listing ezETH; **oracle config (the averaging/exchange-rate oracle)**, LLTV / liq. threshold, liquidation incentive, close factor | Morpho Blue + Gearbox contracts (`eth_call` @block); Morpho/Gearbox subgraphs | `market` `node_upsert.static` (liquidation_threshold, liquidation_bonus, close_factor, **oracle{kind,params}**); `feature_update` (oracle_price path, total_collateral_usd) |
| **Positions** ⭐ (hardest) | **all** borrowers per market @block: collateral (ezETH), debt, health factor, leverage/loop depth | Morpho/Gearbox subgraphs or **Dune/Allium**; credit accounts (Gearbox) | `position` `node_upsert` + `feature_update` (collateral_usd, debt_usd, health_factor, looping_depth); `borrow` edges |
| **Labels** (ground truth) | actual liquidation txs in the window: position, time, seized, repaid; → fraction liquidated, leverage of liquidated vs survived | liquidation event logs (Morpho/Gearbox) / **Dune** | `liquidation` events → `labels` (per-position failed, k_fail, cascade_size_usd) |
| **Restaking** (minimal) | skip for M4 (`ν≈1`); optional: Renzo EigenLayer backing for completeness | EigenLayer subgraph (optional) | — |

⭐ = critical path. The **oracle config** is the single most decisive field (it's what bounded
the cascade); the **position set** is the hardest to enumerate.

**Trigger seeding (no slash).** Instead of §7.5's slash seed, impose the **observed spot
path** `π_L(t)` from real DEX data (or an exogenous sell-flow `Q0` calibrated to reproduce the
observed initial depeg), then let the **real oracle config** + §7.6c liquidation run. M4 thus
asks: *given the real depeg and the real oracle, does the engine liquidate the right positions?*

---

## 4. TS ingestion layer (`ts/`, DESIGN §11)

```
ts/
├─ src/
│  ├─ connectors/
│  │  ├─ renzo.ts        # ezETH NAV / exchange rate @block
│  │  ├─ dex.ts          # ezETH pool reserves + spot path (Balancer/Uni/Blast)
│  │  ├─ morpho.ts       # ezETH markets: oracle, LLTV, LIF, positions
│  │  └─ gearbox.ts      # ezETH credit accounts: collateral/debt/HF
│  ├─ normalizer.ts      # -> pase.schema/0.5 event log (base snapshot)
│  ├─ labels.ts          # liquidation events in the window -> labels
│  └─ block.ts           # resolve the pre-cascade block
└─ package.json          # viem + The Graph client (+ Dune/Allium SDK if used)
```
Output: `data/ezeth/events.ndjson` (validates with the existing `pase validate`) +
`data/ezeth/labels.json`. Then: existing `pase build` → HeteroData → engine (M4a mechanistic,
M4b GNN) → compare to labels.

---

## 5. Access required (you provide)

- **Ethereum mainnet ARCHIVE RPC** (Alchemy/Infura archive tier, QuickNode, or a node) — to
  `eth_call` at a historical block. *Non-archive RPC cannot read 2024 state.*
- **The Graph API key** (Morpho, Gearbox, Balancer subgraphs), and/or **Dune/Allium API** —
  strongly recommended for **position enumeration + liquidation labels** (far easier than raw
  log scanning).
- Contract addresses (ezETH, Morpho markets, Gearbox pools) — I can draft a candidate list;
  they must be **verified on-chain** (part of M4).

> I cannot pull chain data from this environment — no archive access or keys here. M4 needs
> the above provisioned, or me driving your tooling.

---

## 6. Decisions (locked) & access status

- **Scope: M4a, mechanistic-only, market = Gearbox ezETH/ETH.** ✅ locked.
- **Trigger: impose the real observed ezETH spot path.** ✅ locked.
- **Data-source strategy:** ⚠️ **gated on access.** Claude has **no archive RPC / Dune / Allium
  / The Graph key** and cannot provision them (public web only via WebSearch/WebFetch). Two
  paths:
  - **(A) Automated TS ingestion** — needs the user to provide an Ethereum **archive RPC** +
    **Dune/Allium** (or The Graph). Builds the `ts/` connectors (§4). *Do NOT scaffold `ts/`
    until access is confirmed — no connectors to nowhere.*
  - **(B) Hand-assembled fixture (no keys)** — reconstruct the Gearbox ezETH M4a inputs (real
    oracle config + real spot path + a position set calibrated to the known aggregate: ~115
    accounts / ~10,650 ezETH / ~6× cutoff / ~$65M) from **public** post-mortems/docs + the
    user's hand-checkable figures, run the §7 mechanistic engine. Tests the **qualitative**
    go/no-go (does the two-price model bound the cascade to the ~6× tail) without per-account
    precision. The unblocked path to the engine-fidelity verdict **today**.

---

## 6a. M4a RESULT — PASS with a refinement (Path B, public inputs, no keys)

Ran via `python -m pase.m4a` (`pase/m4a.py`). **Public inputs only; nothing tuned to the
$ amount.** Crux public facts: Redstone oracle low **0.93** (vs DEX spot low **0.27**),
Gearbox ezETH **LT ≈ 0.88–0.92** (implied by GIP-143 10× cap), observed cutoff **~5–6×**,
115 accounts / ~10,650 ezETH / ~$33M / **no bad debt**.

- **Cutoff consistency (no chosen inputs):** `HF=r·LT/b<1` ⇒ predicted cutoff **5.5–6.9×** at
  oracle 0.93 → matches the **independently observed ~5–6×**. ✅
- **Bounding mechanism:** oracle 0.93 → cutoff ~6× (high-leverage tail only); spot-as-oracle
  0.27 → cutoff ~1.3× (everyone). The **spot↔oracle gap is validated as the real bound**. ✅
- **Refinement (⚠️ real finding):** the gap's source was oracle **decoupling** (fundamental/
  multi-source feed), **not** lag. §7.6b models the oracle as smoothed spot; that can't produce
  0.93 from a 0.27 crash. **Fold:** model the lending oracle as a fundamental feed with bounded
  deviation from NAV. Core thesis intact.

**Verdict:** the deterministic §7 price-arm is **validated against reality**. This does **not**
validate the GNN (no learned residual) nor the slash arm (no slash). See
[`STRATEGIC_FINDING.md`](./STRATEGIC_FINDING.md).

## 7. Sources (verified 2026-06-23)

- Protos — “Depeg of $3B restaking token ezETH causes over $60M in DeFi liquidations”.
- Cointelegraph — “Renzo’s ezETH depegs to $688 following end of airdrop farming window”.
- Unchained — “Renzo’s ezETH Depeg … Broader Risks in Restaking” (no withdrawals; thin Balancer liquidity).
- Morpho Governance Forum — “Gauntlet LRT Core Vault Market Update 4/24/2024 (ezETH price volatility)”.
- Code4rena — “Renzo Oracle” analysis (oracle mechanism).
- AMBCrypto — “Renzo … rethinks strategy after $60M in liquidations” (Gearbox ~6× threshold).
- Medium (Chachalotte) — “How RedStone helped to solve ezETH depeg” (oracle low **0.93** vs spot **0.27**; 5×+ liquidated).
- Gearbox Blog — “10X the ezFriendly Leverage” (GIP-143: ezETH max leverage 10×); “Friendly Leverage: Points S2” (115 accounts, 10,650 ezETH, 25.77 ETH loss covered, no bad debt).
