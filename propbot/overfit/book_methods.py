"""Book-derived research tools (numpy only). Paper/research use. Not wired into any bot.
Sizing helpers (carver_*, vince_*) are NOTES-ONLY: changing live sizing needs Carter's OK.
Sources: formulas are public, from the authors' own papers/sites and standard references
(see Research/Books/ notes). No copied book text."""
import numpy as np

# ---------- Ehlers (Rocket Science / Cybernetic Analysis / Cycle Analytics) ----------
def supersmoother(x, period=10):
    x = np.asarray(x, float); a = np.exp(-1.414 * np.pi / period)
    b = 2 * a * np.cos(1.414 * np.pi / period); c2 = b; c3 = -a * a; c1 = 1 - c2 - c3
    y = x.copy()
    for i in range(2, len(x)):
        y[i] = c1 * (x[i] + x[i - 1]) / 2 + c2 * y[i - 1] + c3 * y[i - 2]
    return y

def highpass2(x, period=48):
    x = np.asarray(x, float); a = np.exp(-1.414 * np.pi / period)
    b = 2 * a * np.cos(1.414 * np.pi / period); c2 = b; c3 = -a * a; c1 = (1 + c2 - c3) / 4
    y = np.zeros_like(x)
    for i in range(2, len(x)):
        y[i] = c1 * (x[i] - 2 * x[i - 1] + x[i - 2]) + c2 * y[i - 1] + c3 * y[i - 2]
    return y

def roofing(x, hp=48, lp=10):
    """Roofing filter: 2-pole highpass then SuperSmoother. Removes trend and noise."""
    return supersmoother(highpass2(x, hp), lp)

def decycler(x, hp=60):
    x = np.asarray(x, float); return x - highpass2(x, hp)

def fisher(x, n=10):
    x = np.asarray(x, float); out = np.zeros_like(x); v = 0.0; f = 0.0
    for i in range(len(x)):
        w = x[max(0, i - n + 1): i + 1]; hi, lo = w.max(), w.min()
        raw = 0.0 if hi == lo else 2 * ((x[i] - lo) / (hi - lo) - 0.5)
        v = np.clip(0.33 * raw + 0.67 * v, -0.999, 0.999)
        f = 0.5 * np.log((1 + v) / (1 - v)) + 0.5 * f; out[i] = f
    return out

# ---------- Kaufman ----------
def efficiency_ratio(x, n=10):
    x = np.asarray(x, float); er = np.zeros_like(x)
    for i in range(n, len(x)):
        d = abs(x[i] - x[i - n]); v = np.abs(np.diff(x[i - n:i + 1])).sum()
        er[i] = d / v if v else 0.0
    return er

def kama(x, n=10, fast=2, slow=30):
    x = np.asarray(x, float); er = efficiency_ratio(x, n)
    sc = (er * (2 / (fast + 1) - 2 / (slow + 1)) + 2 / (slow + 1)) ** 2
    y = x.copy()
    for i in range(1, len(x)):
        y[i] = y[i - 1] + sc[i] * (x[i] - y[i - 1])
    return y

