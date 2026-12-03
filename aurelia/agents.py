"""Agenti: nastavljive vloge nad Claude API-jem, z urnikom, dnevnikom in proračunom.

Noben agent ne pošlje ničesar navzven: dopisi gredo v Odobritve (outbox),
kjer jih pregledaš, urediš in šele nato pošlješ.
"""
import json
import os
import re
import threading
import time
import traceback
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from dealfinder import ai, config, digest, scoring
from dealfinder.util import now_iso

from . import store
from .finance import MODELS, fmt

TZ = ZoneInfo("Europe/Ljubljana")
RUN_LOCK = threading.Lock()   # agenti tečejo zaporedno (en števec porabe)

DEFS = {
    "deal_finder": {
        "name": "Deal Finder", "enabled": 1, "days": "0,3", "hour": 6, "budget": 25,
        "about": "Zajame dražbe, portale in AI zajem, oceni hotele in zemljišča, najboljše nove kandidate da v "
                 "pregled analitiku, ob izbranih dneh pošlje digest.",
        "config": {"sources": config.SOURCES + ([] if "aisweep" in config.SOURCES else ["aisweep"]), "ai_sweep_urls": config.AI_SWEEP_URLS, "ai_review_top": 5,
                   "digest_days": [0]},
    },
    "analyst": {
        "name": "Analitik priložnosti", "enabled": 0, "days": "", "hour": 7, "budget": 15,
        "about": "Na zahtevo (gumb pri priložnosti) oceni posamezno priložnost: tveganja, kaj preveriti, grobo izvedljivost.",
        "config": {"read_listing": True},
    },
    "investor_finder": {
        "name": "Investor Finder", "enabled": 0, "days": "0", "hour": 7, "budget": 20,
        "about": "Poišče investitorje (skladi, family offices, razvijalci, hotelske skupine), ki ustrezajo merilom, "
                 "in jih doda med kontakte kot predloge. Nikogar ne kontaktira.",
        "config": {"count": 10, "criteria": (
            "Investitorji v nepremičnine v Sloveniji, Avstriji, Italiji, Hrvaški in Nemčiji: family offices, "
            "zasebni investicijski skladi, razvijalci stanovanj in hotelske skupine, ki vlagajo v (1) razvoj "
            "stanovanjskih stavb in naselij hiš v Sloveniji in (2) butične wellness hotele. Vložek 300.000–5.000.000 €.")},
    },
    "letter_writer": {
        "name": "Pisec dopisov (občine, ustanove, arhitekti)", "enabled": 0, "days": "", "hour": 7, "budget": 10,
        "about": "Na zahtevo pripravi dopis za proces (občina, državna ustanova, arhitekt, investitor) in ga da v Odobritve.",
        "config": {"signature": "Luka Drolc\nAURELIA GROUP d.o.o.\nZaloška cesta 161, Ljubljana",
                   "meeting_link": "", "meeting_label": "Investor Meeting (30 min)"},
    },
    "presentation": {
        "name": "Ustvarjalec predstavitev", "enabled": 0, "days": "", "hour": 7, "budget": 10,
        "about": "Na zahtevo iz podatkov projekta in finančne projekcije napiše predstavitev za investitorje.",
        "config": {"language": "slovenščina"},
    },
}


def ensure_agents(db):
    for key, d in DEFS.items():
        row = db.one("SELECT id, config FROM agents WHERE key = ?", (key,))
        if row:  # nove nastavitve dodamo, obstoječih ne spreminjamo
            cfg = json.loads(row["config"] or "{}")
            missing = {k: v for k, v in d["config"].items() if k not in cfg}
            if missing:
                db.execute("UPDATE agents SET config = ? WHERE id = ?",
                           (json.dumps({**cfg, **missing}, ensure_ascii=False), row["id"]))
            continue
        store.insert(db, "agents", {"key": key, "name": d["name"], "enabled": d["enabled"], "days": d["days"],
                                    "hour": d["hour"], "config": json.dumps(d["config"], ensure_ascii=False),
                                    "monthly_budget_usd": d["budget"]})
    db.commit()


