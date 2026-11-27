"""Dražbe na platformi Izstop: SodneDrazbe.si (sodišča) in eDražbe.si (država,
občine, upravitelji ...). Obe strani uporabljata isti javni JSON API.

En zapis v API-ju = en predmet prodaje; ena objava (publication) ima lahko več
predmetov (npr. hiša + parcele v paketu). Združimo jih v en Listing na objavo.
"""
import requests

from .base import Blocked, CollectResult, Collector, Listing
from ..util import share_is_full, to_float

API = "https://api.sodnedrazbe.si/public/publication/list"
# valueId za "Nepremičnina" (sale_subject 01)
SUBJECT_REAL_ESTATE = "2ee072ab-7833-48e6-9e83-d9cf8d7b92f0"
PAGE = 100


def _rel(row, key):
    r = row.get(key) or {}
    return r.get("valueContent") or ""


def parse_rows(rows, source="sodnedrazbe", site_url="https://sodnedrazbe.si/", forced=True):
    """Seznam zapisov iz API-ja -> seznam Listing (en na objavo)."""
    groups = {}
    for row in rows:
        if _rel(row, "saleSubjectRelation") not in ("", "Nepremičnina"):
            continue
        groups.setdefault(row.get("publicationId") or row.get("id"), []).append(row)

    out = []
    for pub_id, items in groups.items():
        seen, subjects = set(), []
        for it in items:
            sid = it.get("subjectId") or id(it)
            if sid not in seen:
                seen.add(sid)
                subjects.append(it)
        subjects.sort(key=lambda s: str(s.get("subjectId")))  # stabilen vrstni red med zagoni
        head = subjects[0]
        buildings = [s for s in subjects if _rel(s, "propertyKindRelation") != "Zemljiška parcela"]
        parcels = [s for s in subjects if _rel(s, "propertyKindRelation") == "Zemljiška parcela"]
        main = buildings[0] if buildings else head

        area = sum(to_float(s.get("area")) or 0 for s in buildings) or None
        land = sum(to_float(s.get("area")) or 0 for s in parcels) or None
        # subjectEstimatedPrice je ocena posameznega predmeta (paketi);
        # sicer je estimatedPrice ocena celotne objave (ponovljena v vsakem zapisu)
        sub_est = [to_float(s.get("subjectEstimatedPrice")) for s in subjects if s.get("subjectEstimatedPrice")]
        if sub_est:
            est = sum(sub_est)
        else:
            est = max((to_float(s.get("estimatedPrice")) or 0 for s in subjects), default=0) or None
        shares = [s.get("shareInTheBasicLegalPosition") for s in subjects]
        partial = next((sh for sh in shares if not share_is_full(sh)), None)

        addr = main.get("address") or head.get("address") or {}
        street = (addr.get("street") or "").strip(" /")
        city = (addr.get("city") or "").strip()
        if street and city:
            title = f"{street}, {addr.get('zip', '')} {city}".replace("  ", " ")
        elif city:
            title = city
        else:
            title = f"k.o. {main.get('cadastralMunicipalityName', '')} parc. {main.get('parcelNumber', '')}"

        descs = [str(s.get("description")).strip() for s in subjects if s.get("description")]
        kinds = sorted({_rel(s, "propertyKindRelation") for s in subjects} - {""})
        try:
            rnd = int(head.get("saleSequenceNumber") or 0) or None
        except ValueError:
            rnd = None

        out.append(
            Listing(
                source=source,
                source_id=str(pub_id),
                url=site_url,
                title=title,
                property_type=_rel(main, "subjectTypeRelation"),
                city=city or main.get("cadastralMunicipalityName") or "",
                lat=to_float(addr.get("latitude")),
                lon=to_float(addr.get("longitude")),
                area_m2=area,
                land_m2=land,
                year_built=main.get("constructionYear"),
                price=max((to_float(s.get("startingPrice")) or 0 for s in subjects), default=0) or None,
                estimated_price=est,
                seller=_rel(head, "courtRelation") or (f"org. {head['organization']}" if head.get("organization") else ""),
                description=" | ".join(descs)[:2000],
                is_forced_sale=forced,
                sale_round=rnd,
                auction_date=head.get("saleStartAt"),
                share=partial or (shares[0] if shares else None),
                extra={
                    "publication_id": pub_id,
                    "procedure": _rel(head, "procedureTypeRelation"),
                    "public_auction": True,
                    "sale_method": _rel(head, "saleMethodRelation"),
                    "organization": head.get("organization"),
                    "case": f"{_rel(head, 'registerTypeRelation')} {head.get('caseNumber')}/{head.get('caseYear')}".strip(),
                    "sale_form": _rel(head, "saleFormRelation"),
                    "sale_type": _rel(head, "saleTypeRelation"),
                    "status": head.get("status"),
                    "is_resale": head.get("isResale"),
                    "kinds": kinds,
                    "n_subjects": len(subjects),
                    "ko": main.get("cadastralMunicipalityName"),
                    "parcel": main.get("parcelNumber"),
                    "security": to_float(head.get("securityPrice")),
                },
            )
        )
    return out


class IzstopAuctionCollector(Collector):
    name = "sodnedrazbe"
    api = API
    origin = "https://sodnedrazbe.si"
    site_url = "https://sodnedrazbe.si/"
    forced = True

    def fetch_page(self, offset):
        self.polite_wait()
        body = {
            "filter": {"saleSubject": [SUBJECT_REAL_ESTATE]},
            "sort": {"by": "publicationAt", "direction": "desc"},
            "pagination": {"offset": offset, "limit": PAGE},
        }
        r = self.session.post(
            self.api,
            json=body,
            headers={"Origin": self.origin, "Referer": self.origin + "/"},
            timeout=60,
        )
        if r.status_code in (401, 403, 429):
            raise Blocked(f"HTTP {r.status_code}")
        r.raise_for_status()
        return r.json()

    def parse(self, rows):
        return parse_rows(rows, self.name, self.site_url, self.forced)

    def collect(self):
        rows, offset, total = [], 0, None
        try:
            while total is None or offset < total:
                data = self.fetch_page(offset)
                total = (data.get("pagination") or {}).get("countAll") or 0
                batch = data.get("list") or []
                if not batch:
                    break
                rows.extend(batch)
                offset += PAGE
            return CollectResult(self.name, self.parse(rows), complete=total is not None and offset >= total)
        except (Blocked, requests.RequestException, ValueError) as e:
            return CollectResult(self.name, self.parse(rows), complete=False, error=str(e))


class SodneDrazbeCollector(IzstopAuctionCollector):
    """Sodne dražbe: izvršbe in stečaji."""


class EDrazbeCollector(IzstopAuctionCollector):
    """eDražbe.si: javne dražbe države (MNZJU), občin, družb in upraviteljev."""
    name = "edrazbe"
    api = "https://api.sys.edrazbe.si/public/publication/list"
    origin = "https://mju.edrazbe.si"
    site_url = "https://mju.edrazbe.si/"
    forced = False
