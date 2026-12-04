import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dealfinder import digest, scoring
from dealfinder.collectors.base import CollectResult, Listing
from dealfinder.collectors.nepremicnine import NepremicnineCollector, parse_list_page
from dealfinder.collectors.sodnedrazbe import parse_rows
from dealfinder.db import DB
from dealfinder.pipeline import ingest, is_same_property

FX = Path(__file__).parent / "fixtures"
CAT = "https://www.nepremicnine.net/oglasi-prodaja/slovenija/hisa/"
T0 = datetime(2026, 6, 1, 6, tzinfo=timezone.utc)


def iso(dt):
    return dt.replace(microsecond=0).isoformat()


@pytest.fixture
def db():
    d = DB("sqlite:///:memory:")
    d.init_schema()
    yield d
    d.close()


def L(sid, price, **kw):
    base = dict(source="nepremicnine", source_id=sid, url=f"https://x/{sid}", title="KAMNIK, CENTER",
                city="Kamnik", area_m2=250, land_m2=900, property_type="Hiša, Samostojna")
    base.update(kw)
    return Listing(price=price, **base)


# --- parserji ---------------------------------------------------------------
def test_parse_nepremicnine():
    items, pages = parse_list_page((FX / "nepremicnine_list.html").read_text(), CAT)
    assert [i.source_id for i in items] == ["7526790", "6387983", "6462270"]
    b = items[1]
    assert (b.price, b.area_m2, b.land_m2, b.year_built, b.city) == (395000, 400, 700, 1800, "Bodešče")
    assert pages == {2, 3}


def test_parse_sodnedrazbe():
    data = json.loads((FX / "sodnedrazbe_list.json").read_text())
    ls = {l.source_id: l for l in parse_rows(data["list"])}
    nov = ls["20261127-0101-001"]          # hiša + parcela v paketu, 11. prodaja
    assert nov.is_forced_sale and nov.sale_round == 11
    assert nov.area_m2 == pytest.approx(54.6) and nov.land_m2 == 1792
    assert nov.estimated_price == 63140 and nov.price == pytest.approx(20223.36)
    prag = ls["20261126-0101-002"]         # ocena celote, ne seštevek
    assert prag.estimated_price == 19300 and prag.share == "11/80"


# --- pipeline ---------------------------------------------------------------
def test_price_drop_remove_relist_and_score(db):
    # dan 0: dva oglasa, zajem celoten
    ingest(db, CollectResult("nepremicnine", [L("1", 400000), L("2", 300000, city="Bled", title="BLED", area_m2=120)], True), iso(T0))
    # dan 30: znižanje
    ingest(db, CollectResult("nepremicnine", [L("1", 340000), L("2", 300000, city="Bled", title="BLED", area_m2=120)], True), iso(T0 + timedelta(30)))
    # dan 60: oglas 1 izgine
    s = ingest(db, CollectResult("nepremicnine", [L("2", 300000, city="Bled", title="BLED", area_m2=120)], True), iso(T0 + timedelta(60)))
    assert s["removed"] == 1
    # dan 100: isti objekt pod novim ID-jem in nižjo ceno
    s = ingest(db, CollectResult("nepremicnine", [L("9", 299000, description="Nujno prodam"), L("2", 300000, city="Bled", title="BLED", area_m2=120)], True), iso(T0 + timedelta(100)))
    assert s["relisted"] == 1

    pids = {r["property_id"] for r in db.all("SELECT property_id FROM listings WHERE source_id IN ('1','9')")}
    assert len(pids) == 1, "ponovna objava mora biti isti objekt"

    scoring.score_all(db, now=T0 + timedelta(100))
    top = scoring.top_candidates(db, by='distress', min_score=0)
    best = top[0]
    assert best["source_id"] == "9"
    txt = " ".join(best["reasons"])
    assert "znižana za 25%" in txt and "ponovno objavljen" in txt and "opažen 100 dni" in txt and "nujno" in txt


def test_partial_run_does_not_remove(db):
    ingest(db, CollectResult("nepremicnine", [L("1", 1), L("2", 2, city="X")], True), iso(T0))
    s = ingest(db, CollectResult("nepremicnine", [L("1", 1)], False), iso(T0 + timedelta(1)))
    assert s["removed"] == 0


