# PASE — Canonical Data Schema

**The contract between the TypeScript chain layer and the Python ML core.**
Status: Draft (M0) · See [`DESIGN.md`](./DESIGN.md) · Schema version: `pase.schema/0.6`

This document defines the *only* coupling between the two layers. In **v1** the Python
synthetic simulator writes this schema directly; at **M4** the TS chain layer produces the
identical schema from real on-chain data. Neither side needs to know which producer is
active.

There are three artifacts:

1. **Event log** — append-only, continuous-time source of truth (§3). Stored **per
   scenario**: a shared `base` stream plus one stream per injected-shock scenario (§4.0).
2. **Snapshot tables** — discrete graph states derived from the event log (§4), for
   snapshot-based GNNs.
3. **Scenario manifest** — `scenarios.parquet`, one row per scenario describing its
   trigger and fork point (§4.4).

Format: **Parquet** for tables (columnar, typed, big) and **newline-delimited JSON**
(`.ndjson`) for the event log stream during development. All timestamps are **UTC unix
seconds**; all monetary amounts use the **money object** below.

### Conventions (apply throughout this document)

**Requiredness.** Every field is tagged **(R)** required or **(O)** optional. Producers
MUST emit all (R) fields and MAY omit (O) fields; consumers MUST ignore unknown fields
(forward-compatible — see §6). Where a table or example lists fields without inline tags,
the tag is stated in the prose immediately following it.

**Money object.** A monetary value is `{ "amount": <decimal string>, "unit": <string>,
"value_usd": <float> }` where **`value_usd` is (R)** and **`amount` + `unit` are (O)** —
emit `amount`/`unit` whenever a native-unit amount exists (always for on-chain data;
typically omitted for synthetic data, which models USD directly). `amount` is a base-unit
decimal **string** (e.g. wei), never a float, to avoid precision loss. When `unit` is
`"usd"`, `amount` (if present) equals `value_usd` rendered as a string.

---

## 1. Identity & ID conventions

Every entity has a globally unique, human-readable ID:

```
<protocol>:<type>:<local_id>
```

- `protocol` ∈ `eigen | symb | karak | lend | dex | synth`
- `type`     ∈ `staker | vault | strategy | operator | service | lrt | market | position`
- `local_id` is the on-chain address (lowercased) or, for synthetic data, a stable slug.

Examples:
```
eigen:operator:0x1f9840a85d5af5bf1d1762f925bdaddc4201f984
symb:vault:0x00000000000000000000000000000000000000aa
karak:service:dss-mach
lend:market:aave-v3-weeth
dex:lrt:weeth
synth:operator:op_0042
```

**ID grammar (parsing).** Split on the **first two** colons only —
`protocol, type, local_id = id.split(":", 2)`. `local_id` MAY itself contain `:` and `#`
(e.g. `lend:position:0xabc…#3`, `lend:market:aave-v3-weeth`); only the first two colons are
structural. `protocol` and `type` are drawn from the §2 enums.

**Protocol authority.** An entity's protocol is its **ID prefix**, and this is
authoritative — `nodes.parquet.protocol` is derived from it. The event-envelope `protocol`
(§3.1) is *provenance only*: the producer/source domain that emitted the event. For a
cross-protocol event (e.g. a `collateralize` edge from `dex:lrt:weeth` to `lend:market:…`)
the envelope `protocol` is the emitting connector's domain (here `lend`); each entity's own
protocol is still read from its ID.

**Cross-protocol identity.** The *same* economic actor may appear under multiple protocol
IDs (e.g. one operator on both EigenLayer and Symbiotic; an LRT wrapped across venues). An
optional `entity_cluster_id` groups these. Resolution rules (shared signing key, known
wrapper contracts, governance attestations) live in the normalizer; v1 sets
`entity_cluster_id = id` (no merging) unless the simulator deliberately models a
multi-protocol operator.

---

## 2. Enumerations

