"""Knob tables as typed presets.

Encodes DESIGN.md §6.6 (generator) + §7.10 (cascade engine) directly, so the
boundedness/acceptance checks are runnable straight from the spec. Pure stdlib.

Presets:
- calm    : benign — deep liquidity, low leverage/overlap, fat buffers -> ~no cascade.
- fragile : moderate — bounded cascade.
- crisis  : thin liquidity, high overlap/leverage, lagged oracle -> a BOUNDED depeg
            that liquidates only the high-u_p tail (the ezETH chain), NOT all-or-nothing.
            (Set oracle_kind='spot' to collapse to all-or-nothing — the knob that proves
            the spot/oracle distinction is load-bearing; DESIGN §7.9.)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

PROTOCOLS = ("eigen", "symb", "karak")


@dataclass(frozen=True)
class Knobs:
    # ---- scale & node-count ratios (DESIGN §6.2, §6.6) ----
    n_operators: int = 200
    sigma_count: float = 0.0
    r_svc: float = 0.20
    r_vault: float = 1.0
    r_staker: float = 20.0
    r_lrt: float = 0.05
    r_mkt: float = 0.10
    usd_per_size: float = 1_000_000.0
    # ---- sizes (§6.1) ----
    alpha_size: float = 1.5          # Pareto tail (smaller = heavier = more concentration)
    # ---- degrees / allocation (§6.3) ----
    m_del: int = 2
    m_alloc: int = 3
    m_sec: int = 3
    alloc_frac: float = 1.0
    sigma_slashable: float = 1.0
    # ---- collateral-layer overlap (§6.3=B) ----
    overlap: float = 0.30
    # ---- protocol overlays (§6.4=C) ----
    protocol_mean: tuple = (0.55, 0.30, 0.15)   # (eigen, symb, karak)
    protocol_c: float = 5.0
    slash_severity_mult: dict = field(
        default_factory=lambda: {"eigen": 1.0, "symb": 0.6, "karak": 1.2})
    oracle_kind_by_flavor: dict = field(
        default_factory=lambda: {"eigen": "nav_dev", "symb": "nav_dev", "karak": "nav_dev"})
    # ---- leverage (§6.5=B looper mixture) ----
    p_loop: float = 0.25
    lev_med: float = 3.0
    sigma_lev: float = 0.5
    # ---- target-utilization / initial HF (§6.6=C, leverage-coupled) ----
    mu_u0: float = 0.60
    rho_u: float = 0.10
    phi_u: float = 8.0
    # ---- pre-fork baseline dynamics (§6.7=C, OU on peg only) ----
    theta_peg: float = 0.5
    sigma_peg: float = 0.002
    lambda_jump: float = 0.0
    jump_J: float = 0.0
    liq_frac: float = 0.10           # DEX depth as a fraction of LRT backing B_L (scale-invariant)
    liq_scale: float = 5_000_000.0   # absolute fallback (demo uses explicit liquidity)
    sigma_liq: float = 0.7
    # ---- market liquidation params (§6.6) ----
    LT_m: float = 0.85               # load-bearing for liq DEPTH; cancels only at first-crossing
    bonus_m: float = 0.075
    close_factor_m: float = 0.50
    # ---- time base (§6.8=A unified clock) ----
    N_calm: int = 100
    fork_min: int = 20
    # ---- slash severity family (§6.6) ----
    slash_sev_log_median: float = math.log(0.05)
    slash_sev_log_sigma: float = 0.6
    # ---- scenario sampling (§6.9) ----
    tau: float = 1.0                 # stratified trigger ∝ slashable_usd^tau
    # ---- cascade engine (§7.10) ----
    alpha_tau: float = 3.0           # transmission steepness p_e = 1-exp(-alpha*w/W_v)
    theta_S: float = 0.5
    theta_F: float = 1.0
    kappa_vault: float = 0.5
    kappa_mkt: float = 0.5
    delta_L: float = 0.02
    eta: float = 1.0                 # price impact: lambda_L = eta * dex_liquidity_usd
    phi_impulse: float = 1.0         # Q_L(0) = phi * loss_attr_L
    oracle_dev_cap: float = 0.10     # nav_dev: bounded deviation δ_max below NAV (§7.6b); decoupling cap
    oracle_cap_to_nav: bool = True
    oracle_eps: float = 1e-6         # §7.9 fixed-point oracle-convergence tol (M2 range [1e-7,1e-4])
    k_max: int = 100
    R: int = 256
    preset_name: str = "default"


def calm() -> Knobs:
    return replace(
        Knobs(), preset_name="calm",
        overlap=0.05, p_loop=0.08, lev_med=2.0, sigma_lev=0.30,
        mu_u0=0.45, rho_u=0.05, liq_frac=0.40, sigma_liq=0.40,
        oracle_dev_cap=0.03, slash_sev_log_median=math.log(0.02))


def fragile() -> Knobs:
    return replace(
        Knobs(), preset_name="fragile",
        overlap=0.40, p_loop=0.25, lev_med=3.0, sigma_lev=0.50,
        mu_u0=0.60, rho_u=0.14, phi_u=7.0, liq_frac=0.12, sigma_liq=0.60,
        oracle_dev_cap=0.18, slash_sev_log_median=math.log(0.08), m_alloc=2)


def crisis() -> Knobs:
    # thin liquidity (big depeg) + DECOUPLED oracle (small bounded deviation δ_max, nav_dev)
    # + concentration (small n / high overlap / low m_alloc) -> a meaningful NAV drop and a
    # BOUNDED high-u_p-tail liquidation, NOT all-or-nothing.
    return replace(
        Knobs(), preset_name="crisis",
        n_operators=80, overlap=0.70, m_alloc=2, p_loop=0.40, lev_med=4.0, sigma_lev=0.70,
        mu_u0=0.64, rho_u=0.20, phi_u=6.0, liq_frac=0.05, sigma_liq=0.80,
        oracle_dev_cap=0.10, slash_sev_log_median=math.log(0.12))


PRESETS = {"calm": calm, "fragile": fragile, "crisis": crisis}


def get_preset(name: str) -> Knobs:
    if name not in PRESETS:
        raise SystemExit(f"unknown preset {name!r}; choose from {sorted(PRESETS)}")
    return PRESETS[name]()