def month_cost(db, key):
    start = datetime.now(timezone.utc).strftime("%Y-%m-01")
    r = db.one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM agent_runs WHERE agent_key = ? AND started_at >= ?",
               (key, start))
    return float(r["c"] or 0)


# --------------------------------------------------------------------------- izvajanje
def run_agent(key, run_trigger="rocno", **params):
    """Zažene agenta (blokirajoče). Vrne id zapisa v agent_runs."""
    with RUN_LOCK:
        db = store.connect()
        try:
            agent = db.one("SELECT * FROM agents WHERE key = ?", (key,))
            cfg = json.loads(agent["config"] or "{}")
            run_id = store.insert(db, "agent_runs", {"agent_key": key, "run_trigger": run_trigger,
                                                     "started_at": now_iso(), "status": "running"})
            db.execute("UPDATE agents SET last_run_at = ? WHERE key = ?", (now_iso(), key))
            db.commit()
            spent = month_cost(db, key)
            if spent >= agent["monthly_budget_usd"]:
                store.update(db, "agent_runs", run_id, {
                    "status": "preskoceno", "finished_at": now_iso(),
                    "summary": f"Mesečni proračun porabljen ({spent:.2f} / {agent['monthly_budget_usd']:.2f} USD)"})
                db.commit()
                return run_id
            ai.reset_usage()
            status, summary, error = "ok", "", None
            try:
                summary = RUNNERS[key](db, cfg, **params) or ""
            except Exception as e:  # noqa: BLE001
                db.conn.rollback()
                status, error = "napaka", f"{e!r}\n{traceback.format_exc()[-1500:]}"
                print(f"[agent {key}] NAPAKA: {error}", flush=True)
            print(f"[agent {key}] {status}: {(summary or '')[:1500]}", flush=True)
            store.update(db, "agent_runs", run_id, {
                "status": status, "finished_at": now_iso(), "summary": summary[:4000],
                "cost_usd": ai.cost_usd(), "error": error})
            db.commit()
            return run_id
        finally:
            db.close()


def spawn(key, run_trigger="rocno", **params):
    t = threading.Thread(target=run_agent, args=(key, run_trigger), kwargs=params, daemon=True)
    t.start()
    return t


def _due(agent, now_local):
    days = [int(d) for d in (agent["days"] or "").split(",") if d.strip().isdigit()]
    if not agent["enabled"] or now_local.weekday() not in days or now_local.hour < agent["hour"]:
        return False
    last = agent["last_run_at"]
    if not last:
        return True
    last_local = datetime.fromisoformat(last).astimezone(TZ)
    return last_local.date() < now_local.date()


def scheduler_loop(interval=60):
    while True:
        try:
            db = store.connect()
            try:
                due = [a["key"] for a in db.all("SELECT * FROM agents") if _due(a, datetime.now(TZ))]
            finally:
                db.close()
            for key in due:
                run_agent(key, "urnik")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        time.sleep(interval)


def start_scheduler():
    threading.Thread(target=scheduler_loop, daemon=True, name="agent-scheduler").start()


