"""E-poštne predloge s spremenljivkami. Izpolnjena predloga gre v Odobritve kot osnutek."""
import os
import re

from dealfinder.util import now_iso

from . import store

FIELDS = {
    "{pozdrav}": "»Spoštovani gospod Novak,« oz. »Spoštovani,« (EN: »Dear Mr Novak,«)",
    "{ime}": "ime in priimek kontakta",
    "{organizacija}": "organizacija kontakta",
    "{projekt}": "ime povezanega projekta",
    "{lokacija}": "lokacija projekta",
    "{projekt_stavek}": "stavek o projektu (prazno, če projekta ni)",
    "{povezava}": "Calendly povezava za sestanek (slovenska ali angleška glede na jezik predloge)",
    "{podpis}": "podpis iz nastavitev Pisca dopisov",
}

DEFAULTS = [
    {"name": "Povabilo na sestanek – investitor", "language": "sl",
     "subject": "Naložbene priložnosti v Sloveniji – predlog kratkega sestanka",
     "body": """{pozdrav}

sem Luka Drolc iz družbe Aurelia Group. Iščemo in razvijamo nepremičninske projekte v Sloveniji in regiji, predvsem razvojna zemljišča za stanovanjske stavbe in naselja hiš ter objekte za butične wellness hotele.

{projekt_stavek}

Ker {organizacija} vlaga na tem področju, bi vam z veseljem na kratko predstavil naše trenutne priložnosti in slišal, kakšne projekte iščete vi. Termin za 30-minutni spletni sestanek si lahko izberete sami:
{povezava}

Če vam bolj ustreza drug termin ali osebno srečanje, mi prosim odgovorite na to sporočilo.

Lep pozdrav,
{podpis}"""},
    {"name": "Investor meeting invitation", "language": "en",
     "subject": "Real estate opportunities in Slovenia – a short introductory call",
     "body": """{pozdrav}

My name is Luka Drolc from Aurelia Group. We source and develop real estate projects in Slovenia and the wider region, focusing on development land for residential buildings and housing estates, and on properties for boutique wellness hotels.

{projekt_stavek}

As {organizacija} invests in this space, I would be glad to briefly present our current opportunities and hear what kind of projects you are looking for. You can pick a time for a 30-minute video call here:
{povezava}

If another time or an in-person meeting suits you better, simply reply to this email.

Kind regards,
{podpis}"""},
]


def seed(db):
    if not db.one("SELECT id FROM templates LIMIT 1"):
        for t in DEFAULTS:
            store.insert(db, "templates", {**t, "created_at": now_iso(), "updated_at": now_iso()})
        db.commit()


def fill(db, tpl, contact=None, project=None):
    import json
    lw = db.one("SELECT config FROM agents WHERE key = 'letter_writer'")
    cfg = json.loads(lw["config"] or "{}") if lw else {}
    sl = tpl["language"] == "sl"
    link = ((cfg.get("meeting_link_sl") or os.environ.get("INVESTOR_MEETING_LINK_SL")) if sl else None) \
        or cfg.get("meeting_link") or os.environ.get("INVESTOR_MEETING_LINK", "")
    name = (contact or {}).get("name") or ""
    if name:
        greet = f"Spoštovani {name}," if sl else f"Dear {name},"
    else:
        greet = "Spoštovani," if sl else "Dear Sir or Madam,"
    org = (contact or {}).get("organization") or ("vaše podjetje" if sl else "your company")
    proj_sentence = ""
    if project:
        loc = f" ({project['location']})" if project.get("location") else ""
        proj_sentence = (f"Trenutno pripravljamo projekt »{project['name']}«{loc}." if sl
                         else f"We are currently preparing the project “{project['name']}”{loc}.")
    values = {"{pozdrav}": greet, "{ime}": name, "{organizacija}": org,
              "{projekt}": (project or {}).get("name", ""), "{lokacija}": (project or {}).get("location") or "",
              "{projekt_stavek}": proj_sentence, "{povezava}": link, "{podpis}": cfg.get("signature", "Luka Drolc")}

    def sub(text):
        for k, v in values.items():
            text = text.replace(k, v or "")
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    return sub(tpl["subject"]), sub(tpl["body"])


def draft(db, template_id, contact_id=None, project_id=None, process_id=None):
    """Izpolni predlogo in jo da v Odobritve. Vrne id osnutka."""
    tpl = db.one("SELECT * FROM templates WHERE id = ?", (template_id,))
    c = db.one("SELECT * FROM contacts WHERE id = ?", (contact_id,)) if contact_id else None
    p = db.one("SELECT * FROM projects WHERE id = ?", (project_id,)) if project_id else None
    subject, body = fill(db, tpl, c, p)
    oid = store.insert(db, "outbox", {
        "project_id": project_id, "contact_id": contact_id, "process_id": process_id,
        "to_email": (c or {}).get("email") or "", "to_name": (c or {}).get("name") or (c or {}).get("organization") or "",
        "subject": subject, "body": body, "status": "osnutek", "created_by": f"predloga:{tpl['name']}",
        "created_at": now_iso()})
    store.log(db, f"Pripravljen e-mail iz predloge »{tpl['name']}« (čaka na odobritev)",
              project_id=project_id, contact_id=contact_id, process_id=process_id)
    return oid
