"""Ročni (tedenski) zajem s komercialnih portalov.

Tedenski pregled portalov (Nepremicnine.net, Njuškalo, Bolha, Casa.it,
Idealista …) se opravi prek brskalnika z domačega interneta, rezultat pa se
shrani kot JSON v data/manual/<datum>.json in commita v repozitorij.
Ob naslednjem zagonu se vsaka še neuvožena datoteka uvozi enkrat.
"""
import json
from pathlib import Path

from .base import CollectResult, Listing

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "manual"


def load_file(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    by = {}
    for d in data["listings"]:
        by.setdefault(d["source"], []).append(Listing(**d))
    return [CollectResult(src, items, complete=False) for src, items in by.items()]


def pending_files(db):
    if not DATA_DIR.exists():
        return []
    done = {r["source"] for r in db.all("SELECT source FROM runs WHERE source LIKE 'manual:%'")}
    return [p for p in sorted(DATA_DIR.glob("*.json")) if f"manual:{p.name}" not in done]


def import_pending(db, ingest, now_iso):
    out = []
    for p in pending_files(db):
        for res in load_file(p):
            out.append((p.name, res.source, len(res.listings), ingest(db, res)))
        db.execute("INSERT INTO runs (source, started_at, complete) VALUES (?, ?, 1)", (f"manual:{p.name}", now_iso()))
        db.commit()
    return out