# ---------- Clenow (Stocks on the Move) ----------
def clenow_momentum(prices, n=90):
    """Annualised exponential-regression slope x R^2 over last n bars."""
    y = np.log(np.asarray(prices, float)[-n:]); t = np.arange(len(y))
    s, i0 = np.polyfit(t, y, 1); fit = s * t + i0
    r2 = 1 - ((y - fit) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return (np.exp(s * 252) - 1) * r2

# ---------- Masters (permutation tests, selection bias) ----------
def perm_pvalue(returns, position, n=2000, seed=1):
    """p-value that mean(position*returns) beats chance: permute returns, keep positions."""
    r = np.asarray(returns, float); p = np.asarray(position, float)
    obs = (p * r).mean(); rng = np.random.default_rng(seed); c = 0
    for _ in range(n):
        c += (p * rng.permutation(r)).mean() >= obs
    return (c + 1) / (n + 1)

def perm_pvalue_best(returns, positions, n=2000, seed=1):
    """Selection-bias-aware p for the BEST of K rules (positions: K x T).
    Permutes returns jointly, compares best observed mean to best permuted mean."""
    r = np.asarray(returns, float); P = np.asarray(positions, float)
    obs = (P * r).mean(1).max(); rng = np.random.default_rng(seed); c = 0
    for _ in range(n):
        c += (P * rng.permutation(r)).mean(1).max() >= obs
    return (c + 1) / (n + 1)

# ---------- Lopez de Prado ----------
def purged_kfold(t_start, t_end, k=5, embargo_frac=0.01):
    """Yield (train_idx, test_idx). t_start/t_end: label start/end index per sample (end >= start).
    Train samples whose label span overlaps the test block, or fall in the embargo after it, are dropped."""
    t_start = np.asarray(t_start); t_end = np.asarray(t_end); n = len(t_start)
    emb = int(n * embargo_frac)
    for blk in np.array_split(np.arange(n), k):
        lo, hi = t_start[blk[0]], t_end[blk].max()
        keep = ~((t_end >= lo) & (t_start <= hi)) & ~((t_start > hi) & (t_start <= hi + emb))
        yield np.where(keep)[0], blk

def triple_barrier(close, idx, up=0.01, dn=0.01, horizon=20):
    """Label +1/-1/0 and exit index for entries at idx (fractional barriers)."""
    c = np.asarray(close, float); out = []
    for i in idx:
        end = min(i + horizon, len(c) - 1); lab, ex = 0, end
        for j in range(i + 1, end + 1):
            r = c[j] / c[i] - 1
            if r >= up: lab, ex = 1, j; break
            if r <= -dn: lab, ex = -1, j; break
        out.append((lab, ex))
    return out

def fracdiff_weights(d, thresh=1e-4, max_len=500):
    w = [1.0]
    for k in range(1, max_len):
        nw = -w[-1] * (d - k + 1) / k
        if abs(nw) < thresh: break
        w.append(nw)
    return np.array(w)

def fracdiff(x, d=0.4, thresh=1e-4):
    """Fixed-width-window fractional differentiation: stationary but keeps memory."""
    x = np.asarray(x, float); w = fracdiff_weights(d, thresh); L = len(w)
    out = np.full(len(x), np.nan)
    for i in range(L - 1, len(x)):
        out[i] = np.dot(w, x[i - L + 1:i + 1][::-1])
    return out

# ---------- Carver (NOTES-ONLY sizing) ----------
def carver_ewmac(price, fast=16, slow=64, vol_span=35):
    p = np.asarray(price, float)
    ema = lambda x, s: _ewm(x, s)
    raw = ema(p, fast) - ema(p, slow)
    vol = np.sqrt(_ewm(np.diff(p, prepend=p[0]) ** 2, vol_span))
    return np.where(vol > 0, raw / vol, 0.0)

def carver_forecast(raw, target_abs=10.0, cap=20.0):
    """Scale so the long-run mean |forecast| = 10, then cap at +-20."""
    s = target_abs / np.nanmean(np.abs(raw)); return np.clip(raw * s, -cap, cap)

def carver_position(capital, vol_target, price, daily_vol_pct, forecast=10.0):
    """Contracts/shares = forecast/10 * capital*vol_target/(price*ann_vol)."""
    ann = daily_vol_pct * np.sqrt(256)
    return forecast / 10.0 * capital * vol_target / (price * ann)

def _ewm(x, span):
    a = 2 / (span + 1); y = np.empty(len(x)); y[0] = x[0]
    for i in range(1, len(x)):
        y[i] = a * x[i] + (1 - a) * y[i - 1]
    return y

# ---------- Vince (NOTES-ONLY sizing) ----------
def vince_optimal_f(trades, grid=400):
    """Optimal f maximising terminal wealth ratio over per-trade P&L. Returns (f, geometric mean HPR)."""
    t = np.asarray(trades, float); L = -t.min()
    if L <= 0: return 1.0, float(np.prod(1 + t) ** (1 / len(t)))
    best = (0.0, 1.0)
    for f in np.linspace(0.001, 0.999, grid):
        h = 1 + f * t / L
        if (h <= 0).any(): continue
        g = float(np.exp(np.log(h).mean()))
        if g > best[1]: best = (f, g)
    return best


# =====================================================================================
# Added 2026-12-11 by the study desk (book redo from knowledge). Formulas from the
# authors' public papers; anything marked VERIFY should be checked against the book.
# =====================================================================================
from math import erf, sqrt, exp

EULER_GAMMA = 0.5772156649015329


def _norm_cdf(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def _norm_ppf(p):
    """Inverse normal CDF (Acklam's rational approximation, |error| < 1.2e-9)."""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    pl = 0.02425
    if p < pl:
        q = sqrt(-2 * np.log(p)); return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > 1 - pl:
        q = sqrt(-2 * np.log(1 - p)); return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5; r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


# ---------- Lopez de Prado / Bailey: probabilistic and deflated Sharpe ----------
def probabilistic_sharpe(returns, sr_benchmark=0.0):
    """PSR: probability the true per-period Sharpe exceeds sr_benchmark, allowing for skew and fat tails.
    PSR = Phi((SR - SR*) * sqrt(T-1) / sqrt(1 - g3*SR + (g4-1)/4 * SR^2)); g4 = raw (non-excess) kurtosis.
    Sharpe values are per period (not annualised)."""
    r = np.asarray(returns, float); T = len(r)
    sr = r.mean() / r.std(ddof=1)
    z = (r - r.mean()) / r.std(ddof=0)
    g3, g4 = (z ** 3).mean(), (z ** 4).mean()
    den = sqrt(max(1 - g3 * sr + (g4 - 1) / 4 * sr * sr, 1e-12))
    return _norm_cdf((sr - sr_benchmark) * sqrt(T - 1) / den)


def expected_max_sharpe(n_trials, var_sr):
    """Expected maximum of n_trials independent zero-skill Sharpe estimates with variance var_sr
    (Bailey & Lopez de Prado 2014): sqrt(V) * ((1-g)*Z(1-1/N) + g*Z(1-1/(N e)))."""
    if n_trials < 2:
        return 0.0
    return sqrt(var_sr) * ((1 - EULER_GAMMA) * _norm_ppf(1 - 1 / n_trials) + EULER_GAMMA * _norm_ppf(1 - 1 / (n_trials * exp(1))))


def deflated_sharpe(returns, n_trials, var_sr_trials):
    """DSR = PSR with the benchmark set to the Sharpe the best of n_trials would show by luck.
    var_sr_trials = variance of the per-period Sharpe ratios across all trials tried."""
    return probabilistic_sharpe(returns, expected_max_sharpe(n_trials, var_sr_trials))


# ---------- Masters: indicator quality (Statistically Sound Indicators / Assessing...) ----------
def entropy_normalized(x, bins=20):
    """Shannon entropy of an indicator's histogram divided by log(bins): 1 = evenly spread (good),
    near 0 = mostly one value (wasted resolution, outlier-dominated). Masters suggests roughly >= 0.5 (VERIFY)."""
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    h, _ = np.histogram(x, bins=bins); p = h[h > 0] / h.sum()
    return float(-(p * np.log(p)).sum() / np.log(bins))


def mutual_information(x, y, bins=10):
    """Mutual information (nats) between an indicator and a target using equal-count bins.
    Compare with the same value after shuffling y to see what chance gives."""
    x = np.asarray(x, float); y = np.asarray(y, float); m = np.isfinite(x) & np.isfinite(y); x, y = x[m], y[m]
    qx = np.searchsorted(np.quantile(x, np.linspace(0, 1, bins + 1)[1:-1]), x, side="right")
    qy = np.searchsorted(np.quantile(y, np.linspace(0, 1, bins + 1)[1:-1]), y, side="right")
    joint = np.zeros((bins, bins))
    np.add.at(joint, (qx, qy), 1); joint /= joint.sum()
    px, py = joint.sum(1, keepdims=True), joint.sum(0, keepdims=True)
    nz = joint > 0
    return float((joint[nz] * np.log(joint[nz] / (px @ py)[nz])).sum())


# ---------- Masters: Monte Carlo permutation test of a whole trading system ----------
def bar_permutation(o, h, l, c, seed=None):
    """Shuffle log-price bars: the overnight gaps and the intrabar moves (H, L, C relative to O) are shuffled
    separately, so trends and serial dependence are destroyed while each bar's shape and the overall drift are kept.
    The first bar is kept as the start."""
    g = np.random.default_rng(seed)
    lo, lh, ll, lc = (np.log(np.asarray(a, float)) for a in (o, h, l, c))
    gap = lo[1:] - lc[:-1]
    rh, rl, rc = lh[1:] - lo[1:], ll[1:] - lo[1:], lc[1:] - lo[1:]
    pi = g.permutation(len(rc)); pg = g.permutation(len(gap))
    rh, rl, rc, gap = rh[pi], rl[pi], rc[pi], gap[pg]
    no, nh, nl, nc = [lo[0]], [lh[0]], [ll[0]], [lc[0]]
    for k in range(len(rc)):
        op = nc[-1] + gap[k]
        no.append(op); nh.append(op + rh[k]); nl.append(op + rl[k]); nc.append(op + rc[k])
    return tuple(np.exp(np.array(v)) for v in (no, nh, nl, nc))


def mc_permutation_test(o, h, l, c, score_best, n=200, seed=1):
    """Masters-style test that includes selection bias: score_best(o,h,l,c) must run the WHOLE search
    (every parameter tried) and return the best score. p = share of permuted markets whose best score
    >= the real best score."""
    real = score_best(o, h, l, c); g = np.random.default_rng(seed); k = 0
    for _ in range(n):
        if score_best(*bar_permutation(o, h, l, c, seed=int(g.integers(1 << 31)))) >= real:
            k += 1
    return real, (k + 1) / (n + 1)


# ---------- Lopez de Prado: meta-labelling ----------
def meta_labels(close, entries, sides, up=0.01, dn=0.01, horizon=20):
    """For each primary-model trade (entry index, side +1/-1), label 1 if the side-adjusted triple-barrier
    outcome was a win, else 0. A secondary model learns to SIZE/skip the primary signal, never to flip it."""
    c = np.asarray(close, float); out = []
    for i, s in zip(entries, sides):
        lab, ex = triple_barrier(c * 1.0 if s > 0 else 1.0 / c, [i], up=up, dn=dn, horizon=horizon)[0]
        out.append((1 if lab == 1 else 0, ex))
    return out
