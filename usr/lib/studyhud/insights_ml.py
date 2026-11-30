"""Local behavioural analytics - no pre-trained models, only pure Python + NumPy.

Four small algorithms, all written from scratch, read ``study_logs`` and
``weekly_template`` and produce at most one sentence each:

1. Circadian focus windows   - weighted 1-D k-means over session start hours.
2. Session fatigue point     - 2-parameter logistic regression (gradient descent).
3. Subject drift forecasting - EWMA (alpha = 0.3) + ordinary least squares trend.
4. Streak transition risk    - first-order Markov chain over study / skip days.

``pick_insight`` chooses ONE sentence: urgent warnings win, otherwise the
sentence rotates every 20 minutes. Fewer than 5 sessions -> a gentle cold-start
message. A session "interruption" (the logistic label) means a stopwatch pause or
an early-aborted Pomodoro; clean stops and finished Pomodoros are "completed".
"""
import datetime as dt
import math
import time

try:
    import numpy as np
except ImportError:  # the .deb depends on python3-numpy, but never crash the UI
    np = None

MIN_SESSIONS = 5
DAY_START_HOUR = 4          # the "study day" starts at 04:00 so night owls cluster properly
EWMA_ALPHA = 0.3
STUDY_DAY_SECONDS = 600     # >= 10 min counts as a study day
ROTATE_SECONDS = 20 * 60


# ----------------------------------------------------------------- helpers
def _fmt_min(m):
    m = int(round(max(0, m)))
    h, mm = divmod(m, 60)
    return f"{h}h {mm:02d}m" if h else f"{mm} min"


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -40, 40)))


def load_sessions(db, days=120, now=None):
    since = (now or time.time()) - days * 86400
    rows = db.q(
        "SELECT l.id, l.subject_id, s.name AS subject, l.start_ts, l.end_ts, "
        "l.duration_sec, l.mode, l.planned_sec, l.ended_by, l.completed "
        "FROM study_logs l LEFT JOIN subjects s ON s.id = l.subject_id "
        "WHERE l.start_ts >= ? ORDER BY l.start_ts", (since,))
    return [dict(r) for r in rows]


def _local(ts):
    return dt.datetime.fromtimestamp(ts)


# ------------------------------------------------ 1. circadian clustering
def kmeans_1d(x, w, k, iters=80):
    """Weighted 1-D k-means with deterministic weighted-quantile initialisation."""
    order = np.argsort(x)
    xs, ws = x[order], w[order]
    cum = np.cumsum(ws) / ws.sum()
    cents = np.array([xs[min(int(np.searchsorted(cum, (i + 0.5) / k)), len(xs) - 1)]
                      for i in range(k)], dtype=float)
    labels = np.zeros(len(x), dtype=int)
    for it in range(iters):
        new = np.argmin(np.abs(x[:, None] - cents[None, :]), axis=1)
        if it > 0 and np.array_equal(new, labels):
            break
        labels = new
        for j in range(k):
            m = labels == j
            if m.any() and w[m].sum() > 0:
                cents[j] = np.average(x[m], weights=w[m])
    return cents, labels


def circadian_windows(sessions):
    """-> dict(peak=..., slump=...) or None. Quality = minutes of uninterrupted
    work x completion factor; clusters are ranked by mean quality per session."""
    if len(sessions) < MIN_SESSIONS:
        return None
    hours = np.array([(_local(s["start_ts"]).hour + _local(s["start_ts"]).minute / 60.0)
                      for s in sessions])
    x = (hours - DAY_START_HOUR) % 24
    quality = np.array([(s["duration_sec"] / 60.0) * (1.0 if s["completed"] else 0.5)
                        for s in sessions])
    k = min(3, len(set(np.round(x).astype(int).tolist())))
    if k < 2:
        return None
    cents, labels = kmeans_1d(x, np.maximum(quality, 1e-6), k)
    clusters = []
    for j in range(k):
        m = labels == j
        if int(m.sum()) >= 2:
            clusters.append(dict(center=float((cents[j] + DAY_START_HOUR) % 24),
                                 n=int(m.sum()), quality=float(quality[m].mean())))
    if len(clusters) < 2:
        return None
    return dict(peak=max(clusters, key=lambda c: c["quality"]),
                slump=min(clusters, key=lambda c: c["quality"]))


