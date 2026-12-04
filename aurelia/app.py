"""Aurelia Investments – portal za pregled nad procesi (investments.aureliagroup.eu).

Zagon:  uvicorn aurelia.app:app --host 0.0.0.0 --port $PORT
Portal uporablja en uporabnik (geslo PORTAL_PASSWORD). Baza je ista kot pri dealfinderju.
"""
import functools
import hmac
import json
import os
import re
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from dealfinder import ai, scoring
from dealfinder.util import now_iso

from . import agents, finance, mail, opps, store, templates_mail

PASSWORD = os.environ.get("PORTAL_PASSWORD", "")
SECRET = os.environ.get("PORTAL_SECRET") or secrets.token_hex(32)
HTTPS = os.environ.get("PORTAL_HTTPS", "1") == "1"
SCHEDULER = os.environ.get("PORTAL_SCHEDULER", "1") == "1"

env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape())
env.filters["eur"] = lambda v: "–" if v in (None, "") else f"{float(v):,.0f} €".replace(",", ".")
env.filters["num"] = lambda v: "–" if v in (None, "") else f"{float(v):,.0f}".replace(",", ".")
env.filters["d"] = lambda v: (v or "")[:10]
env.filters["dt"] = lambda v: (v or "")[:16].replace("T", " ")
env.filters["fmt"] = finance.fmt
env.filters["jsonload"] = lambda v: (json.loads(v or "[]") if isinstance(v, str) else (v or []))
env.globals.update(PROJECT_KINDS=store.PROJECT_KINDS, PROJECT_STAGES=store.PROJECT_STAGES,
                   CONTACT_KINDS=store.CONTACT_KINDS, INVESTOR_STATUS=store.INVESTOR_STATUS,
                   PROCESS_KINDS=store.PROCESS_KINDS, PROCESS_STATUS=store.PROCESS_STATUS,
                   OUTBOX_STATUS=store.OUTBOX_STATUS, MODELS=finance.MODELS, AGENT_DEFS=agents.DEFS)


# --------------------------------------------------------------------------- pomočniki
def page(fn):
    """Odpre bazo za zahtevo, preveri prijavo in jo zapre."""
    @functools.wraps(fn)
    async def wrapper(request: Request):
        if not request.session.get("ok"):
            return RedirectResponse("/login", 303)
        db = store.connect()
        try:
            request.state.db = db
            return await fn(request, db)
        finally:
            db.close()
    return wrapper


def render(request, name, **ctx):
    db = request.state.db
    ctx["path"] = request.url.path
    ctx["flash"] = request.session.pop("flash", None)
    ctx["pending"] = db.one("SELECT COUNT(*) AS n FROM outbox WHERE status IN ('osnutek','popravki')")["n"]
    ctx["running"] = db.one("SELECT COUNT(*) AS n FROM agent_runs WHERE status = 'running'")["n"]
    ctx["ai_on"] = ai.enabled()
    ctx["today"] = datetime.now(timezone.utc).date().isoformat()
    return HTMLResponse(env.get_template(name).render(request=request, **ctx))


def back(request, url, msg=None):
    if msg:
        request.session["flash"] = msg
    return RedirectResponse(url, 303)


def clean(form, keys, nums=()):
    out = {}
    for k in keys:
        v = form.get(k)
        v = v.strip() if isinstance(v, str) else v
        if k in nums:
            v = parse_num(v)
        out[k] = v if v != "" else None
    return out


parse_num = finance.parse_num


def ival(v):
    try:
        return int(v) if v not in (None, "") else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- prijava
FAILS = {}          # ip -> [časi napačnih poskusov]
MAX_FAILS, WINDOW = 5, 15 * 60


def _client_ip(request):
    return request.client.host if request.client else "?"


async def login(request: Request):
    error = None
    if request.method == "POST":
        form = await request.form()
        ip, now = _client_ip(request), datetime.now(timezone.utc).timestamp()
        FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < WINDOW]
        if len(FAILS[ip]) >= MAX_FAILS:
            return HTMLResponse(env.get_template("login.html").render(
                error="Preveč napačnih poskusov. Poskusi znova čez 15 minut."), status_code=429)
        if not PASSWORD:
            error = "PORTAL_PASSWORD ni nastavljen na strežniku."
        elif hmac.compare_digest(str(form.get("password", "")), PASSWORD):
            request.session["ok"] = True
            return RedirectResponse("/", 303)
        else:
            FAILS[ip].append(now)
            error = "Napačno geslo."
    return HTMLResponse(env.get_template("login.html").render(error=error))


async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", 303)


async def health(request: Request):
    return JSONResponse({"ok": True})


