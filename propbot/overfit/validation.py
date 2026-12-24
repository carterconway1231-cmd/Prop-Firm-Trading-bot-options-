"""Backtest validation tools the vault did not have yet (quant-library, 2026-12-11).

numpy only. Paper/research only; nothing here touches a broker.

What is here (formulas and sources in Research/Library/Validation/):
- stationary_bootstrap_indices  Politis & Romano (1994) stationary bootstrap
- white_reality_check           White (2000) Reality Check for data snooping
- hansen_spa                    Hansen (2005) test for Superior Predictive Ability (lower / consistent / upper p)
- romano_wolf                   Romano & Wolf (2005) stepdown: which strategies individually beat the benchmark (FWER)
- cscv_pbo                      Bailey, Borwein, Lopez de Prado & Zhu (2014/2017) probability of backtest overfitting (CSCV)
- min_track_record_length       Bailey & Lopez de Prado (2012) MinTRL
- cpcv_splits / cpcv_paths      Lopez de Prado (2018) combinatorial purged cross-validation
- walk_forward_windows          rolling or anchored walk-forward train/test windows with a gap

Already in the vault, reused, not duplicated: PSR / DSR / expected max Sharpe / purged k-fold
(Tools/book-methods/book_methods.py), block bootstrap / Monte Carlo / BH (Tools/quant-pipeline/stress.py).
"""
from itertools import combinations
from math import comb, sqrt

import numpy as np

import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "book-methods"))
from book_methods import _norm_ppf  # noqa: E402  (vendored, unchanged copy of the study desk's file)


