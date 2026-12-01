from aurelia import finance
from aurelia.agents import _due, clean_html


def test_dev_projection_residual_matches_target():
    i = finance.defaults("razvoj")
    r = finance.calc("razvoj", i)
    assert r["Skupaj stroški"] > 0 and r["Prihodki od prodaje"] > r["Skupaj stroški"]
    # pri rezidualni ceni zemljišča je marža enaka ciljni
    i2 = dict(i, land_price=r["Najvišja cena zemljišča pri ciljni marži"])
    r2 = finance.calc("razvoj", i2)
    assert abs(r2["Dobiček na stroške"] - i["target_margin_pct"] / 100) < 0.02


def test_hotel_projection_irr():
    r = finance.calc("hotel", finance.defaults("hotel"))
    assert r["NOI (1. leto)"] > 0 and r["IRR lastnega kapitala"] is not None
    assert finance.irr([-100, 110]) == 0.1


def test_parse_inputs_eu_numbers():
    i = finance.parse_inputs("razvoj", {"land_price": "250.000", "interest_pct": "6,5"})
    assert i["land_price"] == 250000 and i["interest_pct"] == 6.5


def test_clean_html_strips_scripts():
    out = clean_html('<h1 onclick="x()">A</h1><script>alert(1)</script><a href="javascript:x">b</a>')
    assert "script" not in out and "onclick" not in out and "javascript" not in out


def test_agent_due():
    from datetime import datetime
    from aurelia.agents import TZ
    now = datetime(2026, 12, 7, 9, 0, tzinfo=TZ)  # ponedeljek
    a = {"enabled": 1, "days": "0", "hour": 6, "last_run_at": None}
    assert _due(a, now)
    assert not _due(dict(a, hour=10), now)
    assert not _due(dict(a, last_run_at="2026-12-07T06:01:00+00:00"), now)
    assert not _due(dict(a, enabled=0), now)
