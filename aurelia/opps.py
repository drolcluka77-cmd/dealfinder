"""Pregled priložnosti: presejanje (statusi), filtri in izračunane številke za seznam."""
import json
import re
from datetime import date, datetime, timezone

from dealfinder import scoring
from dealfinder.util import share_is_explicit_full, share_is_full
from dealfinder.util import now_iso

STATUSES = {"nova": "Nova", "zanimiva": "Zanimiva", "ozji": "Ožji izbor", "zavrnjena": "Zavrnjena"}
VIEWS = {"pregled": "Za pregled", "ozji": "Ožji izbor", "zavrnjene": "Zavrnjene", "vse": "Vse"}
VERDICTS = {"zanimivo": "Zanimivo", "preveriti": "Preveriti", "ni primerno": "Ni primerno"}
COUNTRIES = {"SI": "Slovenija", "HR": "Hrvaška", "AT": "Avstrija", "IT": "Italija"}
SOURCE_COUNTRY = {"sodnedrazbe": "SI", "edrazbe": "SI", "gohome": "SI", "nepremicnine": "SI", "fina": "HR",
                  "pvp": "IT", "ai:casa": "IT", "ai:gate-away": "IT", "ai:astegiudiziarie": "IT",
                  "ai:immobiliare": "IT", "ai:idealista": "IT", "ai:willhaben": "AT", "ai:njuskalo": "HR",
                  "ai:crozilla": "HR", "njuskalo": "HR", "idealista": "IT", "casa": "IT", "immobiliare": "IT"}
RESURFACE_DROP = 0.05   # zavrnjena se vrne, če cena pade za 5 % ali več


def upsert_state(db, pid, **fields):
    fields["updated_at"] = now_iso()
    row = db.one("SELECT property_id FROM opp_state WHERE property_id = ?", (pid,))
    if row:
        db.execute(f"UPDATE opp_state SET {', '.join(f'{k} = ?' for k in fields)} WHERE property_id = ?",
                   list(fields.values()) + [pid])
    else:
        cols = ["property_id"] + list(fields)
        db.execute(f"INSERT INTO opp_state ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                   [pid] + list(fields.values()))


def parse_verdict(text):
    m = re.search(r"VERDIKT:\s*\**\s*(zanimivo|preveriti|ni primerno)", text or "", re.I)
    return m.group(1).lower() if m else None


def get_setting(db, key, default=None):
    r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return r["value"] if r else default


def set_setting(db, key, value):
    if db.one("SELECT key FROM settings WHERE key = ?", (key,)):
        db.execute("UPDATE settings SET value = ? WHERE key = ?", (value, key))
    else:
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))


def _extra(r):
    e = r.get("extra")
    if isinstance(e, str):
        try:
            return json.loads(e or "{}")
        except ValueError:
            return {}
    return e or {}


def country_of(r):
    c = (_extra(r).get("country") or "").upper()
    return c or SOURCE_COUNTRY.get(r.get("source") or "", "")


def _days_between(a, b):
    try:
        return (b - date.fromisoformat(str(a)[:10])).days
    except (TypeError, ValueError):
        return None