```jsonc
// node_type
"staker" | "vault" | "strategy" | "operator" | "service" | "lrt" | "market" | "position"

// edge_type
"delegate"        // staker  -> vault/strategy   (deposit)
"allocate"        // vault/strategy -> operator   (stake delegated)
"secure"          // operator -> service          (opted-in / slashable allocation)
"compose"         // vault -> lrt | lrt -> lrt    (composition/wrapping)
"collateralize"   // lrt -> market               (LRT posted as collateral)
"borrow"          // position -> market          (debt position)
"overlap"         // operator<->operator, service<->service (DERIVED shared-security)

// event_type  (see §3)
"node_upsert" | "edge_upsert" | "edge_remove" |
"feature_update" | "slash" | "liquidation" | "withdrawal_request" | "snapshot_marker"

// node_state (cascade/labels)
"healthy" | "stressed" | "failed"

// protocol  (event-envelope provenance / producer domain; an entity's own protocol is read from its ID — see §1)
"eigen" | "symb" | "karak" | "lend" | "dex" | "synth"

// cadence  (snapshot_marker — the rule used to cut snapshot boundaries)
"block" | "step" | "epoch" | "day"
```

---

## 3. Event log (source of truth)

Append-only stream, ordered by `(block, log_index)` then `ts`. One JSON object per line.

### 3.1 Envelope (all events)
```jsonc
{
  "schema": "pase.schema/0.6",
  "event_type": "feature_update",       // see enum
  "ts": 1750665600,                      // UTC unix seconds
  "block": 22014567,                     // chain block height (synth: logical step)
  "log_index": 3,                        // tie-break within a block
  "protocol": "eigen",
  "payload": { /* event-specific, below */ }
}
```

All envelope fields are **(R)** except `log_index` **(O, default `0`)**. `protocol` here is
*provenance* (the producer/source domain), not the entities' protocol — see §1.

### 3.2 `node_upsert`
Create or update *static/semi-static* node attributes (identity, type, immutable params).
```jsonc
{
  "id": "eigen:operator:0x1f98...f984",
  "node_type": "operator",
  "entity_cluster_id": "eigen:operator:0x1f98...f984",
  "static": {
    "label": "Operator Alpha",
    "collateral_asset": null,            // for vault/strategy/lrt
    "liquidation_threshold": null,       // for market (semi-static)
    "created_block": 21000000
  }
}
```
`id` **(R)**, `node_type` **(R)**; `entity_cluster_id` **(O, default = `id`)**; `static`
**(O)** map whose **required keys depend on `node_type`** per the table below.

**Required `static` fields by node type** (`label` and `created_block` are always (O); any
key not listed is (O)):

| node_type | required `static` keys | meaning |
|---|---|---|
| `market` | `liquidation_threshold` [0..1], `liquidation_bonus` [0..1], `close_factor` [0..1], `oracle` (object) | LT = collateral factor at which health factor = 1; bonus = liquidator's discount on seized collateral; close_factor = max fraction of a position's debt repayable per liquidation call; **`oracle`** = the lending oracle's reported price for `L` (DESIGN §7.6b) — `{ "kind": "nav_dev"\|"nav"\|"spot"\|"ema"\|"twap", "dev_cap": <δ_max, nav_dev>, "window": <int steps, ema/twap counterfactuals only>, "cap_to_nav": <bool> }`. Default **`nav_dev`**: a fundamental/NAV feed that tracks spot only down to a bounded deviation floor `ν_L − dev_cap`, then **decouples** (`ema`/`twap`-of-spot are retained only as counterfactuals). It is a **function, not a label**: the spot↔oracle gap is what bounds the cascade. |
| `vault` / `strategy` / `lrt` | `collateral_asset` (string) | underlying asset symbol |
| all others | — | only the (O) common keys |

> These market params are exactly what a `liquidation` event (§3.5) needs (seized collateral
> vs. debt repaid), and `oracle` is what makes liquidations key off a *fundamental/NAV-based*
> price (decoupled from spot, bounded deviation) rather than spot. The per-step liquidation
> accounting and the oracle model are specified in **DESIGN §7.6** — the schema guarantees the
> params are present and typed.

### 3.3 `edge_upsert` / `edge_remove`
```jsonc
// edge_upsert
{
  "src": "symb:vault:0x..aa",
  "dst": "symb:operator:0x..bb",
  "edge_type": "allocate",
  "weight": { "amount": "1250000000000000000000", "unit": "wei", "value_usd": 4012500.0 }
}
// edge_remove
{ "src": "symb:vault:0x..aa", "dst": "symb:operator:0x..bb", "edge_type": "allocate" }
```
`src`, `dst`, `edge_type` **(R)**. `weight` is **(O)** for purely structural edges
(`overlap`); for value-bearing edges its **`value_usd` is (R)** (money object, §Conventions).
Edges are keyed by **(`src`, `dst`, `edge_type`)** — at most one such edge exists at a time;
`edge_upsert` creates/replaces it and `edge_remove` deletes it. Different edge *types*
between the same pair coexist (the graph is a multigraph over `edge_type`).

