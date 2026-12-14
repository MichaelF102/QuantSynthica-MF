"""Risk-profile portfolio designer: questionnaire scoring, strategic allocation by profile, rule-based fund selection, risk check.

Everything here is a fixed, published rule so a result can be explained line by line:
- five risk profiles, each a fixed split across five building blocks ("sleeves") of fund categories;
- a short questionnaire that maps answers to a profile, with caps when the horizon is short or a fall would be sold;
- funds picked inside each sleeve by a stated rule (largest established funds, or highest QuantSynthica score), spreading
  across categories and fund houses;
- a check of the result's realised volatility against the profile's target range.

Nothing here forecasts returns. Pure pandas/numpy: no web or database code (see tests/test_independence.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant_engine.common import TRADING_DAYS, clean_nav
from quant_engine.risk import max_drawdown

DESIGNER_VERSION = "designer-1.0.0"
MIN_HISTORY_YEARS = 5.0      # preferred track record for a pick
FALLBACK_HISTORY_YEARS = 3.0  # used for a sleeve only when too few funds have 5 years


@dataclass(frozen=True)
class Sleeve:
    key: str
    label: str
    tier: str                      # Equity | Debt
    categories: tuple[str, ...]
    role: str


SLEEVES: tuple[Sleeve, ...] = (
    Sleeve("short_debt", "Short-term debt", "Debt", ("Money Market", "Ultra Short Duration", "Low Duration", "Short Duration"),
           "Stability and liquidity: little interest-rate or credit risk."),
    Sleeve("core_bonds", "Core bonds", "Debt", ("Corporate Bond", "Banking & PSU", "Government Bond", "Dynamic Bond"),
           "Income; prices move with interest rates."),
    Sleeve("large_cap", "Large-cap equity", "Equity", ("Large-Cap",),
           "Core equity: the largest listed companies."),
    Sleeve("diversified", "Diversified equity", "Equity", ("Flexi Cap", "Large & Mid-Cap", "Multi-Cap"),
           "Growth across company sizes, at the manager's discretion."),
    Sleeve("mid_small", "Mid and small-cap equity", "Equity", ("Mid-Cap", "Small-Cap"),
           "The highest growth potential and the deepest falls."),
)
SLEEVE_BY_KEY = {s.key: s for s in SLEEVES}


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    description: str
    horizon: str
    sleeves: dict[str, float]           # sleeve key -> % of the portfolio (sums to 100)
    vol_band: tuple[float, float]       # target range for annualised volatility, %

    @property
    def equity_pct(self) -> float:
        return sum(w for k, w in self.sleeves.items() if SLEEVE_BY_KEY[k].tier == "Equity")


PROFILES: tuple[Profile, ...] = (
    Profile("conservative", "Conservative", "Protecting capital comes first; small, steady gains are enough.", "1 to 3 years",
            {"short_debt": 45, "core_bonds": 35, "large_cap": 15, "diversified": 5, "mid_small": 0}, (0.0, 4.5)),
    Profile("moderately_conservative", "Moderately conservative", "Mostly stability, with some equity for growth.", "3 years or more",
            {"short_debt": 30, "core_bonds": 35, "large_cap": 20, "diversified": 15, "mid_small": 0}, (3.5, 7.0)),
    Profile("balanced", "Balanced", "Growth and stability in equal measure; accepts moderate falls.", "5 years or more",
            {"short_debt": 20, "core_bonds": 30, "large_cap": 20, "diversified": 25, "mid_small": 5}, (5.5, 9.5)),
    Profile("growth", "Growth", "Long-term growth; accepts sizeable falls along the way.", "7 years or more",
            {"short_debt": 10, "core_bonds": 20, "large_cap": 20, "diversified": 35, "mid_small": 15}, (8.0, 12.5)),
    Profile("aggressive", "Aggressive", "Maximum long-term growth; accepts deep, long falls.", "10 years or more",
            {"short_debt": 5, "core_bonds": 10, "large_cap": 15, "diversified": 45, "mid_small": 25}, (10.5, 16.0)),
)
PROFILE_BY_KEY = {p.key: p for p in PROFILES}
PROFILE_ORDER = [p.key for p in PROFILES]


@dataclass(frozen=True)
class Question:
    key: str
    text: str
    options: tuple[tuple[str, int], ...]   # (answer, points)


QUESTIONS: tuple[Question, ...] = (
    Question("horizon", "When will you need most of this money?",
             (("Within a year", 0), ("In 1 to 3 years", 1), ("In 3 to 5 years", 2), ("In 5 to 10 years", 3), ("In more than 10 years", 4))),
    Question("fall", "If the portfolio lost 20% in a few months, what would you most likely do?",
             (("Sell everything", 0), ("Sell some", 1), ("Wait, but worry", 2), ("Hold calmly", 3), ("Invest more", 4))),
    Question("goal", "What matters most for this money?",
             (("Not losing any of it", 0), ("Steady income", 1), ("A balance of growth and safety", 2), ("Growth", 3), ("As much growth as possible", 4))),
    Question("cushion", "How secure are your income and emergency savings?",
             (("Irregular income, no emergency savings", 0), ("Some savings, but under 3 months of expenses", 1),
              ("3 to 6 months of expenses saved", 2), ("Over 6 months saved and a stable income", 3), ("Very secure: this is money I can leave alone", 4))),
    Question("experience", "Have you held equity funds through a market fall?",
             (("I have never invested in equity", 0), ("I have, but never through a big fall", 1), ("Yes, and I sold during the fall", 1),
              ("Yes, and I held on", 3), ("Yes, and I invested more", 4))),
)
MAX_SCORE = sum(max(p for _, p in q.options) for q in QUESTIONS)
# score bands (inclusive upper bounds) -> profile
BANDS = ((4, "conservative"), (8, "moderately_conservative"), (12, "balanced"), (16, "growth"), (MAX_SCORE, "aggressive"))
# hard caps: a short horizon or selling in a fall limits the profile, whatever the total
CAPS = {
    ("horizon", 0): ("conservative", "Money needed within a year belongs in the lowest-risk profile."),
    ("horizon", 1): ("moderately_conservative", "With 1 to 3 years to go there is little time to recover from a fall."),
    ("horizon", 2): ("balanced", "A 3 to 5 year horizon is too short for the growth profiles."),
    ("fall", 0): ("moderately_conservative", "Selling everything after a fall locks in the loss, so the equity share is kept low."),
}


class DesignError(ValueError):
    pass


def score_answers(answers: list[int]) -> dict:
    """answers[i] = index of the chosen option for QUESTIONS[i]. Returns profile, score and the caps that applied."""
    if len(answers) != len(QUESTIONS):
        raise DesignError(f"answer all {len(QUESTIONS)} questions")
    points, caps = 0, []
    key = None
    for q, a in zip(QUESTIONS, answers):
        if not isinstance(a, int) or not 0 <= a < len(q.options):
            raise DesignError(f"answer to '{q.text}' must be 0 to {len(q.options) - 1}")
        points += q.options[a][1]
    for upper, k in BANDS:
        if points <= upper:
            key = k
            break
    by_score = key
    for q, a in zip(QUESTIONS, answers):
        cap = CAPS.get((q.key, a))
        if cap and PROFILE_ORDER.index(cap[0]) < PROFILE_ORDER.index(key):
            key = cap[0]
            caps.append(cap[1])
    return {"profile": key, "score": points, "max_score": MAX_SCORE, "profile_from_score": by_score, "caps_applied": caps}


def _ranked(cands: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Order candidates by the selection rule, then interleave categories: best of each category first, then the second best..."""
    c = cands.copy()
    if rule == "score":
        c = c.sort_values(["composite", "years", "scheme_id"], ascending=[False, False, True], na_position="last")
    else:  # established: largest assets first; funds without a known size after them, longest history first
        c = c.assign(_has=c["aum"].notna()).sort_values(["_has", "aum", "years", "scheme_id"], ascending=[False, False, False, True]).drop(columns="_has")
    c["_order"] = range(len(c))
    c["_in_cat"] = c.groupby("category").cumcount()
    return c.sort_values(["_in_cat", "_order"]).drop(columns=["_order", "_in_cat"])


