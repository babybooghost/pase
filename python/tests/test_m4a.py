"""M4a: the §7 liquidation mechanism reproduces the real ezETH cutoff from PUBLIC inputs."""
from __future__ import annotations

from pase.m4a import cutoff_leverage


def test_cutoff_consistency_with_real_ezeth():
    # PUBLIC: Redstone oracle low 0.93; Gearbox LT in [0.88, 0.92]; observed cutoff ~5-6x.
    for lt in (0.88, 0.90, 0.92):
        cut = cutoff_leverage(0.93, lt)
        assert 4.5 <= cut <= 7.0, (lt, cut)        # lands on the observed ~5-6x band


def test_spot_as_oracle_is_all_or_nothing():
    # had the oracle tracked spot (0.27), the cutoff collapses toward ~1x = everyone.
    assert cutoff_leverage(0.27, 0.90) < 1.5
