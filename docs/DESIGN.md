# PASE — Predictive Anti-Slashing Engine

**Design document**
Status: Draft (M0) · Owner: PASE maintainers · Last updated: 2026-06-23

> A system that predicts and helps prevent **cascading liquidations** triggered by
> slashing events across the **EigenLayer**, **Symbiotic**, and **Karak** restaking
> ecosystems, by modelling the shared-security graph as a **dynamic graph** and
> learning the contagion dynamics with **temporal graph ML**.

---

## 1. Executive summary

Restaking re-hypothecates the *security* of staked ETH (and, increasingly, other
collateral): the same capital simultaneously backs many Actively Validated Services
(AVSs) / networks / DSSs, and the resulting **liquid restaking tokens (LRTs)** are then
posted as collateral in lending markets. This produces a tightly coupled financial
graph in which a *single* slashing event can reflexively cascade into mass liquidations.

PASE's thesis: this cascade is fundamentally a **propagation process on a time-evolving
graph**, so it should be modelled as one. We:

1. Represent the cross-protocol system as a **dynamic graph** (stakers → vaults/strategies
   → operators → AVSs, plus LRT → lending-market collateral edges) with time-varying
   features.
2. Learn the **contagion dynamics** with a temporal GNN that parameterizes a
   **cascade simulator** (per-edge transmission probabilities + per-node failure
   thresholds), rather than emitting an opaque risk number.
3. Expose **preemptive risk scores, what-if stress tests, and recommended de-risking
   actions** ("anti-slashing") with enough lead time to act before the cascade fires.

**v1 (this milestone series)** runs entirely on a **synthetic data simulator** so the
graph, cascade, and ML pipeline can be built and validated end-to-end with no on-chain
dependencies. The synthetic simulator also produces **ground-truth cascade labels**,
which is what makes the GNN trainable before any real data exists. Real ingestion (the
TypeScript chain layer) is wired in afterward against the same normalized schema
(see [`DATA_SCHEMA.md`](./DATA_SCHEMA.md)).

---

## 2. Problem domain

### 2.1 Restaking primitives across the three ecosystems

The three protocols share a conceptual shape (capital → operator → service) but differ in
naming, modularity, and slashing mechanics. PASE abstracts them into a **canonical graph
vocabulary** so one model spans all three.

| Concept (PASE canonical) | EigenLayer | Symbiotic | Karak |
|---|---|---|---|
| Capital container | Strategy | Vault | Vault |
| Capital provider | Restaker / delegator | Staker (vault depositor) | Restaker |
| Operator | Operator | Operator | Operator |
| Secured service | AVS / **Operator Set** | **Network** | **DSS** (Distributed Secure Service) |
| Slashing trigger | AVS-defined, via `AllocationManager` slashable allocations | `Slasher` module (instant / veto) | DSS-defined conditions |
| Veto / dispute | (limited) | **Resolver** can veto | DSS-dependent |
| Accepted collateral | ETH / LSTs (+ EIGEN) | Arbitrary ERC-20 per vault | Arbitrary (ETH, BTC LSTs, stables, …) |
| Time gating | Withdrawal/deallocation escrow | Vault **epochs** | Withdrawal delay |

