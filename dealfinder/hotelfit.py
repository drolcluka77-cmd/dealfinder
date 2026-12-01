"""Ocena primernosti objekta za butični wellness hotel (0–100).

Ločena od distress točk: distress pove, ali je cena ugodna, hotel fit pa,
ali objekt sploh ustreza konceptu (velikost, tip, zemljišče, lega, wellness
potencial). Vse uteži in seznami so tukaj, da jih zlahka prilagodiš.
"""
import math
import re

from . import config
from .util import norm_text

# --- turistične točke (približne koordinate) ---------------------------------
# (ime, lat, lon, vrsta) – vrsta "terme" dobi dodaten bonus za wellness
HOTSPOTS = [
    # Slovenija
    ("Bled", 46.369, 14.114, "jezero"), ("Bohinj", 46.278, 13.886, "jezero"),
    ("Kranjska Gora", 46.485, 13.785, "gore"), ("Bovec", 46.338, 13.552, "gore"),
    ("Kobarid", 46.247, 13.579, "gore"), ("Goriška Brda", 45.999, 13.535, "vino"),
    ("Vipavska dolina", 45.846, 13.962, "vino"), ("Piran", 45.528, 13.568, "morje"),
    ("Portorož", 45.514, 13.592, "morje"), ("Izola", 45.537, 13.660, "morje"),
    ("Ljubljana", 46.056, 14.506, "mesto"), ("Postojna", 45.776, 14.215, "narava"),
    ("Logarska dolina", 46.398, 14.629, "gore"), ("Rogaška Slatina", 46.237, 15.640, "terme"),
    ("Terme Olimia", 46.137, 15.597, "terme"), ("Čatež", 45.889, 15.596, "terme"),
    ("Dolenjske Toplice", 45.757, 15.059, "terme"), ("Šmarješke Toplice", 45.860, 15.226, "terme"),
    ("Radenci", 46.643, 16.040, "terme"), ("Moravske Toplice", 46.684, 16.222, "terme"),
    ("Laško", 46.155, 15.234, "terme"), ("Zreče", 46.375, 15.385, "terme"),
    ("Ptuj", 46.420, 15.870, "terme"), ("Jeruzalem", 46.479, 16.188, "vino"),
    ("Goričko", 46.800, 16.150, "narava"), ("Kras", 45.760, 13.840, "vino"),
    # Hrvaška
    ("Rovinj", 45.081, 13.639, "morje"), ("Poreč", 45.227, 13.595, "morje"),
    ("Motovun", 45.336, 13.828, "vino"), ("Grožnjan", 45.379, 13.722, "vino"),
    ("Opatija", 45.338, 14.305, "morje"), ("Plitvice", 44.880, 15.616, "narava"),
    ("Split", 43.508, 16.440, "morje"), ("Dubrovnik", 42.650, 18.094, "morje"),
    ("Hvar", 43.172, 16.443, "morje"), ("Zadar", 44.119, 15.231, "morje"),
    ("Krk", 45.027, 14.575, "morje"), ("Lošinj", 44.531, 14.468, "morje"),
    ("Samobor", 45.801, 15.711, "narava"), ("Tuheljske Toplice", 46.067, 15.785, "terme"),
    ("Varaždinske Toplice", 46.209, 16.420, "terme"), ("Stubičke Toplice", 45.975, 15.930, "terme"),
    ("Daruvar", 45.592, 17.224, "terme"), ("Istarske Toplice", 45.384, 13.892, "terme"),
    # Italija
    ("Trieste", 45.650, 13.777, "morje"), ("Collio", 45.950, 13.530, "vino"),
    ("Cividale", 46.093, 13.432, "vino"), ("Grado", 45.678, 13.384, "morje"),
    ("Lignano", 45.690, 13.130, "morje"), ("Venezia", 45.438, 12.335, "mesto"),
    ("Valdobbiadene", 45.900, 12.000, "vino"), ("Cortina", 46.540, 12.136, "gore"),
    ("Lago di Garda", 45.600, 10.650, "jezero"), ("Abano Terme", 45.360, 11.790, "terme"),
    ("Firenze", 43.769, 11.256, "mesto"), ("Siena", 43.318, 11.331, "mesto"),
    ("Chianti", 43.530, 11.330, "vino"), ("Val d'Orcia", 43.050, 11.600, "vino"),
    ("Montepulciano", 43.092, 11.781, "vino"), ("Montalcino", 43.058, 11.489, "vino"),
    ("San Gimignano", 43.468, 11.043, "mesto"), ("Lucca", 43.843, 10.505, "mesto"),
    ("Saturnia", 42.648, 11.512, "terme"), ("Bagno Vignoni", 43.028, 11.618, "terme"),
    ("Montecatini Terme", 43.883, 10.773, "terme"), ("Chianciano Terme", 43.060, 11.828, "terme"),
    ("San Casciano dei Bagni", 42.871, 11.877, "terme"), ("Rapolano Terme", 43.290, 11.604, "terme"),
    ("Lurisia", 44.270, 7.733, "terme"), ("Sciacca", 37.509, 13.083, "terme"), ("Ischia", 40.731, 13.904, "terme"),
    ("Salsomaggiore", 44.815, 9.980, "terme"), ("Bormio", 46.467, 10.371, "terme"), ("Merano", 46.669, 11.159, "terme"), ("Forte dei Marmi", 43.960, 10.170, "morje"),
    ("Assisi", 43.070, 12.617, "mesto"), ("Perugia", 43.111, 12.389, "mesto"),
    ("Orvieto", 42.718, 12.111, "mesto"), ("Montefalco", 42.892, 12.651, "vino"),
    ("Spello", 42.989, 12.672, "mesto"), ("Lago Trasimeno", 43.140, 12.100, "jezero"),
    ("Spoleto", 42.734, 12.738, "mesto"), ("Todi", 42.781, 12.407, "mesto"),
    ("Norcia", 42.793, 13.094, "gore"),
]
HOT_NAMES = {norm_text(n): k for n, _, _, k in HOTSPOTS}