# --------------------------------------------------------------------------- pregled
@page
async def dashboard(request, db):
    week = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    soon = (datetime.now(timezone.utc) + timedelta(days=14)).date().isoformat()
    ctx = {
        "hotels": scoring.top_candidates(db, limit=6, by="hotel"),
        "lands": scoring.top_candidates(db, limit=6, by="land"),
        "new_week": db.one("SELECT COUNT(*) AS n FROM listings WHERE first_seen >= ?", (week,))["n"],
        "projects": db.all("SELECT * FROM projects WHERE stage NOT IN ('zakljuceno','opusceno') ORDER BY updated_at DESC LIMIT 8"),
        "due": db.all("SELECT pr.*, p.name AS project_name, c.organization, c.name AS contact_name FROM processes pr "
                      "LEFT JOIN projects p ON p.id = pr.project_id LEFT JOIN contacts c ON c.id = pr.contact_id "
                      "WHERE pr.status IN ('odprto','v_teku','caka') AND (pr.due_date IS NULL OR pr.due_date <= ?) "
                      "ORDER BY pr.due_date IS NULL, pr.due_date LIMIT 12", (soon,)),
        "outbox": db.all("SELECT * FROM outbox WHERE status IN ('osnutek','popravki') ORDER BY created_at DESC LIMIT 5"),
        "investors": db.all("SELECT status, COUNT(*) AS n FROM contacts WHERE kind = 'investitor' GROUP BY status"),
        "runs": db.all("SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT 6"),
        "month_cost": db.one("SELECT COALESCE(SUM(cost_usd),0) AS c FROM agent_runs WHERE started_at >= ?",
                             (datetime.now(timezone.utc).strftime("%Y-%m-01"),))["c"],
        "activity": db.all("SELECT * FROM activity ORDER BY at DESC LIMIT 10"),
        "funnel": {
            "najdeno": db.one("SELECT COUNT(DISTINCT property_id) AS n FROM listings WHERE first_seen >= ?", (week,))["n"],
            "pregledano": db.one("SELECT COUNT(*) AS n FROM opp_state WHERE updated_at >= ?", (week,))["n"],
            "ozji": db.one("SELECT COUNT(*) AS n FROM opp_state WHERE status = 'ozji'")["n"],
            "projekti": db.one("SELECT COUNT(*) AS n FROM projects WHERE stage NOT IN ('zakljuceno','opusceno')")["n"],
        },
        "auction_months": opps.auctions_by_month(db),
    }
    return render(request, "dashboard.html", **ctx)