### 3.4 `feature_update`
Time-varying numeric features for a node. Sparse — only changed fields.
```jsonc
{
  "id": "dex:lrt:weeth",
  "features": {
    "nav": 1.0000,
    "market_price": 0.9831,
    "peg_deviation": -0.0169,            // (price - nav)/nav
    "dex_liquidity_usd": 7400000.0,
    "redemption_backlog_usd": 1200000.0
  }
}
```
`id` **(R)** and a non-empty `features` map **(R)**; keys MUST be drawn from §5, values are
floats, and only changed keys appear (sparse). Resolution into a full per-node vector and
the forward-fill imputation rule are defined in §5. Canonical feature keys per node type
are listed in §5.

### 3.5 Domain events
```jsonc
// slash  (the trigger)
{ "operator": "eigen:operator:0x1f98...f984",
  "service": "eigen:service:avs-eoracle",
  "slashed": { "amount": "5000...0", "unit": "wei", "value_usd": 1600000.0 },
  "fraction": 0.05, "reason": "double_sign" }

// liquidation
{ "position": "lend:position:0xabc...#3", "market": "lend:market:aave-v3-weeth",
  "collateral_asset": "dex:lrt:weeth",
  "seized": { "amount": "320...0", "unit": "wei", "value_usd": 410000.0 },
  "repaid_usd": 395000.0, "price_impact": -0.004 }

// withdrawal_request
{ "src": "synth:staker:s_17", "vault": "symb:vault:0x..aa",
  "amount": { "value_usd": 900000.0, "unit": "usd" }, "queue_position": 42 }
```
**Requiredness.** `slash`: `operator`, `service`, `slashed` (money obj), `fraction` **(R)**;
`reason` **(O)**. `liquidation`: `position`, `market`, `collateral_asset`, `seized` (money
obj), `repaid_usd` **(R)**; `price_impact` **(O)** — both `seized` (collateral value
force-sold) and `repaid_usd` (debt cleared) are required because `cascade_size_usd` is
defined from `seized` (§4.3). `withdrawal_request`: `src`, `vault`, `amount` (money obj)
**(R)**; `queue_position` **(O)**.

### 3.6 `snapshot_marker`
Delimits a discrete snapshot boundary so the builder can cut snapshot tables
deterministically.
```jsonc
{ "snapshot_id": 128, "ts": 1750665600, "block": 22014567,
  "cadence": "epoch", "note": "symbiotic epoch close" }
```
`snapshot_id`, `ts`, `block`, `cadence` **(R)**; `note` **(O)**. `cadence` ∈ §2 enum.

---

## 4. Snapshot tables (derived)

Materialized by the Python graph builder from the event log. Parquet, partitioned by
**`(scenario_id, snapshot_id)`**.

### 4.0 Scenario / partition model

The dataset is **one shared shock-free world line plus many forked counterfactuals** — this
lets N scenarios' divergent trajectories and labels coexist without re-storing the shared
history.

- **`base`** — a reserved `scenario_id` holding the **shock-free counterfactual over the
  full horizon** (snapshots `0..N`): the topology and baseline feature dynamics in the world
  where **no slash is ever injected**. (Earlier drafts said "pre-trigger" — that was a
  misnomer; `base` does **not** stop at any trigger, it is the complete no-shock timeline.)
  Stored as `data/events/base.ndjson` and the `scenario_id = "base"` partitions.
- **scenario `<sid>`** — one injected-shock trajectory that **forks off `base`** at
  `fork_snapshot_id` (declared in §4.4). Its event stream `data/events/<sid>.ndjson` carries
  **only the post-fork divergence**: the `slash` trigger plus the `feature_update` /
  `liquidation` / `withdrawal_request` / `edge_upsert` / `edge_remove` events the cascade
  produces. Scenarios do **not** emit `snapshot_marker`s.

**Shared snapshot clock.** There is one global, **contiguous** integer snapshot axis
`0,1,…,N`, defined solely by `base`'s `snapshot_marker`s. Every scenario reuses it — this is
why `time_to_fail = snapshot_id − fork_snapshot_id` (§4.3) is well-defined and why
`snapshot_id ≥ fork_snapshot_id` partitions a scenario cleanly.