def funds_for_weight(w: float) -> int:
    """Small sleeves get one fund, larger ones two or three, so no single fund carries a large sleeve alone."""
    return 0 if w <= 0 else 1 if w < 15 else 2 if w < 35 else 3


def select(profile_key: str, candidates: pd.DataFrame, rule: str = "established") -> dict:
    """Pick funds for each sleeve of a profile.

    candidates: one row per eligible fund with columns scheme_id, name, category, amc, aum (may be NaN), years (history length),
    composite (may be NaN). Returns holdings with weights in %, and notes about anything that had to give.
    """
    if profile_key not in PROFILE_BY_KEY:
        raise DesignError(f"profile must be one of {PROFILE_ORDER}")
    if rule not in ("established", "score"):
        raise DesignError("selection must be 'established' or 'score'")
    need = {"scheme_id", "name", "category", "amc", "aum", "years", "composite"}
    if missing := need - set(candidates.columns):
        raise DesignError(f"candidate table lacks {sorted(missing)}")
    prof = PROFILE_BY_KEY[profile_key]
    pool = candidates.drop_duplicates("scheme_id")
    if rule == "score":
        pool = pool[pool["composite"].notna()]
    used_amc: set[str] = set()
    taken: set[int] = set()
    picks: list[dict] = []
    notes: list[str] = []
    empty: list[str] = []
    for s in SLEEVES:
        w = float(prof.sleeves.get(s.key, 0))
        n = funds_for_weight(w)
        if n == 0:
            continue
        sl = pool[pool["category"].isin(s.categories) & ~pool["scheme_id"].isin(taken)]
        long = sl[sl["years"] >= MIN_HISTORY_YEARS]
        if len(long) < n:
            if len(sl[sl["years"] >= FALLBACK_HISTORY_YEARS]) > len(long):
                notes.append(f"{s.label}: fewer than {n} funds have {MIN_HISTORY_YEARS:g} years of history, so {FALLBACK_HISTORY_YEARS:g} years was accepted.")
            long = sl[sl["years"] >= FALLBACK_HISTORY_YEARS]
        ranked = _ranked(long, rule)
        chosen: list[pd.Series] = []
        for strict in (True, False):  # first try a fund house not used yet anywhere in the portfolio, then allow repeats
            for _, r in ranked.iterrows():
                if len(chosen) >= n:
                    break
                if any(int(r["scheme_id"]) == int(c["scheme_id"]) for c in chosen):
                    continue
                if strict and (r["amc"] in used_amc or any(r["amc"] == c["amc"] for c in chosen)):
                    continue
                chosen.append(r)
        if not chosen:
            empty.append(s.key)
            continue
        if len(chosen) < n:
            notes.append(f"{s.label}: only {len(chosen)} eligible fund{'s' if len(chosen) > 1 else ''} found, so the sleeve is split {len(chosen)} way{'s' if len(chosen) > 1 else ''}.")
        for r in chosen:
            used_amc.add(r["amc"])
            taken.add(int(r["scheme_id"]))
            picks.append({"scheme_id": int(r["scheme_id"]), "name": r["name"], "category": r["category"], "amc": r["amc"], "sleeve": s.key,
                          "sleeve_weight": w, "weight_pct": w / len(chosen)})
    if not picks:
        raise DesignError("no eligible funds were found for any part of this profile")
    if empty:  # give an empty sleeve's weight to the other sleeves of the same asset tier, else to everything, pro rata
        for k in empty:
            s = SLEEVE_BY_KEY[k]
            w = float(prof.sleeves[k])
            same_tier = [p for p in picks if SLEEVE_BY_KEY[p["sleeve"]].tier == s.tier]
            target = same_tier or picks
            tot = sum(p["weight_pct"] for p in target)
            for p in target:
                p["weight_pct"] += w * p["weight_pct"] / tot
            where = f"the other {s.tier.lower()} sleeves" if same_tier else "the rest of the portfolio"
            notes.append(f"{s.label}: no eligible fund was found, so its {w:g}% went to {where}.")
    total = sum(p["weight_pct"] for p in picks)
    for p in picks:
        p["weight_pct"] = p["weight_pct"] * 100 / total
    return {"profile": profile_key, "rule": rule, "holdings": picks, "notes": notes, "empty_sleeves": empty}


