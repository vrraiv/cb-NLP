"""Ordered logit by maximum likelihood, for outcomes ``0 < 1 < ... < K-1``.

    P(y <= k | x) = F(theta_k - x'beta),   k = 0, ..., K-2,   F(a) = 1 / (1 + exp(-a))

so ``P(y = k) = F(theta_k - x'beta) - F(theta_{k-1} - x'beta)``, with ``F(theta_{-1}) = 0`` and
``F(theta_{K-1}) = 1``. A positive ``beta_j`` moves probability toward the higher outcomes. The
cut points are kept in order by fitting ``theta_0`` and the logs of the gaps between them.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


@dataclass
class Fit:
    beta: np.ndarray
    cuts: np.ndarray
    nll: float
    converged: bool


def _cuts(free: np.ndarray) -> np.ndarray:
    return free[0] + np.concatenate([[0.0], np.cumsum(np.exp(free[1:]))])


def probabilities(x: np.ndarray, beta: np.ndarray, cuts: np.ndarray) -> np.ndarray:
    """``(n, K)`` probabilities of each outcome."""
    eta = np.asarray(x, dtype=float) @ beta
    below = expit(cuts[None, :] - eta[:, None])  # P(y <= k), k = 0..K-2
    upper = np.hstack([below, np.ones((len(eta), 1))])
    lower = np.hstack([np.zeros((len(eta), 1)), below])
    return np.clip(upper - lower, 1e-12, 1.0)


def objective(params: np.ndarray, x: np.ndarray, y: np.ndarray, ridge: float = 0.0):
    """Mean negative log-likelihood (plus ``ridge * |beta|^2 / n``) and its gradient, in the
    free parameters ``(beta, theta_0, log gaps)``.

    With ``a_k = theta_k - x'beta``, ``f = F(1 - F)`` and ``P = F(a_y) - F(a_{y-1})``:
    ``d(-log P)/d beta = x (f(a_y) - f(a_{y-1})) / P``; ``d(-log P)/d theta_j`` is
    ``-f(a_j)/P`` when ``y = j`` and ``+f(a_j)/P`` when ``y = j + 1``."""
    n, p = x.shape
    beta, free = params[:p], params[p:]
    cuts = _cuts(free)
    a = cuts[None, :] - (x @ beta)[:, None]
    big_f = expit(a)
    small_f = big_f * (1 - big_f)
    ones, zeros = np.ones((n, 1)), np.zeros((n, 1))
    rows = np.arange(n)
    upper, lower = np.hstack([big_f, ones])[rows, y], np.hstack([zeros, big_f])[rows, y]
    f_up, f_low = np.hstack([small_f, zeros])[rows, y], np.hstack([zeros, small_f])[rows, y]
    prob = np.maximum(upper - lower, 1e-300)
    value = (-np.log(prob).sum() + ridge * beta @ beta) / n
    g_beta = (x.T @ ((f_up - f_low) / prob) + 2 * ridge * beta) / n
    g_theta = np.array(
        [((-small_f[:, j] * (y == j) + small_f[:, j] * (y == j + 1)) / prob).sum()
         for j in range(len(cuts))]
    ) / n  # fmt: skip
    g_free = np.concatenate(
        [[g_theta.sum()], np.exp(free[1:]) * np.cumsum(g_theta[::-1])[::-1][1:]]
    )
    return value, np.concatenate([g_beta, g_free])


def fit(x: np.ndarray, y: np.ndarray, n_classes: int = 3, ridge: float = 0.0) -> Fit:
    """Maximum likelihood (BFGS with the exact gradient); ``ridge`` adds ``ridge * |beta|^2``
    to the negative log-likelihood (0: none). ``nll`` is the total, not the mean."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=int)
    p = x.shape[1]
    share = np.bincount(y, minlength=n_classes).cumsum()[:-1] / len(y)
    share = np.clip(share, 0.01, 0.99)
    start_cuts = np.log(share / (1 - share))
    start = np.concatenate(
        [np.zeros(p), [start_cuts[0]], np.log(np.maximum(np.diff(start_cuts), 0.1))]
    )
    res = minimize(
        objective, start, args=(x, y, ridge), jac=True, method="BFGS",
        options={"gtol": 1e-7, "maxiter": 5000},
    )  # fmt: skip
    return Fit(res.x[:p], _cuts(res.x[p:]), float(res.fun) * len(y), bool(res.success))


def predict(model: Fit, x: np.ndarray) -> np.ndarray:
    return probabilities(x, model.beta, model.cuts)