# --------------------------------------------------------------------------- priložnosti
@page
async def opportunities(request, db):
    qp = request.query_params
    tab = qp.get("tab", "land") if qp.get("tab") in ("land", "hotel", "distress") else "land"
    seen_mark = opps.get_setting(db, "seen_mark") or (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    f = {"view": qp.get("view") if qp.get("view") in opps.VIEWS else "pregled",
         "country": qp.get("country", ""), "q": qp.get("q", "").strip(), "source": qp.get("source", ""),
         "pmin": parse_num(qp.get("pmin")), "pmax": parse_num(qp.get("pmax")),
         "auction": qp.get("auction") == "1", "full": qp.get("full") == "1", "verdict": qp.get("verdict", ""), "new": qp.get("new") == "1",
         "since": seen_mark}
    rows, counts = opps.query(db, tab, f)
    sort = qp.get("sort", "ocena")
    keyf = {"cena": lambda r: r.get("price") or 0, "eur_m2": lambda r: r.get("eur_m2") or 9e9,
            "drazba": lambda r: r["auction_in"] if r.get("auction_in") is not None and r["auction_in"] >= 0 else 9e9,
            "novo": lambda r: r.get("first_seen") or ""}.get(sort)
    if keyf:
        rows.sort(key=keyf, reverse=(sort == "novo"))
    sources = sorted({r["source"] for r in scoring.top_candidates(db, limit=1500, by=tab)})
    new_count = sum(1 for r in rows if (r.get("first_seen") or "") >= seen_mark)
    return render(request, "opportunities.html", rows=rows[:300], total=len(rows), counts=counts, tab=tab, f=f,
                  sort=sort, sources=sources, seen_mark=seen_mark, new_count=new_count,
                  query=str(request.url.query), STATUSES=opps.STATUSES, VIEWS=opps.VIEWS,
                  VERDICTS=opps.VERDICTS, COUNTRIES=opps.COUNTRIES)


@page
async def opportunities_seen(request, db):
    opps.set_setting(db, "seen_mark", now_iso())
    db.commit()
    return back(request, request.headers.get("referer") or "/prilike", "Vse označeno kot videno.")


@page
async def opportunity(request, db):
    pid = int(request.path_params["pid"])
    p = db.one("SELECT * FROM properties WHERE id = ?", (pid,))
    if not p:
        return back(request, "/prilike", "Priložnost ne obstaja.")
    listings = db.all("SELECT * FROM listings WHERE property_id = ? ORDER BY last_seen DESC", (pid,))
    events = db.all("SELECT * FROM events WHERE property_id = ? ORDER BY at DESC LIMIT 30", (pid,))
    notes = db.all("SELECT * FROM activity WHERE property_id = ? ORDER BY at DESC", (pid,))
    project = db.one("SELECT id, name FROM projects WHERE property_id = ?", (pid,))
    state = db.one("SELECT * FROM opp_state WHERE property_id = ?", (pid,)) or {}
    return render(request, "opportunity.html", p=p, listings=listings, events=events, notes=notes, project=project,
                  state=state, STATUSES=opps.STATUSES, VERDICTS=opps.VERDICTS)


@page
async def opportunity_action(request, db):
    pid = int(request.path_params["pid"])
    form = await request.form()
    action = form.get("action")
    if action == "projekt":
        l = db.one("SELECT * FROM listings WHERE property_id = ? ORDER BY last_seen DESC", (pid,))
        p = db.one("SELECT strategy FROM properties WHERE id = ?", (pid,))
        kind = "zemljisce" if (p and p["strategy"] == "land") else "hotel"
        prid = store.insert(db, "projects", {
            "name": (l["title"] or f"Priložnost #{pid}")[:150], "kind": kind, "stage": "analiza", "location": l["city"],
            "property_id": pid, "url": l["url"], "price": l["price"], "area_m2": l["area_m2"], "land_m2": l["land_m2"],
            "summary": (l["description"] or "")[:1000], "created_at": now_iso(), "updated_at": now_iso()})
        store.log(db, "Projekt ustvarjen iz priložnosti", project_id=prid, property_id=pid)
        opps.upsert_state(db, pid, status="ozji")
        db.commit()
        return back(request, f"/projekti/{prid}", "Projekt ustvarjen.")
    if action in opps.STATUSES:
        l = db.one("SELECT MIN(price) AS p FROM listings WHERE property_id = ? AND status = 'active'", (pid,))
        opps.upsert_state(db, pid, status=action, reason=(form.get("reason") or None),
                          price_at=l["p"] if l else None)
        store.log(db, f"Status: {opps.STATUSES[action]}" + (f" – {form.get('reason')}" if form.get("reason") else ""),
                  property_id=pid)
        db.commit()
        ref = request.headers.get("referer") or f"/prilike/{pid}"
        return RedirectResponse(ref, 303)
    if action == "ocena":
        agents.spawn("analyst", property_id=pid)
        return back(request, f"/prilike/{pid}", "Analitik ocenjuje – rezultat se prikaže v opombah čez približno minuto.")
    if action == "opomba" and form.get("text"):
        store.log(db, form["text"], property_id=pid)
        db.commit()
    return back(request, f"/prilike/{pid}")


# --------------------------------------------------------------------------- projekti
PROJECT_FIELDS = ["name", "kind", "stage", "location", "municipality", "url", "price", "area_m2", "land_m2",
                  "budget", "summary", "notes"]
PROJECT_NUMS = ("price", "area_m2", "land_m2", "budget")


@page
async def projects(request, db):
    if request.method == "POST":
        data = clean(await request.form(), PROJECT_FIELDS, PROJECT_NUMS)
        if not data["name"]:
            return back(request, "/projekti", "Ime projekta je obvezno.")
        data.update(kind=data["kind"] or "zemljisce", stage=data["stage"] or "ideja", created_at=now_iso(), updated_at=now_iso())
        prid = store.insert(db, "projects", data)
        store.log(db, "Projekt ustvarjen", project_id=prid)
        db.commit()
        return back(request, f"/projekti/{prid}", "Projekt ustvarjen.")
    rows = db.all("SELECT p.*, (SELECT COUNT(*) FROM processes pr WHERE pr.project_id = p.id AND pr.status IN "
                  "('odprto','v_teku','caka')) AS open_proc FROM projects p ORDER BY p.updated_at DESC")
    return render(request, "projects.html", rows=rows)


@page
async def project(request, db):
    prid = int(request.path_params["id"])
    if request.method == "POST":
        form = await request.form()
        action = form.get("action", "uredi")
        if action == "uredi":
            data = clean(form, PROJECT_FIELDS, PROJECT_NUMS)
            data["updated_at"] = now_iso()
            old = db.one("SELECT stage FROM projects WHERE id = ?", (prid,))
            store.update(db, "projects", prid, data)
            if old and data.get("stage") and old["stage"] != data["stage"]:
                store.log(db, f"Faza: {store.PROJECT_STAGES.get(old['stage'])} → {store.PROJECT_STAGES.get(data['stage'])}",
                          project_id=prid)
            msg = "Shranjeno."
        elif action == "opomba" and form.get("text"):
            store.log(db, form["text"], project_id=prid)
            msg = None
        elif action == "projekcija":
            model = form.get("model") if form.get("model") in finance.MODELS else "razvoj"
            inputs = finance.defaults(model)
            p = db.one("SELECT * FROM projects WHERE id = ?", (prid,))
            if model == "razvoj" and p["price"]:
                inputs["land_price"] = p["price"]
            if model == "hotel" and p["price"]:
                inputs["purchase_price"] = p["price"]
                if p["area_m2"]:
                    inputs["gfa_m2"] = p["area_m2"]
            pjid = store.insert(db, "projections", {
                "project_id": prid, "name": form.get("name") or finance.MODELS[model][0], "model": model,
                "inputs": json.dumps(inputs), "results": json.dumps(finance.calc(model, inputs)),
                "created_at": now_iso(), "updated_at": now_iso()})
            db.commit()
            return back(request, f"/projekcije/{pjid}", "Projekcija ustvarjena – prilagodi predpostavke.")
        elif action == "predstavitev":
            agents.spawn("presentation", project_id=prid)
            msg = "Ustvarjalec predstavitev dela – dokument se prikaže čez minuto ali dve."
        elif action == "izbrisi" and form.get("confirm") == "IZBRIŠI":
            for t in ("projections", "documents"):
                db.execute(f"DELETE FROM {t} WHERE project_id = ?", (prid,))
            db.execute("UPDATE processes SET project_id = NULL WHERE project_id = ?", (prid,))
            db.execute("DELETE FROM projects WHERE id = ?", (prid,))
            db.commit()
            return back(request, "/projekti", "Projekt izbrisan.")
        else:
            msg = None
        db.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now_iso(), prid))
        db.commit()
        return back(request, f"/projekti/{prid}", msg)
    p = db.one("SELECT * FROM projects WHERE id = ?", (prid,))
    if not p:
        return back(request, "/projekti", "Projekt ne obstaja.")
    ctx = {
        "p": p,
        "processes": db.all("SELECT pr.*, c.organization, c.name AS contact_name FROM processes pr LEFT JOIN contacts c "
                            "ON c.id = pr.contact_id WHERE pr.project_id = ? ORDER BY pr.status, pr.due_date", (prid,)),
        "projections": db.all("SELECT * FROM projections WHERE project_id = ? ORDER BY updated_at DESC", (prid,)),
        "documents": db.all("SELECT id, title, created_by, created_at FROM documents WHERE project_id = ? "
                            "ORDER BY created_at DESC", (prid,)),
        "activity": db.all("SELECT * FROM activity WHERE project_id = ? OR (property_id IS NOT NULL AND property_id = ?) "
                           "ORDER BY at DESC LIMIT 40", (prid, p["property_id"] or -1)),
        "contacts": db.all("SELECT id, kind, organization, name FROM contacts ORDER BY kind, organization, name"),
        "outbox": db.all("SELECT * FROM outbox WHERE project_id = ? ORDER BY created_at DESC LIMIT 10", (prid,)),
    }
    return render(request, "project.html", **ctx)


