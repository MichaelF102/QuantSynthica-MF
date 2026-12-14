"""Risk-profile portfolio designer: loads the eligible funds, applies quant_engine.designer, and checks the result's realised risk.

Rules live in quant_engine.designer; this module only gathers data and shapes the response. Nothing is predicted.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
from quant_engine import designer as qd
from quant_engine import portfolio as pf
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AMC, FundScore, FundSnapshot, IngestionRun, NavCoverage, Scheme, SchemeMetric
from app.services import lite
from app.services.portfolio import RequestError

MAX_AMOUNT = 1e10
RULES = {
    "established": ("Established funds", "Within each sleeve, the largest funds by assets with at least five years of NAV history. "
                    "Size is not a measure of future returns; it favours widely held, long-running funds."),
    "score": ("Highest QuantSynthica score", "Within each sleeve, the highest composite score in the fund's peer group. Our own research found "
              "no demonstrated selection advantage from this score after costs, so treat the picks as representatives, not predicted winners."),
}
CAVEATS = [
    "An illustration built by fixed rules from your answers, not investment advice. It does not know your taxes, existing investments, goals or liabilities.",
    "The allocation by profile is a published rule of thumb, not an optimisation, and it is not tailored beyond your answers.",
    "Historical risk figures describe the past few years of the funds chosen; future falls can be larger.",
    "Only Direct Growth schemes with a confirmed link to official NAV records are considered. Exit loads, expense ratios and taxes are not modelled.",
]


def options() -> dict[str, Any]:
    """Everything the page needs to render the questionnaire and the profile ladder. Static: no database access."""
    return {
        "version": qd.DESIGNER_VERSION,
        "questions": [{"key": q.key, "text": q.text, "options": [o for o, _ in q.options]} for q in qd.QUESTIONS],
        "profiles": [_profile(p) for p in qd.PROFILES],
        "sleeves": [{"key": s.key, "label": s.label, "tier": s.tier, "categories": list(s.categories), "role": s.role} for s in qd.SLEEVES],
        "rules": [{"key": k, "label": v[0], "description": v[1]} for k, v in RULES.items()],
        "caveats": CAVEATS,
    }


def _profile(p: qd.Profile) -> dict[str, Any]:
    return {"key": p.key, "label": p.label, "description": p.description, "horizon": p.horizon, "equity_pct": p.equity_pct,
            "debt_pct": 100 - p.equity_pct, "sleeves": [{"key": k, "label": qd.SLEEVE_BY_KEY[k].label, "weight_pct": float(w)} for k, w in p.sleeves.items() if w > 0],
            "vol_band": {"low": p.vol_band[0], "high": p.vol_band[1]}}


def candidates(session: Session) -> pd.DataFrame:
    """Direct Growth funds in the designer's categories, with fund house, size, history length, score and 3-year metrics."""
    cats = [c for s in qd.SLEEVES for c in s.categories]
    uni = lite.universe(session).reset_index()
    uni = uni[(uni["plan"] == "Direct") & uni["category"].isin(cats)]
    if uni.empty:
        return uni.assign(amc=[], aum=[], years=[], composite=[])
    ids = [int(i) for i in uni["scheme_id"]]
    amc = dict(session.execute(select(Scheme.id, AMC.name).join(AMC, AMC.id == Scheme.amc_id).where(Scheme.id.in_(ids))).all())
    score = dict(session.execute(select(FundScore.scheme_id, FundScore.composite).where(FundScore.scheme_id.in_(ids))).all())
    m = {r[0]: r[1:] for r in session.execute(select(SchemeMetric.scheme_id, SchemeMetric.ret_3y, SchemeMetric.vol_3y, SchemeMetric.max_dd_3y)
                                               .where(SchemeMetric.scheme_id.in_(ids))).all()}
    run = session.scalar(select(func.max(IngestionRun.id)).where(IngestionRun.status == "succeeded", IngestionRun.source == "yahoo_csv"))
    aum = dict(session.execute(select(FundSnapshot.scheme_id, FundSnapshot.net_assets)
                               .where(FundSnapshot.scheme_id.in_(ids), FundSnapshot.ingestion_run_id == run)).all()) if run else {}
    cov = {c: (f, last) for c, f, last in session.execute(select(NavCoverage.amfi_code, NavCoverage.first_date, NavCoverage.last_date)
                                                         .where(NavCoverage.amfi_code.in_(list(uni["code"])))).all()}

    def years(code: str) -> float:
        f, last = cov.get(code, (None, None))
        return (last - f).days / 365.25 if f and last else 0.0

    uni = uni.assign(
        amc=[amc.get(int(i), f"house {i}") for i in uni["scheme_id"]],
        aum=[aum.get(int(i)) for i in uni["scheme_id"]],
        years=[years(c) for c in uni["code"]],
        composite=[score.get(int(i)) for i in uni["scheme_id"]],
        ret_3y=[m.get(int(i), (None,) * 3)[0] for i in uni["scheme_id"]],
        vol_3y=[m.get(int(i), (None,) * 3)[1] for i in uni["scheme_id"]],
        max_dd_3y=[m.get(int(i), (None,) * 3)[2] for i in uni["scheme_id"]],
    )
    uni["aum"] = pd.to_numeric(uni["aum"], errors="coerce")
    uni["composite"] = pd.to_numeric(uni["composite"], errors="coerce")
    return uni