TYPE_STRONG = [  # že turistična raba ali idealna tipologija
    "hotel", "penzion", "gostisc", "gostilna z", "turisticna kmetija", "turisticni objekt",
    "albergo", "alberghi", "agriturismo", "b&b", "bed and breakfast", "residence",
    "dvorec", "grascina", "kurija", "dvorac", "castello", "dimora storica",
    "villa storica", "villa padronale", "palazzo", "masseria", "relais", "residence", "borgo medievale", "antico borgo", "casale",
    "chateau", "manoir",
]
TYPE_GOOD = [
    "apartmaj", "apartman", "sobe za oddajo", "vila", "villa", "kmetija", "domacija", "posestvo", "imanje", "rustico", "casa colonica",
    "abitazione tipo rur", "abitazione in ville", "hisa", "kuca", "samostojn",
]
WELLNESS = [
    "turisticn",
    "termal", "terme", "toplice", "vrelec", "izvir", "sorgente", "bazen", "piscina", "savn",
    "sauna", "wellness", "spa ", "jezero", "lago", "reka", "fiume", "pogled", "razgled",
    "panoram", "vista", "gozd", "bosco", "vinograd", "vigneto", "oljk", "uliv", "morje", "mare",
    "park", "vrt", "giardino", "mir", "tranquill",
]
NEGATIVE = [
    ("industrij", -35, "industrijski objekt"), ("skladisc", -30, "skladišče"),
    ("magazzin", -30, "skladišče"), ("capannone", -35, "industrijska hala"),
    ("garaz", -30, "garaža"), ("parkirn", -30, "parkirišče"), ("box auto", -30, "garaža"),
    ("ufficio", -20, "pisarna"), ("pisarn", -20, "pisarna"),
]
FLAT = ["stan", "stanovanje", "etazn", "appartamento", "abitazione tipo eco", "abitazione tipo civ",
        "abitazione tipo pop", "posamezni del stavbe"]


FULLWORD = { "mir", "park", "vrt", "reka", "mare", "spa", "vila", "villa", "hisa", "kuca",
            "lago", "bosco", "hotel", "borgo", "palazzo", "residence"}


