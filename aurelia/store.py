"""Dostop do baze za portal (ista baza kot dealfinder)."""
import re
from pathlib import Path

from dealfinder.db import DB
from dealfinder.util import now_iso

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")

PROJECT_KINDS = {"zemljisce": "Zemljišče (stanovanjska stavba)", "naselje": "Naselje hiš",
                 "hotel": "Butični wellness hotel", "drugo": "Drugo"}
PROJECT_STAGES = {"ideja": "Ideja", "analiza": "Analiza", "ogled": "Ogled / skrbni pregled",
                  "pogajanja": "Pogajanja", "financiranje": "Financiranje", "dovoljenja": "Dovoljenja",
                  "izvedba": "Izvedba", "zakljuceno": "Zaključeno", "opusceno": "Opuščeno"}
CONTACT_KINDS = {"investitor": "Investitor", "obcina": "Občina", "drzava": "Državna ustanova",
                 "arhitekt": "Arhitekt", "agent": "Nepremičninski agent", "odvetnik": "Odvetnik / notar",
                 "banka": "Banka / financer", "drugo": "Drugo"}
INVESTOR_STATUS = {"predlog": "Predlog (agent)", "kontaktiran": "Kontaktiran", "sestanek": "Sestanek",
                   "zainteresiran": "Zainteresiran", "zavezan": "Zavezan", "zavrnil": "Zavrnil",
                   "aktiven": "Aktiven"}
PROCESS_KINDS = {"obcina": "Občina", "drzava": "Državne ustanove", "arhitekt": "Arhitekt",
                 "investitor": "Investitor", "financiranje": "Financiranje", "pravno": "Pravno / ZK",
                 "drugo": "Drugo"}
PROCESS_STATUS = {"odprto": "Odprto", "v_teku": "V teku", "caka": "Čaka na odgovor",
                  "zakljuceno": "Zaključeno", "preklicano": "Preklicano"}
OUTBOX_STATUS = {"osnutek": "Čaka na odobritev", "popravki": "Popravki", "poslano": "Poslano",
                 "zavrnjeno": "Zavrnjeno", "napaka": "Napaka pri pošiljanju"}


def connect():
    return DB()


def init(db=None):
    own = db is None
    db = db or DB()
    db.init_schema()
    pk = "BIGSERIAL PRIMARY KEY" if db.kind == "pg" else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ddl = re.sub(r"--[^\n]*", "", SCHEMA.replace("{PK}", pk))   # komentarji lahko vsebujejo ';' ali '?'
    if db.kind == "sqlite":
        db.conn.executescript(ddl)
    else:
        for stmt in ddl.split(";"):
            if stmt.strip():
                db.execute(stmt)
    db.commit()
    from .agents import ensure_agents
    from .templates_mail import seed
    ensure_agents(db)
    seed(db)
    if own:
        db.close()


def log(db, text, actor="jaz", **ids):
    cols = ["at", "actor", "text"] + list(ids)
    db.execute(f"INSERT INTO activity ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
               [now_iso(), actor, text] + list(ids.values()))


def insert(db, table, data):
    cols = list(data)
    return db.insert(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     [data[c] for c in cols])


def update(db, table, id_, data):
    if not data:
        return
    sets = ", ".join(f"{c} = ?" for c in data)
    db.execute(f"UPDATE {table} SET {sets} WHERE id = ?", list(data.values()) + [id_])