# --------------------------------------------------------------------------- projekcije
@page
async def projection(request, db):
    pjid = int(request.path_params["id"])
    pj = db.one("SELECT * FROM projections WHERE id = ?", (pjid,))
    if not pj:
        return back(request, "/projekti", "Projekcija ne obstaja.")
    if request.method == "POST":
        form = await request.form()
        if form.get("action") == "izbrisi":
            db.execute("DELETE FROM projections WHERE id = ?", (pjid,))
            db.commit()
            return back(request, f"/projekti/{pj['project_id']}", "Projekcija izbrisana.")
        inputs = finance.parse_inputs(pj["model"], form)
        store.update(db, "projections", pjid, {"name": form.get("name") or pj["name"], "inputs": json.dumps(inputs),
                                               "results": json.dumps(finance.calc(pj["model"], inputs)),
                                               "updated_at": now_iso()})
        db.commit()
        return back(request, f"/projekcije/{pjid}", "Preračunano.")
    p = db.one("SELECT id, name FROM projects WHERE id = ?", (pj["project_id"],))
    inputs = {**finance.defaults(pj["model"]), **json.loads(pj["inputs"])}
    results = json.loads(pj["results"] or "{}")
    return render(request, "projection.html", pj=pj, p=p, inputs=inputs, results=results,
                  fields=finance.MODELS[pj["model"]][1])


