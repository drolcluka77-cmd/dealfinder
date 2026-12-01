"""AI zajem: portali, ki nimajo API-ja in jih je težko razčleniti ali nas blokirajo.

Za vsak URL iz AI_SWEEP_URLS (in strani ?page=2..N):
1. poskusi navaden GET z vljudnim zamikom; besedilo strani (s povezavami) da Claudu,
   ki iz njega izlušči oglase kot JSON;
2. če portal strežnik zavrne (403/429), Claude stran prebere sam z orodjem web_fetch
   (Anthropicova infrastruktura). Če zavrne tudi tega, vir preskočimo – blokad ne obhajamo.

Zajem je vedno delni (complete=False), zato se oglasi nikoli ne označijo kot umaknjeni.
"""
import hashlib
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .. import ai, config
from .base import Blocked, CollectResult, Collector, Listing

SYSTEM = (
    "Si natančen pomočnik za zajem nepremičninskih oglasov. Vrneš SAMO JSON seznam, brez komentarjev. "
    "Ničesar si ne izmišljuj: če podatka ni na strani, ga izpusti ali daj null."
)
FIELDS = (
    'Za vsak oglas na strani vrni objekt s polji: "url" (absolutna povezava do oglasa), "source_id" '
    '(ID oglasa iz povezave, če obstaja), "title", "property_type" (kot na strani, npr. "Rustico/casale", '
    '"Terreno edificabile", "Hiša"), "city", "price" (število v EUR), "area_m2" (bivalna/uporabna površina), '
    '"land_m2" (zemljišče), "description" (do 200 znakov), "country" (ISO, npr. IT, SI, HR). '
    "Preskoči oglase za najem, oglase brez cene in promocijske bloke."
)


def page_urls(url, pages):
    out = [url]
    for n in range(2, pages + 1):
        out.append(url + ("&" if "?" in url else "?") + f"page={n}")
    return out


def page_text(html, base):
    """Besedilo strani z ohranjenimi povezavami, brez skript in navigacije."""
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "svg", "header", "footer", "nav", "form"]):
        t.decompose()
    for a in soup.find_all("a", href=True):
        a.replace_with(f"{a.get_text(' ', strip=True)} <{urljoin(base, a['href'])}>")
    text = re.sub(r"\n\s*\n+", "\n", soup.get_text("\n", strip=True))
    return text[:60000]


def to_listings(items, page_url):
    host = urlparse(page_url).netloc.replace("www.", "")
    source = "ai:" + host.split(".")[0]
    out = []
    for it in items or []:
        if not isinstance(it, dict) or not it.get("url"):
            continue
        url = urljoin(page_url, it["url"])
        sid = str(it.get("source_id") or "") or hashlib.sha1(url.encode()).hexdigest()[:16]

        def num(k):
            try:
                v = it.get(k)
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None

        out.append(Listing(
            source=source, source_id=sid, url=url, title=(it.get("title") or "")[:300],
            property_type=it.get("property_type") or "", city=it.get("city") or "",
            area_m2=num("area_m2"), land_m2=num("land_m2"), price=num("price"),
            description=(it.get("description") or "")[:500],
            extra={"country": (it.get("country") or "").upper() or None, "via": f"AI zajem · {host}"},
        ))
    return out


class AISweepCollector(Collector):
    name = "aisweep"

    def __init__(self, urls=None, pages=None, **kw):
        super().__init__(**kw)
        self.urls = urls if urls is not None else config.AI_SWEEP_URLS
        self.pages = pages or config.AI_SWEEP_MAX_PAGES

    def extract(self, url):
        try:
            if not self.allowed(url):
                raise Blocked("robots.txt")
            html = self.get(url).text
            text = page_text(html, url)
            reply = ai.ask(f"Stran: {url}\n\n{FIELDS}\n\nVSEBINA STRANI:\n{text}", system=SYSTEM, max_tokens=8000)
        except Blocked:
            reply = ai.ask(
                f"Z orodjem web_fetch preberi {url} (samo to stran). {FIELDS}",
                system=SYSTEM, tools=[ai.WEB_FETCH], max_tokens=8000,
            )
        items = ai.extract_json(reply, default=[])
        return to_listings(items if isinstance(items, list) else [], url)

    def collect(self):
        if not ai.enabled():
            return CollectResult("aisweep", [], complete=False, error="ANTHROPIC_API_KEY ni nastavljen")
        listings, errors, seen = [], [], set()
        for base in self.urls:
            for url in page_urls(base, self.pages):
                try:
                    got = [l for l in self.extract(url) if (l.source, l.source_id) not in seen]
                except Exception as e:  # en portal ne sme ustaviti ostalih
                    errors.append(f"{url}: {e}")
                    break
                if not got:
                    break  # prazna stran ali ponovitev -> konec strani
                seen.update((l.source, l.source_id) for l in got)
                listings += got
        return CollectResult("aisweep", listings, complete=False, error="; ".join(errors)[:1000] or None)
