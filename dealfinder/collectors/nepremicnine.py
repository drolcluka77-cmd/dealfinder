"""Nepremicnine.net – seznam oglasov po kategorijah (HTML kartice .property-box).

Hrani le osnovna dejstva + povezavo (brez slik in celotnih opisov).
"""
import re
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .. import config
from .base import Blocked, CollectResult, Collector, Listing
from ..util import to_float

ID_RE = re.compile(r"_(\d+)/?$")
YEAR_RE = re.compile(r"^(1[5-9]\d\d|20\d\d)$")


def parse_list_page(html, category_url=""):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for box in soup.select("div.property-box"):
        meta = box.select_one('meta[itemprop="mainEntityOfPage"]')
        a = box.select_one("a.url-title-d") or box.select_one("a[href*='/oglasi-']")
        url = (meta.get("content") if meta else None) or (a.get("href") if a else None)
        if not url:
            continue
        m = ID_RE.search(url)
        if not m:
            continue
        title = (a.get("title") if a else "") or (box.select_one("h2").get_text(strip=True) if box.select_one("h2") else "")

        price_meta = box.select_one('meta[itemprop="price"]')
        price = to_float(price_meta.get("content")) if price_meta else None
        if price is None and box.select_one("h6"):
            price = to_float(box.select_one("h6").get_text())

        # "Prodaja: Hiša, Samostojna"
        typ_el = box.select_one(".property-details > span.font-roboto")
        ptype = re.sub(r"^\s*Prodaja:\s*", "", typ_el.get_text(" ", strip=True)) if typ_el else ""

        desc_el = box.select_one('[itemprop="description"]')
        desc = desc_el.get_text(" ", strip=True) if desc_el else ""

        area = land = year = None
        m2_vals = []
        for li in box.select('ul[itemprop="disambiguatingDescription"] li'):
            t = li.get_text("", strip=True)
            if "m2" in t.replace("²", "2"):
                m2_vals.append(to_float(t.replace("m2", "").replace("m²", "")))
            elif YEAR_RE.match(t):
                year = int(t)
        if m2_vals:
            area = m2_vals[0]
            land = m2_vals[1] if len(m2_vals) > 1 else None
        # rezerva iz opisa: "... 846 m2 zemljišča"
        if land is None:
            mm = re.search(r"([\d.,]+)\s*m2 zemlji", desc)
            land = to_float(mm.group(1)) if mm else None

        seller_el = box.select_one('[itemprop="seller"] meta[itemprop="name"]')
        city = title.split(",")[0].strip().title() if title else ""

        out.append(
            Listing(
                source="nepremicnine",
                source_id=m.group(1),
                url=url,
                title=title,
                property_type=ptype,
                city=city,
                area_m2=area,
                land_m2=land,
                year_built=year,
                price=price,
                seller=seller_el.get("content") if seller_el else "",
                description=desc[:500],  # le kratek povzetek s kartice
                extra={"category": category_url},
            )
        )
    # številke strani iz paginacije (/oglasi-prodaja/slovenija/hisa/3/)
    path = urlparse(category_url).path.rstrip("/") if category_url else ""
    pages = set()
    for a_el in soup.select("a[href]"):
        href = urlparse(a_el["href"]).path
        if path and href.startswith(path + "/"):
            mm = re.match(r"^(\d+)/?$", href[len(path) + 1:])
            if mm:
                pages.add(int(mm.group(1)))
    return out, pages


class NepremicnineCollector(Collector):
    name = "nepremicnine"

    def __init__(self, categories=None, max_pages=None, **kw):
        super().__init__(**kw)
        self.categories = categories or config.NEPREMICNINE_CATEGORIES
        self.max_pages = config.NEPREMICNINE_MAX_PAGES if max_pages is None else max_pages

    def page_url(self, base, n):
        base = base if base.endswith("/") else base + "/"
        return base if n == 1 else f"{base}{n}/"

    def fetch(self, url):
        self.polite_wait()
        r = self.session.get(url, timeout=60)
        if r.status_code in (403, 429, 503):
            raise Blocked(f"HTTP {r.status_code} na {url}")
        r.raise_for_status()
        return r.text

    def collect(self):
        found, complete, error = {}, True, None
        for cat in self.categories:
            n = 1
            while True:
                url = self.page_url(cat, n)
                if not self.allowed(url):
                    error, complete = f"robots.txt ne dovoli {url}", False
                    break
                try:
                    items, pages = parse_list_page(self.fetch(url), cat)
                    has_next = (n + 1) in pages
                except (Blocked, requests.RequestException) as e:
                    error, complete = str(e), False
                    break
                for it in items:
                    found[it.source_id] = it
                if not items or not has_next:
                    break
                n += 1
                if self.max_pages and n > self.max_pages:
                    complete = False  # nismo prišli do konca -> ne označuj umaknjenih
                    break
        return CollectResult(self.name, list(found.values()), complete=complete, error=error)