# --------------------------------------------------------------------------- dokumenti
@page
async def document(request, db):
    did = int(request.path_params["id"])
    d = db.one("SELECT * FROM documents WHERE id = ?", (did,))
    if not d:
        return back(request, "/projekti", "Dokument ne obstaja.")
    if request.method == "POST":
        form = await request.form()
        if form.get("action") == "izbrisi":
            db.execute("DELETE FROM documents WHERE id = ?", (did,))
            db.commit()
            return back(request, f"/projekti/{d['project_id']}", "Dokument izbrisan.")
        if form.get("action") == "shrani":
            store.update(db, "documents", did, {"title": form.get("title") or d["title"],
                                                "html": agents.clean_html(form.get("html") or "")})
            db.commit()
            return back(request, f"/dokumenti/{did}", "Shranjeno.")
    return render(request, "document.html", d=d, edit=request.query_params.get("uredi") == "1")


# --------------------------------------------------------------------------- kontakti
CONTACT_FIELDS = ["kind", "organization", "name", "role", "email", "phone", "website", "country", "city", "status",
                  "ticket_min", "ticket_max", "focus", "source_url", "notes"]


@page
async def contacts(request, db):
    if request.method == "POST":
        data = clean(await request.form(), CONTACT_FIELDS, ("ticket_min", "ticket_max"))
        if not (data["organization"] or data["name"]):
            return back(request, "/kontakti", "Vpiši organizacijo ali ime.")
        data.update(kind=data["kind"] or "drugo", status=data["status"] or ("kontaktiran" if data["kind"] == "investitor" else "aktiven"),
                    created_at=now_iso(), updated_at=now_iso())
        cid = store.insert(db, "contacts", data)
        db.commit()
        return back(request, f"/kontakti/{cid}", "Kontakt dodan.")
    kind = request.query_params.get("kind", "")
    q = request.query_params.get("q", "").strip()
    sql, params = "SELECT * FROM contacts WHERE 1=1", []
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if q:
        sql += " AND (LOWER(COALESCE(organization,'')) LIKE ? OR LOWER(COALESCE(name,'')) LIKE ? OR LOWER(COALESCE(city,'')) LIKE ?)"
        params += [f"%{q.lower()}%"] * 3
    rows = db.all(sql + " ORDER BY CASE status WHEN 'predlog' THEN 0 ELSE 1 END, updated_at DESC", params)
    return render(request, "contacts.html", rows=rows, kind=kind, q=q)


@page
async def contact(request, db):
    cid = int(request.path_params["id"])
    if request.method == "POST":
        form = await request.form()
        action = form.get("action", "uredi")
        if action == "uredi":
            data = clean(form, CONTACT_FIELDS, ("ticket_min", "ticket_max"))
            old = db.one("SELECT status FROM contacts WHERE id = ?", (cid,))
            data["updated_at"] = now_iso()
            store.update(db, "contacts", cid, data)
            if old and data.get("status") and old["status"] != data["status"]:
                store.log(db, f"Status: {old['status']} → {data['status']}", contact_id=cid)
        elif action == "opomba" and form.get("text"):
            store.log(db, form["text"], contact_id=cid)
        elif action == "predloga" and ival(form.get("template_id")):
            c = db.one("SELECT * FROM contacts WHERE id = ?", (cid,))
            project_id = ival(form.get("project_id"))
            prid = store.insert(db, "processes", {
                "project_id": project_id, "contact_id": cid, "kind": "investitor" if c["kind"] == "investitor" else c["kind"]
                if c["kind"] in store.PROCESS_KINDS else "drugo",
                "title": f"Sestanek – {c['organization'] or c['name']}", "status": "v_teku",
                "next_step": "Počakati na rezervacijo termina", "created_at": now_iso(), "updated_at": now_iso()})
            templates_mail.draft(db, ival(form["template_id"]), contact_id=cid, project_id=project_id, process_id=prid)
            db.commit()
            return back(request, "/odobritve", "E-mail iz predloge je pripravljen – preglej ga in pošlji.")
        elif action == "izbrisi":
            db.execute("UPDATE processes SET contact_id = NULL WHERE contact_id = ?", (cid,))
            db.execute("DELETE FROM contacts WHERE id = ?", (cid,))
            db.commit()
            return back(request, "/kontakti", "Kontakt izbrisan.")
        db.commit()
        return back(request, f"/kontakti/{cid}", "Shranjeno." if action == "uredi" else None)
    c = db.one("SELECT * FROM contacts WHERE id = ?", (cid,))
    if not c:
        return back(request, "/kontakti", "Kontakt ne obstaja.")
    return render(request, "contact.html", c=c,
                  templates=db.all("SELECT id, name, language FROM templates ORDER BY language, name"),
                  projects=db.all("SELECT id, name FROM projects WHERE stage NOT IN ('zakljuceno','opusceno') ORDER BY name"),
                  processes=db.all("SELECT pr.*, p.name AS project_name FROM processes pr LEFT JOIN projects p ON "
                                   "p.id = pr.project_id WHERE pr.contact_id = ? ORDER BY pr.updated_at DESC", (cid,)),
                  activity=db.all("SELECT * FROM activity WHERE contact_id = ? ORDER BY at DESC LIMIT 30", (cid,)),
                  outbox=db.all("SELECT * FROM outbox WHERE contact_id = ? ORDER BY created_at DESC", (cid,)))


