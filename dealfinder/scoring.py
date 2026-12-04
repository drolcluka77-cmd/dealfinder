"""Distress score 0–100 na objekt (property) + razlogi v slovenščini."""
import json
import re
import statistics
from datetime import datetime, timezone

from . import config, hotelfit, landfit
from .util import norm_text, now_iso, parse_iso, share_is_explicit_full, share_is_full


def _has_kw(text, words):
    """besede z mejo na začetku (\\basta ne ujame 'nastanitev')"""
    t = norm_text(text)
    return [w for w in words if re.search(r"\b" + re.escape(w), t)]


def price_per_m2_medians(db):
    """mediana €/m² po kraju (aktivni oglasi z objektom, ne dražbe)."""
    rows = db.all(
        "SELECT city_norm, price, area_m2 FROM listings WHERE status = 'active' AND is_forced_sale = 0 "
        "AND price > 0 AND area_m2 >= 30"
    )
    by_city = {}
    for r in rows:
        by_city.setdefault(r["city_norm"], []).append(r["price"] / r["area_m2"])
    return {c: statistics.median(v) for c, v in by_city.items() if len(v) >= 5}


def score_property(listings, events, medians, now=None):
    now = now or datetime.now(timezone.utc)
    pts, why = 0, []

    def add(p, reason):
        nonlocal pts
        pts += p
        why.append(f"{'+' if p >= 0 else ''}{p} {reason}")

    active = [l for l in listings if l["status"] == "active"] or listings
    best = min(active, key=lambda l: l["price"] or 1e18)

    for l in listings:
        if isinstance(l.get("extra"), str):
            try:
                l["extra"] = json.loads(l["extra"] or "{}")
            except ValueError:
                l["extra"] = {}
        l["extra"] = l.get("extra") or {}

    # 1) prisilna prodaja / javna dražba
    forced = [l for l in active if l["is_forced_sale"]]
    public = [l for l in active if l["extra"].get("public_auction") and not l["is_forced_sale"]]
    if forced or public:
        f = (forced or public)[0]
        if forced:
            add(30, "sodna dražba / stečajna prodaja")
        else:
            add(15, "javna dražba (država, občina, družba)")
        rnd = f.get("sale_round") or 1
        if rnd >= 3:
            add(20, f"že {rnd}. prodaja")
        elif rnd == 2:
            add(10, "2. prodaja")
        if f.get("estimated_price") and f.get("price"):
            ratio = f["price"] / f["estimated_price"]
            if ratio <= 0.5:
                add(25, f"izklicna cena {ratio:.0%} ocenjene vrednosti")
            elif ratio <= 0.7:
                add(15, f"izklicna cena {ratio:.0%} ocenjene vrednosti")

    # 2) znižanja cene
    drops = [e for e in events if e["kind"] == "price_drop"]
    first_prices = [e["new_value"] for e in events if e["kind"] == "new" and e["new_value"]]
    first_prices += [l["extra"]["orig_price"] for l in listings if l["extra"].get("orig_price")]
    if first_prices and best.get("price"):
        cut = 1 - best["price"] / max(first_prices)
        if cut > 0.6 and not (forced or public):
            why.append(f"+0 ⚠ nenavadna sprememba cene −{cut:.0%} (preveri oglas)")
        elif cut >= 0.2:
            add(20, f"cena znižana za {cut:.0%}")
        elif cut >= 0.1:
            add(10, f"cena znižana za {cut:.0%}")
    if len(drops) >= 2:
        add(5, f"{len(drops)}× znižanje cene")

    # 3) čas na trgu (lastno opažanje)
    first_seen = min(parse_iso(l["first_seen"]) for l in listings)
    days = (now - first_seen).days
    label = f"opažen {days} dni"
    listed = [parse_iso(l["extra"]["listed_at"] + "T00:00:00+00:00") for l in listings if l["extra"].get("listed_at")]
    if listed:
        pdays = (now - min(listed)).days
        if pdays > days:
            days, label = pdays, f"na trgu ~{pdays} dni (datum portala)"
    if not (forced or public):
        if days >= 2 * config.LONG_DAYS:
            add(15, label)
        elif days >= config.LONG_DAYS:
            add(10, label)

    # 4) ponovne objave / več virov
    if any(e["kind"] == "relisted" for e in events):
        add(10, "ponovno objavljen")
    if len({l["source"] for l in listings}) > 1:
        add(5, "na več portalih")

    # 5) ključne besede
    text = " ".join(f"{l.get('title', '')} {l.get('description', '')}" for l in listings)
    kws = _has_kw(text, config.DISTRESS_KEYWORDS)
    if kws and not (forced or public):
        add(10, "ključne besede: " + ", ".join(kws[:3]))
    fit = _has_kw(text + " " + " ".join(l.get("property_type") or "" for l in listings), config.FIT_KEYWORDS)
    if fit:
        add(5, "tip/fit: " + ", ".join(fit[:3]))

    # 6) €/m² pod mediano kraja
    if best.get("price") and (best.get("area_m2") or 0) >= 30:
        med = medians.get(best.get("city_norm"))
        if med:
            r = (best["price"] / best["area_m2"]) / med
            if r < 0.6:
                add(15, f"€/m² {r:.0%} mediane kraja")
            elif r < 0.75:
                add(8, f"€/m² {r:.0%} mediane kraja")

    # celoten lastniški delež na dražbi je velika prednost (brez solastnikov in predkupnih zapletov)
    if any(l.get("is_forced_sale") for l in active) and any(share_is_explicit_full(l.get("share")) for l in active) \
            and all(share_is_full(l.get("share")) for l in active):
        add(15, "celoten delež 1/1")

    # kazni
    if any(not share_is_full(l.get("share")) for l in active):
        add(-25, f"le solastniški delež ({next(l['share'] for l in active if not share_is_full(l.get('share')))})")
    if any(l["extra"].get("occupied") for l in active):
        add(-10, "ni prosta (stanovalci/stvari)")
    is_land = all(
        any(w in norm_text(l.get("property_type")) for w in ("zemlji", "terren"))
        for l in active
    )
    # zemljišča se ne kaznujejo več: ocenjuje jih land fit (strategija "land")

    return max(0, min(100, pts)), why