# --------------------------------------------------------------------------- agenti
def run_deal_finder(db, cfg, **_):
    from dealfinder.__main__ import COLLECTORS
    from dealfinder.collectors.aisweep import AISweepCollector
    from dealfinder.collectors.manual import import_pending
    from dealfinder.pipeline import ingest

    started = now_iso()
    lines = []
    for name in cfg.get("sources", config.SOURCES):
        if name not in COLLECTORS:
            continue
        if name == "aisweep" and not ai.enabled():
            lines.append("aisweep: preskočeno (ni ANTHROPIC_API_KEY)")
            continue
        try:
            col = AISweepCollector(urls=cfg.get("ai_sweep_urls")) if name == "aisweep" else COLLECTORS[name]()
            res = col.collect()
            stats = ingest(db, res)
            lines.append(f"{name}: {len(res.listings)} oglasov {stats}" + (f" – NAPAKA: {res.error}" if res.error else ""))
        except Exception as e:  # noqa: BLE001
            db.conn.rollback()
            lines.append(f"{name}: NAPAKA {e!r}")
        print(f"[deal_finder] {lines[-1][:300]}", flush=True)
    for fname, src, n, stats in import_pending(db, ingest, now_iso):
        lines.append(f"ročni uvoz {fname} ({src}): {n} oglasov")
    lines.append(f"ocenjenih objektov: {scoring.score_all(db)}")

    new = {}
    for by in ("hotel", "land"):
        c = [x for x in scoring.top_candidates(db, limit=60, by=by) if (x.get("first_seen") or "") >= started]
        new[by] = c
        lines.append(f"novi kandidati – {'hoteli' if by == 'hotel' else 'zemljišča'}: {len(c)}")
    top = int(cfg.get("ai_review_top") or 0)
    if top and ai.enabled():
        for by in ("hotel", "land"):
            for c in new[by][:top]:
                try:
                    review_property(db, c["property_id"], read_listing=False)
                except Exception as e:  # noqa: BLE001
                    db.conn.rollback()
                    lines.append(f"ocena #{c['property_id']}: NAPAKA {e!r}")
    if datetime.now(TZ).weekday() in (cfg.get("digest_days") or []):
        try:
            lines.append("digest: " + digest.send(digest.build(db, days=7)))
        except Exception as e:  # noqa: BLE001
            lines.append(f"digest: NAPAKA {e!r}")
    db.commit()
    return "\n".join(lines)


def _property_context(db, pid):
    rows = db.all("SELECT * FROM listings WHERE property_id = ? ORDER BY last_seen DESC", (pid,))
    p = db.one("SELECT * FROM properties WHERE id = ?", (pid,))
    if not rows or not p:
        raise ValueError(f"priložnost #{pid} ne obstaja")
    parts = []
    for l in rows[:4]:
        parts.append(
            f"- {l['title']} | tip: {l['property_type']} | kraj: {l['city']} | cena: {l['price']} € | "
            f"ocenjena vrednost: {l['estimated_price']} | objekt: {l['area_m2']} m² | zemljišče: {l['land_m2']} m² | "
            f"leto: {l['year_built']} | prisilna prodaja: {bool(l['is_forced_sale'])} | krog: {l['sale_round']} | "
            f"dražba: {l['auction_date']} | delež: {l['share']} | vir: {l['source']} | {l['url']}\n  opis: {(l['description'] or '')[:800]}")
    scores = (f"distress {p['score']} ({p['score_reasons']}); hotel fit {p.get('fit_score')} ({p.get('fit_reasons')}); "
              f"zemljišče {p.get('land_score')} ({p.get('land_reasons')}); strategija: {p.get('strategy')}")
    return rows, "\n".join(parts), scores


def review_property(db, pid, read_listing=True):
    rows, listing_text, scores = _property_context(db, pid)
    tools = [ai.WEB_FETCH] if read_listing and rows[0]["url"] else None
    prompt = (
        "Oceni to nepremičninsko priložnost za investitorja, ki išče (a) zemljišča za razvoj stanovanjskih stavb ali "
        "naselij hiš do 300.000 € in (b) objekte za butične wellness hotele do 500.000 €.\n\n"
        f"PODATKI:\n{listing_text}\n\nTOČKE SISTEMA: {scores}\n\n"
        + ("Če je koristno, z web_fetch preberi prvo povezavo oglasa za več podrobnosti.\n" if tools else "")
        + "Odgovori v slovenščini, kratko (največ 180 besed), v tej obliki:\n"
        "VERDIKT: zanimivo / preveriti / ni primerno\nZAKAJ: ...\nTVEGANJA: ...\nPREVERITI: (npr. ZK, bremena, "
        "namenska raba po OPN, komunalna opremljenost, dostop, solastnina, rok dražbe)\nGROBA IZVEDLJIVOST: ...\n"
        "Ne izmišljuj si podatkov; kar ni znano, označi kot neznano."
    )
    text = ai.ask(prompt, tools=tools, max_tokens=1200)
    store.log(db, text, actor="agent:analitik", property_id=pid)
    from .opps import parse_verdict, upsert_state
    v = parse_verdict(text)
    if v:
        upsert_state(db, pid, ai_verdict=v, ai_at=now_iso())
    db.commit()
    return text


