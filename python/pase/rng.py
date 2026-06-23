"""Distribution samplers and weighted selection (stdlib `random` only)."""
from __future__ import annotations

import math
import random


class RNG:
    def __init__(self, seed: int):
        self.r = random.Random(seed)

    def pareto(self, alpha: float) -> float:
        # Python's paretovariate returns values >= 1 (x_min = 1), per DESIGN §6.1.
        return self.r.paretovariate(alpha)

    def lognormal(self, log_median: float, sigma: float) -> float:
        return math.exp(self.r.normalvariate(log_median, sigma))

    def beta_mean_conc(self, mean: float, conc: float) -> float:
        # Beta via (mean, concentration): a = mean*conc, b = (1-mean)*conc  (DESIGN §6.7 rule 4).
        mean = min(max(mean, 1e-6), 1 - 1e-6)
        a = max(1e-6, mean * conc)
        b = max(1e-6, (1.0 - mean) * conc)
        return self.r.betavariate(a, b)

    def normal(self, mu: float, sigma: float) -> float:
        return self.r.normalvariate(mu, sigma)

    def uniform(self, a: float, b: float) -> float:
        return self.r.uniform(a, b)

    def randint(self, a: int, b: int) -> int:
        return self.r.randint(a, b)

    def random(self) -> float:
        return self.r.random()

    def bernoulli(self, p: float) -> bool:
        return self.r.random() < p

    def dirichlet(self, alphas):
        gs = [self.r.gammavariate(max(1e-6, a), 1.0) for a in alphas]
        s = sum(gs) or 1.0
        return [g / s for g in gs]

    def categorical(self, probs) -> int:
        x = self.r.random()
        c = 0.0
        for i, p in enumerate(probs):
            c += p
            if x <= c:
                return i
        return len(probs) - 1

    def poisson(self, lam: float) -> int:
        if lam <= 0:
            return 0
        # Knuth
        L = math.exp(-lam)
        k = 0
        p = 1.0
        while True:
            k += 1
            p *= self.r.random()
            if p <= L:
                return k - 1

    def sample_without_replacement_weighted(self, items, weights, m: int):
        """Multinomial WITHOUT replacement, prob proportional to weight; take-all if
        fewer than m candidates (DESIGN §6.7 rule 3)."""
        items = list(items)
        weights = [max(0.0, float(w)) for w in weights]
        m = min(m, len(items))
        chosen = []
        for _ in range(m):
            tot = sum(weights)
            if tot <= 0:
                idx = self.r.randrange(len(items))
            else:
                idx = self.r.choices(range(len(items)), weights=weights, k=1)[0]
            chosen.append(items.pop(idx))
            weights.pop(idx)
        return chosen