def test_cross_post_detected(db):
    ingest(db, CollectResult("nepremicnine", [L("1", 200000)], True), iso(T0))
    s = ingest(db, CollectResult("other", [L("A", 210000, source="other", title="Kamnik center")], True), iso(T0))
    assert s["cross_posted"] == 1


def test_not_same_when_area_differs():
    a = dict(area_m2=200, land_m2=800, city_norm="kamnik", title="a")
    assert not is_same_property(a, dict(a, area_m2=240))
    assert is_same_property(a, dict(a, area_m2=203))


def test_auction_scoring_and_digest(db, monkeypatch):
    data = json.loads((FX / "sodnedrazbe_list.json").read_text())
    ingest(db, CollectResult("sodnedrazbe", parse_rows(data["list"]), True), iso(T0))
    scoring.score_all(db, now=T0)
    top = scoring.top_candidates(db, by='distress', min_score=0, limit=100)
    by = {t["source_id"]: t for t in top}
    nov = by["20261127-0101-001"]
    assert nov["score"] >= 75  # dražba + 11. prodaja + 32 % ocene
    # solastniški delež kaznovan
    assert by["20261126-0101-002"]["score"] < nov["score"]
    assert any("solastniški" in r for r in by["20261126-0101-002"]["reasons"])

    d = digest.build(db, days=7, now=T0 + timedelta(1), by='distress')
    assert "Novinci 42" in d["text"] and "<table" in d["html"]
    assert "DIGEST_TO" in digest.send(d) or "ni" in digest.send(d)


def test_collector_paginates(monkeypatch):
    html = (FX / "nepremicnine_list.html").read_text()
    calls = []

    c = NepremicnineCollector(categories=[CAT], max_pages=0, delay=0)
    monkeypatch.setattr(c, "allowed", lambda url: True)

    def fake(url):
        calls.append(url)
        return html if not url.endswith("/3/") else html.replace('href="/oglasi-prodaja/slovenija/hisa/3/"', "")
    monkeypatch.setattr(c, "fetch", fake)
    res = c.collect()
    assert calls == [CAT, CAT + "2/", CAT + "3/"]
    assert res.complete and len(res.listings) == 3


# --- novi slovenski viri ----------------------------------------------------
def test_parse_edrazbe_and_score(db):
    from dealfinder.collectors.sodnedrazbe import EDrazbeCollector
    data = json.loads((FX / "edrazbe_list.json").read_text())
    ls = {l.source_id: l for l in EDrazbeCollector(delay=0).parse(data["list"])}
    assert len(ls) == 5                      # paket Trubarjeva = 1 objava
    pol = ls["20261106-01010-001"]
    assert pol.source == "edrazbe" and not pol.is_forced_sale and pol.extra["public_auction"]
    assert (pol.area_m2, pol.year_built, pol.price, pol.city) == (136.8, 1900, 135600, "Polzela")
    assert ls["20261104-01040-001"].land_m2 == 835
    ingest(db, CollectResult("edrazbe", list(ls.values()), True), iso(T0))
    scoring.score_all(db, now=T0)
    by = {t["source_id"]: t for t in scoring.top_candidates(db, by='distress', min_score=0, limit=50)}
    assert any("javna dražba" in r for r in by["20261106-01010-001"]["reasons"])
    assert any("solastniški" in r for r in by["20261111-01010-001"]["reasons"])


def test_parse_gohome():
    from dealfinder.collectors.gohome import parse_list_page as gh
    items, nxt = gh((FX / "gohome_list.html").read_text())
    assert nxt == "https://www.gohome.si/nepremicnine/hisa/stran-2"
    by = {i.source_id: i for i in items}
    p = by["8611389"]
    assert (p.property_type, p.city, p.price, p.area_m2) == ("Hiša", "Prelože Pri Lokvi", 359000, 178.7)
    assert p.extra["orig_price"] == 394900 and p.extra["listed_at"] == "2026-05-28"
    assert p.url.startswith("https://ruj-meridoma.si/")
    k = by["8614567"]
    assert k.year_built == 1930 and k.seller == "www.dfi.si"
    assert by["8642207"].land_m2 == 1072