def run_analyst(db, cfg, property_id=None, **_):
    if not property_id:
        return "Analitik teče samo na zahtevo pri posamezni priložnosti."
    text = review_property(db, int(property_id), read_listing=cfg.get("read_listing", True))
    return f"Ocena priložnosti #{property_id}:\n{text}"


def _domain(url):
    m = re.search(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1).lower() if m else ""


def run_investor_finder(db, cfg, country=None, **_):
    projects = db.all("SELECT name, kind, location, budget FROM projects WHERE stage NOT IN ('zakljuceno','opusceno') "
                      "ORDER BY updated_at DESC LIMIT 8")
    known = db.all("SELECT organization, website FROM contacts WHERE kind = 'investitor'")
    known_names = {(k["organization"] or "").strip().lower() for k in known}
    known_domains = {_domain(k["website"]) for k in known if k["website"]}
    proj = "\n".join(f"- {p['name']} ({p['kind']}, {p['location'] or '?'}, proračun {p['budget'] or '?'})" for p in projects)
    only = (f"\n\nOMEJITEV: išči IZKLJUČNO investitorje s sedežem v državi {country}. Investitorjev iz drugih držav ne "
            "navajaj, tudi če ustrezajo ostalim merilom.") if country else ""
    prompt = (
        f"MERILA: {cfg.get('criteria')}{only}\n\nAKTUALNI PROJEKTI:\n{proj or '- (še ni projektov)'}\n\n"
        f"Že znani (izpusti jih): {', '.join(sorted(n for n in known_names if n))[:2000] or '-'}\n\n"
        f"Z orodjem web_search poišči {int(cfg.get('count') or 10)} novih, realnih investitorjev, ki ustrezajo merilom. "
        "Navedi samo javno objavljene poslovne kontakte (splošni e-mail podjetja, kontaktna stran); osebnih "
        "zasebnih podatkov ne zbiraj. Vsak vnos mora imeti vir (source_url), kjer si podatek našel.\n"
        'Vrni SAMO JSON seznam objektov: {"organization", "name", "role", "email", "phone", "website", "country", '
        '"city", "ticket_min", "ticket_max", "focus", "source_url", "why"} (why = zakaj ustreza, 1 stavek, slovensko). '
        "Neznana polja naj bodo null."
    )
    items = ai.extract_json(ai.ask(prompt, tools=[ai.WEB_SEARCH], max_tokens=6000), default=[]) or []
    added = []
    for it in items if isinstance(items, list) else []:
        org = (it.get("organization") or "").strip()
        if not org or org.lower() in known_names or (_domain(it.get("website")) and _domain(it.get("website")) in known_domains):
            continue

        def num(k):
            try:
                return float(it.get(k)) if it.get(k) not in (None, "") else None
            except (TypeError, ValueError):
                return None
        cid = store.insert(db, "contacts", {
            "kind": "investitor", "organization": org[:200], "name": it.get("name"), "role": it.get("role"),
            "email": it.get("email"), "phone": it.get("phone"), "website": it.get("website"),
            "country": it.get("country"), "city": it.get("city"), "status": "predlog",
            "ticket_min": num("ticket_min"), "ticket_max": num("ticket_max"), "focus": it.get("focus"),
            "source_url": it.get("source_url"), "notes": it.get("why"), "created_by": "agent:investor_finder",
            "created_at": now_iso(), "updated_at": now_iso()})
        store.log(db, f"Predlagan investitor: {org}", actor="agent:investor_finder", contact_id=cid)
        known_names.add(org.lower())
        added.append(org)
    db.commit()
    return (f"Država: {country}\n" if country else "") + f"Dodanih predlogov: {len(added)}\n" \
        + "\n".join(f"- {a}" for a in added)