> ⚠️ **Verification TODO:** exact slashing fractions, escrow/epoch lengths, and which
> mechanisms are live on mainnet vs testnet change frequently. These are treated as
> **tunable parameters** in the v1 simulator and must be sourced from current protocol
> docs/contracts before any real-data deployment. See [§13](#13-open-questions--risks).

Key structural fact PASE exploits: **shared security**. One operator typically secures
many services; one vault/strategy backs many operators; one LRT aggregates many vaults.
This overlap is exactly the set of graph edges along which contagion travels.

### 2.2 The cascade mechanism

```mermaid
flowchart TD
    A["Slashing event on operator O<br/>(secures AVS/network/DSS A)"] --> B["Slashable stake backing O is burned/reduced"]
    B --> C["LRTs routed through O lose NAV → depeg vs ETH"]
    C --> D["LRT collateral in lending markets<br/>crosses liquidation threshold"]
    D --> E["Liquidators seize & dump LRT<br/>into thin DEX liquidity"]
    E --> F["LRT price drops further (reflexive loop)"]
    F --> D
    C --> G["Panic withdrawals from shared vaults/strategies"]
    G --> H["Liquidity crunch + queue congestion"]
    H --> I["Correlated operators / AVSs destabilized<br/>via shared-security edges"]
    I --> C
```

Two reinforcing loops make this dangerous and hard to reason about by hand:

- **Reflexive liquidation loop** (D→E→F→D): selling depressed collateral lowers price,
  which liquidates more positions.
- **Shared-security contagion loop** (C→G→H→I→C): stress in one service propagates to
  *unrelated-looking* services that happen to share operators or collateral.

### 2.3 Why dynamic graph ML (and not a static risk model)

- The exposure topology **changes continuously** (delegations, opt-ins, deposits,
  withdrawals, new AVSs, collateral migrations). A static snapshot model goes stale.
- Risk is **path-dependent and higher-order**: an operator can look safe in isolation
  but be one hop from a fragile collateral cluster. Tabular/per-entity models miss this;
  message-passing on the graph captures it natively.
- We need **lead time**, i.e. to extrapolate the *trajectory* of the graph, not just
  score its current state — hence *temporal* GNNs over static GNNs.

### 2.4 Grounding precedent

Real LRT depeg/liquidation episodes (e.g. the **ezETH depeg of April 2024**, where
leveraged looping positions on lending markets were force-unwound during a sharp depeg)
are the empirical template for the cascade. The synthetic simulator (§6) is calibrated to
reproduce this *qualitative* dynamic — a depeg shock concentrated in leveraged collateral
clusters — so the model learns realistic failure modes before touching live data.

---

## 3. Goals, non-goals, success metrics

### Goals
- **G1.** Unified dynamic-graph representation spanning EigenLayer + Symbiotic + Karak +
  downstream lending markets.
- **G2.** A cascade/contagion simulator that turns a triggering shock into a distribution
  of system outcomes (liquidated $ value, # positions, affected services).
- **G3.** A temporal GNN that predicts per-node failure risk and per-edge transmission
  probability with useful **lead time** and **calibration**.
- **G4.** An anti-slashing action layer: ranked, counterfactually-validated de-risking
  recommendations.

### Non-goals (v1)
- Not executing on-chain transactions / automated hedging (advisory only).
- Not a general DeFi risk platform — scope is restaking-driven slashing contagion.
- Not real-time mainnet ingestion in v1 (synthetic first; real data is a later milestone).

### Success metrics
| Dimension | Metric | Target (v1, synthetic) |
|---|---|---|
| Node risk ranking | AUC-PR (cascades are rare → PR over ROC) | beat degree/health-factor baseline by ≥20% relative |
| Calibration | Brier score / reliability curve | well-calibrated (ECE < 0.05) |
| Cascade size | MAE / RMSE on liquidated value & ranking corr (Spearman) | Spearman ≥ 0.8 vs ground truth |
| Lead time | blocks/epochs between risk-cross and event | positive, materially > 0 |
| Anti-slashing value | counterfactual cascade-size reduction when acting on recommendations | demonstrable reduction in sim |

---

## 4. System architecture

Two cooperating layers with a **normalized data contract** between them so either side can
evolve independently. v1 replaces the TS ingestion layer with the synthetic simulator,
which emits the *same* schema.

```mermaid
flowchart LR
    subgraph TS["TypeScript chain layer (real data; later milestone)"]
      RPC["RPC / The Graph subgraphs<br/>EigenLayer · Symbiotic · Karak"]
      LEND["Lending + DEX feeds<br/>Aave · Morpho · Spark · Euler · pools"]
      NORM["Normalizer →<br/>canonical event log"]
    end

    subgraph SIM["Synthetic simulator (v1)"]
      GEN["Graph generator +<br/>stochastic feature processes +<br/>injected shocks & GT labels"]
    end

    CONTRACT[("Normalized event log<br/>+ snapshot tables<br/>(Parquet/JSON)<br/>DATA_SCHEMA.md")]

    subgraph PY["Python ML core"]
      BUILD["Graph builder<br/>(temporal snapshots / event stream)"]
      FEAT["Feature engineering"]
      CASC["Cascade simulator<br/>(Monte Carlo contagion)"]
      GNN["Temporal GNN<br/>(parameterizes cascade)"]
      RISK["Risk scoring +<br/>what-if + recommendations"]
    end

    API["Serving API (FastAPI)<br/>+ optional dashboard"]

    RPC --> NORM
    LEND --> NORM
    NORM --> CONTRACT
    GEN --> CONTRACT
    CONTRACT --> BUILD --> FEAT
    FEAT --> GNN
    FEAT --> CASC
    GNN --> CASC
    CASC --> RISK
    GNN --> RISK
    RISK --> API
```

**Why this split (Python ML + TS chain layer).**
- TypeScript/ethers/viem is the idiomatic, well-supported way to read EVM state, decode
  logs, and query subgraphs; the TS layer's *only* job is to produce the canonical event
  log. It is **stateless w.r.t. the model**.
- Python owns everything ML/simulation (PyTorch Geometric, NetworkX, NumPy/Polars).
- The **only** coupling is [`DATA_SCHEMA.md`](./DATA_SCHEMA.md). In v1 the synthetic
  simulator (Python) writes that schema directly; swapping in the TS layer later requires
  no model changes.

---

## 5. The dynamic graph data model

Full field-level spec in [`DATA_SCHEMA.md`](./DATA_SCHEMA.md). Summary:

**Node types**

| Node | Examples of features (time-varying unless noted) |
|---|---|
| `staker` | total deposited, # delegations, leverage/looping flag |
| `vault` / `strategy` | TVL, collateral asset (static), utilization, withdrawal-queue depth, epoch phase |
| `operator` | total delegated stake, # services secured, concentration (HHI), historical slash count, slashable allocation |
| `service` (AVS/network/DSS) | protocol, slashing severity params, # operators, stake redundancy |
| `lrt` | NAV, market price, **peg deviation**, DEX liquidity depth, redemption backlog |
| `lending_market` | total collateral, borrow utilization, liquidation threshold/LTV (semi-static), oracle source |
| `position` | collateral asset, debt, **health factor**, looping depth |

**Edge types** (directed, weighted, timestamped)

| Edge | Meaning | Weight |
|---|---|---|
| `staker → vault` | deposit/delegation | amount |
| `vault → operator` | stake delegated | amount |
| `operator → service` | opted-in / slashable allocation | slashable amount |
| `vault → lrt` / `lrt → lrt` | composition / wrapping | share |
| `lrt → lending_market` | collateral posted | collateral value |
| `position → lending_market` | borrow position | debt + HF |
| `operator ↔ operator`, `service ↔ service` | **shared-security overlap** (derived) | Jaccard/overlap of common backers |

**Temporal representation.** We support both and recommend a hybrid:
- **Discrete snapshots** `G_1 … G_T` at fixed cadence (block window / epoch) — simple,
  works with EvolveGCN/DySAT, good for v1.
- **Continuous-time event stream** (the canonical event log) — needed for TGN-style models
  and for accurate lead-time; this is the long-term target.

Recommendation: **build the event log as the source of truth; derive snapshots from it.**
That keeps M1 simple (snapshots) without precluding M2+ (continuous-time).

---

## 6. Synthetic data simulator (v1) — specified

Locked decisions: generator **6.1=C** (size-latent hierarchical PA), counts **6.2** (ratios),
overlap **6.3=B** (collateral layer), protocol **6.4=C** (shared graph + per-protocol
overlays — v1 models cross-ecosystem contagion **parametrically, not structurally**;
structural per-protocol subgraphs are v2), leverage **6.5=B** (looper mixture), initial HF
**6.6=C** (target-utilization Beta, leverage-coupled), baseline dynamics **6.7=C** (OU on peg
only), time base **6.8=A** (unified clock), scenario sampling **6.9=B+C** (stratified + regime
grid). **Every distribution parameter is a config knob (§6.6)** — none hardcoded — so M2 can
train on one regime and test on another. A single `seed` reproduces an entire scenario; the
generator emits the canonical event log + derived tables (DATA_SCHEMA), and §7 produces labels.

### 6.1 Size-latent hierarchical generator (6.1=C)
Every node gets a heavy-tailed **size** `z_v ~ Pareto(x_min=1, α_size)` (smaller `α_size` ⇒
heavier tail ⇒ more concentration). `usd_per_size` maps size→USD. All edges attach with
probability **and** weight increasing in endpoint size (preferential attachment) ⇒ *aligned*
concentration across layers (a big operator threads into a big LRT into leveraged positions).
All weights are **stock-flow consistent** (forced #5): no node allocates more than it holds,
and every aggregate (`tvl_usd`, `B_L`, `slashable_usd`, `total_collateral_usd`) is the sum of
its inflows. All derived node features (`concentration_hhi`, `n_services`, `stake_redundancy`,
…) are computed from the generated graph, not drawn separately.

### 6.2 Node counts (6.2) — ratios to scale `n = n_operators`
Each count `= round(rᵢ · n)`, `rᵢ ~ LogNormal(log(defaultᵢ), σ_count)` (`σ_count=0` ⇒ deterministic):

| count | ratio default | M2 range |
|---|---|---|
| `n_services` | 0.20 (1 : 5) | [0.10, 0.50] |
| `n_vaults` | 1.0 | [0.5, 2.0] |
| `n_stakers` | 20 | [5, 50] |
| `n_lrts` | 0.05 | [0.02, 0.15] |
| `n_markets` | 0.10 | [0.05, 0.30] |
| `n_positions` | **derived** = #loopers (6.3 step 6) | — |

### 6.3 Edge generation (procedure; weights derived ⇒ stock-flow consistent)
Generated in dependency order; **overlap (6.3=B)** acts at steps 4–5, **leverage/HF (6.5,6.6)**
at step 6, **protocol overlays (6.4=C)** applied throughout.

1. **`delegate`:** staker `s` stake `S_s = z_s · usd_per_size`; delegates to `m_del` vaults
   (∝ vault size); weight = `S_s` split ∝ vault sizes. `staker.deposited_usd = S_s`.
2. **`allocate`:** vault allocates `alloc_frac · tvl_v` across `m_alloc` operators (∝ operator
   size — PA → concentration). `vault.tvl_usd = Σ` inbound `delegate`;
   `operator.delegated_usd = Σ` inbound `allocate`; `operator.slashable_usd = delegated_usd · σ_slashable`.
3. **`secure`:** operator secures `m_sec` services (∝ service size); weight = `slashable_usd / m_sec`.
   (Heavy-tailed operator↔service layer; feeds the v2 correlation channel — inert in v1 per 3C.)
4. **`compose` (overlap):** each vault composes fully into one LRT — with prob `overlap` the
   **largest** LRT (collateral concentration), else ∝ LRT size. `share_{L,v} = tvl_v / B_L`;
   `B_L = Σ` composing `tvl_v`.
5. **`collateralize` listing (overlap):** each LRT is listed in `m_coll = 1 + round(overlap·(n_markets−1))`
   markets (∝ market size — concentrated, so high-overlap LRTs share the same big markets). Weight set in step 7.
6. **looping positions / `borrow` (6.5, 6.6):** staker is a looper w.p. `p_loop`. A looper `s`
   opens position `p`: collateral LRT `L` = the LRT its vault composed into; market `m` ∝ size
   among markets listing `L`. Then:
   ```
   L_p   ~ LogNormal(log(lev_med), σ_lev)                       # leverage (6.5)
   collateral_usd_p = deposited_usd_s · L_p
   μ_u(L_p) = clip( μ_u0 + ρ_u·(L_p/lev_med − 1), 0.05, 0.95 )  # loopers: higher leverage ⇒ higher u (6.6)
   u_p   ~ Beta(mean=μ_u(L_p), concentration=φ_u)
   debt_usd_p = collateral_usd_p · LT_m · u_p ;  HF₀_p = 1/u_p  # thin buffer ⇔ high leverage
   q_p   = collateral_usd_p / 1.0  (peg) ;  looping_depth from L_p
   ```
   `borrow` weight = `(debt_usd_p, HF₀_p)`. `n_positions = #loopers`.

   **Market liquidation params** (`LT_m, bonus_m, close_factor_m`) are drawn **per market**
   (families/ranges in §6.6), optionally protocol-flavored per the 6.4 overlay.
   **Single debt path & `LT_m` scope.** Debt is defined *only* as `collateral_usd_p · LT_m · u_p`;
   leverage `L_p` enters it solely by scaling `collateral_usd_p` and by raising `u_p` via the
   `μ_u(L_p)` coupling (the `ρ_u` term) — **no second debt equation** — so higher leverage
   manifests *as a higher `u_p`*, and the **initial** trigger reduces to `HF₀ = O_m/u_p`
   (`LT_m` cancels *at the fork*). The leverage→fragility link is therefore carried entirely
   by `ρ_u`; **`ρ_u > 0` is required** for the "only the high-leverage tail liquidates"
   behaviour (with `ρ_u = 0`, leverage scales position *size* but not fragility).
   **`LT_m` is NOT globally inert:** the dynamic `HF_p(k)=q_p·O_m·LT_m/d_p` (§7.6c) keeps `LT_m`
   after any partial liquidation, because `bonus_m` breaks collateral/debt proportionality —
   `HF = O_m·[1/u_p − cf·(1+bonus)·LT_m/π_L]/(1−cf)`. So `LT_m` governs liquidation **depth**
   (→ cascade magnitude) and stays perturbable in M2; it only drops out of the *first-crossing
   ordering* (pure `u_p`). `L_p` additionally scales each position's dollar size → its
   liquidation sell-flow into `Q_L`, so leverage drives magnitude two ways: fragility via `u_p`
   and sell-flow via debt size.
7. **fill `collateralize` + market aggregates:** `collateralize(L→m)` weight = `Σ` position
   collateral on `L` in `m`; `market.total_collateral_usd = Σ` inbound.

**Protocol overlays (6.4=C).** Each node's protocol `~ Dirichlet(c · (eigen 0.55, symb 0.30,
karak 0.15))` per scenario. The shared graph wires across protocols freely (parametric
cross-ecosystem exposure: one LRT may compose mixed-protocol vaults). Overlays modify §7
parameters only: `protocol_overlay[P] = { slash_severity_mult, oracle_kind }` — e.g.
`symb.slash_severity_mult < 1` (resolver veto), `karak` wider severity variance + wider
oracle deviation; default `oracle_kind = nav_dev` (§7.6b). **Structural per-protocol subgraphs
are explicitly v2.**

### 6.4 Baseline feature dynamics (6.7=C) + time base (6.8=A)
Pre-fork, only the **LRT peg** is dynamic (everything else static):
```
dπ_L = θ_peg·(1 − π_L)·dt + σ_peg·dW + Jump(intensity λ_jump, size J)
dex_liquidity_usd_L = liq_frac · B_L · exp( N(0, σ_liq) )   # depth ∝ backing ⇒ price impact is
                                                            # SCALE-INVARIANT; σ_liq>0 (forced #4 ⇒ graded depegs)
```
**Unified clock (forced #1):** 1 step = 1 block = 1 snapshot = 1 acute `k`; horizon
`N = N_calm + k_max` (`N_calm` default 100; `k_max` per §7.10) ⇒ `time_to_fail` (snapshots) ≡
`k_fail`. At a fork, the base timeline's fork-time `π_L` and `dex_liquidity_usd` become the
**initial conditions** `π_L(0)`, `λ_L` for §7.6a — the cascade clock takes over at the fork
(resolves the §6↔§7 seam).

### 6.5 Scenario sampling & labels (6.9=B+C)
- **Regime grid:** a config grid over `{overlap, p_loop, lev_med, μ_u0, protocol mix,
  slash_severity, oracle_kind, …}`. M2 trains on a subset of cells, tests on held-out cells.
- **Per regime:** sample `n_scen_per_regime` scenarios. Topology from `seed`. Trigger operator
  by **stratified** sampling `∝ slashable_usd^τ` (oversample large operators; record
  `sampling_weight = 1/P(selected)` for unbiased eval). `fork_snapshot ~ Uniform[fork_min, N_calm]`.
  Severity `f ~ slash_severity_dist · protocol_overlay[P].slash_severity_mult`.
- Run §7 → per-entity `(failed?, k_fail)` + `Σ seized` → labels (DATA_SCHEMA §4.3).
- `scenarios.parquet` records the **full perturbed knob vector** + `regime_id` +
  `sampling_weight` (forced #7; DATA_SCHEMA §4.4).

### 6.6 Configuration knobs (master) — presets `calm` / `fragile` / `crisis`
Every knob below is config; cascade-engine knobs (`α_τ, θ_v^{S,F}, κ_vault, κ_mkt, δ_L, η, φ,
R`, oracle/`LT`/`bonus`/`cf`) live in **§7.10**.

| knob | family / role | default | M2 range |
|---|---|---|---|
| `n_operators` (`n`) | scale | 200 | [50, 1000] |
| `σ_count` | count-ratio LogNormal spread | 0.0 | [0.0, 0.6] |
| `r_svc, r_vault, r_staker, r_lrt, r_mkt` | count ratios (§6.2) | 0.2, 1, 20, 0.05, 0.1 | §6.2 table |
| `usd_per_size` | size→USD scale | 1e6 | [1e5, 1e7] |
| `α_size` | Pareto size tail | 1.5 | [1.1, 2.5] |
| `m_del, m_alloc, m_sec` | out-degrees | 2, 3, 3 | [1, 6] |
| `alloc_frac, σ_slashable` | allocation / slashable fraction | 1.0, 1.0 | [0.5, 1.0] |
| `overlap` | collateral-layer concentration (6.3) | 0.3 | [0.0, 0.9] |
| Dirichlet mean / `c` | protocol mix (6.4) | (0.55,0.30,0.15) / 5 | mean + `c∈[1,20]` |
| `slash_severity_mult[P]` | per-protocol overlay | eigen 1.0, symb 0.6, karak 1.2 | [0.3, 1.5] |
| `p_loop` | looper fraction (6.5) | 0.25 | [0.05, 0.50] |
| `lev_med, σ_lev` | looper leverage LogNormal | 3.0, 0.5 | med [2,5], σ [0.3,0.8] |
| `μ_u0, ρ_u, φ_u` | target-utilization Beta (6.6) | 0.6, 0.1, 8 | μ_u0 [0.4,0.8] |
| `θ_peg, σ_peg, λ_jump, J` | pre-fork peg OU+jump (6.7) | 0.5, 0.002, 0.0, 0.0 | calm→crisis |
| `liq_frac, σ_liq` | LRT DEX depth as fraction of `B_L` (6.7) | 0.10, 0.7 | liq_frac [0.03,0.4] |
| `LT_m` | market liq. threshold — load-bearing (liq. depth; cancels only at first-crossing) | 0.85 | [0.70, 0.93] |
| `bonus_m` | liquidation bonus — load-bearing (seizure size → `Q` spiral) | 0.075 | [0.05, 0.12] |
| `close_factor_m` | max debt repaid per liq. call — load-bearing (clearing depth/speed) | 0.5 | [0.20, 1.00] |
| `N_calm, fork_min` | base-timeline horizon (6.8) | 100, 20 | — |
| `slash_severity_dist` | `f` family per scenario | LogNormal(log 0.05, 0.6) | median [0.01,0.2] |
| `n_scen_per_regime, τ` | sampling (6.9) | 1000, 1.0 | τ [0,2] |

Presets `calm`/`fragile`/`crisis` set these jointly; `crisis` (high `overlap`, high `p_loop`,
fat `lev`/thin `u` tail, thin `σ_liq` liquidity, decoupled oracle `δ_max`) qualitatively matches the
§2.4 / ezETH precedent.

> Design principle: the simulator is the **ground-truth oracle** in v1. Every ML claim is
> validated against simulator labels; the real-data milestone replaces labels with observed
> historical incidents + backtesting.

### 6.7 Graph-validity & degenerate-case rules
Applied during generation and in the cascade so every formula is a **total function**:

1. **Every LRT has ≥ 1 composing vault.** Before PA wiring (6.3 step 4), seed each LRT with
   one deterministically-assigned vault, then PA the rest. Guarantees `B_L > 0`, so
   `ν_L = 1 − loss_attr_L/B_L` (§7.5) never divides by zero. (A vault with no `delegate`
   inflow gets `tvl_usd=0` and allocates nothing — harmless; an operator with no `allocate`
   inflow gets `slashable_usd=0` and, if chosen as trigger, yields an empty cascade — a valid
   negative label.)

2. **`W_v` is STRUCTURAL, not dynamic — the isolation guard must never kill a live node.**
   In `p_e = 1 − exp(−α_τ·w_e/W_v)` (§7.4), `W_v = Σ_{e'∈in(v)} w_{e'}` is the sum over **all**
   inbound `G_loss` edges of `v` — *regardless of whether their sources have failed* — computed
   **once** from the static graph. Consequences:
   - any edge `e=(u→v)` being scored is itself in `in(v)`, so `W_v ≥ w_e > 0` whenever there is
     an edge to score → `p_e` is always well-defined;
   - `W_v = 0` therefore means **`v` has no inbound `G_loss` edges at all** (structurally
     isolated on the receiving side); then `s_v ≡ 0` and `p_e` is vacuous, so `v` can fail
     **only as the seed**.
   - ⚠️ Do **not** compute `W_v` from currently-failed neighbours only. A node with inbound
     edges but no failed neighbours *yet* has `W_v > 0` and `s_v(k)=0` **now**, and must stay
     **live** to receive contagion when a neighbour fails later. Conflating "zero current
     stress" with "structurally isolated" would silently kill propagation for not-yet-hit nodes.

3. **Target selection = multinomial without replacement, ∝ size.** When a source picks its `m`
   targets (`m_del`, `m_alloc`, `m_sec`, and the `m_coll` markets per LRT), draw `m` **distinct**
   targets with probability ∝ target size; if fewer than `m` candidates exist, take all of them.
   Ties in "largest LRT" (6.3 step 4) broken deterministically by id.

4. **Numerical / discretization defaults.** Pre-fork OU by **Euler–Maruyama, `dt = 1` step**:
   `π_L ← π_L + θ_peg·(1−π_L) + σ_peg·ε`, `ε ~ N(0,1)`. **Beta** via mean/concentration:
   `a = μ·φ`, `b = (1−μ)·φ`. **Jumps** (only if `λ_jump > 0`): `Poisson(λ_jump)` arrivals per
   step, each a **fixed downward** move `π_L ← π_L·(1 − J)`.

### 6.8 Consistency-locked items (from §7 + schema) & knob-name reconcile
1. **Unified per-block clock** (6.8) — forced by the contiguous snapshot clock (DATA_SCHEMA
   §4.0), `time_to_fail`-in-snapshots (§4.3), and the `k`-step cascade (§7.9).
2. **`overlap` targets the collateral layer** (6.3) — operator/service correlation is deferred
   by 3C, so a security-layer overlap knob would be inert in v1.
3. **Leverage (6.5) + initial HF (6.6) are dispersed with a controllable thin-buffer tail** —
   forced by §7's bounded-cascade acceptance (a degenerate value ⇒ all-or-nothing).
4. **`dex_liquidity_usd` dispersed across LRTs** (`σ_liq>0`) — forced by §7.6a graded depegs.
5. **Edge weights stock-flow consistent** (6.1) — forced by §7's mass-conserving arithmetic.
6. **Protocols differ at least in `slash_severity_mult` / `oracle_kind`** (6.4) — else the
   protocol tag is inert; this is the parametric cross-ecosystem channel for v1.
7. **`scenarios.parquet` records the full perturbed knob vector + `regime_id` + `sampling_weight`**
   (6.9) — for M2 regime splits and unbiased eval (DATA_SCHEMA §4.4).

**Knob-name reconcile:** the old `reflexivity` knob is now **`η`** and the old `dex_depth` is
now **`dex_liquidity_usd` + `σ_liq`**; price impact is `λ_L = η · dex_liquidity_usd` (§7.6a, §7.10).

---

## 7. Cascade / contagion model (mechanistic core) — specified

Locked modeling decisions: stress accumulation **1B**, transmission **2B**, propagation
**3C** (acute scope), slash→price **two-price (NAV + spot + oracle)**, freeze **5A**.
Runnable with or without the GNN — §8.3 replaces the hand-set `α`, `θ`, `λ` with learned
values. All dynamics run on a **discrete acute-window clock** `k = 0,1,…,k_max` (one step ≈
one block; `k_max` spans the acute crash, ~20 min — Decision 5).

### 7.1 State & notation
- `σ_v(k) ∈ {H, S, F}` healthy/stressed/failed; **monotone** H→S→F, no recovery (Decision 1, no decay in v1).
- `s_v(k) ≥ 0` normalized accumulated stress (Decision 1B scale); value/price symbols defined inline.
- A node/edge is **on-path** if the cascade reaches it; everything else is **frozen** at its
  fork-snapshot value for the whole window (Decision 5A, §7.7).

### 7.2 Loss-flow graph `G_loss` (Decision 3C)
Contagion runs on a typed, directed graph derived from the schema edges — **not** the
capital-flow graph. Per edge type, loss flows:

| schema edge (capital dir.) | loss-flow dir. in `G_loss` | arm | v1? |
|---|---|---|---|
| `delegate` staker→vault | vault→staker (reverse) | security (backward) | ✓ (staker = sink) |
| `allocate` vault→operator | operator→vault (reverse) | security (backward) | ✓ |
| `compose` vault→lrt | vault→lrt (forward) | price (forward) | ✓ |
| `collateralize` lrt→market | lrt→market (forward) | price (forward) | ✓ |
| `borrow` position→market | market→position (reverse) | price (forward) | ✓ |
| withdrawal-run | staker→other vaults | security (backward) | ✗ → v2 |
| `secure` / `overlap` | operator↔operator, service↔service | correlation | ✗ → v2 |

The **LRT is the pivot**: the backward arm delivers a dollar loss into the LRT's backing
(7.5); the forward arm turns that into depeg → liquidation → spiral (7.6).

### 7.3 Per-node capacity, stress, failure (Decision 1B)
Accumulated stress at an **accumulator node** `v` (operator, vault, market):
```
s_v(k) = Σ over { u : σ_u(k)=F , e=(u→v) ∈ G_loss }   Bern(p_e) · (w_e / C_v) · ψ_u
```
`w_e` = USD weight of the loss edge; `C_v` = `v`'s loss-absorbing capacity (table below);
`ψ_u ∈ [0,1]` = `u`'s impairment fraction (7.5); `Bern(p_e)` is drawn **once**, the step `u`
first enters `F` (independent-cascade shot, Decision 2B). State map (two thresholds, both on
the normalized `s` scale):
```
σ_v = H  if s_v < θ_v^S ;   S  if θ_v^S ≤ s_v < θ_v^F ;   F  if s_v ≥ θ_v^F     (monotone)
```
**Stress source by node type (resolves seam 7.8.2 — what drives each node's failure):**

| node | failure driven by | capacity `C_v` |
|---|---|---|
| operator | seed slash only in v1 (no inbound contagion until v2) | `slashable_usd` (for `f`, 7.5) |
| vault | inbound security-arm loss via `s_v` above | `tvl_usd · κ_vault` |
| lrt | **mechanical** peg deviation, *not* `p_e` accumulation: `s_L = |peg_dev_L| / δ_L` | depeg tol. `δ_L` |
| market | impaired-collateral / bad-debt fraction via `s_v` | `total_collateral_usd · κ_mkt` |
| position | **mechanical**: `σ_p = F ⇔ HF_p < 1` (7.6c); no accumulation | — |

### 7.4 Transmission probability (Decision 2B)
For a **failure-state contagion** edge `e=(u→v)`, `v` an accumulator node:
```
p_e = 1 − exp( −α_τ · w_e / W_v ) ,        W_v = Σ over e'∈in(v) of w_{e'}
```
`α_τ ≥ 0` per edge type `τ`; `w_e / W_v ∈ [0,1]` is the share of `v`'s backing through `e`.
**Feature-light:** no peg/HF features enter `p_e` (those are the GNN's to earn, §8.3).
**Value/dollar flows are NOT gated by `p_e`** — they are deterministic and mass-conserving
(7.5–7.6, seam 7.8.1).

### 7.5 Seed & security arm — backward, deterministic (Decisions 3C, 4-fundamental)
Slash on operator `O` securing service `A`, severity `f`:
```
slashed_O = f · slashable_O ,        ψ_O = f                       # impairment fraction
ℓ_v       = f · w_{v→O}              (each vault v delegating to O)  # pro-rata burn, deterministic
```
Fundamental NAV impairment of each LRT `L` (forward `compose`), Decision 4 fundamental:
```
loss_attr_L = Σ over composing vaults v of  share_{L,v} · ℓ_v      # share_{L,v} = compose-edge weight
ν_L = NAV_L(k)/NAV_L(0) = 1 − loss_attr_L / B_L                    # B_L = L's total backing (USD)
```
`ν_L` is set once at the slash and held for the window (freeze; no further slashes in v1).

### 7.6 Price arm — two prices, the reflexive spiral (Decision 4)
**(a) Spot — Option B convex liquidity amplification.** Cumulative net sell flow into `L`'s
DEX, `Q_L(k)` (redemptions + liquidation dumping), with depth `λ_L = η · dex_liquidity_usd`:
```
D_L(k) = 1 − exp( −Q_L(k) / λ_L )            # market discount, convex, ∈ [0,1)
π_L(k) = ν_L · ( 1 − D_L(k) )                # SPOT ratio (par = 1)
peg_dev_L(k) = π_L(k) − 1                     # feeds 7.3 lrt stress
Q_L(0) = φ · loss_attr_L                       # initial panic / redemption impulse
```
**(b) Oracle — a fundamental / NAV feed with a bounded deviation (refined per M4a).** Each
market `m`'s collateral oracle reports a price for `L`. Real lending oracles (e.g. ezETH's
Redstone feed) are **fundamental / multi-source feeds largely DECOUPLED from DEX spot**, not
time-smoothed spot. Model the lending oracle on the **`nav` primitive** with a bounded
downward deviation:
```
kind="nav"     : O_m(k) = ν_L                                   # pure fundamental feed (no depeg)
kind="nav_dev" : O_m(k) = max( ν_L − δ_m(k) , floor_m )         # fundamental feed, BOUNDED deviation
kind="spot"    : O_m(k) = π_L(k)                                # tracks spot → all-or-nothing
kind="ema"/"twap": smoothed spot (lagged)                       # COUNTERFACTUAL — not realistic for lending oracles (M4a)
if cap_to_nav  : O_m(k) = min( O_m(k) , ν_L )
```
`δ_m(k) ≥ 0` is the oracle's bounded **stress deviation** from NAV (a fundamental-feed
parameter — e.g. a deviation/manipulation cap), **not** a function of the DEX-spot trough.
`O_m(−1) = 1`.
> **Oracle model — refined (M4a finding, ezETH 2024-04-24; see [`M4_INGESTION.md` §6a](./M4_INGESTION.md)).**
> The real bound came from oracle **decoupling, not lag**: Redstone reported ezETH ≈ **0.93**
> (≈ NAV − 0.07) while DEX spot hit **0.27**. A spot-smoother (`ema`/`twap`) fed the 0.27 crash
> would chase it down → near-total liquidation, and does **not** reproduce the incident. The
> **spot↔oracle gap** still bounds the cascade (M4a cutoff-consistency was consistent with the
> real ~5–6× cutoff), but its **source is the oracle's decoupling from spot** (a fundamental
> feed), modelled by `nav` / `nav_dev`. `ema`/`twap`-of-spot are retained only as counterfactuals.

**(c) Liquidation — trigger on ORACLE, impact on SPOT.** Position `p`, collateral `L`,
quantity `q_p`, debt `d_p`:
```
HF_p(k) = ( q_p · O_m(k) · LT_m ) / d_p           # ORACLE price × liquidation_threshold
liquidatable ⇔ HF_p(k) < 1
intended_repay = close_factor_m · d_p             # debt repaid this step (close-factor cap)
intended_seize = intended_repay · (1 + liquidation_bonus_m)   # at SPOT π_L
avail = q_p · π_L(k)                               # collateral the position actually holds
if intended_seize ≤ avail:  seize = intended_seize ;  repaid = intended_repay
else:                       seize = avail         ;  repaid = avail / (1 + liquidation_bonus_m)
d_p ← d_p − repaid ;  q_p ← q_p − seize / π_L(k) ;  σ_p = F
bad_debt_p += d_p   (once q_p → 0 with d_p > 0)    # collateral exhausted before debt cleared
```
> **Seizure cap (v1, ratified).** Liquidation cannot seize more collateral than the position
> holds; at a depressed spot the idealized `seize = Δd·(1+bonus)` would demand more collateral
> *tokens* than `q_p`. v1 **caps** seizure at `avail = q_p·π_L` and **records** the shortfall
> as `bad_debt_p`. **Bad debt is GENERATED but NOT propagated in v1** — whether it cascades to
> *market solvency* (impairing the market node / other suppliers) is a **v2** question; it
> reopens the deferred market-accumulator channel (§7.3) and is intentionally out of scope here.
**(d) Reflexive close — impact on SPOT.** Seized collateral is dumped into the DEX:
```
Q_L(k+1) = Q_L(k) + Σ over liquidated p of seized_value_p(k)
```
→ raises `D_L` → lowers `π_L(k+1)` → the `nav_dev` oracle `O_m` tracks spot down only to its
floor `ν_L − δ_max`, then **decouples** → positions with `u_p` above the floor cross `HF<1` →
… The spiral is **bounded** because the oracle never falls below `ν_L − δ_max` no matter how
far spot crashes (7.9).

### 7.7 Freeze (Decision 5A)
Any node/edge not on the cascade path keeps its fork-snapshot value for all `k ≤ k_max` (no
baseline drift; the acute window is ~20 min, so drift is negligible). On-path = the slashed
operator, the vaults that delegated to it, the LRTs composing those vaults, the markets
listing those LRTs, and those markets' positions. Everything else is constant ⇒ any change
in a post-fork snapshot is causally attributable to the cascade (clean labels; ties to
DATA_SCHEMA §4.0 freeze policy).

### 7.8 Resolved seams (flagged before implementing)
1. **Deterministic value vs. stochastic failure-state.** `p_e` (2B) cannot gate the slash
   burn / NAV composition / liquidation seizure — those are mass-conserving dollar flows (a
   burned stake is *removed*, not "removed with probability `p_e`"). Resolution (forced by
   mass conservation, not a free guess): **value/dollar flows are deterministic (`p_e ≡ 1`);
   `p_e < 1` governs only failure-state contagion** among accumulator nodes (7.3–7.4). This
   is the one place Decisions 2B and 4 would conflict if read naively.
2. **No double-counting at the LRT/position.** LRT and position *failure* are mechanical
   (peg / HF), **not** `p_e`-accumulated (7.3 table) — otherwise their stress would be
   counted twice (once through the price arm, once through inbound `p_e`).
3. **`p_e` / 1B are lightly exercised in a single-LRT scenario** (the security arm is then a
   single deterministic pass and the cascade is the deterministic price spiral); they bite
   fully only with multiple vaults / LRTs / operators. A scope note, not an inconsistency.
4. **Freeze ⇒ no healing.** v1 models the crash to its bounded trough, not the post-acute
   recovery — consistent with the acute-window label definition.

### 7.9 Simulation loop, Monte Carlo, outputs
```
for each scenario (topology, slashed O, severity f, params):
    apply 7.5 (deterministic seed + security arm + fundamental NAV)
    draw Bern(p_e) once for every contagion edge
    for k = 0 … k_max:
        update spot π_L (7.6a) and oracle O_m (7.6b)
        liquidate every position with HF_p<1 (7.6c); accumulate sell flow (7.6d)
        update s_v, σ_v (7.3) for accumulator nodes
        if no new liquidation AND no new failure AND max|ΔO_m| < ε_oracle: break   # fixed point
    record per-entity (failed?, k_fail) and Σ seized_value → labels (DATA_SCHEMA §4.3)
