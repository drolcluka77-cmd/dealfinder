"""Hrvaška: FINA Očevidnik nekretnina i pokretnina (ponip.fina.hr).

FINA javno objavlja celoten register sodnih e-dražb kot CSV. Vzamemo
nepremičnine, katerih nadmetanje se še ni končalo.
Zakonske spodnje meje: 1. dražba 4/5 (ovrha) ali 3/4 (stečaj) vrednosti,
2. dražba 3/5 oz. 1/2, v stečaju 3. dražba 1/4 in 4. dražba od 1 €.
"""
import csv
import io
import re
from datetime import datetime, timezone

import requests

from .base import Blocked, CollectResult, Collector, Listing
from ..util import to_float

CSV_URL = "https://ponip.fina.hr/ocevidnik-web/preuzmi/csv"
SEARCH_URL = "https://ponip.fina.hr/ocevidnik-web/pretrazivanje/nekretnina"
ROUNDS = {"prva": 1, "druga": 2, "treća": 3, "treca": 3, "četvrta": 4, "cetvrta": 4, "peta": 5}

KO_RE = re.compile(r"k\.\s*o\.\s*(?:\d+\s*,?\s*)?([A-ZČĆŠŽĐ][A-Za-zČĆŠŽĐčćšžđ .\-]+?)\s*(?:[,.;)(]|$)")
AREA_RE = re.compile(r"(?:ukupne\s+)?površin\w*\s+(?:od\s+)?([\d.]+(?:,\d+)?)\s*m", re.I)
AREA2_RE = re.compile(r"\b(?:od|sa)\s+([\d.]+(?:,\d+)?)\s*m", re.I)
SHARE_RE = re.compile(r"(\d+)\s*/\s*(\d+)\s*(?:suvlasni|dijel|nekretnine)", re.I)
OCC_RE = re.compile(r"\b(?:nije|nisu)\s+slobodn", re.I)


def _num(s):
    if s is None or s == "":
        return None
    s = str(s).strip()
    return to_float(s.replace(".", "").replace(",", ".")) if "," in s else to_float(s)


def _ptype(text):
    t = text.lower()
    if re.search(r"\bstan\b|etažn", t):
        return "Stan"
    if re.search(r"kuć|kuc|obiteljsk", t):
        return "Kuća"
    if "poslovn" in t or "hotel" in t or "apartman" in t:
        return "Poslovni prostor"
    if "zgrad" in t:
        return "Zgrada"
    return "Zemljište"


def parse_csv(text, today=None):
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";")
    out = []
    for r in reader:
        if (r.get("Vrsta predmeta prodaje") or "").strip().lower() != "nekretnina":
            continue
        end = (r.get("Datum i vrijeme završetka nadmetanja") or "").strip()
        if not end or end[:10] < today:
            continue
        opis = (r.get("Opis") or "").strip()
        nap = (r.get("Napomena uz detalje predmeta prodaje") or "").strip()
        text = f"{opis} {nap}"

        ko = KO_RE.search(opis)
        city = ko.group(1).strip() if ko else ""
        city = re.split(r"\s+(?:i\s+to|i|k\.?\s*č|kč|kc|zk|z\.\s*k|u\s+naravi)\b", city, flags=re.I)[0].strip().title()
        ptype = _ptype(opis)
        am = AREA_RE.search(opis) or AREA2_RE.search(opis)
        area = _num(am.group(1)) if am else None
        sm = SHARE_RE.search(text)
        share = f"{sm.group(1)}/{sm.group(2)}" if sm else "1/1"
        rnd = ROUNDS.get((r.get("Oznaka EJD") or "").strip().lower())
        start = (r.get("Datum i vrijeme početka nadmetanja") or "").strip()
        court = (r.get("Nadležno tijelo") or "").strip()
        case = (r.get("Poslovni broj spisa") or "").strip()
        bid_id = (r.get("ID nadmetanja") or "").strip()

        out.append(
            Listing(
                source="fina",
                source_id=bid_id,
                url=SEARCH_URL,
                title=f"{ptype}, {city or court}",
                property_type=ptype,
                city=city,
                area_m2=area if ptype != "Zemljište" else None,
                land_m2=area if ptype == "Zemljište" else None,
                price=_num(r.get("Početna cijena za nadmetanje")),
                estimated_price=_num(r.get("Utvrđena vrijednost")),
                seller=court,
                description=text[:600],
                is_forced_sale=True,
                sale_round=rnd,
                auction_date=start.replace(" ", "T") if start else None,
                share=share,
                extra={
                    "country": "HR",
                    "publication_id": bid_id,
                    "case": case,
                    "procedure": "stečaj" if case.upper().startswith("ST") else "ovrha",
                    "public_auction": True,
                    "occupied": bool(OCC_RE.search(text)),
                    "min_price": _num(r.get("Minimalna zakonska cijena ispod koje se predmet prodaje ne može prodati")),
                    "auction_end": end,
                    "security": _num(r.get("Iznos jamčevine")),
                },
            )
        )
    return merge_by_id(out)


def merge_by_id(listings):
    """Isto nadmetanje ima lahko več vrstic (več predmetov) -> ena na ID."""
    by = {}
    for l in listings:
        if l.source_id not in by:
            by[l.source_id] = l
            continue
        a = by[l.source_id]
        a.price = max(x for x in (a.price, l.price, 0) if x is not None) or None
        a.estimated_price = max(x for x in (a.estimated_price, l.estimated_price, 0) if x is not None) or None
        a.area_m2 = a.area_m2 or l.area_m2
        a.land_m2 = a.land_m2 or l.land_m2
        if l.description and l.description not in a.description:
            a.description = (a.description + " | " + l.description)[:1200]
        a.extra["occupied"] = a.extra.get("occupied") or l.extra.get("occupied")
        if l.share != "1/1":
            a.share = l.share
    return list(by.values())


class FinaCollector(Collector):
    name = "fina"

    def collect(self):
        try:
            r = self.get(CSV_URL, retries=2)
            r.encoding = "utf-8"
            return CollectResult(self.name, parse_csv(r.text), complete=True)
        except (Blocked, requests.RequestException, csv.Error) as e:
            return CollectResult(self.name, [], complete=False, error=str(e))
