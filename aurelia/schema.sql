-- Aurelia Investments portal. {PK} kot v dealfinder/schema.sql.
CREATE TABLE IF NOT EXISTS projects (
    id {PK},
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'zemljisce',   -- zemljisce | naselje | hotel | drugo
    stage TEXT NOT NULL DEFAULT 'ideja',
    location TEXT,
    municipality TEXT,
    property_id BIGINT,                       -- povezava na dealfinder properties.id
    url TEXT,
    price REAL,
    area_m2 REAL,
    land_m2 REAL,
    budget REAL,
    summary TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id {PK},
    kind TEXT NOT NULL,                       -- investitor | obcina | drzava | arhitekt | agent | odvetnik | banka | drugo
    organization TEXT,
    name TEXT,
    role TEXT,
    email TEXT,
    phone TEXT,
    website TEXT,
    country TEXT,
    city TEXT,
    status TEXT NOT NULL DEFAULT 'aktiven',
    ticket_min REAL,
    ticket_max REAL,
    focus TEXT,
    source_url TEXT,
    notes TEXT,
    created_by TEXT NOT NULL DEFAULT 'rocno',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_contacts_kind ON contacts(kind);

CREATE TABLE IF NOT EXISTS processes (
    id {PK},
    project_id BIGINT REFERENCES projects(id),
    contact_id BIGINT REFERENCES contacts(id),
    kind TEXT NOT NULL,                       -- obcina | drzava | arhitekt | investitor | financiranje | pravno | drugo
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'odprto',    -- odprto | v_teku | caka | zakljuceno | preklicano
    next_step TEXT,
    due_date TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_processes_project ON processes(project_id);

CREATE TABLE IF NOT EXISTS activity (
    id {PK},
    at TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'jaz',
    project_id BIGINT,
    contact_id BIGINT,
    process_id BIGINT,
    property_id BIGINT,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_activity_project ON activity(project_id);
CREATE INDEX IF NOT EXISTS ix_activity_property ON activity(property_id);

CREATE TABLE IF NOT EXISTS projections (
    id {PK},
    project_id BIGINT NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    model TEXT NOT NULL,                      -- razvoj | hotel
    inputs TEXT NOT NULL,
    results TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id {PK},
    project_id BIGINT REFERENCES projects(id),
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'predstavitev',
    html TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT 'jaz',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox (
    id {PK},
    project_id BIGINT,
    contact_id BIGINT,
    process_id BIGINT,
    to_email TEXT,
    to_name TEXT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'osnutek',   -- osnutek | popravki | poslano | zavrnjeno | napaka
    note TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    sent_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS agents (
    id {PK},
    key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    days TEXT NOT NULL DEFAULT '',            -- npr. "0,3" (0 = ponedeljek); prazno = samo ročno
    hour INTEGER NOT NULL DEFAULT 6,
    config TEXT NOT NULL DEFAULT '{}',
    monthly_budget_usd REAL NOT NULL DEFAULT 20,
    last_run_at TEXT
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id {PK},
    agent_key TEXT NOT NULL,
    run_trigger TEXT NOT NULL,                -- urnik | rocno
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,                     -- running | ok | napaka | preskoceno
    summary TEXT,
    cost_usd REAL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS ix_agent_runs_key ON agent_runs(agent_key, started_at);

CREATE TABLE IF NOT EXISTS templates (
    id {PK},
    name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'sl',
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS opp_state (
    property_id BIGINT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'nova',
    reason TEXT,
    price_at REAL,
    ai_verdict TEXT,
    ai_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