def test_gohome_history_scores_drop_and_age(db):
    from dealfinder.collectors.gohome import parse_list_page as gh
    items, _ = gh((FX / "gohome_list.html").read_text())
    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    ingest(db, CollectResult("gohome", items, False), iso(now))
    scoring.score_all(db, now=now)
    by = {t["source_id"]: t for t in scoring.top_candidates(db, by='distress', min_score=0, limit=50)}
    txt = " ".join(by["8611389"]["reasons"])
    assert "znižana" not in txt  # -9 % je pod pragom 10 %
    assert "na trgu ~183 dni" in txt


def test_backoff_on_429(monkeypatch):
    import dealfinder.collectors.base as base
    from dealfinder.collectors.gohome import GoHomeCollector

    class R:
        def __init__(self, code):
            self.status_code, self.headers, self.text = code, {"Retry-After": "1"}, "ok"
        def raise_for_status(self):
            pass
    seq = [R(429), R(429), R(200)]
    c = GoHomeCollector(delay=0)
    monkeypatch.setattr(c.session, "get", lambda url, **kw: seq.pop(0))
    slept = []
    monkeypatch.setattr(base.time, "sleep", lambda s: slept.append(s))
    assert c.fetch("https://www.gohome.si/x") == "ok" and slept == [1, 1]


def test_gohome_partial_when_page_cap(monkeypatch):
    from dealfinder.collectors.gohome import GoHomeCollector
    html = (FX / "gohome_list.html").read_text().replace(
        "<ul", '<p>Za iskalni niz "hiša" je bilo najdenih 1.739 nepremičninskih oglasov</p><ul', 1
    ).replace('rel="next"', "")
    c = GoHomeCollector(paths=["/nepremicnine/hisa"], delay=0)
    monkeypatch.setattr(c, "allowed", lambda u: True)
    monkeypatch.setattr(c, "fetch", lambda u: html)
    res = c.collect()
    assert len(res.listings) == 3 and not res.complete and "3 od 1739" in res.error


# --- Hrvaška in Italija -----------------------------------------------------
def test_parse_fina_csv(db):
    from dealfinder.collectors.fina import parse_csv
    ls = {l.source_id: l for l in parse_csv((FX / "fina_ocevidnik.csv").read_text(encoding="utf-8"), today="2026-11-27")}
    assert set(ls) == {"58903", "59155", "46171", "59255", "55551"}   # brez imovine in končanih
    p = ls["58903"]
    assert (p.sale_round, p.price, p.estimated_price, p.city) == (4, 1.0, 89500.0, "Donja Pačetina")
    assert p.extra["country"] == "HR" and p.extra["procedure"] == "stečaj"
    assert ls["59255"].share == "1/4"
    assert ls["46171"].extra["occupied"] and ls["46171"].property_type == "Kuća" and ls["46171"].city == "Rakitje"
    s = ls["55551"]
    assert s.property_type == "Stan" and s.area_m2 == 85.52 and s.city == "Split"

    ingest(db, CollectResult("fina", list(ls.values()), True), iso(T0))
    scoring.score_all(db, now=T0)
    by = {t["source_id"]: t for t in scoring.top_candidates(db, by='distress', min_score=0, limit=50)}
    assert by["58903"]["score"] >= 75 and any("4. prodaja" in r for r in by["58903"]["reasons"])
    assert any("ni prosta" in r for r in by["46171"]["reasons"])


def test_parse_pvp(db):
    from dealfinder.collectors.pvp import parse_items
    data = json.loads((FX / "pvp_list.json").read_text())
    ls = {l.title: l for l in parse_items(data["body"]["content"], "Umbria")}
    v = next(l for t, l in ls.items() if t.startswith("Villa"))
    assert v.price == 384000 and v.city == "Alessandria" and v.extra["country"] == "IT"
    assert v.url.endswith("idAnnuncio=790749") and v.source_id == "0060030091-35-LOTTO UNICO-alessandria"
    fol = next(l for l in ls.values() if l.city == "Foligno")
    assert fol.extra["occupied"] and fol.extra["min_offer"] == 157500

    # naslednji poskus prodaje istega lota z nižjo ceno -> price_drop
    ingest(db, CollectResult("pvp", list(ls.values()), True), iso(T0))
    again = parse_items([dict(data["body"]["content"][3], id=999, prezzoBaseAsta=288000.0)], "Piemonte")
    s = ingest(db, CollectResult("pvp", again, False), iso(T0 + timedelta(60)))
    assert s["price_drop"] == 1
    scoring.score_all(db, now=T0 + timedelta(60))
    top = {t["city"]: t for t in scoring.top_candidates(db, by='distress', min_score=0, limit=50)}
    r = " ".join(top["Alessandria"]["reasons"])
    assert "cena znižana za 25%" in r
    assert "d'epoca" in r or "dimora" in r