repeat over R Monte-Carlo draws → outcome distribution (P(cascade), E[liquidated], CVaR, paths)
```
> **Convergence tolerance `ε_oracle` (ratified, load-bearing).** "No liquidation this step"
> alone is **not** a fixed point: the oracle keeps moving as the reflexive spiral drives spot
> down toward the `nav_dev` floor (and the floor binds only once spot passes it), so a
> quiet lull can precede the oracle reaching the next victim's `u_p`. Termination therefore also
> requires the oracle to have **converged** (`max|ΔO_m| < ε_oracle`). `ε_oracle` is a real knob
> (§7.10), **not** a hardcoded constant: too **loose** stops while the oracle is still moving and
> **undercounts** the cascade; too **tight** never settles and always runs to `k_max`.
**Boundedness — the ezETH acceptance condition.** With `kind="nav_dev"` the oracle tracks
spot only down to a **bounded deviation floor** `ν_L − δ_max`, then **decouples** — so as the
spiral drives `π_L` far below that floor, the oracle stays at the floor and only the
**high-leverage tail** (whose `u_p` exceeds the floor) crosses `HF<1` → the cascade is
**bounded** by `δ_max`. Setting `δ_max` large (or `kind="spot"`) makes the oracle track spot
down → **all-or-nothing** — which is precisely why the spot/oracle gap is load-bearing and why
`market.oracle` is a *function*, not a label. Calibration target: a large spot depeg, a far
smaller (capped) oracle deviation, only high-leverage positions liquidated — the April-2024
ezETH chain, where the lending oracle bottomed ≈ 0.93 while spot hit ≈ 0.27 (validated, M4a /
[`M4_INGESTION.md`](./M4_INGESTION.md)).

### 7.10 Parameters & defaults
Forms above are fixed; only these values are config (`calm` / `fragile` / `crisis` presets, §6.6):

| symbol | meaning | scope | default |
|---|---|---|---|
| `f` | slash severity fraction | per scenario | `slash_severity_dist` |
| `α_τ` | transmission steepness | per edge type | 3.0 (`p≈0.95` at full share) |
| `θ_v^S, θ_v^F` | stress thresholds | accumulator node | 0.5, 1.0 |
| `κ_vault, κ_mkt` | capacity-as-fraction (→ `C_v`) | vault, market | 0.5, 0.5 |
| `δ_L` | LRT depeg tolerance | lrt | 0.02 |
| `η` | DEX-depth multiplier (→ `λ_L`) | lrt | 1.0 × `dex_liquidity_usd` |
| `φ` | initial redemption impulse | lrt | 1.0 |
| `oracle.kind / dev_cap (δ_max) / cap_to_nav` | nav_dev oracle: bounded deviation from NAV (§7.6b) | market | `nav_dev`, `δ_max=0.10`, `true` |
| `LT_m, bonus_m, cf_m` | liq. threshold / bonus / close factor | market | from `static` (DATA_SCHEMA §3.2) |
| `oracle_eps` (`ε_oracle`) | oracle-convergence tolerance for §7.9 fixed point | global | 1e-6 (M2 range [1e-7, 1e-4]) |
| `k_max` | acute-window length (steps) | global | 100 (~20 min @ ~12 s blocks) |
| `R` | Monte-Carlo draws | global | 256 |

---

## 8. ML model

### 8.1 Task formulations
1. **Node failure risk:** `P(node fails within horizon Δ)` — binary, per node, per time.
2. **Edge transmission probability:** `p_e` for the cascade engine — the learned core.
3. **System cascade size:** regression on total liquidated value / # liquidations given a
   (state, shock) pair.

### 8.2 Candidate temporal-GNN architectures

| Model | Temporal style | Strengths | Weaknesses | Role in PASE |
|---|---|---|---|---|
| **GraphSAGE + GRU** | snapshots | simple, strong baseline | no fine-grained time | **M1 baseline** |
| **EvolveGCN** | snapshots | evolves weights, handles changing node sets | discrete only | M1/M2 candidate |
| **DySAT** | snapshots | structural+temporal attention | heavier | M2 candidate |
| **TGN** | continuous-time events | per-node memory, irregular events, best lead time | complex, harder to train | **M3 target** |
| **GraphMixer** | recent events, MLP-mixer | simple & competitive on temporal link pred | newer/less battle-tested | comparison |

### 8.3 Recommended architecture: **GNN-parameterized cascade simulator**

Rather than a black-box risk regressor, the GNN **outputs the parameters of the §7
cascade engine**:

```
temporal GNN(node features, edge features, time)  ->  per-edge p_e , per-node θ_v
        |
        v