def _window_text(center):
    a = int(round(center - 1)) % 24
    return f"{a:02d}:00–{(a + 2) % 24:02d}:00"


def circadian_insight(sessions):
    r = circadian_windows(sessions)
    if not r:
        return None
    peak, slump = r["peak"], r["slump"]
    if peak["quality"] <= 0:
        return None
    gap = (peak["quality"] / max(slump["quality"], 1e-6) - 1) * 100
    text = (f"Your peak focus window is {_window_text(peak['center'])} "
            f"(≈{_fmt_min(peak['quality'])} of clean focus per session)")
    if gap >= 15:
        text += (f"; around {_window_text(slump['center'])} it drops about {int(round(gap))}% "
                 "- save hard topics for the peak.")
    else:
        text += " - protect it for your hardest subject."
    return 60, "circadian", text


# --------------------------------------------- 2. logistic fatigue point
def fit_logistic(z, y, lr=0.5, steps=3000, l2=1e-3):
    """sigma(w0 + w1*z) fitted by batch gradient descent on log-loss."""
    w0 = w1 = 0.0
    for _ in range(steps):
        p = _sigmoid(w0 + w1 * z)
        g0 = float(np.mean(p - y))
        g1 = float(np.mean((p - y) * z)) + l2 * w1
        w0 -= lr * g0
        w1 -= lr * g1
    return w0, w1


def fatigue_threshold(sessions):
    """Minutes of continuous work where P(interruption) crosses 50%, or None."""
    usable = [s for s in sessions if s["duration_sec"] >= 60]
    if len(usable) < 8:
        return None
    mins = np.array([s["duration_sec"] / 60.0 for s in usable])
    y = np.array([0.0 if s["ended_by"] in ("stop", "complete") else 1.0 for s in usable])
    if y.sum() < 2 or (len(y) - y.sum()) < 2:
        return None
    mu, sd = float(mins.mean()), float(mins.std())
    if sd < 1e-6:
        return None
    w0, w1 = fit_logistic((mins - mu) / sd, y)
    if w1 <= 0.05:                    # no evidence that longer sessions get worse
        return None
    t = mu - sd * w0 / w1             # solve w0 + w1 * z = 0
    return t if 5 <= t <= 180 else None


def fatigue_insight(sessions):
    t = fatigue_threshold(sessions)
    if t is None:
        return None
    work = int(min(90, max(15, round(0.85 * t / 5) * 5)))
    brk = 5 if work <= 30 else (10 if work <= 55 else 15)
    return 65, "fatigue", (f"Distraction risk passes 50% near {int(round(t))} min of continuous "
                           f"work - try {work}/{brk} Pomodoros.")


# ------------------------------------------ 3. EWMA + OLS subject drift
def ewma(series, alpha=EWMA_ALPHA):
    e = float(series[0])
    for v in series[1:]:
        e = alpha * float(v) + (1 - alpha) * e
    return e


def ols_slope(y):
    n = len(y)
    if n < 3:
        return 0.0
    A = np.vstack([np.arange(n, dtype=float), np.ones(n)]).T
    slope, _ = np.linalg.lstsq(A, np.asarray(y, dtype=float), rcond=None)[0]
    return float(slope)


def _template_minutes(db):
    out = {}
    for r in db.q("SELECT subject_id, start_time, end_time FROM weekly_template"):
        sh, sm = map(int, r["start_time"].split(":"))
        eh, em = map(int, r["end_time"].split(":"))
        out[r["subject_id"]] = out.get(r["subject_id"], 0) + max(0, (eh * 60 + em) - (sh * 60 + sm))
    return out


def drift_insights(db, sessions, today=None):
    if not sessions:
        return []
    today = today or dt.date.today()
    first = _local(sessions[0]["start_ts"]).date()
    start = max(first, today - dt.timedelta(days=28))
    end = today - dt.timedelta(days=1)          # today is still in progress
    n = (end - start).days + 1
    if n < 7:
        return []
    tpl = _template_minutes(db)
    results = []
    for subj in db.subjects():
        target = tpl.get(subj["id"], 0) or subj["weekly_target_hours"] * 60
        if target <= 0:
            continue
        series = np.zeros(n)
        for s in sessions:
            if s["subject_id"] != subj["id"]:
                continue
            idx = (_local(s["start_ts"]).date() - start).days
            if 0 <= idx < n:
                series[idx] += s["duration_sec"] / 60.0
        level = ewma(series)
        slope = ols_slope(series[-min(14, n):])
        projected = sum(max(0.0, level + slope * k) for k in range(1, 8))
        ratio = projected / target
        name = subj["name"]
        if ratio < 0.75:
            prio = 90 if ratio < 0.5 else 80
            results.append((prio, "drift",
                            f"{name} is on pace for {_fmt_min(projected)} this week against "
                            f"{_fmt_min(target)} planned - about {_fmt_min(target - projected)} "
                            "behind. Add a block soon."))
        elif ratio >= 1.05:
            results.append((25, "drift", f"{name} is ahead of plan ({int(round(ratio * 100))}% "
                                          "of its weekly target) - nice rhythm."))
    return results