# --------------------------------------------------------------------------- procesi
PROCESS_FIELDS = ["project_id", "contact_id", "kind", "title", "status", "next_step", "due_date", "notes"]


@page
async def processes(request, db):
    if request.method == "POST":
        form = await request.form()
        data = clean(form, PROCESS_FIELDS)
        data["project_id"], data["contact_id"] = ival(data["project_id"]), ival(data["contact_id"])
        if not data["title"]:
            return back(request, request.headers.get("referer") or "/procesi", "Naslov procesa je obvezen.")
        data.update(kind=data["kind"] or "drugo", status=data["status"] or "odprto", created_at=now_iso(), updated_at=now_iso())
        prid = store.insert(db, "processes", data)
        store.log(db, f"Nov proces: {data['title']}", process_id=prid, project_id=data["project_id"], contact_id=data["contact_id"])
        db.commit()
        return back(request, form.get("next") or f"/procesi/{prid}", "Proces dodan.")
    kind = request.query_params.get("kind", "")
    show = request.query_params.get("show", "odprti")
    sql = ("SELECT pr.*, p.name AS project_name, c.organization, c.name AS contact_name FROM processes pr "
           "LEFT JOIN projects p ON p.id = pr.project_id LEFT JOIN contacts c ON c.id = pr.contact_id WHERE 1=1")
    params = []
    if kind:
        sql += " AND pr.kind = ?"
        params.append(kind)
    if show == "odprti":
        sql += " AND pr.status IN ('odprto','v_teku','caka')"
    rows = db.all(sql + " ORDER BY pr.due_date IS NULL, pr.due_date, pr.updated_at DESC", params)
    return render(request, "processes.html", rows=rows, kind=kind, show=show,
                  projects=db.all("SELECT id, name FROM projects ORDER BY name"),
                  contacts=db.all("SELECT id, kind, organization, name FROM contacts ORDER BY kind, organization, name"))


@page
async def process(request, db):
    prid = int(request.path_params["id"])
    if request.method == "POST":
        form = await request.form()
        action = form.get("action", "uredi")
        msg = None
        if action == "uredi":
            data = clean(form, PROCESS_FIELDS)
            data["project_id"], data["contact_id"] = ival(data["project_id"]), ival(data["contact_id"])
            old = db.one("SELECT status FROM processes WHERE id = ?", (prid,))
            data["updated_at"] = now_iso()
            store.update(db, "processes", prid, data)
            if old and old["status"] != data.get("status"):
                store.log(db, f"Status: {store.PROCESS_STATUS.get(old['status'])} → {store.PROCESS_STATUS.get(data['status'])}",
                          process_id=prid, project_id=data["project_id"])
            msg = "Shranjeno."
        elif action == "opomba" and form.get("text"):
            pr = db.one("SELECT project_id, contact_id FROM processes WHERE id = ?", (prid,))
            store.log(db, form["text"], process_id=prid, project_id=pr["project_id"], contact_id=pr["contact_id"])
        elif action == "predloga" and ival(form.get("template_id")):
            pr = db.one("SELECT * FROM processes WHERE id = ?", (prid,))
            templates_mail.draft(db, ival(form["template_id"]), contact_id=pr["contact_id"],
                                 project_id=pr["project_id"], process_id=prid)
            db.commit()
            return back(request, "/odobritve", "E-mail iz predloge je pripravljen – preglej ga in pošlji.")
        elif action == "dopis":
            agents.spawn("letter_writer", process_id=prid, purpose=form.get("purpose", ""))
            msg = "Pisec dopisov pripravlja osnutek – našel ga boš v Odobritvah."
        elif action == "izbrisi":
            db.execute("DELETE FROM processes WHERE id = ?", (prid,))
            db.commit()
            return back(request, "/procesi", "Proces izbrisan.")
        db.commit()
        return back(request, f"/procesi/{prid}", msg)
    pr = db.one("SELECT * FROM processes WHERE id = ?", (prid,))
    if not pr:
        return back(request, "/procesi", "Proces ne obstaja.")
    return render(request, "process.html", pr=pr,
                  templates=db.all("SELECT id, name, language FROM templates ORDER BY language, name"),
                  projects=db.all("SELECT id, name FROM projects ORDER BY name"),
                  contacts=db.all("SELECT id, kind, organization, name FROM contacts ORDER BY kind, organization, name"),
                  activity=db.all("SELECT * FROM activity WHERE process_id = ? ORDER BY at DESC", (prid,)),
                  outbox=db.all("SELECT * FROM outbox WHERE process_id = ? ORDER BY created_at DESC", (prid,)))