def score_all(db, now=None):
    now_dt = parse_iso(now) if isinstance(now, str) else (now or datetime.now(timezone.utc))
    medians = price_per_m2_medians(db)
    props = db.all("SELECT id FROM properties")
    for p in props:
        listings = db.all("SELECT * FROM listings WHERE property_id = ?", (p["id"],))
        if not listings:
            continue
        events = db.all("SELECT * FROM events WHERE property_id = ? ORDER BY at", (p["id"],))
        s, why = score_property(listings, events, medians, now_dt)
        f, fwhy = hotelfit.score_fit(listings)
        rank = hotelfit.combined(s, f) if config.RANK_BY == "hotel" else s
        lf, lwhy = landfit.score_land(listings)
        strategy = "land" if landfit.is_land(listings) else "hotel"
        db.execute(
            "UPDATE properties SET score = ?, score_reasons = ?, fit_score = ?, fit_reasons = ?, "
            "rank_score = ?, land_score = ?, land_reasons = ?, land_rank = ?, strategy = ?, scored_at = ? WHERE id = ?",
            (s, json.dumps(why, ensure_ascii=False), f, json.dumps(fwhy, ensure_ascii=False), rank,
             lf, json.dumps(lwhy, ensure_ascii=False), hotelfit.combined(s, lf), strategy, now_iso(), p["id"]),
        )
    db.commit()
    return len(props)


def top_candidates(db, limit=25, max_price=None, min_score=None, active_only=True, min_fit=None, by=None):
    """by="hotel": hotel fit >= FIT_MIN, po skupni oceni, do HOTEL_MAX_PRICE;
    by="land": razvojna zemljišča (land fit >= LAND_MIN), do LAND_MAX_PRICE;
    by="distress": samo distress točke."""
    by = by or config.RANK_BY
    if by == "hotel":
        max_price = config.HOTEL_MAX_PRICE if max_price is None else max_price
        min_fit = config.FIT_MIN if min_fit is None else min_fit
        min_score = 0 if min_score is None else min_score
        where = "COALESCE(p.strategy, 'hotel') = 'hotel' AND COALESCE(p.fit_score, 0) >= ? AND p.score >= ?"
        order = "p.rank_score DESC, p.fit_score DESC"
        params = (min_fit, min_score, max_price)
    elif by == "land":
        max_price = config.LAND_MAX_PRICE if max_price is None else max_price
        min_fit = config.LAND_MIN if min_fit is None else min_fit
        min_score = 0 if min_score is None else min_score
        where = "p.strategy = 'land' AND COALESCE(p.land_score, 0) >= ? AND p.score >= ?"
        order = "p.land_rank DESC, p.land_score DESC"
        params = (min_fit, min_score, max_price)
    else:
        max_price = config.MAX_PRICE if max_price is None else max_price
        min_score = config.MIN_SCORE if min_score is None else min_score
        where, order = "p.score >= ?", "p.score DESC"
        params = (min_score, max_price)
    rows = db.all(
        "SELECT p.id AS property_id, p.score, p.score_reasons, p.fit_score, p.fit_reasons, p.rank_score, "
        "p.land_score, p.land_reasons, p.land_rank, p.strategy, l.* "
        "FROM properties p JOIN listings l ON l.property_id = p.id "
        f"WHERE {where} AND l.price <= ? " + ("AND l.status = 'active' " if active_only else "")
        + f"ORDER BY {order}, l.price ASC",
        params,
    )
    seen, out = set(), []
    for r in rows:
        if r["property_id"] in seen:
            continue
        seen.add(r["property_id"])
        r["reasons"] = json.loads(r.pop("score_reasons") or "[]")
        r["fit_reasons"] = json.loads(r.get("fit_reasons") or "[]")
        r["land_reasons"] = json.loads(r.get("land_reasons") or "[]")
        out.append(r)
        if len(out) >= limit:
            break
    return out