def risk_check(nav: pd.Series, band: tuple[float, float], years: float = 3.0) -> dict:
    """Realised risk of the designed portfolio over the last `years` (or all common history if shorter, minimum one year)."""
    nav = clean_nav(nav)
    if len(nav) < 2:
        return {"available": False, "reason": "not enough common NAV history"}
    start = nav.index[-1] - pd.DateOffset(years=years)
    win = nav.loc[nav.index >= start] if nav.index[0] <= start else nav
    span_years = (win.index[-1] - win.index[0]).days / 365.25
    if span_years < 1:
        return {"available": False, "reason": "the selected funds share less than a year of history"}
    r = win.pct_change().dropna()
    vol = float(r.std(ddof=1) * math.sqrt(TRADING_DAYS) * 100)
    cagr = float(((win.iloc[-1] / win.iloc[0]) ** (365.25 / (win.index[-1] - win.index[0]).days) - 1) * 100)
    dd = max_drawdown(win)
    full_dd = max_drawdown(nav)
    worst_12m = None
    if (nav.index[-1] - nav.index[0]).days >= 400:
        yearly = nav.resample("ME").last().pct_change(12).dropna()
        worst_12m = float(yearly.min() * 100) if len(yearly) else None
    lo, hi = band
    status = "within" if lo <= vol <= hi else "below" if vol < lo else "above"
    return {
        "available": True, "window": {"start": str(win.index[0].date()), "end": str(win.index[-1].date()), "years": round(span_years, 2)},
        "volatility_pct": vol, "cagr_pct": cagr, "max_drawdown_pct": _metric_value(dd),
        "max_drawdown_full_pct": _metric_value(full_dd), "full_history": {"start": str(nav.index[0].date()), "end": str(nav.index[-1].date())},
        "worst_12m_return_pct": worst_12m, "band": {"low": lo, "high": hi}, "status": status,
    }


def _metric_value(dd: dict) -> float | None:
    v = dd["metric"].value
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
