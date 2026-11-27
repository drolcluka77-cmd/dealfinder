"""Italija: Portale delle Vendite Pubbliche (pvp.giustizia.it) – uradni
portal vseh sodnih prodaj (izvršbe in stečaji).

Spletna stran uporablja JSON API; pot do njega vsebuje oznako različice
(npr. ric-496b258c-986a1b71), zato jo poiščemo ob vsakem zagonu.
Vsak neuspešen poskus prodaje se ponovi z nižjo izhodiščno ceno (običajno
-25 %). Ker je ID oglasa nov ob vsakem poskusu, za source_id uporabimo
sodišče + številko postopka + lot, da se znižanja vidijo kot price_drop.
"""
import re
from urllib.parse import urljoin

import requests

from .. import config
from .base import Blocked, CollectResult, Collector, Listing
from ..util import norm_text, to_float

BASE = "https://pvp.giustizia.it"
DETAIL = BASE + "/pvp/it/detail_annuncio.page?idAnnuncio={id}"
FALLBACK_RIC = "/ric-496b258c-986a1b71/ric-ms"
PAGE = 100


def _label(code):
    return (code or "").replace("_", " ").lower()


def parse_items(items, region=""):
    out = []
    for it in items:
        if it.get("tipoLotto") not in (None, "IMMOBILI"):
            continue
        ind = it.get("indirizzo") or {}
        coord = ind.get("coordinate") or {}
        city = (ind.get("citta") or "").strip()
        cats = it.get("categoriaBene") or []
        ptype = _label(cats[0]) if cats else _label(it.get("categoriaLotto"))
        disp = it.get("disponibilita") or []
        key = "-".join(
            str(x) for x in (it.get("codiceTribunale"), it.get("procedura"), it.get("numeroLotto"), norm_text(city))
        )
        desc = (it.get("descLotto") or "").strip()
        out.append(
            Listing(
                source="pvp",
                source_id=key,
                url=DETAIL.format(id=it.get("id")),
                title=f"{ptype.capitalize()}, {city}" + (f" ({ind.get('provincia')})" if ind.get("provincia") else ""),
                property_type=ptype,
                city=city,
                lat=to_float(coord.get("latitudine")),
                lon=to_float(coord.get("longitudine")),
                price=to_float(it.get("prezzoBaseAsta")),
                seller=it.get("tribunale") or "",
                description=desc[:600],
                is_forced_sale=True,
                auction_date=it.get("dataOraVendita"),
                extra={
                    "country": "IT",
                    "region": region,
                    "pvp_id": it.get("id"),
                    "publication_id": it.get("id"),
                    "case": f"{it.get('tribunale', '')} proc. {it.get('procedura')} lotto {it.get('numeroLotto')}",
                    "public_auction": True,
                    "min_offer": to_float(it.get("offertaMinima")),
                    "occupied": any(d in ("OCCUP", "OCCST") for d in disp),
                    "availability": sorted(set(disp)),
                    "category": it.get("categoriaLotto"),
                    "published_at": it.get("dataPubblicazione"),
                },
            )
        )
    return out


class PVPCollector(Collector):
    name = "pvp"

    def __init__(self, regions=None, max_price=None, **kw):
        super().__init__(**kw)
        self.regions = regions or config.PVP_REGIONS
        self.max_price = config.MAX_PRICE if max_price is None else max_price
        self.api = None

    def discover_api(self):
        """lista_annunci.page -> bo-xxxx -> fe-config -> ric-xxxx/ric-ms"""
        try:
            html = self.get(BASE + "/pvp/it/lista_annunci.page").text
            bo = re.search(r"(bo-[0-9a-f]{8}-[0-9a-f]{8})", html)
            if bo:
                cfg = self.get(f"{BASE}/{bo.group(1)}/bo-ms/fe-config/lista-annunci").text
                ric = re.search(r"(ric-[0-9a-f]{8}-[0-9a-f]{8}/ric-ms)", cfg)
                if ric:
                    return "/" + ric.group(1)
        except (Blocked, requests.RequestException):
            pass
        return FALLBACK_RIC

    def fetch(self, region, page):
        self.polite_wait()
        url = urljoin(BASE, f"{self.api}/ricerca/vendite")
        body = {"tipoLotto": "IMMOBILI", "filtroAnnunci": 1, "flagRicerca": 1, "regione": region}
        if self.max_price:
            body["prezzoBaseAstaMax"] = self.max_price
        r = self.session.post(
            url,
            params=[("language", "it"), ("page", page), ("size", PAGE), ("sort", "dataVendita,asc")],
            json=body,
            headers={"Origin": BASE, "Referer": BASE + "/pvp/it/lista_annunci.page"},
            timeout=60,
        )
        if r.status_code in (401, 403, 429):
            raise Blocked(f"HTTP {r.status_code}")
        r.raise_for_status()
        return (r.json() or {}).get("body") or {}

    def collect(self):
        self.api = self.discover_api()
        found, complete, error = {}, True, None
        for region in self.regions:
            page, total, got = 0, None, 0
            try:
                while True:
                    body = self.fetch(region, page)
                    total = body.get("totalElements", 0) if total is None else total
                    items = body.get("content") or []
                    for l in parse_items(items, region):
                        # več poskusov istega lota: obdrži najbližjo prodajo
                        if l.source_id not in found or (l.auction_date or "") < (found[l.source_id].auction_date or ""):
                            found[l.source_id] = l
                    got += len(items)
                    page += 1
                    if not items or body.get("last", True) or got >= total:
                        break
            except (Blocked, requests.RequestException, ValueError) as e:
                complete, error = False, f"{region}: {e}"
        return CollectResult(self.name, list(found.values()), complete=complete, error=error)