def test_pvp_collect_paginates(monkeypatch):
    from dealfinder.collectors.pvp import PVPCollector
    data = json.loads((FX / "pvp_list.json").read_text())["body"]
    c = PVPCollector(regions=["Umbria", "Toscana"], delay=0)
    monkeypatch.setattr(c, "discover_api", lambda: "/ric-x/ric-ms")
    calls = []
    def fake(region, page):
        calls.append((region, page))
        return data
    monkeypatch.setattr(c, "fetch", fake)
    res = c.collect()
    assert calls == [("Umbria", 0), ("Toscana", 0)] and res.complete and len(res.listings) == 4


def test_fina_merges_duplicate_rows():
    from dealfinder.collectors.fina import parse_csv
    text = (FX / "fina_ocevidnik.csv").read_text(encoding="utf-8")
    lines = text.strip().split("\n")
    dup = next(l for l in lines if '"58903"' in l).replace("89500.00", "12000.00").replace('"1.00";"1.00"', '"5.00";"5.00"')
    ls = parse_csv("\n".join(lines + [dup]), today="2026-11-27")
    one = [l for l in ls if l.source_id == "58903"]
    assert len(one) == 1 and one[0].price == 5.0 and one[0].estimated_price == 89500.0


def test_duplicates_in_one_run_do_not_create_price_events(db):
    s = ingest(db, CollectResult("x", [L("1", 100, source="x"), L("1", 90, source="x")], True), iso(T0))
    assert s["new"] == 1 and s["price_drop"] == 0
    # stari artefakt v bazi se ob init_schema pobriše
    lid = db.one("SELECT id, property_id, first_seen FROM listings WHERE source_id='1'")
    db.execute("INSERT INTO events (listing_id, property_id, at, kind, old_value, new_value) VALUES (?,?,?,?,?,?)",
               (lid["id"], lid["property_id"], lid["first_seen"], "price_drop", 100, 90))
    db.commit()
    db.init_schema()
    assert db.one("SELECT COUNT(*) AS n FROM events WHERE kind='price_drop'")["n"] == 0


# --- butični wellness hotel -------------------------------------------------
def _l(**kw):
    base = dict(status="active", title="", property_type="", description="", city="", area_m2=None,
                land_m2=None, lat=None, lon=None)
    base.update(kw)
    return base


def test_hotel_fit_ranks_manor_over_flat_and_warehouse():
    from dealfinder.hotelfit import score_fit
    manor, mr = score_fit([_l(title="Dvorec z gospodarskim poslopjem", property_type="Hiše", area_m2=620,
                              land_m2=8200, lat=46.24, lon=15.62,
                              description="Graščina iz 18. stoletja, park, razgled, mirna lega")])
    flat, _ = score_fit([_l(title="Stanovanje Maribor", property_type="Stanovanja", area_m2=60)])
    shed, sr = score_fit([_l(title="Skladišče Ljubljana", property_type="Poslovni prostori",
                             area_m2=900, description="industrijski objekt s skladiščem")])
    assert manor >= 80 and flat == 0 and shed < 20
    txt = " ".join(mr)
    assert "dvorec" in txt and "termalno" in txt and "Rogaška" in txt and "~13 sob" in txt
    assert "zemljišče 8200" in txt


def test_hotel_fit_word_boundaries():
    from dealfinder.hotelfit import score_fit
    # "gradbeni" ne sme šteti kot "grad", "parkirišče" ne kot "park"
    s, why = score_fit([_l(title="Hiša, KAMNIK", property_type="Hiša", area_m2=300,
                           description="v 4. gradbeni fazi, parkirišče pred hišo")])
    t = " ".join(why)
    assert "grad" not in t.replace("gradbeni", "") and "park" not in t