**Event-boundary cut (precise).** Let `B = (block, log_index)` of `base`'s `snapshot_marker`
whose `snapshot_id == fork_snapshot_id`. Then:
- the **base prefix** = all `base` events with `(block, log_index) ≤ B`;
- every scenario event MUST have `(block, log_index) > B` (strictly), and scenarios live on
  the **same block/step axis** as `base`, so `base_prefix ++ <sid>` is itself a single,
  correctly `(block, log_index)`-ordered log;
- to materialize scenario `<sid>` at snapshot `t (≥ fork)`, the builder replays `base_prefix`
  then all `<sid>` events with `(block, log_index) ≤ B_t`, where `B_t` is the
  `(block, log_index)` of `base`'s `snapshot_marker` for `snapshot_id == t`; it then resolves
  state per §5 (node features) and §4.2 (edges).

**Storage decision — FULL materialization (not deltas).** For every `snapshot_id ≥ fork`, a
scenario partition stores a **complete** snapshot: a row for **every** node and **every**
edge present at that snapshot, not only those that diverged from `base`. The row duplication
is deliberate. Rationale:
- **Consumer is merge-free.** Reading scenario `<sid>` at snapshot `t` is exactly one
  partition — `base` if `t < fork`, else `<sid>` — and one `(scenario_id, snapshot_id)`
  yields one full `HeteroData`. No per-node fallback, no reach-back to the fork snapshot.
- **Builder is replay-then-dump.** Resolve the whole state at each marker and write it; no
  diffing against `base`, no "what counts as changed" rule.
- The only thing not re-stored is the **pre-fork** history (`t < fork`), read from `base`.
  Post-fork, full snapshots win because correctness/simplicity on both sides beats disk:
  this is synthetic data, Parquet dictionary/RLE-compresses the mostly-static columns hard,
  and partition pruning keeps reads fast.

> **Post-fork inheritance policy — RESOLVED: FREEZE (Decision 5A).** For a node/edge a
> scenario's stream **never** touches after the fork, its fully-stored post-fork row carries
> the **fork-snapshot value, frozen** for the whole acute window — it does **not** follow
> `base`'s post-fork drift. Justification: the acute slash→depeg→liquidation cascade resolves
> in ~20 min (DESIGN §5, §7.7), over which baseline drift is negligible, and freezing makes
> every post-fork change causally attributable to the cascade (clean labels). This is the
> policy referenced by the §5 node-feature fallback and the §4.2 edge fallback.

**Worked example — two forks (A@30, B@60).** Shared clock `0..N`. Scenario **A** slashes
`synth:operator:op_1` at snapshot 30; **B** slashes `synth:operator:op_2` at 60. `op_2`,
`synth:vault:v_1`, and the edge `v_1→op_1` are untouched by A. (`features` abbreviated;
illustrative values; `state`/diverged numbers come from the cascade engine, DESIGN §7.)

`scenarios.parquet`

| scenario_id | fork_snapshot_id | trigger |
|---|---|---|
| `base` | -1 | (null) |
| `A` | 30 | `synth:operator:op_1` |
| `B` | 60 | `synth:operator:op_2` |

`nodes.parquet` (selected rows)

| scenario_id | snapshot_id | id | state | features (abbrev.) |
|---|---|---|---|---|
| base | 29 | `dex:lrt:xeth` | healthy | `peg_deviation=0.000` |
| base | 30 | `dex:lrt:xeth` | healthy | `peg_deviation=0.000` |
| base | 45 | `dex:lrt:xeth` | healthy | `peg_deviation=0.000` |
| base | 30 | `synth:operator:op_1` | healthy | `slashable_usd=5.0e6` |
| A | 30 | `synth:operator:op_1` | stressed | `slashable_usd=4.7e6` *(post-slash)* |
| A | 30 | `dex:lrt:xeth` | stressed | `peg_deviation=-0.041` *(diverged)* |
| A | 31 | `lend:position:p_7` | failed | `health_factor=0.92` *(diverged)* |
| A | 30 | `synth:operator:op_2` | healthy | untouched → **frozen** at its fork (snapshot-30 base) value (§4.0) |
| A | 45 | `synth:operator:op_2` | healthy | untouched → **frozen** at the same fork value (no drift) |
| B | 60 | `synth:operator:op_2` | stressed | `slashable_usd=…` *(post-slash)* |

