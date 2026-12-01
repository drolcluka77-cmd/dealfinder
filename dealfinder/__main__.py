"""CLI:  python -m dealfinder <ukaz>

  init                     ustvari tabele
  collect [--source X]     zajem (sodnedrazbe, nepremicnine; privzeto vsi)
  score                    izračun distress score
  top [--limit N]          izpis najboljših kandidatov
  digest [--days 7] [--send] [--out file.html]
  run [--digest-weekday 0] zajem + score; ob izbranem dnevu (0=pon) še digest (za cron)
  deal add|list            ročni pipeline posla
  export [--out file.csv]  izvoz kandidatov v CSV
"""
import argparse
import csv
import sys
from datetime import datetime, timezone

from . import config, digest, scoring
from .collectors.nepremicnine import NepremicnineCollector
from .collectors.aisweep import AISweepCollector
from .collectors.fina import FinaCollector
from .collectors.gohome import GoHomeCollector
from .collectors.pvp import PVPCollector
from .collectors.sodnedrazbe import EDrazbeCollector, SodneDrazbeCollector
from .db import DB
from .pipeline import ingest
from .util import now_iso

COLLECTORS = {
    "sodnedrazbe": SodneDrazbeCollector,
    "edrazbe": EDrazbeCollector,
    "gohome": GoHomeCollector,
    "nepremicnine": NepremicnineCollector,
    "fina": FinaCollector,
    "pvp": PVPCollector,
    "aisweep": AISweepCollector,
}
STAGES = ["kandidat", "desk_check", "ogled", "memo", "investitorji", "spv", "zavrnjeno"]


def cmd_collect(db, sources):
    for name in sources:
        try:
            res = COLLECTORS[name]().collect()
        except Exception as e:  # en pokvarjen vir ne sme ustaviti ostalih
            print(f"[{name}] NAPAKA: {e!r}")
            continue
        stats = ingest(db, res)
        flag = "celoten" if res.complete else "delni"
        print(f"[{name}] {len(res.listings)} oglasov ({flag} zajem) {stats}" + (f" NAPAKA: {res.error}" if res.error else ""))


def cmd_top(db, limit, by=None):
    from .digest import _label
    for c in scoring.top_candidates(db, limit=limit, by=by):
        print(f"[{c.get('rank_score')}|fit {c.get('fit_score')}|dist {c['score']}] "
              f"{c['price'] or 0:>10,.0f} €  {c['title']}  ({_label(c)})")
        print(f"       hotel: {'; '.join(c.get('fit_reasons') or [])}")
        print(f"       distress: {'; '.join(c['reasons'])}\n       {c['url']}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dealfinder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("collect"); p.add_argument("--source", choices=list(COLLECTORS))
    sub.add_parser("score")
    p = sub.add_parser("top"); p.add_argument("--limit", type=int, default=25)
    p.add_argument("--by", choices=["hotel", "land", "distress"])
    p = sub.add_parser("digest"); p.add_argument("--days", type=int, default=7)
    p.add_argument("--send", action="store_true"); p.add_argument("--out")
    p = sub.add_parser("run"); p.add_argument("--digest-weekday", type=int, default=0)
    p = sub.add_parser("deal"); p.add_argument("action", choices=["add", "list"])
    p.add_argument("--property", type=int); p.add_argument("--stage", choices=STAGES, default="kandidat")
    p.add_argument("--note", default="")
    p = sub.add_parser("export"); p.add_argument("--out", default="kandidati.csv")
    a = ap.parse_args(argv)

    db = DB()
    db.init_schema()

    if a.cmd == "init":
        print(f"Baza pripravljena ({db.kind}).")
    elif a.cmd == "collect":
        cmd_collect(db, [a.source] if a.source else [s for s in config.SOURCES if s in COLLECTORS])
    elif a.cmd == "score":
        print(f"Ocenjenih objektov: {scoring.score_all(db)}")
    elif a.cmd == "top":
        cmd_top(db, a.limit, a.by)
    elif a.cmd == "digest":
        d = digest.build(db, days=a.days)
        if a.out:
            open(a.out, "w", encoding="utf-8").write(d["html"])
        print(d["text"])
        if a.send:
            print(digest.send(d))
    elif a.cmd == "run":
        cmd_collect(db, [s for s in config.SOURCES if s in COLLECTORS])
        from .collectors.manual import import_pending
        for fname, src, n, stats in import_pending(db, ingest, now_iso):
            print(f"[ročni uvoz {fname}] {src}: {n} oglasov {stats}")
        print(f"Ocenjenih objektov: {scoring.score_all(db)}")
        print("--- TOP 15 ---")
        cmd_top(db, 15)
        if datetime.now(timezone.utc).weekday() == a.digest_weekday:
            today = datetime.now(timezone.utc).date().isoformat()
            sent = db.one("SELECT COUNT(*) AS n FROM runs WHERE source = 'digest' AND started_at >= ?", (today,))
            if sent["n"]:
                print("Digest je bil danes že poslan.")
            else:
                print(digest.send(digest.build(db, days=7)))
                db.execute("INSERT INTO runs (source, started_at, complete) VALUES ('digest', ?, 1)", (now_iso(),))
                db.commit()
    elif a.cmd == "deal":
        if a.action == "add":
            if not a.property:
                sys.exit("--property je obvezen")
            db.execute("INSERT INTO deals (property_id, stage, note, updated_at) VALUES (?, ?, ?, ?)",
                       (a.property, a.stage, a.note, now_iso()))
            db.commit()
            print("Dodano.")
        else:
            for r in db.all(
                "SELECT d.*, p.score, l.title, l.price, l.url FROM deals d JOIN properties p ON p.id = d.property_id "
                "JOIN listings l ON l.property_id = p.id ORDER BY d.updated_at DESC"
            ):
                print(f"#{r['property_id']} [{r['stage']}] score {r['score']} {r['title']} {r['price']} – {r['note']}\n   {r['url']}")
    elif a.cmd == "export":
        rows = scoring.top_candidates(db, limit=5000, min_score=0, min_fit=0)
        cols = ["property_id", "score", "source", "title", "property_type", "city", "price", "estimated_price",
                "area_m2", "land_m2", "year_built", "sale_round", "auction_date", "share", "first_seen", "url", "rank_score", "fit_score", "fit_reasons", "reasons"]
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for r in rows:
                w.writerow(["; ".join(r[c]) if c in ("reasons", "fit_reasons") else r.get(c) for c in cols])
        print(f"Izvoženo {len(rows)} -> {a.out}")
    db.close()


if __name__ == "__main__":
    main()
