import numpy as np
import pandas as pd
import pytest

from quant_engine import designer as d


def _cands(per_cat: int = 3, amcs: int = 12, missing: tuple[str, ...] = ()) -> pd.DataFrame:
    rows, sid = [], 1
    cats = [c for s in d.SLEEVES for c in s.categories if c not in missing]
    for c in cats:
        for i in range(per_cat):
            rows.append({"scheme_id": sid, "name": f"{c} fund {i}", "category": c, "amc": f"AMC{sid % amcs}",
                         "aum": float(1000 - i * 100) if i != 1 else np.nan, "years": 8.0 - i, "composite": 50.0 + i * 10})
            sid += 1
    return pd.DataFrame(rows)


def test_profiles_are_complete_and_ordered_by_risk():
    for p in d.PROFILES:
        assert sum(p.sleeves.values()) == 100 and set(p.sleeves) <= set(d.SLEEVE_BY_KEY)
        assert p.vol_band[0] < p.vol_band[1]
    eq = [p.equity_pct for p in d.PROFILES]
    assert eq == sorted(eq) and len(set(eq)) == len(eq)  # each step up the ladder takes more equity risk
    assert [p.vol_band[1] for p in d.PROFILES] == sorted(p.vol_band[1] for p in d.PROFILES)


def test_score_bands_cover_every_total():
    assert d.BANDS[-1][0] == d.MAX_SCORE
    assert d.score_answers([4, 4, 4, 4, 4])["profile"] == "aggressive"
    assert d.score_answers([0, 0, 0, 0, 0])["profile"] == "conservative"
    assert d.score_answers([2, 2, 2, 2, 3])["profile"] == "balanced"  # 11 points


def test_short_horizon_and_panic_selling_cap_the_profile():
    r = d.score_answers([0, 4, 4, 4, 4])
    assert r["profile_from_score"] == "growth" and r["profile"] == "conservative" and len(r["caps_applied"]) == 1
    r = d.score_answers([4, 0, 4, 4, 4])
    assert r["profile"] == "moderately_conservative"
    r = d.score_answers([2, 4, 4, 4, 4])  # 18 points, but 3 to 5 years
    assert r["profile"] == "balanced"
    assert d.score_answers([1, 0, 0, 0, 0])["caps_applied"] == []  # a cap never raises a profile


def test_invalid_answers_are_rejected():
    with pytest.raises(d.DesignError):
        d.score_answers([1, 2, 3])
    with pytest.raises(d.DesignError):
        d.score_answers([9, 0, 0, 0, 0])


@pytest.mark.parametrize("profile", d.PROFILE_ORDER)
def test_selection_matches_the_profile_allocation(profile):
    out = d.select(profile, _cands())
    h = pd.DataFrame(out["holdings"])
    assert h["weight_pct"].sum() == pytest.approx(100)
    assert h["scheme_id"].is_unique
    by_sleeve = h.groupby("sleeve")["weight_pct"].sum()
    for k, w in d.PROFILE_BY_KEY[profile].sleeves.items():
        assert by_sleeve.get(k, 0) == pytest.approx(w)
        assert (h["sleeve"] == k).sum() == d.funds_for_weight(w)
    for _, r in h.iterrows():
        assert r["category"] in d.SLEEVE_BY_KEY[r["sleeve"]].categories
    assert out["notes"] == []


def test_established_rule_prefers_size_then_history_and_spreads_categories():
    out = d.select("aggressive", _cands(amcs=1000))  # every fund its own house, so only the ranking decides
    div = [x for x in out["holdings"] if x["sleeve"] == "diversified"]  # 45% -> three funds
    assert len(div) == 3 and len({x["category"] for x in div}) == 3  # one per category before any second pick
    assert all(x["name"].endswith("fund 0") for x in div)  # the largest fund of each category