# ---------------------------------------------------------------- bootstrap
def stationary_bootstrap_indices(n, mean_block, B, rng):
    """(B, n) array of time indices. Each resample is a chain of blocks whose lengths are
    geometric with mean `mean_block`; the series wraps around (Politis & Romano 1994).
    mean_block = 1 gives the plain iid bootstrap."""
    p = 1.0 / mean_block
    idx = np.empty((B, n), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n, B)
    new_block = rng.random((B, n)) < p
    starts = rng.integers(0, n, (B, n))
    for t in range(1, n):
        idx[:, t] = np.where(new_block[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return idx


def _as_2d(x):
    x = np.asarray(x, float)
    return x[:, None] if x.ndim == 1 else x


def _boot_means(d, idx):
    """Bootstrap means of each column of d (T, K) for index matrix idx (B, T) -> (B, K)."""
    B, T = idx.shape
    out = np.empty((B, d.shape[1]))
    for b in range(B):
        out[b] = d[idx[b]].mean(axis=0)
    return out


def _boot_p(hit, observed, null):
    """(hits + 1) / (B + 1): the observed sample counts as one draw, so p is never 0. A statistic that is not a
    number gives p = 1 and a resample that is not a number counts as a hit: missing data never looks significant."""
    if not np.isfinite(observed):
        return 1.0
    return float((1 + np.sum(hit | ~np.isfinite(null))) / (1 + len(null)))


# ---------------------------------------------------------------- White / Hansen / Romano-Wolf
def white_reality_check(perf, benchmark=None, B=2000, mean_block=10, seed=0):
    """White's Reality Check. perf: (T, K) per-period returns of K strategies (all tried!);
    benchmark: (T,) returns of the benchmark (default 0 = cash).
    H0: no strategy beats the benchmark, max_k E[d_k] <= 0, d_k = perf_k - benchmark.
    Statistic V = max_k sqrt(T) * mean(d_k); bootstrap V*_b = max_k sqrt(T) * (mean*(d_k) - mean(d_k)).
    Returns dict(stat, p, best)."""
    d = _as_2d(perf)
    if benchmark is not None:
        d = d - np.asarray(benchmark, float)[:, None]
    T = d.shape[0]
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(T, mean_block, B, rng)
    m = d.mean(axis=0)
    bm = _boot_means(d, idx)
    V = sqrt(T) * m.max()
    Vb = sqrt(T) * (bm - m).max(axis=1)
    return dict(stat=float(V), p=_boot_p(Vb >= V, V, Vb), best=int(m.argmax()))


def hansen_spa(perf, benchmark=None, B=2000, mean_block=10, seed=0):
    """Hansen's SPA test (studentized, recentred). Same inputs as white_reality_check.
    t_k = sqrt(T) mean_k / w_k with w_k^2 the bootstrap variance of sqrt(T) mean*_k.
    T_SPA = max(max_k t_k, 0). Null recentring:
      lower      g(m) = max(m, 0)
      consistent g(m) = m * 1{ sqrt(T) m / w >= -sqrt(2 ln ln T) }
      upper      g(m) = m   (= studentized Reality Check, most conservative)
    Bootstrap T*_b = max(max_k sqrt(T)(mean*_k - g(m_k)) / w_k, 0); p = (1 + #{T*_b > T_SPA}) / (1 + B).
    p_lower <= p_consistent <= p_upper. Report p_consistent; Hansen recommends it."""
    d = _as_2d(perf)
    if benchmark is not None:
        d = d - np.asarray(benchmark, float)[:, None]
    T = d.shape[0]
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(T, mean_block, B, rng)
    m = d.mean(axis=0)
    bm = _boot_means(d, idx)
    w = np.sqrt(T * ((bm - m) ** 2).mean(axis=0))
    w = np.where(w > 0, w, np.inf)
    t = sqrt(T) * m / w
    stat = max(t.max(), 0.0)
    thr = -sqrt(2 * np.log(np.log(T)))
    g = dict(lower=np.maximum(m, 0), consistent=m * (t >= thr), upper=m)
    out = dict(stat=float(stat), best=int(t.argmax()))
    for k, gk in g.items():
        Tb = np.maximum((sqrt(T) * (bm - gk) / w).max(axis=1), 0)
        out["p_" + k] = _boot_p(Tb > stat, stat, Tb) if stat > 0 else 1.0
    return out


def romano_wolf(perf, benchmark=None, B=2000, mean_block=10, seed=0, alpha=0.05):
    """Romano & Wolf (2005) studentized stepdown. Which individual strategies beat the benchmark,
    controlling the family-wise error rate at alpha. Returns adjusted p-values (monotone) per strategy."""
    d = _as_2d(perf)
    if benchmark is not None:
        d = d - np.asarray(benchmark, float)[:, None]
    T, K = d.shape
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(T, mean_block, B, rng)
    m = d.mean(axis=0)
    bm = _boot_means(d, idx)
    w = np.sqrt(T * ((bm - m) ** 2).mean(axis=0))
    w = np.where(w > 0, w, np.inf)
    t = sqrt(T) * m / w
    tb = sqrt(T) * (bm - m) / w          # (B, K) null-centred
    order = np.argsort(-t)
    p_adj = np.empty(K)
    running = 0.0
    for j, k in enumerate(order):
        rest = order[j:]
        maxb = tb[:, rest].max(axis=1)
        p = _boot_p(maxb >= t[k], t[k], maxb)
        running = max(running, p)
        p_adj[k] = running
    return dict(t=t, p_adj=p_adj, rejected=p_adj < alpha)


# ---------------------------------------------------------------- CSCV / PBO
def _sharpe_from_sums(s1, s2, n):
    mu = s1 / n
    var = (s2 - n * mu ** 2) / (n - 1)
    sd = np.sqrt(np.maximum(var, 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(sd > 0, mu / sd, 0.0)


def cscv_pbo(M, S=16):
    """Probability of Backtest Overfitting by combinatorially symmetric cross-validation.
    M: (T, N) per-period returns of N strategy variants (EVERY variant tried, same dates).
    Rows are cut into S equal contiguous blocks (the first T mod S rows are dropped). For each of the
    C(S, S/2) ways to pick S/2 blocks as in-sample (rest out-of-sample):
      n* = variant with the best in-sample Sharpe;
      w  = rank of n* out-of-sample / (N + 1)   (rank 1 = worst, average ranks for ties);
      logit = ln(w / (1 - w)).
    PBO = share of splits with logit <= 0 (the IS winner lands at or below the OOS median).
    Also returns the OOS Sharpe of the IS winner on each split, the probability it is < 0,
    and the slope of OOS vs IS Sharpe of the winner (performance degradation)."""
    M = np.asarray(M, float)
    T, N = M.shape
    if S % 2 or S < 2:
        raise ValueError("S must be even")
    L = T // S
    M = M[T - L * S:]
    blocks = M.reshape(S, L, N)
    b1 = blocks.sum(axis=1)                # (S, N)
    b2 = (blocks ** 2).sum(axis=1)
    tot1, tot2 = b1.sum(0), b2.sum(0)
    half = S // 2
    logits, is_best, oos_best = [], [], []
    for c in combinations(range(S), half):
        c = list(c)
        i1, i2 = b1[c].sum(0), b2[c].sum(0)
        sr_is = _sharpe_from_sums(i1, i2, half * L)
        sr_oos = _sharpe_from_sums(tot1 - i1, tot2 - i2, (S - half) * L)
        n_star = int(np.argmax(sr_is))
        # average rank (1..N) of n* out of sample
        less = (sr_oos < sr_oos[n_star]).sum()
        eq = (sr_oos == sr_oos[n_star]).sum()
        rank = less + (eq + 1) / 2.0
        w = rank / (N + 1)
        logits.append(np.log(w / (1 - w)))
        is_best.append(sr_is[n_star])
        oos_best.append(sr_oos[n_star])
    logits, is_best, oos_best = map(np.asarray, (logits, is_best, oos_best))
    slope = float(np.polyfit(is_best, oos_best, 1)[0]) if np.ptp(is_best) > 0 else float("nan")
    return dict(pbo=float((logits <= 0).mean()), logits=logits, n_splits=len(logits),
                is_sharpe=is_best, oos_sharpe=oos_best,
                p_oos_loss=float((oos_best < 0).mean()), degradation_slope=slope,
                rows_used=L * S, block_len=L)


# ---------------------------------------------------------------- MinTRL
def min_track_record_length(returns, sr_benchmark=0.0, prob=0.95):
    """Bailey & Lopez de Prado (2012): how many periods of this track record are needed before
    PSR(SR > sr_benchmark) reaches `prob`.
    MinTRL = 1 + (1 - g3*SR + (g4-1)/4 * SR^2) * (Z_prob / (SR - SR*))^2, per-period Sharpe, g4 raw kurtosis.
    Returns inf when the observed SR is not above the benchmark."""
    r = np.asarray(returns, float)
    sr = r.mean() / r.std(ddof=1)
    if sr <= sr_benchmark:
        return float("inf")
    z = (r - r.mean()) / r.std(ddof=0)
    g3, g4 = (z ** 3).mean(), (z ** 4).mean()
    return float(1 + (1 - g3 * sr + (g4 - 1) / 4 * sr ** 2) * (_norm_ppf(prob) / (sr - sr_benchmark)) ** 2)


# ---------------------------------------------------------------- CPCV
def cpcv_splits(n, n_groups=6, k_test=2, horizon=0, embargo=0):
    """Combinatorial purged CV (Lopez de Prado 2018, ch. 12).
    n observations in time order; observation i's label uses data up to i + horizon.
    Cut into n_groups contiguous groups; every choice of k_test groups is one test set -> C(N, k) splits.
    Purge: drop train obs i whose label window [i, i+horizon] reaches into a test group,
    and test obs whose label leaks into a later train obs is fine (labels look forward only).
    Embargo: also drop `embargo` train obs right after each test group.
    Returns list of dict(train=idx, test=idx, test_groups=tuple)."""
    bounds = np.linspace(0, n, n_groups + 1).astype(int)
    groups = [np.arange(bounds[g], bounds[g + 1]) for g in range(n_groups)]
    out = []
    for tg in combinations(range(n_groups), k_test):
        test = np.concatenate([groups[g] for g in tg])
        bad = np.zeros(n, bool)
        bad[test] = True
        for g in tg:
            s, e = bounds[g], bounds[g + 1]
            bad[max(0, s - horizon):s] = True          # purge: train labels running into the test group
            bad[e:min(n, e + embargo)] = True           # embargo after the test group
        train = np.flatnonzero(~bad)
        out.append(dict(train=train, test=test, test_groups=tg))
    return out


def cpcv_paths(n_groups=6, k_test=2):
    """Assemble the phi = k/N * C(N, k) backtest paths. Returns an (n_paths, n_groups) array whose
    entry [p, g] is the index (into cpcv_splits order) of the split whose test predictions fill group g
    on path p. Each group is tested in C(N-1, k-1) splits = number of paths."""
    splits = list(combinations(range(n_groups), k_test))
    n_paths = comb(n_groups - 1, k_test - 1)
    used = {g: [i for i, s in enumerate(splits) if g in s] for g in range(n_groups)}
    return np.array([[used[g][p] for g in range(n_groups)] for p in range(n_paths)])


# ---------------------------------------------------------------- walk-forward
def walk_forward_windows(n, train, test, step=None, anchored=False, gap=0):
    """Train/test index windows in time order. `gap` rows are skipped between train and test
    (set it to the label horizon so no train label overlaps the test window).
    anchored=True grows the train window from 0; otherwise it rolls with fixed length `train`."""
    step = step or test
    out, start = [], 0
    while True:
        tr_end = start + train
        te_start = tr_end + gap
        te_end = te_start + test
        if te_end > n:
            break
        tr = np.arange(0 if anchored else start, tr_end)
        out.append((tr, np.arange(te_start, te_end)))
        start += step
    return out


# ---------------------------------------------------------------- generic one-sided bootstrap p
def stationary_bootstrap_p(stat_fn, arrays, B=2000, mean_block=20, seed=0):
    """One-sided p for H0: true statistic <= 0, by the centred stationary bootstrap.
    arrays: list of equal-length arrays resampled jointly (same time indices).
    p = (1 + #{resamples with stat* - stat_hat >= stat_hat}) / (1 + B). Returns (stat_hat, p, (2.5%, 97.5%) of stat*)."""
    arrays = [np.asarray(a) for a in arrays]
    n = len(arrays[0])
    rng = np.random.default_rng(seed)
    idx = stationary_bootstrap_indices(n, mean_block, B, rng)
    s = stat_fn(*arrays)
    sb = np.array([stat_fn(*[a[i] for a in arrays]) for i in idx])
    return float(s), _boot_p((sb - s) >= s, s, sb), (float(np.percentile(sb, 2.5)), float(np.percentile(sb, 97.5)))