# --------------------------------------------------------------------------- odobritve
@page
async def approvals(request, db):
    show = request.query_params.get("show", "caka")
    sql = "SELECT o.*, p.name AS project_name FROM outbox o LEFT JOIN projects p ON p.id = o.project_id"
    if show == "caka":
        sql += " WHERE o.status IN ('osnutek','popravki','napaka')"
    rows = db.all(sql + " ORDER BY o.created_at DESC LIMIT 200")
    return render(request, "approvals.html", rows=rows, show=show, mail_ok=mail.configured())


@page
async def approval(request, db):
    oid = int(request.path_params["id"])
    o = db.one("SELECT * FROM outbox WHERE id = ?", (oid,))
    if not o:
        return back(request, "/odobritve", "Sporočilo ne obstaja.")
    form = await request.form()
    action = form.get("action")
    if o["status"] == "poslano":
        return back(request, "/odobritve", "Sporočilo je že poslano.")
    edits = clean(form, ["to_email", "to_name", "subject", "body", "note"])
    edits = {k: v for k, v in edits.items() if v is not None or k == "note"}
    if action == "shrani":
        store.update(db, "outbox", oid, edits)
        msg = "Shranjeno."
    elif action == "popravki":
        store.update(db, "outbox", oid, {**edits, "status": "popravki", "decided_at": now_iso()})
        msg = "Označeno za popravke."
    elif action == "zavrni":
        store.update(db, "outbox", oid, {**edits, "status": "zavrnjeno", "decided_at": now_iso()})
        store.log(db, f"Zavrnjen osnutek: {o['subject']}", project_id=o["project_id"], process_id=o["process_id"],
                  contact_id=o["contact_id"])
        msg = "Zavrnjeno."
    elif action == "poslji":
        o = {**o, **edits}
        if not o.get("to_email") or "@" not in o["to_email"]:
            return back(request, "/odobritve", "Manjka veljaven e-mail prejemnika.")
        try:
            mail.send(o["to_email"], o["subject"], o["body"], o.get("to_name") or "")
            store.update(db, "outbox", oid, {**edits, "status": "poslano", "decided_at": now_iso(), "sent_at": now_iso(),
                                             "error": None})
            store.log(db, f"Poslano ({o['to_email']}): {o['subject']}", project_id=o["project_id"],
                      process_id=o["process_id"], contact_id=o["contact_id"])
            if o["process_id"]:
                db.execute("UPDATE processes SET status = 'caka', updated_at = ? WHERE id = ? AND status IN ('odprto','v_teku')",
                           (now_iso(), o["process_id"]))
            if o["contact_id"]:
                db.execute("UPDATE contacts SET status = 'kontaktiran', updated_at = ? WHERE id = ? AND kind = 'investitor' "
                           "AND status IN ('predlog','aktiven')", (now_iso(), o["contact_id"]))
            msg = "Odobreno in poslano."
        except Exception as e:  # noqa: BLE001
            store.update(db, "outbox", oid, {**edits, "status": "napaka", "error": str(e)[:500]})
            msg = f"Pošiljanje ni uspelo: {e}"
    else:
        msg = None
    db.commit()
    return back(request, "/odobritve", msg)


# --------------------------------------------------------------------------- predloge
@page
async def templates_page(request, db):
    if request.method == "POST":
        form = await request.form()
        tid = ival(form.get("id"))
        if form.get("action") == "izbrisi" and tid:
            db.execute("DELETE FROM templates WHERE id = ?", (tid,))
            msg = "Predloga izbrisana."
        else:
            data = {"name": (form.get("name") or "").strip() or "Predloga", "language": form.get("language") or "sl",
                    "subject": form.get("subject") or "", "body": form.get("body") or "", "updated_at": now_iso()}
            if tid:
                store.update(db, "templates", tid, data)
            else:
                store.insert(db, "templates", {**data, "created_at": now_iso()})
            msg = "Predloga shranjena."
        db.commit()
        return back(request, "/predloge", msg)
    return render(request, "templates.html", rows=db.all("SELECT * FROM templates ORDER BY language, name"),
                  fields=templates_mail.FIELDS)


# --------------------------------------------------------------------------- agenti
@page
async def agents_page(request, db):
    rows = db.all("SELECT * FROM agents ORDER BY id")
    for a in rows:
        a["month_cost"] = agents.month_cost(db, a["key"])
        a["config_pretty"] = json.dumps(json.loads(a["config"] or "{}"), ensure_ascii=False, indent=2)
    runs = db.all("SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT 40")
    return render(request, "agents.html", rows=rows, runs=runs)