def _clean(v: Any) -> Any:
    return None if v is None or (isinstance(v, float) and pd.isna(v)) else (float(v) if isinstance(v, (int, float)) else v)


def design(session: Session, req: dict[str, Any]) -> dict[str, Any]:
    answers, profile = req.get("answers"), req.get("profile")
    quiz = None
    try:
        if answers is not None:
            if not isinstance(answers, list) or not all(isinstance(a, int) and not isinstance(a, bool) for a in answers):
                raise RequestError("answers must be a list of option numbers")
            quiz = qd.score_answers(answers)
            profile = quiz["profile"]
        if profile not in qd.PROFILE_BY_KEY:
            raise RequestError(f"choose a risk profile ({', '.join(qd.PROFILE_ORDER)}) or answer the questions")
        rule = req.get("selection", "established")
        amount = req.get("amount")
        if amount is not None:
            amount = float(amount)
            if not 0 < amount <= MAX_AMOUNT:
                raise RequestError("amount must be more than 0 and at most ₹1,000 crore")
        cands = candidates(session)
        picked = qd.select(profile, cands, rule)
    except qd.DesignError as exc:
        raise RequestError(str(exc)) from exc

    prof = qd.PROFILE_BY_KEY[profile]
    by_id = cands.set_index("scheme_id")
    holdings = []
    for h in picked["holdings"]:
        r = by_id.loc[h["scheme_id"]]
        row = {**h, "sleeve_label": qd.SLEEVE_BY_KEY[h["sleeve"]].label, "aum": _clean(r["aum"]), "years": round(float(r["years"]), 1),
               "composite": _clean(r["composite"]), "ret_3y": _clean(r["ret_3y"]), "vol_3y": _clean(r["vol_3y"]), "max_dd_3y": _clean(r["max_dd_3y"])}
        if amount is not None:
            row["amount"] = round(amount * h["weight_pct"] / 100)
        holdings.append(row)
    if amount is not None and holdings:  # rounding to whole rupees: give the difference to the largest holding so the total is exact
        big = max(holdings, key=lambda x: x["weight_pct"])
        big["amount"] += round(amount) - sum(x["amount"] for x in holdings)
    sleeves = []
    for s in qd.SLEEVES:
        target = float(prof.sleeves.get(s.key, 0))
        actual = sum(h["weight_pct"] for h in holdings if h["sleeve"] == s.key)
        if target or actual:
            sleeves.append({"key": s.key, "label": s.label, "tier": s.tier, "role": s.role, "target_pct": target, "weight_pct": actual})

    # realised risk of the designed mix, rebalanced monthly, on the funds' common history
    codes = [by_id.at[h["scheme_id"], "code"] for h in holdings]
    b = lite.load(session, codes, lite.universe(session))
    usable = [c for c in codes if c in b.panel.columns]
    if usable:
        w = {c: h["weight_pct"] for c, h in zip(codes, holdings) if c in usable}
        try:
            check = qd.risk_check(pf.portfolio_nav(b.panel, w, "M"), prof.vol_band)
        except pf.OptimisationError as exc:
            check = {"available": False, "reason": str(exc)}
    else:
        check = {"available": False, "reason": "no NAV history could be loaded for the selected funds"}
    notes = list(picked["notes"])
    if len(usable) < len(codes):
        notes.append("Some selected funds have NAV gaps or suspect moves, so the risk check uses the others only.")
    if check.get("available") and check["status"] != "within":
        notes.append(f"Over the last {check['window']['years']:g} years this mix was {'more' if check['status'] == 'above' else 'less'} volatile than the "
                     f"{prof.label.lower()} target range ({prof.vol_band[0]:g}% to {prof.vol_band[1]:g}%). Markets differ from period to period; "
                     f"consider the {'lower' if check['status'] == 'above' else 'higher'} profile if that matters to you.")
    equity = sum(h["weight_pct"] for h in holdings if qd.SLEEVE_BY_KEY[h["sleeve"]].tier == "Equity")
    return {
        "version": qd.DESIGNER_VERSION, "profile": {**_profile(prof), "equity_pct": equity, "debt_pct": 100 - equity},
        "questionnaire": quiz, "selection": {"key": rule, "label": RULES[rule][0], "description": RULES[rule][1]},
        "amount": amount, "sleeves": sleeves, "holdings": holdings, "risk_check": check, "notes": notes, "caveats": CAVEATS,
    }
