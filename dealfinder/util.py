import re
import unicodedata
from datetime import datetime, timezone


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(s):
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def norm_text(s):
    """male črke, brez šumnikov/naglasov, enojni presledki"""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def to_float(v):
    """'1.150.000,00 €' / '192,37' / '20223.36' / 39000 -> float"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not s:
        return None
    if "," in s and "." in s:
        # evropski zapis: 1.150.000,00
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def share_is_explicit_full(share):
    """True samo, če je delež izrecno celoten: '1/1', '2/2', 'celota', '1/1 (celota)'."""
    if not share:
        return False
    if re.search(r"celot|cijel|intero|100\s*%", str(share), re.I):
        return True
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)", str(share))
    return bool(m and m.group(1) == m.group(2))


def share_is_full(share):
    if not share:
        return True
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)", str(share))
    return not m or m.group(1) == m.group(2)