differentiable / Monte-Carlo independent-cascade simulation  ->  cascade outcomes
        |
        v
loss vs synthetic ground-truth (node failures, cascade size)  ->  backprop into GNN
```

Why this is the right call here:
- **Interpretability:** outputs are transmission probabilities and thresholds on a real
  graph — operators can see *which edges* carry risk and *why* a path is dangerous.
- **Inductive bias:** the cascade structure is known physics; the GNN only learns the
  *parameters*, so it generalizes from far less data and won't hallucinate implausible
  contagion.
- **Actionability:** counterfactual "what if we cut this exposure / add this resolver veto"
  is a direct edge/threshold edit re-run through the same simulator (§9).
- **Trainability:** the simulator is made differentiable (soft-Bernoulli / Gumbel
  relaxations) or trained via score-function / surrogate-loss; labels come free from §6.

Start with the mechanistic engine + GraphSAGE-GRU parameterization (M1), then upgrade the
encoder to TGN for continuous-time lead time (M3).

### 8.4 Features, labels, loss
- **Features:** §5 node/edge features + structural (degree, overlap/Jaccard, HHI
  concentration) + temporal (deltas, rolling vol of peg/HF) + positional/time encodings.
- **Labels:** from the synthetic simulator — per-node failure & time, per-scenario cascade
  size.
- **Loss:** focal/weighted BCE for rare node failures + Huber on cascade size +
  calibration term (e.g. Brier/temperature scaling).

### 8.5 Methodology
- **Splits:** by scenario *and* by time (no leakage across the horizon); hold out unseen
  topology regimes to test generalization.
- **Baselines:** (a) per-node health-factor threshold, (b) degree/overlap centrality, (c)
  mechanistic cascade with hand-set parameters. The GNN must beat all three.
- **Eval:** §3 metrics + reliability curves + ablations (remove temporal, remove
  shared-security edges) to prove each design choice earns its place.

---

## 9. Risk scoring & anti-slashing action layer

- **Risk scores:** per-operator / per-vault / per-LRT / per-market failure probability and
  contribution to system cascade size (a Shapley-style attribution over the simulation).
- **What-if / stress tests:** apply a hypothetical shock or exposure change, re-run the
  Monte Carlo cascade, return the outcome distribution delta.
- **Recommendations ("anti-slashing"):** search over a constrained action set —
  *reduce LTV / unwind looping*, *rebalance collateral away from a fragile LRT*,
  *diversify operator delegation*, *raise withdrawal buffers*, *(Symbiotic) configure
  resolver veto* — rank by **counterfactual cascade-size reduction per unit cost**, and
  only surface actions whose benefit is validated in simulation.

---

## 10. Serving API surface (sketch)
- `GET /risk/nodes` — current risk scores + attributions.
- `POST /whatif` — shock/exposure edit → outcome distribution delta.
- `POST /recommend` — ranked, counterfactually-validated de-risking actions.
- `GET /paths` — most-likely contagion paths from a given trigger.
FastAPI; the optional dashboard (later) renders the graph, a risk heatmap, and animated
cascade paths.

---

## 11. Repository layout (proposed monorepo)

```
pase/
├─ README.md
├─ docs/
│  ├─ DESIGN.md          # this document
│  └─ DATA_SCHEMA.md     # the TS↔Python contract
├─ python/               # ML core (PyTorch Geometric, NetworkX, Polars, FastAPI)
│  ├─ pase/
│  │  ├─ simulator/      # §6 synthetic data + §7 cascade engine
│  │  ├─ graph/          # builder: event log -> snapshots / event stream
│  │  ├─ models/         # temporal GNNs + GNN-parameterized cascade
│  │  ├─ risk/           # scoring, what-if, recommendations
│  │  └─ serve/          # FastAPI app
│  ├─ tests/
│  └─ pyproject.toml
├─ ts/                   # chain ingestion (later milestone)
│  ├─ src/connectors/    # eigenlayer / symbiotic / karak / lending
│  ├─ src/normalizer/    # -> canonical event log (DATA_SCHEMA.md)
│  └─ package.json
└─ data/                 # generated event logs / snapshot tables (gitignored)
```

---

## 12. Roadmap / milestones

| Milestone | Content | Exit criteria |
|---|---|---|
| **M0** (this doc) | Architecture, model choice, data-schema spec | Design approved |
| **M1** | Synthetic simulator + cascade engine + graph builder + GraphSAGE-GRU baseline + risk report (CLI) | End-to-end run on synthetic data; baseline beats naive thresholds |
| **M2** | Upgrade encoder (EvolveGCN/DySAT), full eval harness, what-if + recommendations | Hits §3 targets on synthetic |
| **M3** | TGN continuous-time encoder; FastAPI serving | Lead-time improvement demonstrated |
| **M4** | TS chain layer → real data against same schema; backtest on historical incidents | Reproduces a known depeg/liquidation episode |
| **M5** | Dashboard + operator-facing recommendations | Usable advisory product |

---

## 13. Open questions & risks
- **Protocol parameter drift:** slashing fractions, escrow/epoch lengths, and which
  slashing is live change often — must be sourced from current docs/contracts at M4 (see
  §2.1 verification TODO).
- **Real-label scarcity:** large cascades are rare on-chain → heavy reliance on the
  simulator + backtesting; sim-to-real gap is the key research risk.
- **Differentiable-cascade training:** relaxations of discrete propagation can be unstable;
  fallback is score-function / surrogate losses (§8.3).
- **Data freshness vs lead time:** subgraph/RPC latency caps achievable lead time at M4.
- **Cross-protocol identity:** mapping the *same* economic actor across EigenLayer/
  Symbiotic/Karak and LRT wrappers is non-trivial; addressed in [`DATA_SCHEMA.md`](./DATA_SCHEMA.md) ID conventions.
- **Adversarial use:** risk paths could inform an attacker. Access controls on the
  recommendation/path APIs are a product concern, not solved here.

---

## 14. Glossary
- **AVS / Network / DSS** — the service secured by restaked capital (EigenLayer / Symbiotic
  / Karak terms).
- **LRT** — Liquid Restaking Token; a tokenized claim on restaked positions, used as
  collateral elsewhere.
- **Slashing** — penalty burning a portion of an operator's (and delegators') stake for
  misbehaviour.
- **Cascade / contagion** — failure propagating along graph edges (shared security +
  shared collateral).
- **Reflexivity** — liquidations depress price, which triggers more liquidations.
- **Health factor** — collateral-to-debt safety ratio; < 1 ⇒ liquidatable.

---

## 15. References / verification TODOs
- EigenLayer slashing / operator sets / `AllocationManager` — verify current mainnet spec.
- Symbiotic vaults / delegators / slashers / resolvers — verify module behaviour & epochs.
- Karak vaults / operators / DSS slashing — verify current spec (mainnet vs K2 testnet).
- Lending-market liquidation mechanics (Aave/Morpho/Spark/Euler) — verify thresholds/oracles.
- Temporal GNNs: TGN (Rossi et al. 2020), EvolveGCN (Pareja et al. 2020), DySAT (Sankar et
  al. 2020), GraphMixer (Cong et al. 2023), TGAT (Xu et al. 2020).
- Empirical grounding: ezETH depeg (Apr 2024) and similar LRT looping-liquidation episodes.