def test_hotel_ranking_combines(db, monkeypatch):
    from dealfinder import config
    monkeypatch.setattr(config, "RANK_BY", "hotel")
    ingest(db, CollectResult("nepremicnine", [
        L("v", 450000, title="VILA, PIRAN", city="Piran", area_m2=480, land_m2=2100,
          description="Zgodovinska vila s pogledom na morje, vrt, možnost bazena"),
        L("s", 90000, title="STANOVANJE, PIRAN", city="Piran", area_m2=55, land_m2=None,
          property_type="Stanovanje", description="Nujno prodam"),
    ], True), iso(T0))
    scoring.score_all(db, now=T0)
    top = scoring.top_candidates(db, min_score=0)
    assert [t["source_id"] for t in top] == ["v"]          # stanovanje izpade (fit < 40)
    assert top[0]["fit_score"] >= 70 and top[0]["rank_score"] > 0


def test_no_false_grad_turisticno_and_asta():
    from dealfinder.hotelfit import score_fit
    s, why = score_fit([_l(title="Hiša, PTUJ", property_type="Hiša", area_m2=260,
                           description="lep pogled na grad, turistična lega")])
    t = " ".join(why)
    assert "+30" not in t and "tip: hisa" in t
    assert scoring._has_kw("možnost nastanitev gostov", ["asta"]) == []
    assert scoring._has_kw("vendita all'asta giudiziaria", ["asta"]) == ["asta"]


def test_suspicious_drop_not_scored(db):
    ingest(db, CollectResult("nepremicnine", [L("1", 74000, extra={"orig_price": 820000})], False), iso(T0))
    scoring.score_all(db, now=T0)
    t = scoring.top_candidates(db, by="distress", min_score=0)[0]
    r = " ".join(t["reasons"])
    assert "znižana" not in r and "preveri" in r


def test_fina_city_cut():
    from dealfinder.collectors.fina import KO_RE
    import re as _re
    from dealfinder.collectors import fina
    rows = (FX / "fina_ocevidnik.csv").read_text(encoding="utf-8").replace(
        "k.o. Šestine.", "k.o. Daruvar i to kčbr. 12, kuća")
    ls = {l.source_id: l for l in fina.parse_csv(rows, today="2026-11-27")}
    assert ls["59155"].city == "Daruvar"


def test_manual_import_once(db, tmp_path, monkeypatch):
    from dealfinder.collectors import manual
    from dealfinder.util import now_iso
    f = tmp_path / "2026-11-30.json"
    f.write_text(json.dumps({"listings": [
        L("a1", 200000, source="casa").as_dict(), L("b1", 300000, source="njuskalo").as_dict()]}))
    monkeypatch.setattr(manual, "DATA_DIR", tmp_path)
    r1 = manual.import_pending(db, ingest, now_iso)
    r2 = manual.import_pending(db, ingest, now_iso)
    assert {x[1] for x in r1} == {"casa", "njuskalo"} and r2 == []


def test_landfit_buildable_plot_near_ljubljana():
    from dealfinder import landfit
    l = {"status": "active", "property_type": "Posest, Zazidljiva parcela", "title": "Brezovica",
         "description": "zazidljiva parcela, komunalno opremljena, primerna za vrstne hiše", "city": "Brezovica",
         "land_m2": 3200, "area_m2": None, "price": 280000, "lat": None, "lon": None, "extra": {"country": "SI"}}
    s, why = landfit.score_land([l])
    assert landfit.is_land([l]) and s >= 60, why
    farm = dict(l, property_type="Posest, Kmetijsko zemljišče", description="njiva", land_m2=600)
    assert landfit.score_land([farm])[0] < 30
    house = dict(l, property_type="Hiša", area_m2=200)
    assert not landfit.is_land([house])


def test_aisweep_to_listings_and_json():
    from dealfinder import ai
    from dealfinder.collectors.aisweep import to_listings
    items = ai.extract_json('Tu je:\n```json\n[{"url": "/vendita/123", "price": "250000", "land_m2": 1500, '
                            '"property_type": "Terreno edificabile", "country": "it"}]\n```')
    ls = to_listings(items, "https://www.casa.it/vendita/case/umbria/")
    assert ls[0].url == "https://www.casa.it/vendita/123" and ls[0].price == 250000
    assert ls[0].source == "ai:casa" and ls[0].extra["country"] == "IT"
    assert ai.extract_json('{"a": [1, 2]}') == {"a": [1, 2]}


def test_full_share_bonus():
    from dealfinder.util import share_is_explicit_full
    assert share_is_explicit_full("1/1") and share_is_explicit_full("1/1 (celota)") and share_is_explicit_full("celota")
    assert not share_is_explicit_full(None) and not share_is_explicit_full("1/2")
