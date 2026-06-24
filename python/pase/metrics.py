"""Eval metrics (numpy only): AUC-PR (average precision), Spearman, Brier."""
from __future__ import annotations


def auc_pr(scores, labels) -> float:
    """Average precision = area under precision-recall (handles rare positives, §3)."""
    pairs = sorted(zip(scores, labels), key=lambda t: -t[0])
    P = sum(labels)
    if P == 0:
        return float("nan")
    tp = fp = 0
    ap = 0.0
    prev_recall = 0.0
    for _, y in pairs:
        if y:
            tp += 1
        else:
            fp += 1
        recall = tp / P
        precision = tp / (tp + fp)
        ap += precision * (recall - prev_recall)
        prev_recall = recall
    return ap


def _rank(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(a, b) -> float:
    if len(a) < 2:
        return float("nan")
    ra, rb = _rank(a), _rank(b)
    n = len(a)
    ma = sum(ra) / n; mb = sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    da = sum((x - ma) ** 2 for x in ra) ** 0.5
    db = sum((y - mb) ** 2 for y in rb) ** 0.5
    return num / (da * db) if da and db else float("nan")


def brier(scores, labels) -> float:
    n = len(labels)
    return sum((p - y) ** 2 for p, y in zip(scores, labels)) / n if n else float("nan")
