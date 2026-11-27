"""Zapis zajema v bazo: posnetki, dogodki, združevanje v objekte (dedupe)."""
import json
import math
from difflib import SequenceMatcher

from .util import norm_text, now_iso

FIELDS = [
    "url", "title", "property_type", "city", "city_norm", "lat", "lon", "area_m2", "land_m2",
    "year_built", "price", "estimated_price", "seller", "description", "is_forced_sale",
    "sale_round", "auction_date", "share", "extra",
]


def _close(a, b, tol):
    if not a or not b:
        return None
    return abs(a - b) / max(a, b) <= tol


def _dist_m(a, b):
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return None
    r = 6371000
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def is_same_property(a, b):
    """Hevristika: isti objekt, če se ujemata kraj + površina (in zemljišče), ali
    koordinate + površina. Namenoma konzervativno – raje zgrešimo kot zlepimo."""
    area = _close(a.get("area_m2"), b.get("area_m2"), 0.03)
    if not area or (a.get("area_m2") or 0) < 20:
        return False
    land = _close(a.get("land_m2"), b.get("land_m2"), 0.10)
    if land is False:
        return False
    d = _dist_m(a, b)
    if d is not None:
        return d < 400
    if a.get("city_norm") and a.get("city_norm") == b.get("city_norm"):
        if land:
            return True
        # brez zemljišča zahtevamo še podoben naslov
        return SequenceMatcher(None, norm_text(a.get("title")), norm_text(b.get("title"))).ratio() > 0.6
    return False


def _find_property(db, row, listing_id):
    cands = db.all(
        "SELECT * FROM listings WHERE id <> ? AND property_id IS NOT NULL AND "
        "(city_norm = ? OR lat IS NOT NULL)",
        (listing_id, row["city_norm"]),
    )
    for c in cands:
        if is_same_property(row, c):
            return c
    return None


def _event(db, kind, listing_id, property_id, at, old=None, new=None, note=None):
    db.execute(
        "INSERT INTO events (listing_id, property_id, at, kind, old_value, new_value, note) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (listing_id, property_id, at, kind, old, new, note),
    )


def ingest(db, result, now=None):
    """Zapiše CollectResult. Vrne statistiko."""
    now = now or now_iso()
    run_id = db.insert(
        "INSERT INTO runs (source, started_at, n_listings, complete, error) VALUES (?, ?, ?, ?, ?)",
        (result.source, now, len(result.listings), int(result.complete), result.error),
    )
    # isti oglas večkrat v enem zajemu -> obdrži zadnjega
    result.listings = list({l.source_id: l for l in result.listings}.values())
    stats = {"new": 0, "price_drop": 0, "price_up": 0, "returned": 0, "removed": 0, "relisted": 0, "cross_posted": 0}

    for lst in result.listings:
        row = lst.as_dict()
        row["city_norm"] = norm_text(row["city"])
        row["is_forced_sale"] = int(bool(row["is_forced_sale"]))
        row["extra"] = json.dumps(row["extra"], ensure_ascii=False)
        old = db.one("SELECT * FROM listings WHERE source = ? AND source_id = ?", (lst.source, lst.source_id))

        if old is None:
            cols = ["source", "source_id"] + FIELDS + ["first_seen", "last_seen", "status"]
            vals = [lst.source, lst.source_id] + [row[f] for f in FIELDS] + [now, now, "active"]
            lid = db.insert(
                f"INSERT INTO listings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals
            )
            match = _find_property(db, row, lid)
            if match:
                pid = match["property_id"]
                if match["source"] == lst.source and match["status"] == "removed":
                    _event(db, "relisted", lid, pid, now, match["price"], row["price"],
                           f"prej {match['source_id']}")
                    stats["relisted"] += 1
                elif match["source"] != lst.source:
                    _event(db, "cross_posted", lid, pid, now, note=f"tudi na {match['source']}")
                    stats["cross_posted"] += 1
            else:
                pid = db.insert("INSERT INTO properties (created_at) VALUES (?)", (now,))
            db.execute("UPDATE listings SET property_id = ? WHERE id = ?", (pid, lid))
            db.execute("INSERT INTO snapshots (listing_id, seen_at, price, status) VALUES (?, ?, ?, ?)",
                       (lid, now, row["price"], "active"))
            _event(db, "new", lid, pid, now, new=row["price"])
            stats["new"] += 1
            continue

        lid, pid = old["id"], old["property_id"]
        changed = False
        if old["status"] != "active":
            _event(db, "returned", lid, pid, now, new=row["price"])
            stats["returned"] += 1
            changed = True
        if row["price"] and old["price"] and abs(row["price"] - old["price"]) >= 1:
            kind = "price_drop" if row["price"] < old["price"] else "price_up"
            _event(db, kind, lid, pid, now, old["price"], row["price"])
            stats[kind] += 1
            changed = True
        sets = ", ".join(f"{f} = ?" for f in FIELDS)
        db.execute(
            f"UPDATE listings SET {sets}, last_seen = ?, status = 'active' WHERE id = ?",
            [row[f] for f in FIELDS] + [now, lid],
        )
        if changed:
            db.execute("INSERT INTO snapshots (listing_id, seen_at, price, status) VALUES (?, ?, ?, ?)",
                       (lid, now, row["price"], "active"))

    # Umaknjeni: samo, če je zajem pokril celoten nabor vira
    if result.complete:
        gone = db.all(
            "SELECT id, property_id, price FROM listings WHERE source = ? AND status = 'active' AND last_seen < ?",
            (result.source, now),
        )
        for g in gone:
            db.execute("UPDATE listings SET status = 'removed' WHERE id = ?", (g["id"],))
            db.execute("INSERT INTO snapshots (listing_id, seen_at, price, status) VALUES (?, ?, ?, ?)",
                       (g["id"], now, g["price"], "removed"))
            _event(db, "removed", g["id"], g["property_id"], now, old=g["price"])
            stats["removed"] += 1

    db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (now_iso(), run_id))
    db.commit()
    return stats
