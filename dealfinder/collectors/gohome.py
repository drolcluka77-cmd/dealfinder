"""GoHome.si – iskalnik, ki združuje oglase ~34 agencij in portalov.

Kartice imajo tudi zgodovino cene in datum objave, kar je dober signal
za znižanja, ki so se zgodila pred začetkom našega spremljanja.
Hranimo le povezavo do izvornega oglasa in osnovna dejstva.
"""
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .. import config
from .base import Blocked, CollectResult, Collector, Listing
from ..util import to_float

BASE = "https://www.gohome.si"
TITLE_RE = re.compile(r"^(?P<type>[^,]+),\s*(?P<city>.+?),\s*(?P<price>[\d.]+(?:,\d+)?)\s*€(?:,\s*(?P<area>[\d.]+(?:,\d+)?)\s*m2)?\s*$")
HIST_RE = re.compile(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})\s*-\s*([\d.]+(?:,\d+)?)\s*€")
LAND_RE = re.compile(r"([\d.]+(?:,\d+)?)\s*m2\s*(?:površine\s+)?zemlji|parcel\w*\s+velikosti\s+([\d.]+(?:,\d+)?)\s*m2", re.I)
YEAR_RE = re.compile(r"zgrajen\w*\s+l\.\s*(\d{4})", re.I)


def _num(s):
    """Evropski zapis: pika = tisočice, vejica = decimalke ('359.000', '1.072', '178,70')."""
    return to_float(s.replace(".", "")) if s else None


def parse_list_page(html):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for li in soup.select("li.result[data-estate-id]"):
        a = li.select_one("h2.result__title a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        m = TITLE_RE.match(title)
        ptype = city = None
        price = area = None
        if m:
            ptype, city = m.group("type").strip(), m.group("city").strip().title()
            price, area = _num(m.group("price")), _num(m.group("area"))
        t = li.select_one("time.result__date")
        src = li.select_one(".result__source")
        desc_el = li.select_one(".result__desc")
        desc = desc_el.get_text(" ", strip=True) if desc_el else ""

        hist = []
        for line in li.select(".price-history .tip__line"):
            hm = HIST_RE.search(line.get_text(" ", strip=True))
            if hm:
                d, mth, y, p = hm.groups()
                hist.append({"date": f"{y}-{int(mth):02d}-{int(d):02d}", "price": _num(p)})
        hist.sort(key=lambda h: h["date"])
        orig = hist[0]["price"] if hist else None

        lm = LAND_RE.search(desc)
        land = _num(lm.group(1) or lm.group(2)) if lm else None
        if ptype and re.search(r"zemlji|parcel|posest", ptype, re.I):
            # pri zemljiščih je m2 v naslovu velikost parcele, ne objekta
            land, area = land or area, None
        ym = YEAR_RE.search(desc)

        out.append(
            Listing(
                source="gohome",
                source_id=li["data-estate-id"],
                url=a.get("href"),
                title=title,
                property_type=ptype or "",
                city=city or "",
                area_m2=area,
                land_m2=land,
                year_built=int(ym.group(1)) if ym else None,
                price=price,
                seller=src.get_text(strip=True) if src else "",
                description=desc[:500],
                extra={
                    "listed_at": t.get("datetime") if t else None,
                    "price_history": hist,
                    "orig_price": orig,
                    "via": src.get_text(strip=True) if src else None,
                },
            )
        )
    nxt = soup.select_one('a[rel="next"]')
    return out, (urljoin(BASE, nxt["href"]) if nxt else None)


TOTAL_RE = re.compile(r"najden\w*\s+([\d.]+)\s+nepremi", re.I)


def parse_total(html):
    """'... je bilo najdenih 1.739 nepremičninskih oglasov' -> 1739"""
    m = TOTAL_RE.search(BeautifulSoup(html, "lxml").get_text(" ", strip=True))
    return int(m.group(1).replace(".", "")) if m else None


class GoHomeCollector(Collector):
    name = "gohome"

    def __init__(self, paths=None, max_pages=None, **kw):
        kw.setdefault("delay", config.GOHOME_DELAY)
        super().__init__(**kw)
        self.paths = paths or config.GOHOME_PATHS
        self.max_pages = config.GOHOME_MAX_PAGES if max_pages is None else max_pages

    def fetch(self, url):
        return self.get(url).text

    def collect(self):
        found, complete, error = {}, True, None
        for path in self.paths:
            url, n, total, got = urljoin(BASE, path), 0, None, 0
            while url:
                n += 1
                if self.max_pages and n > self.max_pages:
                    complete = False
                    break
                if not self.allowed(url):
                    error, complete = f"robots.txt ne dovoli {url}", False
                    break
                try:
                    html = self.fetch(url)
                    items, url = parse_list_page(html)
                except (Blocked, requests.RequestException) as e:
                    error, complete = str(e), False
                    break
                if total is None:
                    total = parse_total(html)
                for it in items:
                    if it.source_id not in found:
                        got += 1
                    found[it.source_id] = it
                if not items:
                    break
            # GoHome pokaže največ ~20 strani: zajem je celoten le, če smo dobili (skoraj) vse
            if total is None or got < 0.95 * total:
                complete = False
                if total and not error:
                    error = f"{path}: zajetih {got} od {total} (omejitev strani)"
        return CollectResult(self.name, list(found.values()), complete=complete, error=error)