# ------------------------------------------------ 4. Markov streak risk
def markov_insight(sessions, today=None):
    if not sessions:
        return None
    today = today or dt.date.today()
    first = _local(sessions[0]["start_ts"]).date()
    if (today - first).days < 7:
        return None
    totals = {}
    for s in sessions:
        d = _local(s["start_ts"]).date()
        totals[d] = totals.get(d, 0) + s["duration_sec"]

    def studied(d):
        return 1 if totals.get(d, 0) >= STUDY_DAY_SECONDS else 0

    # counts[kind][state_t][state_t+1]; kind 0 = weekday, 1 = weekend (day t+1)
    counts = np.zeros((2, 2, 2))
    d = first
    while d < today - dt.timedelta(days=1):
        nxt = d + dt.timedelta(days=1)
        counts[1 if nxt.weekday() >= 5 else 0, studied(d), studied(nxt)] += 1
        d = nxt

    if studied(today):
        state, target = 1, today + dt.timedelta(days=1)
        when = "Tomorrow"
    else:
        state, target = studied(today - dt.timedelta(days=1)), today
        when = "Today"
    kind = 1 if target.weekday() >= 5 else 0
    row = counts[kind, state]
    if row.sum() < 4:
        return None
    p_skip = (row[0] + 1) / (row.sum() + 2)       # Laplace smoothing
    after = "a study day" if state else "a skipped day"
    kind_name = "weekend" if kind else "weekday"
    if p_skip >= 0.5:
        return 85, "markov", (f"{when} ({target.strftime('%A')}) is risky: after {after} you skip "
                              f"{kind_name}s {int(round(p_skip * 100))}% of the time - "
                              "plan one short block early.")
    if p_skip <= 0.2:
        return 20, "markov", (f"You rarely skip {kind_name}s after {after} "
                              f"({int(round((1 - p_skip) * 100))}% follow-through) - keep the streak.")
    return None


# ------------------------------------------------------------ public API
def analyze(db, now=None):
    """-> dict(cold=bool, n=int, items=[(priority, tag, text), ...])."""
    now = now or time.time()
    sessions = load_sessions(db, now=now)
    n = len(sessions)
    if np is None:
        return dict(cold=True, n=n, items=[(0, "cold", "Install python3-numpy to enable insights.")])
    if n < MIN_SESSIONS:
        left = MIN_SESSIONS - n
        return dict(cold=True, n=n, items=[(0, "cold",
                    f"Learning your rhythm - log {left} more session{'s' if left != 1 else ''} "
                    "to unlock personal insights.")])
    today = _local(now).date()
    items = []
    for fn in (circadian_insight, fatigue_insight):
        try:
            r = fn(sessions)
            if r:
                items.append(r)
        except Exception:
            pass
    try:
        items += drift_insights(db, sessions, today)
    except Exception:
        pass
    try:
        r = markov_insight(sessions, today)
        if r:
            items.append(r)
    except Exception:
        pass
    if not items:
        items.append((0, "none", "Keep logging sessions - patterns will appear as data grows."))
    return dict(cold=False, n=n, items=sorted(items, key=lambda i: -i[0]))


def pick_insight(db, now=None):
    """One sentence: top warning if any (>=80), else rotate through everything."""
    now = now or time.time()
    try:
        res = analyze(db, now)
    except Exception as exc:  # analytics must never crash the HUD
        return f"Insights unavailable ({exc.__class__.__name__})."
    items = res["items"]
    if items[0][0] >= 80:
        return items[0][2]
    return items[int(now // ROTATE_SECONDS) % len(items)][2]
