"""Nastavitve iz okoljskih spremenljivk (Railway -> Variables)."""
import os


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///dealfinder.db")

# Filter za digest (oglaševana / izklicna cena)
MAX_PRICE = _int("MAX_PRICE", 500_000)
# Minimalni score, da gre kandidat v digest
MIN_SCORE = _int("MIN_SCORE", 35)
# Po koliko dneh lastnega opažanja je oglas "dolgo spremljan"
LONG_DAYS = _int("LONG_DAYS", 90)

# Zamik med zahtevki na portale (sekunde) – bodi prijazen do strežnikov
REQUEST_DELAY = float(os.environ.get("REQUEST_DELAY", "4"))
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (compatible; dealfinder/0.1; osebno iskanje nepremicnin)",
)

# Nepremicnine.net: kategorije in max. strani na kategorijo (0 = vse strani)
NEPREMICNINE_CATEGORIES = [
    c.strip()
    for c in os.environ.get(
        "NEPREMICNINE_CATEGORIES",
        "https://www.nepremicnine.net/oglasi-prodaja/slovenija/hisa/",
    ).split(",")
    if c.strip()
]
NEPREMICNINE_MAX_PAGES = _int("NEPREMICNINE_MAX_PAGES", 40)

# GoHome.si: poti seznamov (vsaka mora biti celovit seznam, ne podmnožica,
# sicer bi oglase, ki izpadejo iz seznama, napačno označili kot umaknjene)
GOHOME_PATHS = [
    p.strip() for p in os.environ.get(
        "GOHOME_PATHS",
        "/nepremicnine/hisa,/nepremicnine/hotel,/nepremicnine/penzion,/nepremicnine/kmetija,/nepremicnine/vila",
    ).split(",") if p.strip()
]
GOHOME_MAX_PAGES = _int("GOHOME_MAX_PAGES", 20)
GOHOME_DELAY = float(os.environ.get("GOHOME_DELAY", "12"))

# Italija (PVP): regije, ločene z vejico (imena kot na pvp.giustizia.it)
PVP_REGIONS = [
    r.strip()
    for r in os.environ.get("PVP_REGIONS", "Friuli-Venezia Giulia,Veneto,Toscana,Umbria").split(",")
    if r.strip()
]

# Butični wellness hotel: ciljna velikost objekta (bruto m²) in razvrščanje
HOTEL_MIN_M2 = _int("HOTEL_MIN_M2", 250)
HOTEL_MAX_M2 = _int("HOTEL_MAX_M2", 1500)
FIT_WEIGHT = float(os.environ.get("FIT_WEIGHT", "0.6"))  # delež fit v skupni oceni
FIT_MIN = _int("FIT_MIN", 40)                             # min. hotel fit za digest
RANK_BY = os.environ.get("RANK_BY", "hotel")              # "hotel" ali "distress"

# Vklopljeni viri (ločeni z vejico)
SOURCES = [
    s.strip()
    for s in os.environ.get("SOURCES", "sodnedrazbe,edrazbe,gohome,nepremicnine,fina,pvp").split(",")
    if s.strip()
]

# Digest: prejemnik in pošiljanje (Brevo API ali SMTP). Brez nastavitev se
# digest le izpiše / shrani v datoteko.
DIGEST_TO = os.environ.get("DIGEST_TO", "")
DIGEST_FROM = os.environ.get("DIGEST_FROM", "")
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")

# Ključne besede (brez šumnikov in z malimi črkami – besedilo se normalizira)
DISTRESS_KEYWORDS = [
    # SLO
    "nujno", "hitra prodaja", "hitro prodam", "ugodno", "znizana cena", "znizano",
    "dedovanje", "dediscina", "stecaj", "izvrsb", "drazba", "potrebno obnove",
    "potrebna obnova", "za obnovo", "zapuscen",
    # IT
    "urgente", "occasione", "asta", "liquidazione", "fallimento", "da ristrutturare",
    "prezzo ribassato",
    # HR/BS/SR
    "hitna prodaja", "hitno", "povoljno", "snizena cijena", "za renovaciju", "ostavstina",
    # FR
    "urgent", "a renover", "prix en baisse", "succession", "vente aux encheres",
]

FIT_KEYWORDS = [
    "grad", "dvorec", "grascina", "zgodovinska vila", "posestvo", "domacija", "kmetija",
    "castello", "dimora storica", "palazzo", "borgo", "villa storica", "casale",
    "dvorac", "kurija", "ladanjska", "imanje",
    "chateau", "manoir", "demeure", "domaine", "maison de maitre",
    "villa padronale", "d'epoca", "rustico", "agriturismo", "dvorac", "kurija",
    "hotel", "penzion", "gostisce", "turisticn", "apartmaj",
]