No `A` rows exist for `snapshot_id < 30`; no `B` rows for `snapshot_id < 60` (both inherit
`base` there).

`edges.parquet` (selected)

| scenario_id | snapshot_id | src → dst | edge_type | weight_usd |
|---|---|---|---|---|
| base | 30 | `dex:lrt:xeth → lend:market:m1` | collateralize | 1_000_000 |
| A | 30 | `dex:lrt:xeth → lend:market:m1` | collateralize | 760_000 *(diverged)* |
| A | 30 | `synth:vault:v_1 → synth:operator:op_1` | allocate | untouched → **frozen** at fork value (§4.0) |

**Reads that fall out of this (all merge-free):**
- A @ `t=20` → `base` partition (`20 < 30`) = shock-free world.
- A @ `t=45` → `A` partition (`45 ≥ 30`).
- B @ `t=45` → `base` partition (`45 < 60`); B hasn't forked yet.
- B @ `t=70` → `B` partition.

### 4.1 `nodes.parquet`
| column | type | notes |
|---|---|---|
| `scenario_id` | string | partition key; `"base"` or a scenario id (§4.0) |
| `snapshot_id` | int32 | partition key; a scenario stores a **full** snapshot (every node) for each `snapshot_id ≥ fork_snapshot_id` (§4.0 full materialization); earlier snapshots are not stored — read from `base` |
| `id` | string | canonical ID |
| `node_type` | string (enum) | |
| `protocol` | string (enum) | **derived from the ID prefix** (§1 Protocol authority) |
| `entity_cluster_id` | string | cross-protocol grouping |
| `features` | map<string,double> | resolved (forward-filled) feature vector at this snapshot, in this scenario (§5) |
| `state` | string (enum) | the entity's **realized** state in *this scenario* at *this snapshot* (healthy/stressed/failed) |
| `ts` | int64 | snapshot timestamp |

### 4.2 `edges.parquet`
| column | type | notes |
|---|---|---|
| `scenario_id` | string | partition key (§4.0) |
| `snapshot_id` | int32 | partition key |
| `src` / `dst` | string | canonical IDs |
| `edge_type` | string (enum) | `overlap` edges are derived by the builder (DESIGN §5); all others come from the event log |
| `weight_usd` | double | resolved USD weight (`0` / null for structural-only edges) |
| `attrs` | map<string,double> | e.g. `p_transmit` once learned |

**Edge-state resolution rule (builder; parallel to the §5 node-feature rule).** An edge
`(src, dst, edge_type)` **exists** at snapshot `t` iff its most recent `edge_upsert` /
`edge_remove` at or before `t` is an `edge_upsert`; its `weight_usd` is that upsert's
`value_usd` (structural-only edges carry `0`/null), and `edge_remove` deletes it. "Most
recent" is evaluated over the scenario's resolved stream (`base_prefix ++ <sid>`, §4.0). For
an edge a scenario never touches **after the fork**, its weight and existence are **frozen at
the fork-snapshot value** (the resolved FREEZE policy, §4.0; Decision 5A). Derived
`overlap` edges are **recomputed** by the builder from the then-current graph at each
snapshot (they are not event-sourced).

### 4.3 `labels.parquet` (supervision; synthetic)

One row per **(`scenario_id`, entity `id`)**, derived from that scenario's realized
trajectory in `nodes.parquet`.

| column | type | notes |
|---|---|---|
| `scenario_id` | string | FK → §4.4; matches the `nodes`/`edges` partition |
| `id` | string | entity |
| `failed` | bool | **true iff** the entity's `state` reaches `failed` in `nodes.parquet` for this scenario at any `snapshot_id ≥ fork_snapshot_id` |
| `time_to_fail` | int32 | `(first snapshot_id with state == failed) − fork_snapshot_id`, in snapshot steps; `-1` if it never fails |
| `cascade_size_usd` | double | scenario-level outcome (defined below); identical on every row of the scenario |
| `n_failed_nodes` | int32 | scenario-level count of entities that reached `failed`; identical per scenario |

The triggering operator/service is **not** repeated here — it lives once per scenario in
the manifest (§4.4), joined on `scenario_id`.