def test_score_rule_prefers_the_highest_score():
    out = d.select("aggressive", _cands(amcs=1000), rule="score")
    lc = [x for x in out["holdings"] if x["sleeve"] == "large_cap"]
    assert lc[0]["name"] == "Large-Cap fund 2"  # composite 70 beats 60 and 50


def test_fund_houses_are_not_repeated_while_others_are_available():
    out = d.select("aggressive", _cands(amcs=40))
    amcs = [x["amc"] for x in out["holdings"]]
    assert len(amcs) == len(set(amcs))
    # with only two fund houses in total the selection still completes, repeating them
    out2 = d.select("aggressive", _cands(amcs=2))
    assert sum(x["weight_pct"] for x in out2["holdings"]) == pytest.approx(100)


def test_one_sleeve_does_not_take_two_funds_from_the_same_house_when_others_exist():
    c = _cands(amcs=1000)
    div = c["category"].isin(d.SLEEVE_BY_KEY["diversified"].categories)
    c.loc[div & c["name"].str.endswith("fund 0"), "amc"] = "Same House"  # the top pick of every diversified category
    out = d.select("aggressive", c)
    houses = [x["amc"] for x in out["holdings"] if x["sleeve"] == "diversified"]
    assert len(houses) == 3 and houses.count("Same House") == 1


def test_short_histories_fall_back_with_a_note_and_too_short_are_excluded():
    c = _cands()
    c.loc[c["category"] == "Large-Cap", "years"] = [4.0, 3.5, 2.0]
    out = d.select("balanced", c)  # large-cap sleeve 20% -> two funds
    lc = [x for x in out["holdings"] if x["sleeve"] == "large_cap"]
    assert len(lc) == 2 and {x["name"] for x in lc} == {"Large-Cap fund 0", "Large-Cap fund 1"}
    assert any("Large-cap equity" in n and "3 years" in n for n in out["notes"])


def test_an_empty_sleeve_hands_its_weight_to_the_same_asset_tier():
    out = d.select("growth", _cands(missing=("Mid-Cap", "Small-Cap")))
    h = pd.DataFrame(out["holdings"])
    assert out["empty_sleeves"] == ["mid_small"] and h["weight_pct"].sum() == pytest.approx(100)
    eq = h[h["sleeve"].isin(["large_cap", "diversified"])]["weight_pct"].sum()
    assert eq == pytest.approx(70)  # the equity share is kept
    assert any("Mid and small-cap" in n for n in out["notes"])


def test_bad_inputs():
    with pytest.raises(d.DesignError):
        d.select("reckless", _cands())
    with pytest.raises(d.DesignError):
        d.select("balanced", _cands(), rule="hot_tips")
    with pytest.raises(d.DesignError):
        d.select("balanced", _cands().iloc[0:0])


def _nav(vol_daily: float, days: int = 1300, seed: int = 1) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2021-01-01", periods=days)
    return pd.Series(100 * np.cumprod(1 + rng.normal(0.0004, vol_daily, days)), index=idx)


def test_risk_check_measures_volatility_against_the_band():
    nav = _nav(0.005)  # about 7.9% a year
    r = d.risk_check(nav, (5.5, 9.5))
    assert r["available"] and r["status"] == "within" and 6.5 < r["volatility_pct"] < 9.5
    assert r["window"]["years"] == pytest.approx(3, abs=0.05)
    assert r["max_drawdown_pct"] < 0 and r["max_drawdown_full_pct"] <= r["max_drawdown_pct"]
    assert r["worst_12m_return_pct"] is not None
    assert d.risk_check(nav, (0, 4.5))["status"] == "above"
    assert d.risk_check(nav, (10.5, 16))["status"] == "below"


def test_risk_check_needs_a_year_of_common_history():
    assert d.risk_check(_nav(0.005, days=150), (0, 5))["available"] is False
    short = d.risk_check(_nav(0.005, days=400), (0, 20))
    assert short["available"] and short["window"]["years"] < 3  # uses what there is
