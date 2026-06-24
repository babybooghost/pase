"""GNN unit acceptance: trains end-to-end, no leakage, beats the §7 baseline out-of-regime."""
from __future__ import annotations

from pase.gnn import train_and_eval


def test_gnn_runs_no_leakage_beats_baseline_out_of_regime():
    rep = train_and_eval(seeds_train=14, seeds_eval=6, epochs=15, verbose=False)
    # (1) runs end-to-end with data in every split
    assert rep["counts"]["train"] > 0
    assert rep["counts"]["in_regime"] > 0 and rep["counts"]["out_of_regime"] > 0
    # no leakage (regimes/scenarios/params disjoint across splits)
    assert rep["leakage"] == [], rep["leakage"]
    # (3) GNN-parameterized beats the nominal §7 baseline OUT-OF-REGIME
    gnn = rep["out_of_regime"]["gnn"]
    base = rep["out_of_regime"]["baseline"]
    assert gnn["brier"] <= base["brier"] + 1e-6                 # better calibrated
    assert gnn["spearman_size"] >= base["spearman_size"] - 1e-6  # >= on size ranking