**`cascade_size_usd` — definition.** The **sum of `seized.value_usd` over all
`liquidation` events in the scenario's event stream** (total collateral value force-sold).
This is the one consistently USD-denominated outcome and is the basis of the "liquidated
value" success metric in DESIGN §3. Notes:
- `repaid_usd` is **not** summed (it would double-count debt against collateral).
- Non-position failures (an operator/vault/LRT reaching `failed`) do **not** add to this
  figure — they are captured per entity by `failed`/`time_to_fail` and in aggregate by
  `n_failed_nodes`.

### 4.4 `scenarios.parquet` (manifest)

One row per scenario, including the reserved `base`.

| column | type | notes |
|---|---|---|
| `scenario_id` | string | PK; `"base"` is reserved |
| `fork_snapshot_id` | int32 | snapshot at which the shock is injected (`base`: `-1`) |
| `trigger` | string | triggering operator/service ID (`base`: null) |
| `slash_fraction` | double | injected severity (`base`: null) |
| `preset` | string | `calm` / `fragile` / `crisis` (DESIGN §6.6) |
| `regime_id` | string | which regime-grid cell this scenario belongs to (DESIGN §6.5); for M2 train/test splits by regime |
| `params` | map<string,double> | the **full perturbed knob vector** for this scenario (DESIGN §6.6) — lets M2 split by regime and reproduce exactly |
| `sampling_weight` | double | `1/P(selected)` from stratified trigger sampling (DESIGN §6.5); use to unbias eval metrics |
| `seed` | int64 | RNG seed — full reproducibility of the scenario |
| `n_snapshots` | int32 | trajectory length (snapshots) |

---

## 5. Canonical feature keys by node type

> Units in brackets. `*` = primary signal for cascade risk. These are the **dynamic**
> features resolved into `nodes.parquet.features`; **semi-static** params (a market's
> `liquidation_threshold` / `liquidation_bonus` / `close_factor`, a vault/LRT's
> `collateral_asset`) live in `node_upsert.static` (§3.2), **not** here.
>
> **Resolution & imputation rule (builder).** A node's feature value at snapshot `t` is the
> **most recent** value set for that node at or before `t` (forward-fill; never across node
> identities). Over the scenario's own post-fork events and the shared pre-fork history this
> is unambiguous. For a feature the scenario **never re-sets after the fork**, the value is
> **frozen at the fork-snapshot value** (the resolved FREEZE policy, §4.0; Decision 5A) — it
> does not follow `base`'s post-fork drift. A feature **never observed anywhere** for a node is filled `0.0`
> with a companion flag `<feature>__seen = 0.0` (`1.0` when a real value exists) so the model
> can tell a true zero from a missing value.

```jsonc
"staker":   { "deposited_usd": "[usd]", "n_delegations": "[count]", "is_looping": "[0/1]" }

"vault" / "strategy": {
  "tvl_usd": "[usd]", "utilization": "[0..1]",
  "withdrawal_queue_usd": "[usd]*", "epoch_phase": "[0..1]" }

"operator": {
  "delegated_usd": "[usd]", "n_services": "[count]*",
  "concentration_hhi": "[0..1]*", "hist_slash_count": "[count]",
  "slashable_usd": "[usd]*" }

"service": {
  "n_operators": "[count]", "stake_redundancy": "[ratio]",
  "slash_severity": "[0..1]*" }

"lrt": {
  "nav": "[ratio]", "market_price": "[ratio]",
  "peg_deviation": "[signed ratio]*", "dex_liquidity_usd": "[usd]*",
  "redemption_backlog_usd": "[usd]*" }

"market": {  // liquidation params + `oracle` config are semi-static → node_upsert.static (§3.2)
  "total_collateral_usd": "[usd]", "borrow_utilization": "[0..1]",
  "oracle_price": "[ratio]*",   // lending oracle's reported price of collateral; via the market's `oracle` (nav_dev; DESIGN §7.6b)
  "oracle_lag_blocks": "[count]" }

"position": {
  "collateral_usd": "[usd]", "debt_usd": "[usd]",
  "health_factor": "[ratio]*", "looping_depth": "[count]" }
```

---

## 6. Versioning & validation
- **Current version: `pase.schema/0.6`.** 0.6: `market.oracle` re-modeled to **`nav_dev`**
  (fundamental/NAV feed with a bounded deviation `dev_cap = δ_max`, decoupled from spot) per
  the M4a ezETH finding (§3.2; DESIGN §7.6b). The oracle object's `window` (ema/twap lag) is
  superseded by `dev_cap` for the default `nav_dev` kind; `ema`/`twap` retained as counterfactuals.
