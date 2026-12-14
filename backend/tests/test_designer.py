"""Risk Profiler API (/api/v1/portfolio/designer, /api/v1/portfolio/design) on a synthetic NAV universe (no network)."""
import os

import numpy as np
import pandas as pd
import pytest
from data_pipeline.nav.store import NavStore
from fastapi.testclient import TestClient
from quant_engine import designer as qd
from sqlalchemy import select, text

from app.core.config import get_settings
from app.models import AmfiScheme, FundCategory, NavCoverage, Scheme, SchemeMapping
from app.services import analytics, quant

CATS = {"Money Market": "debt", "Short Duration": "debt", "Corporate Bond": "debt", "Government Bond": "debt",
        "Large-Cap": "equity", "Flexi Cap": "equity", "Large & Mid-Cap": "equity", "Mid-Cap": "equity", "Small-Cap": "equity"}


@pytest.fixture(scope="module")
def universe(migrated, loaded, tmp_path_factory):
    from app.db import session_factory

    tmp = tmp_path_factory.mktemp("designer")
    old = os.environ.get("QSMF_DATA_DIR")
    os.environ["QSMF_DATA_DIR"] = str(tmp)
    get_settings.cache_clear()
    analytics._rf_cached.cache_clear()
    quant._bundle_cache.clear()
    ids: dict[str, list[int]] = {}
    with session_factory()() as s:
        for t in ("fund_scores", "backtest_runs", "scheme_metrics", "scheme_mappings", "nav_coverage", "amfi_schemes"):
            s.execute(text(f"delete from {t}"))
        s.commit()
        store = NavStore(tmp / "silver" / "nav")
        idx = pd.bdate_range("2016-01-01", "2026-10-30")
        rng = np.random.default_rng(7)
        market = rng.normal(0.0004, 0.009, len(idx))
        k = 0
        for cat, kind in CATS.items():
            funds = list(s.scalars(select(Scheme).join(FundCategory, FundCategory.id == Scheme.category_id)
                                   .where(FundCategory.name == cat, Scheme.plan_type == "Direct", Scheme.option_type == "Growth",
                                          Scheme.is_insurer_fund.is_(False)).order_by(Scheme.id).limit(3)))
            assert funds, f"the sample CSV has no Direct Growth {cat} fund"
            for f in funds:
                code = str(930000 + k)
                k += 1
                r = rng.normal(0.00028, 0.0008, len(idx)) if kind == "debt" else 0.9 * market + rng.normal(0.0001, 0.003, len(idx))
                nav = 100 * np.cumprod(1 + r)
                s.add(AmfiScheme(code=code, name=f.name, amc="x", latest_nav=float(nav[-1])))
                s.flush()
                s.add(SchemeMapping(scheme_id=f.id, amfi_code=code, variant="growth", status="confirmed", method="t", matcher_version="t"))
                s.add(NavCoverage(amfi_code=code, source="t", first_date=idx[0].to_pydatetime(), last_date=idx[-1].to_pydatetime(), n_obs=len(idx)))
                store.upsert((code, d.date(), float(v), "t") for d, v in zip(idx, nav))
                ids.setdefault(cat, []).append(f.id)
        s.commit()
    yield ids
    if old is None:
        os.environ.pop("QSMF_DATA_DIR", None)
    else:
        os.environ["QSMF_DATA_DIR"] = old
    get_settings.cache_clear()
    analytics._rf_cached.cache_clear()
    quant._bundle_cache.clear()


def client():
    from app.main import app

    return TestClient(app)


def test_options_describe_questions_profiles_and_rules():
    o = client().get("/api/v1/portfolio/designer").json()
    assert len(o["questions"]) == len(qd.QUESTIONS) and all(len(q["options"]) >= 4 for q in o["questions"])
    assert [p["key"] for p in o["profiles"]] == qd.PROFILE_ORDER
    for p in o["profiles"]:
        assert sum(x["weight_pct"] for x in p["sleeves"]) == pytest.approx(100) and p["equity_pct"] + p["debt_pct"] == 100
    assert {r["key"] for r in o["rules"]} == {"established", "score"} and o["caveats"]
    assert "points" not in str(o["questions"])  # the page gets the wording only; scoring stays on the server


@pytest.mark.parametrize("profile", qd.PROFILE_ORDER)
def test_design_follows_the_profile_and_checks_its_risk(universe, profile):
    r = client().post("/api/v1/portfolio/design", json={"profile": profile, "amount": 250000})
    assert r.status_code == 200, r.text
    d = r.json()
    h = d["holdings"]
    assert sum(x["weight_pct"] for x in h) == pytest.approx(100)
    assert sum(x["amount"] for x in h) == 250000  # rupee split adds up exactly
    assert len({x["scheme_id"] for x in h}) == len(h)
    allowed = {i for v in universe.values() for i in v}
    assert all(x["scheme_id"] in allowed for x in h)
    for x in h:
        assert x["category"] in qd.SLEEVE_BY_KEY[x["sleeve"]].categories and x["years"] >= 5
    target = qd.PROFILE_BY_KEY[profile]
    assert d["profile"]["equity_pct"] == pytest.approx(target.equity_pct)
    assert {s["key"]: s["weight_pct"] for s in d["sleeves"]} == pytest.approx({k: float(v) for k, v in target.sleeves.items() if v})
    rc = d["risk_check"]
    assert rc["available"] and rc["window"]["years"] == pytest.approx(3, abs=0.05)
    assert rc["status"] in ("within", "above", "below") and rc["band"] == {"low": target.vol_band[0], "high": target.vol_band[1]}
    assert d["selection"]["key"] == "established" and d["caveats"]


def test_more_risk_means_more_volatility(universe):
    vols = [client().post("/api/v1/portfolio/design", json={"profile": p}).json()["risk_check"]["volatility_pct"] for p in qd.PROFILE_ORDER]
    assert vols == sorted(vols)


def test_answers_choose_the_profile_and_report_caps(universe):
    d = client().post("/api/v1/portfolio/design", json={"answers": [1, 4, 4, 4, 4]}).json()
    q = d["questionnaire"]
    assert q["profile_from_score"] == "aggressive" and q["profile"] == "moderately_conservative" and q["caps_applied"]
    assert d["profile"]["key"] == "moderately_conservative" and "amount" not in d["holdings"][0]


@pytest.mark.parametrize("body, message", [
    ({"profile": "reckless"}, "risk profile"),
    ({}, "risk profile"),
    ({"answers": [1, 2]}, "answer all"),
    ({"answers": [1, 2, 3, 4, "x"]}, "option numbers"),
    ({"answers": [9, 0, 0, 0, 0]}, "must be 0 to"),
    ({"profile": "balanced", "amount": -5}, "amount"),
    ({"profile": "balanced", "selection": "tips"}, "selection"),
])
def test_bad_requests_are_explained(universe, body, message):
    r = client().post("/api/v1/portfolio/design", json=body)
    assert r.status_code == 422 and message in r.json()["detail"]


def test_score_rule_without_scores_says_so(universe):
    r = client().post("/api/v1/portfolio/design", json={"profile": "balanced", "selection": "score"})
    assert r.status_code == 422 and "no eligible funds" in r.json()["detail"]