def enrich(db, rows, tab):
    """Doda stanje presejanja, AI verdikt, državo, €/m², popust, znižanja, dni na trgu, rok dražbe."""
    if not rows:
        return rows
    ids = [r["property_id"] for r in rows]
    marks = ",".join("?" * len(ids))
    states = {s["property_id"]: s for s in db.all(f"SELECT * FROM opp_state WHERE property_id IN ({marks})", ids)}
    drops = {}
    for e in db.all(f"SELECT property_id, old_value, new_value FROM events WHERE kind = 'price_drop' "
                    f"AND property_id IN ({marks})", ids):
        d = drops.setdefault(e["property_id"], [0, None])
        d[0] += 1
        try:
            d[1] = max(d[1] or 0, float(e["old_value"]))
        except (TypeError, ValueError):
            pass
    projects = {p["property_id"]: p["id"] for p in db.all(
        f"SELECT id, property_id FROM projects WHERE property_id IN ({marks})", ids)}
    today = datetime.now(timezone.utc).date()
    for r in rows:
        st = states.get(r["property_id"]) or {}
        r["state"] = "projekt" if r["property_id"] in projects else st.get("status") or "nova"
        r["project_id"] = projects.get(r["property_id"])
        r["reason"] = st.get("reason")
        r["ai_verdict"] = st.get("ai_verdict")
        r["country"] = country_of(r)
        ex = _extra(r)
        size = (r.get("land_m2") or r.get("area_m2")) if tab == "land" else (r.get("area_m2") or r.get("land_m2"))
        r["eur_m2"] = r["price"] / size if r.get("price") and size else None
        est = r.get("estimated_price")
        r["discount"] = (1 - r["price"] / est) if r.get("price") and est and est > r["price"] else None
        n, top = drops.get(r["property_id"], [0, None])
        orig = max(filter(None, [top, ex.get("orig_price")]), default=None)
        r["drop_n"] = n
        r["drop_pct"] = (1 - r["price"] / orig) if orig and r.get("price") and orig > r["price"] else None
        r["days_on_market"] = _days_between(ex.get("listed_at") or r.get("first_seen"), today)
        r["auction_in"] = -_days_between(r.get("auction_date"), today) if r.get("auction_date") else None
        r["share_full"] = share_is_explicit_full(r.get("share"))
        r["share_partial"] = not share_is_full(r.get("share"))
        r["resurfaced"] = bool(r["state"] == "zavrnjena" and st.get("price_at") and r.get("price")
                               and r["price"] <= st["price_at"] * (1 - RESURFACE_DROP))
    return rows


def query(db, tab, f):
    """Vrne (vrstice, štetje po pogledih). f: dict filtrov iz URL-ja."""
    rows = enrich(db, scoring.top_candidates(db, limit=1500, by=tab), tab)
    since = f.get("since")
    out, counts = [], {k: 0 for k in VIEWS}
    for r in rows:
        if f.get("country") and r["country"] != f["country"]:
            continue
        if f.get("q") and f["q"].lower() not in f"{r.get('city') or ''} {r.get('title') or ''}".lower():
            continue
        if f.get("pmin") and (r.get("price") or 0) < f["pmin"]:
            continue
        if f.get("pmax") and (r.get("price") or 0) > f["pmax"]:
            continue
        if f.get("source") and r.get("source") != f["source"]:
            continue
        if f.get("auction") and not r.get("is_forced_sale"):
            continue
        if f.get("full") and not r.get("share_full"):
            continue
        if f.get("verdict") and r.get("ai_verdict") != f["verdict"]:
            continue
        if f.get("new") and since and (r.get("first_seen") or "") < since:
            continue
        view = ("zavrnjene" if r["state"] == "zavrnjena" and not r["resurfaced"]
                else "ozji" if r["state"] in ("ozji", "projekt") else "pregled")
        counts[view] += 1
        counts["vse"] += 1
        r["view"] = view
        if f["view"] == "vse" or f["view"] == view:
            out.append(r)
    return out, counts


def auctions_by_month(db, months=12):
    """Število novih dražb (prisilnih prodaj), ki jih je Deal Finder prvič opazil, po mesecih in državah."""
    rows = db.all(
        "SELECT SUBSTR(l.first_seen, 1, 7) AS m, l.source, COUNT(*) AS n FROM listings l "
        "WHERE l.is_forced_sale = 1 OR l.is_forced_sale = TRUE GROUP BY 1, 2 ORDER BY 1"
        if db.kind == "sqlite" else
        "SELECT SUBSTR(l.first_seen, 1, 7) AS m, l.source, COUNT(*) AS n FROM listings l "
        "WHERE l.is_forced_sale GROUP BY 1, 2 ORDER BY 1")
    out = {}
    for r in rows:
        c = SOURCE_COUNTRY.get(r["source"], "drugo")
        out.setdefault(r["m"], {}).setdefault(c, 0)
        out[r["m"]][c] += r["n"]
    keys = sorted(out)[-months:]
    return [(k, out[k], sum(out[k].values())) for k in keys]