@page
async def agent_action(request, db):
    key = request.path_params["key"]
    if key not in agents.DEFS:
        return back(request, "/agenti", "Neznan agent.")
    form = await request.form()
    if form.get("action") == "zazeni" or (key == "investor_finder" and form.get("action") == "zazeni_drzava"):
        if key in ("analyst", "letter_writer", "presentation"):
            return back(request, "/agenti", "Ta agent se zažene pri priložnosti, procesu ali projektu.")
        country = (form.get("country_other") or form.get("country") or "").strip()[:60] if key == "investor_finder" else ""
        agents.spawn(key, **({"country": country} if country else {}))
        return back(request, "/agenti", "Agent zagnan" + (f" ({country})" if country else "")
                    + " – stanje spremljaj v dnevniku spodaj.")
    try:
        cfg = json.loads(form.get("config") or "{}")
    except ValueError:
        return back(request, "/agenti", "Nastavitve niso veljaven JSON.")
    days = ",".join(d for d in form.getlist("days") if d.isdigit())
    store.update(db, "agents", db.one("SELECT id FROM agents WHERE key = ?", (key,))["id"], {
        "enabled": 1 if form.get("enabled") else 0, "days": days, "hour": ival(form.get("hour")) or 6,
        "monthly_budget_usd": float(form.get("budget") or 0), "config": json.dumps(cfg, ensure_ascii=False)})
    db.commit()
    return back(request, "/agenti", "Nastavitve shranjene.")


@page
async def run_detail(request, db):
    r = db.one("SELECT * FROM agent_runs WHERE id = ?", (int(request.path_params["id"]),))
    return render(request, "run.html", r=r)


# --------------------------------------------------------------------------- aplikacija
@asynccontextmanager
async def lifespan(app):
    store.init()
    db = store.connect()
    # zagoni, ki jih je prekinil ponovni zagon strežnika
    db.execute("UPDATE agent_runs SET status = 'napaka', error = 'prekinjeno (ponovni zagon)', finished_at = ? "
               "WHERE status = 'running'", (now_iso(),))
    db.commit()
    db.close()
    if SCHEDULER:
        agents.start_scheduler()
    threading.Thread(target=_rescore_if_needed, daemon=True).start()
    yield


def _rescore_if_needed():
    """Po nadgradnji: objekti brez strategije še nimajo land fit ocene."""
    db = store.connect()
    try:
        if db.one("SELECT COUNT(*) AS n FROM properties WHERE strategy IS NULL")["n"]:
            scoring.score_all(db)
            db.commit()
    except Exception:  # noqa: BLE001
        db.conn.rollback()
    finally:
        db.close()


STATIC = Path(__file__).parent / "static"


async def favicon(request: Request):
    from starlette.responses import FileResponse
    return FileResponse(STATIC / "favicon.ico", headers={"Cache-Control": "public, max-age=604800"})


routes = [
    Route("/favicon.ico", favicon),
    Mount("/static", StaticFiles(directory=STATIC), name="static"),
    Route("/login", login, methods=["GET", "POST"]),
    Route("/logout", logout),
    Route("/health", health),
    Route("/", dashboard),
    Route("/prilike", opportunities),
    Route("/prilike/videno", opportunities_seen, methods=["POST"]),
    Route("/prilike/{pid:int}", opportunity),
    Route("/prilike/{pid:int}/akcija", opportunity_action, methods=["POST"]),
    Route("/projekti", projects, methods=["GET", "POST"]),
    Route("/projekti/{id:int}", project, methods=["GET", "POST"]),
    Route("/projekcije/{id:int}", projection, methods=["GET", "POST"]),
    Route("/dokumenti/{id:int}", document, methods=["GET", "POST"]),
    Route("/kontakti", contacts, methods=["GET", "POST"]),
    Route("/kontakti/{id:int}", contact, methods=["GET", "POST"]),
    Route("/procesi", processes, methods=["GET", "POST"]),
    Route("/procesi/{id:int}", process, methods=["GET", "POST"]),
    Route("/odobritve", approvals),
    Route("/odobritve/{id:int}", approval, methods=["POST"]),
    Route("/predloge", templates_page, methods=["GET", "POST"]),
    Route("/agenti", agents_page),
    Route("/agenti/zagon/{id:int}", run_detail),
    Route("/agenti/{key}", agent_action, methods=["POST"]),
]

app = Starlette(
    routes=routes, lifespan=lifespan,
    middleware=[Middleware(SessionMiddleware, secret_key=SECRET, https_only=HTTPS, same_site="lax",
                           max_age=60 * 60 * 24 * 30, session_cookie="aurelia")],
)