- 0.5 (additive): `scenarios.parquet` gains
  `regime_id`, `params` (full perturbed knob vector), and `sampling_weight` (§4.4) to support
  the §6 data-generating process — M2 regime train/test splits and unbiased eval.
- 0.4 (additive; supports the now-specified cascade
  equations, DESIGN §7): added the `market.oracle` smoothing function to `static` (§3.2) and
  `market.oracle_price` to features (§5); resolved the post-fork inheritance policy to
  **FREEZE** (§4.0, §4.2, §5; Decision 5A).
- 0.3 (derived-table semantics; **no** event-wire
  change): `base` redefined as the full-horizon **shock-free counterfactual** + explicit
  shared snapshot clock (§4.0); the **full-materialization** storage decision for scenario
  partitions (§4.0, §4.1); the precise **event-boundary cut** (§4.0); the **edge-state
  resolution rule** (§4.2); and the open `TODO(post-fork-inheritance-policy)` marker
  (referenced by §4.2 and §5). 0.2 had added: field requiredness tags and the money object
  (§Conventions); ID grammar + protocol authority (§1); `cadence` enum (§2); market
  liquidation params in `static` (§3.2); the feature imputation rule (§5); and the
  scenario/partition model + `scenarios.parquet` manifest (§4.0, §4.4).
- `schema` string (`pase.schema/<major.minor>`) on every event; consumers reject unknown
  **major**, tolerate unknown **minor** (forward-compatible additive fields).
- A JSON Schema (`schemas/event.schema.json`) and a Python `pydantic`/`pandera` validator
  gate both producers in CI — the synthetic simulator and the TS normalizer must both pass
  the *same* validation suite. This is what guarantees the v1→real-data swap is seamless.
- Golden fixtures: a tiny hand-written event log + expected snapshot tables, checked into
  `tests/`, so any schema change is caught.

---

## 7. Worked mini-example (synthetic)

A 3-node fragment: one staker loops into a vault → LRT → posts as collateral; a slash
depegs the LRT and liquidates the position. This is a single **scenario** stream (it
contains the `slash` trigger and its consequences); the `base` stream would hold the shared
prefix up to the fork, without the slash.

```ndjson
{"schema":"pase.schema/0.6","event_type":"node_upsert","ts":1750665600,"block":1,"log_index":0,"protocol":"synth","payload":{"id":"synth:operator:op_1","node_type":"operator","entity_cluster_id":"synth:operator:op_1","static":{"label":"Op1"}}}
{"schema":"pase.schema/0.6","event_type":"node_upsert","ts":1750665600,"block":1,"log_index":1,"protocol":"synth","payload":{"id":"dex:lrt:xeth","node_type":"lrt","entity_cluster_id":"dex:lrt:xeth","static":{"collateral_asset":"eth"}}}
{"schema":"pase.schema/0.6","event_type":"edge_upsert","ts":1750665600,"block":1,"log_index":2,"protocol":"synth","payload":{"src":"dex:lrt:xeth","dst":"lend:market:m1","edge_type":"collateralize","weight":{"value_usd":1000000.0,"unit":"usd"}}}
{"schema":"pase.schema/0.6","event_type":"slash","ts":1750669200,"block":50,"log_index":0,"protocol":"synth","payload":{"operator":"synth:operator:op_1","service":"synth:service:svc_1","slashed":{"value_usd":300000.0,"unit":"usd"},"fraction":0.06,"reason":"sim"}}
{"schema":"pase.schema/0.6","event_type":"feature_update","ts":1750669260,"block":51,"log_index":0,"protocol":"synth","payload":{"id":"dex:lrt:xeth","features":{"peg_deviation":-0.041,"dex_liquidity_usd":500000.0}}}
{"schema":"pase.schema/0.6","event_type":"liquidation","ts":1750669320,"block":52,"log_index":0,"protocol":"synth","payload":{"position":"lend:position:p_7","market":"lend:market:m1","collateral_asset":"dex:lrt:xeth","seized":{"value_usd":250000.0,"unit":"usd"},"repaid_usd":240000.0,"price_impact":-0.012}}
{"schema":"pase.schema/0.6","event_type":"snapshot_marker","ts":1750669380,"block":53,"log_index":0,"protocol":"synth","payload":{"snapshot_id":1,"ts":1750669380,"block":53,"cadence":"step"}}
```