def _hits(words, text):
    out = []
    for w in words:
        k = w.strip()
        pat = rf"\b{re.escape(k)}\b" if k in FULLWORD else rf"\b{re.escape(k)}"
        if re.search(pat, text):
            out.append(k)
    return out


def _dist_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def nearest_hotspot(lat, lon):
    best = None
    for name, hl, ho, kind in HOTSPOTS:
        d = _dist_km(lat, lon, hl, ho)
        if best is None or d < best[1]:
            best = (name, d, kind)
    return best


def score_fit(listings):
    """listings: dict-i iz baze (istega objekta). Vrne (točke, razlogi)."""
    pts, why = 0, []

    def add(p, r):
        nonlocal pts
        pts += p
        why.append(f"{'+' if p >= 0 else ''}{p} {r}")

    active = [l for l in listings if l.get("status") == "active"] or listings
    text = norm_text(" ".join(
        f"{l.get('title', '')} {l.get('property_type', '')} {l.get('description', '')}" for l in active
    ))
    # imena krajev, ki niso tip objekta
    text = re.sub(r"citta di castello|castel\w* \w+|borgo \w+(?= -|,)", " ", text)
    ptype = norm_text(" ".join(l.get("property_type") or "" for l in active))
    area = max((l.get("area_m2") or 0) for l in active)
    land = max((l.get("land_m2") or 0) for l in active)

    # 1) tip objekta
    strong = _hits(TYPE_STRONG, text)
    good = _hits(TYPE_GOOD, text)
    if strong:
        add(30, "tip: " + ", ".join(strong[:3]))
    elif good:
        add(15, "tip: " + ", ".join(good[:2]))
    if any(f == ptype.strip() or ptype.startswith(f) for f in FLAT) and not strong:
        add(-40, "stanovanje / del stavbe")
    for kw, p, label in NEGATIVE:
        if _hits([kw], text) and not strong:
            add(p, label)
            break

    # 2) velikost objekta (≈ 40–50 m² bruto na sobo z skupnimi prostori)
    lo, hi = config.HOTEL_MIN_M2, config.HOTEL_MAX_M2
    if area:
        rooms = int(area // 45)
        if lo <= area <= hi:
            add(25, f"{area:.0f} m² (~{rooms} sob)")
        elif lo * 0.6 <= area < lo:
            add(10, f"{area:.0f} m² – manjši, možna dozidava")
        elif area > hi:
            add(10, f"{area:.0f} m² – večji od cilja")
        elif area < lo * 0.6:
            add(-20, f"le {area:.0f} m²")

    # 3) zemljišče za wellness, bazen, vrt
    if land >= 5000:
        add(15, f"zemljišče {land:.0f} m²")
    elif land >= 1500:
        add(10, f"zemljišče {land:.0f} m²")
    elif land >= 600:
        add(4, f"zemljišče {land:.0f} m²")

    # 4) lega: bližina turističnih točk / term
    loc = None
    lat = next((l.get("lat") for l in active if l.get("lat")), None)
    lon = next((l.get("lon") for l in active if l.get("lon")), None)
    if lat and lon:
        name, d, kind = nearest_hotspot(lat, lon)
        if d <= 15:
            loc = (name, kind, f"{d:.0f} km od: {name}")
        elif d <= 35:
            add(6, f"{d:.0f} km od: {name}")
    if not loc:
        city = norm_text(" ".join(l.get("city") or "" for l in active))
        for n, kind in HOT_NAMES.items():
            if n and n in city:
                loc = (n.title(), kind, f"v kraju/bližini: {n.title()}")
                break
    if loc:
        add(15, loc[2])
        if loc[1] == "terme":
            add(10, "termalno območje")

    # 5) wellness / ambient potencial iz opisa
    w = _hits(WELLNESS, text)
    if w:
        add(min(15, 5 * len(w)), "potencial: " + ", ".join(w[:3]))

    return max(0, min(100, pts)), why


def combined(distress, fit):
    """Skupna ocena za razvrščanje: privzeto 60 % fit, 40 % distress."""
    wf = config.FIT_WEIGHT
    return round(wf * (fit or 0) + (1 - wf) * (distress or 0))
