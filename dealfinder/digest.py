"""Tedenski (ali dnevni) pregled sprememb in najboljših kandidatov."""
import html
import json
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests

from . import config
from .scoring import top_candidates

KIND_SL = {
    "new": "Nov", "price_drop": "Znižanje cene", "price_up": "Zvišanje cene", "removed": "Umaknjen",
    "returned": "Vrnil se je", "relisted": "Ponovna objava", "cross_posted": "Na več portalih",
}


def _eur(v):
    return "—" if v is None else f"{v:,.0f} €".replace(",", ".")


def _label(l):
    extra = json.loads(l["extra"]) if isinstance(l.get("extra"), str) and l["extra"] else (l.get("extra") or {})
    country = f"[{extra['country']}] " if extra.get("country") else ""
    if l["source"] in ("sodnedrazbe", "edrazbe", "fina", "pvp"):
        return f"{country}{l['source']} · ID {extra.get('publication_id', l['source_id'])} · {extra.get('case', '')}"
    if extra.get("via"):
        return f"{l['source']} · {extra['via']}"
    return l["source"]


def build(db, days=7, now=None, limit=25, by=None):
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).replace(microsecond=0).isoformat()
    by = by or config.RANK_BY
    cands = top_candidates(db, limit=limit, by=by)
    lands = top_candidates(db, limit=15, by="land")
    events = db.all(
        "SELECT e.kind, e.at, e.old_value, e.new_value, e.note, l.title, l.url, l.source, l.source_id, "
        "l.price, l.extra, p.score FROM events e JOIN listings l ON l.id = e.listing_id "
        "LEFT JOIN properties p ON p.id = e.property_id "
        "WHERE e.at >= ? AND e.kind <> 'new' AND (l.price IS NULL OR l.price <= ?) "
        "ORDER BY p.score DESC, e.at DESC",
        (since, config.MAX_PRICE),
    )
    new_count = db.one("SELECT COUNT(*) AS n FROM events WHERE at >= ? AND kind = 'new'", (since,))["n"]
    soon = [c for c in cands if c.get("auction_date") and c["auction_date"] >= now.isoformat()[:10]]

    # --- text ---
    lines = [f"Dealfinder – pregled zadnjih {days} dni ({now:%d. %m. %Y})", "",
             f"Novih oglasov: {new_count} | sprememb: {len(events)} | kandidatov ≥{config.MIN_SCORE}: {len(cands)}", ""]
    lines.append("NAJBOLJŠI KANDIDATI ZA BUTIČNI WELLNESS HOTEL" if by == "hotel" else "NAJBOLJŠI KANDIDATI")
    for c in cands:
        head = f"[skupaj {c.get('rank_score')} | hotel {c.get('fit_score')} | distress {c['score']}]" if by == "hotel" else f"[{c['score']}]"
        lines.append(f"{head} {c['title']} – {_eur(c['price'])}"
                     + (f" (ocena {_eur(c['estimated_price'])})" if c.get("estimated_price") else ""))
        lines.append(f"    {c.get('property_type') or ''} · {c.get('area_m2') or '?'} m² · zemljišče {c.get('land_m2') or '?'} m²"
                     + (f" · dražba {c['auction_date'][:10]}" if c.get("auction_date") else ""))
        if by == "hotel":
            lines.append(f"    hotel: {'; '.join(c.get('fit_reasons') or [])}")
        lines.append(f"    distress: {'; '.join(c['reasons'])}")
        lines.append(f"    {c['url']}  [{_label(c)}]")
    lines += ["", f"RAZVOJNA ZEMLJIŠČA (≤ {_eur(config.LAND_MAX_PRICE)})"]
    for c in lands:
        lines.append(f"[skupaj {c.get('land_rank')} | zemljišče {c.get('land_score')} | distress {c['score']}] "
                     f"{c['title']} – {_eur(c['price'])} · {c.get('land_m2') or '?'} m²")
        lines.append(f"    {'; '.join(c.get('land_reasons') or [])}")
        lines.append(f"    {c['url']}  [{_label(c)}]")
    lines += ["", "SPREMEMBE"]
    for e in events[:60]:
        delta = f" {_eur(e['old_value'])} → {_eur(e['new_value'])}" if e["kind"] in ("price_drop", "price_up") else ""
        lines.append(f"- {KIND_SL.get(e['kind'], e['kind'])}: {e['title']}{delta} [{e['score'] or 0}] {e['url']}")
    text = "\n".join(lines)

    # --- html ---
    esc = html.escape
    rows = "".join(
        f"<tr><td><b>{c.get('rank_score') if by == 'hotel' else c['score']}</b>"
        + (f"<br><small>hotel {c.get('fit_score')}<br>distress {c['score']}</small>" if by == "hotel" else "")
        + f"</td><td><a href='{esc(c['url'])}'>{esc(c['title'] or '')}</a><br>"
        f"<small>{esc(_label(c))}</small></td><td>{_eur(c['price'])}"
        + (f"<br><small>ocena {_eur(c['estimated_price'])}</small>" if c.get("estimated_price") else "")
        + f"</td><td>{esc(c.get('property_type') or '')}<br><small>{c.get('area_m2') or '?'} m² / {c.get('land_m2') or '?'} m²</small></td>"
        f"<td>{(c.get('auction_date') or '')[:10]}</td><td><small>{esc('; '.join((c.get('fit_reasons') or []) + c['reasons']))}</small></td></tr>"
        for c in cands
    )
    land_rows = "".join(
        f"<tr><td><b>{c.get('land_rank')}</b><br><small>zemljišče {c.get('land_score')}<br>distress {c['score']}</small></td>"
        f"<td><a href='{esc(c['url'])}'>{esc(c['title'] or '')}</a><br><small>{esc(_label(c))}</small></td>"
        f"<td>{_eur(c['price'])}</td><td>{c.get('land_m2') or '?'}</td>"
        f"<td><small>{esc('; '.join((c.get('land_reasons') or []) + c['reasons']))}</small></td></tr>"
        for c in lands
    )
    ev = "".join(
        f"<li>{KIND_SL.get(e['kind'], e['kind'])}: <a href='{esc(e['url'])}'>{esc(e['title'] or '')}</a>"
        + (f" {_eur(e['old_value'])} → {_eur(e['new_value'])}" if e["kind"] in ("price_drop", "price_up") else "")
        + "</li>"
        for e in events[:60]
    )
    body = f"""<html><body style="font-family:Arial,sans-serif;font-size:14px">
<h2>Dealfinder – zadnjih {days} dni</h2>
<p>Novih oglasov: <b>{new_count}</b> · sprememb: <b>{len(events)}</b> · kandidatov: <b>{len(cands)}</b> · dražb pred nami: <b>{len(soon)}</b></p>
<h3>{"Kandidati za butični wellness hotel" if by == "hotel" else "Najboljši kandidati"} (≤ {_eur(config.HOTEL_MAX_PRICE)})</h3>
<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse">
<tr><th>Score</th><th>Objekt</th><th>Cena</th><th>Tip</th><th>Dražba</th><th>Razlogi</th></tr>{rows}</table>
<h3>Razvojna zemljišča (≤ {_eur(config.LAND_MAX_PRICE)})</h3>
<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse">
<tr><th>Score</th><th>Zemljišče</th><th>Cena</th><th>m²</th><th>Razlogi</th></tr>{land_rows}</table>
<h3>Spremembe</h3><ul>{ev}</ul>
<p style="color:#888">Stari oglas ni dokaz, da se ne prodaja – preveri pri agentu/upravitelju. Pri dražbah preveri ZK, bremena in delež.</p>
</body></html>"""
    return {"subject": f"Dealfinder: {len(cands)} hotelov, {len(lands)} zemljišč, {len(events)} sprememb", "text": text, "html": body}


def send(d):
    if not config.DIGEST_TO:
        return "DIGEST_TO ni nastavljen – digest samo izpisan"
    to = [a.strip() for a in config.DIGEST_TO.split(",") if a.strip()]
    sender = config.DIGEST_FROM or to[0]
    if config.BREVO_API_KEY:
        r = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": config.BREVO_API_KEY, "accept": "application/json"},
            json={"sender": {"email": sender, "name": "Dealfinder"}, "to": [{"email": a} for a in to],
                  "subject": d["subject"], "htmlContent": d["html"], "textContent": d["text"]},
            timeout=30,
        )
        r.raise_for_status()
        return f"poslano prek Brevo ({r.status_code})"
    if config.SMTP_HOST:
        msg = MIMEMultipart("alternative")
        msg["Subject"], msg["From"], msg["To"] = d["subject"], sender, ", ".join(to)
        msg.attach(MIMEText(d["text"], "plain", "utf-8"))
        msg.attach(MIMEText(d["html"], "html", "utf-8"))
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
            s.starttls()
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.sendmail(sender, to, msg.as_string())
        return "poslano prek SMTP"
    return "ni BREVO_API_KEY ali SMTP_HOST – digest samo izpisan"