def run_letter_writer(db, cfg, process_id=None, purpose="", **_):
    if not process_id:
        return "Pisec dopisov teče samo na zahtevo pri procesu."
    pr = db.one("SELECT * FROM processes WHERE id = ?", (int(process_id),))
    proj = db.one("SELECT * FROM projects WHERE id = ?", (pr["project_id"],)) if pr["project_id"] else None
    c = db.one("SELECT * FROM contacts WHERE id = ?", (pr["contact_id"],)) if pr["contact_id"] else None
    hist = db.all("SELECT at, text FROM activity WHERE process_id = ? ORDER BY at DESC LIMIT 8", (pr["id"],))
    ctx = (
        f"PROCES: {pr['title']} (vrsta: {pr['kind']}, stanje: {pr['status']}, naslednji korak: {pr['next_step']})\n"
        f"Opombe: {pr['notes'] or '-'}\n"
        + (f"PROJEKT: {proj['name']} – {proj['kind']}, lokacija {proj['location']}, občina {proj['municipality']}, "
           f"zemljišče {proj['land_m2']} m², opis: {proj['summary'] or '-'}\n" if proj else "")
        + (f"PREJEMNIK: {c['organization'] or ''} {c['name'] or ''} ({c['role'] or ''}), e-mail {c['email'] or 'neznan'}, "
           f"spletna stran {c['website'] or '-'}\n" if c else "PREJEMNIK: ni določen\n")
        + "ZGODOVINA:\n" + "\n".join(f"- {h['at'][:10]}: {h['text'][:300]}" for h in hist)
    )
    need_email = not (c and c["email"])
    link = cfg.get("meeting_link") or os.environ.get("INVESTOR_MEETING_LINK", "")
    link_sl = cfg.get("meeting_link_sl") or os.environ.get("INVESTOR_MEETING_LINK_SL", "")
    prompt = (
        f"{ctx}\n\nNAMEN DOPISA: {purpose or pr['next_step'] or pr['title']}\n\n"
        "Napiši vljuden, jedrnat poslovni dopis v slovenščini (za tujega prejemnika v angleščini) v imenu pošiljatelja. "
        "Pri občinah in ustanovah navedi konkretna vprašanja (npr. namenska raba po OPN, OPPN, komunalna opremljenost, "
        "pogoji gradnje, roki) in parcelne številke, če so znane. Ne obljubljaj ničesar, česar ni v podatkih.\n"
        + ("Prejemnikov e-mail ni znan: z web_search poišči uradni javni e-mail ustanove (npr. glavna pisarna/"
           "tajništvo) in navedi vir.\n" if need_email else "")
        + (f"Če dopis predlaga ali dogovarja sestanek (npr. z investitorjem), vanj vključi povezavo za izbiro termina, "
           f"da prejemnik sam izbere termin: za slovensko pisan dopis {link_sl or link}, za dopis v tujem jeziku {link or link_sl}.\n"
           if (link or link_sl) else "")
        + f"Podpis:\n{cfg.get('signature', '')}\n\n"
        'Vrni SAMO JSON: {"to_email", "to_name", "subject", "body", "email_source"}'
    )
    d = ai.extract_json(ai.ask(prompt, tools=[ai.WEB_SEARCH] if need_email else None, max_tokens=2500), default={}) or {}
    if not d.get("body"):
        raise ValueError("agent ni vrnil dopisa")
    oid = store.insert(db, "outbox", {
        "project_id": pr["project_id"], "contact_id": pr["contact_id"], "process_id": pr["id"],
        "to_email": (c["email"] if c and c["email"] else d.get("to_email")) or "",
        "to_name": d.get("to_name") or (c and (c["name"] or c["organization"])) or "",
        "subject": d.get("subject") or pr["title"], "body": d["body"], "status": "osnutek",
        "note": f"e-mail najden: {d.get('email_source')}" if need_email and d.get("email_source") else None,
        "created_by": "agent:letter_writer", "created_at": now_iso()})
    store.log(db, f"Pripravljen osnutek dopisa »{d.get('subject')}« (čaka na odobritev)", actor="agent:letter_writer",
              project_id=pr["project_id"], process_id=pr["id"], contact_id=pr["contact_id"])
    db.commit()
    return f"Osnutek #{oid} v Odobritvah: {d.get('subject')}"


