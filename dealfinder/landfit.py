"""Ocena primernosti zemljišča za razvoj (stanovanjske stavbe, naselja hiš), 0–100.

Tako kot hotel fit je ločena od distress točk: distress pove, ali je cena
ugodna, land fit pa, ali je to sploh razvojno zemljišče (tip, namenska raba,
velikost, lega). Uteži so tu, da jih zlahka prilagodiš.
"""
import re

from . import config
from .hotelfit import _dist_km
from .util import norm_text

# središča povpraševanja po stanovanjih (ime, lat, lon)
CENTERS = [
    ("Ljubljana", 46.056, 14.506), ("Maribor", 46.554, 15.646), ("Kranj", 46.239, 14.355),
    ("Celje", 46.231, 15.260), ("Koper", 45.548, 13.730), ("Novo mesto", 45.804, 15.169),
    ("Domžale", 46.138, 14.594), ("Kamnik", 46.225, 14.612), ("Nova Gorica", 45.956, 13.648),
    ("Velenje", 46.360, 15.110), ("Škofja Loka", 46.165, 14.306), ("Vrhnika", 45.966, 14.296),
    ("Grosuplje", 45.955, 14.659), ("Medvode", 46.141, 14.412), ("Litija", 46.058, 14.823),
    ("Ptuj", 46.420, 15.870), ("Murska Sobota", 46.662, 16.166), ("Izola", 45.537, 13.660),
]
# kraji v ljubljanski regiji in okolici večjih mest (če ni koordinat)
NEAR_NAMES = {norm_text(n) for n, _, _ in CENTERS} | {norm_text(n) for n in (
    "Brezovica", "Dobrova", "Horjul", "Ig", "Škofljica", "Šmarje-Sap", "Trzin", "Mengeš", "Komenda",
    "Vodice", "Dol pri Ljubljani", "Lukovica", "Moravče", "Logatec", "Borovnica", "Log", "Polhov Gradec",
    "Šentjur", "Žalec", "Slovenska Bistrica", "Hoče", "Miklavž", "Rače", "Lenart", "Naklo", "Šenčur",
    "Cerklje na Gorenjskem", "Radovljica", "Bled", "Ankaran", "Piran", "Portorož", "Ajdovščina",
    "Šempeter", "Trebnje", "Brežice", "Krško", "Kočevje", "Ribnica", "Ivančna Gorica",
)}

LAND_TYPES = ["zemljisce", "parcela", "posest", "terreno", "terren", "zemljiste", "stavbisce", "gradbisce"]
BUILDABLE = [
    "zazidljiv", "stavbno zemljisce", "stavbna parcela", "gradbena parcela", "za gradnjo",
    "namenjeno gradnji", "terreno edificabile", "edificabile", "gradevinsk",
]
PERMIT = ["gradbeno dovoljenje", "oppn", "lokacijsk", "idejni projekt", "pgd", "dgd", "projekt za",
          "komunalno opremljen", "komunalna oprema", "priklju"]
MULTI = ["vecstanovanj", "blok", "naselje", "vrstn", "dvojcek", "vec his", "stanovanjsk"]
NOT_BUILDABLE = ["kmetijsko zemljisce", "kmetijska zemljisca", "gozd", "travnik", "njiva", "pasnik",
                 "vinograd", "sadovnjak", "terreno agricolo", "agricolo", "poljoprivredn", "ni zazidljiv",
                 "nezazidljiv"]


def _hits(words, text):
    return [w for w in words if re.search(r"\b" + re.escape(w), text)]


def is_land(listings):
    """True, če gre za zemljišče brez (pomembnega) objekta.
    Če tip oglasa pove, da je zemljišče, velja ne glede na površino (portali pogosto
    velikost parcele vpišejo kot površino); če to piše le v naslovu, mora biti objekt < 150 m²."""
    ptype = norm_text(" ".join(l.get("property_type") or "" for l in listings))
    if _hits(LAND_TYPES, ptype) and not _hits(["his", "stanovanj", "hotel", "penzion", "vila", "casa", "rustico"], ptype):
        return True
    text = norm_text(" ".join(f"{l.get('property_type') or ''} {l.get('title') or ''}" for l in listings))
    area = max((l.get("area_m2") or 0) for l in listings)
    return bool(_hits(LAND_TYPES, text)) and area < 150


def score_land(listings):
    """listings: dict-i iz baze (istega objekta). Vrne (točke, razlogi)."""
    pts, why = 0, []

    def add(p, r):
        nonlocal pts
        pts += p
        why.append(f"{'+' if p >= 0 else ''}{p} {r}")

    active = [l for l in listings if l.get("status") == "active"] or listings
    if not is_land(active):
        return 0, ["ni zemljišče"]
    text = norm_text(" ".join(
        f"{l.get('title') or ''} {l.get('property_type') or ''} {l.get('description') or ''}" for l in active
    ))
    land = max((l.get("land_m2") or 0) for l in active) or max((l.get("area_m2") or 0) for l in active)
    price = min((l.get("price") or 0) for l in active) or None
    country = next(((l.get("extra") or {}).get("country") for l in active if (l.get("extra") or {}).get("country")), None)

    add(20, "zemljišče")
    b = _hits(BUILDABLE, text)
    nb = _hits(NOT_BUILDABLE, text)
    if b:
        add(25, "stavbno: " + ", ".join(b[:2]))
    elif nb:
        add(-30, "verjetno ni stavbno: " + ", ".join(nb[:2]))
    p = _hits(PERMIT, text)
    if p:
        add(min(15, 5 * len(p)), "pripravljenost: " + ", ".join(p[:3]))
    m = _hits(MULTI, text)
    if m:
        add(5, "večja pozidava: " + ", ".join(m[:2]))

    # velikost: naselje hiš / večstanovanjska stavba
    if land:
        if land >= 5000:
            add(20, f"{land:.0f} m² – naselje")
        elif land >= 2500:
            add(15, f"{land:.0f} m²")
        elif land >= config.LAND_MIN_M2:
            add(8, f"{land:.0f} m²")
        else:
            add(-20, f"le {land:.0f} m²")
        if price:
            add(0, f"{price / land:.0f} €/m²")

    # lega
    lat = next((l.get("lat") for l in active if l.get("lat")), None)
    lon = next((l.get("lon") for l in active if l.get("lon")), None)
    placed = False
    if lat and lon:
        name, d = min(((n, _dist_km(lat, lon, a, b)) for n, a, b in CENTERS), key=lambda x: x[1])
        if d <= 15:
            add(15, f"{d:.0f} km od: {name}")
            placed = True
        elif d <= 35:
            add(8, f"{d:.0f} km od: {name}")
            placed = True
    if not placed:
        city = norm_text(" ".join(l.get("city") or "" for l in active))
        hit = next((n for n in NEAR_NAMES if n and n in city), None)
        if hit:
            add(10, f"lega: {hit.title()}")
    if config.LAND_COUNTRIES and country and country.upper() not in config.LAND_COUNTRIES:
        add(-25, f"država {country} izven fokusa")

    return max(0, min(100, pts)), why