def clean_html(raw):
    soup = BeautifulSoup(raw or "", "lxml")
    for t in soup(["script", "style", "iframe", "object", "embed", "form", "link", "meta"]):
        t.decompose()
    for t in soup.find_all(True):
        for a in list(t.attrs):
            if a.lower().startswith("on") or (a.lower() in ("href", "src") and str(t[a]).lower().startswith("javascript")):
                del t[a]
    body = soup.body
    return "".join(str(x) for x in body.contents) if body else str(soup)


def run_presentation(db, cfg, project_id=None, **_):
    if not project_id:
        return "Ustvarjalec predstavitev teče samo na zahtevo pri projektu."
    proj = db.one("SELECT * FROM projects WHERE id = ?", (int(project_id),))
    projs = db.all("SELECT * FROM projections WHERE project_id = ? ORDER BY updated_at DESC LIMIT 2", (proj["id"],))
    fin = ""
    for pj in projs:
        res = json.loads(pj["results"] or "{}")
        inp = json.loads(pj["inputs"] or "{}")
        labels = {k: lab for k, lab, _, _ in MODELS[pj["model"]][1]}
        fin += (f"\nPROJEKCIJA »{pj['name']}« ({MODELS[pj['model']][0]})\nPredpostavke: "
                + "; ".join(f"{labels.get(k, k)}: {v}" for k, v in inp.items())
                + "\nRezultati: " + "; ".join(f"{k}: {fmt(k, v)}" for k, v in res.items()))
    listing = ""
    if proj["property_id"]:
        try:
            listing = _property_context(db, proj["property_id"])[1]
        except ValueError:
            pass
    prompt = (
        f"Pripravi predstavitev investicijske priložnosti za investitorje v jeziku: {cfg.get('language', 'slovenščina')}.\n\n"
        f"PROJEKT: {proj['name']} | vrsta: {proj['kind']} | lokacija: {proj['location']} | občina: {proj['municipality']} | "
        f"cena: {proj['price']} | objekt: {proj['area_m2']} m² | zemljišče: {proj['land_m2']} m² | proračun: {proj['budget']}\n"
        f"Opis: {proj['summary'] or '-'}\nOpombe: {proj['notes'] or '-'}\n{listing}\n{fin or 'Finančne projekcije še ni.'}\n\n"
        "Struktura: 1) Povzetek priložnosti, 2) Lokacija in nepremičnina, 3) Koncept in strategija, "
        "4) Finančni povzetek (tabela z ključnimi številkami IZKLJUČNO iz projekcije zgoraj), 5) Tveganja in kako jih "
        "obvladujemo, 6) Struktura naložbe in naslednji koraki. Na koncu dodaj opombo, da so številke ocene in ne "
        "zaveza ter da predstavitev ni ponudba vrednostnih papirjev.\n"
        "Ne izmišljuj si podatkov, ki jih ni zgoraj; kjer manjkajo, napiši »[dopolniti]«.\n"
        "Vrni SAMO HTML vsebino (h1, h2, p, ul, li, table, tr, th, td, strong), brez <html>, <head>, CSS in skript."
    )
    raw = ai.ask(prompt, max_tokens=6000)
    raw = re.sub(r"^```(?:html)?|```$", "", raw.strip(), flags=re.M)
    did = store.insert(db, "documents", {"project_id": proj["id"], "title": f"Predstavitev – {proj['name']}",
                                         "kind": "predstavitev", "html": clean_html(raw),
                                         "created_by": "agent:presentation", "created_at": now_iso()})
    store.log(db, "Ustvarjena predstavitev za investitorje", actor="agent:presentation", project_id=proj["id"])
    db.commit()
    return f"Predstavitev #{did} ustvarjena."


RUNNERS = {"deal_finder": run_deal_finder, "analyst": run_analyst, "investor_finder": run_investor_finder,
           "letter_writer": run_letter_writer, "presentation": run_presentation}
