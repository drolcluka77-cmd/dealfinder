-- {PK} se zamenja: SQLite -> INTEGER PRIMARY KEY AUTOINCREMENT, Postgres -> BIGSERIAL PRIMARY KEY
CREATE TABLE IF NOT EXISTS properties (
    id {PK},
    created_at TEXT NOT NULL,
    score INTEGER,
    score_reasons TEXT,
    scored_at TEXT
);

CREATE TABLE IF NOT EXISTS listings (
    id {PK},
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    url TEXT,
    title TEXT,
    property_type TEXT,
    city TEXT,
    city_norm TEXT,
    lat REAL,
    lon REAL,
    area_m2 REAL,
    land_m2 REAL,
    year_built INTEGER,
    price REAL,
    estimated_price REAL,
    seller TEXT,
    description TEXT,
    is_forced_sale INTEGER DEFAULT 0,
    sale_round INTEGER,
    auction_date TEXT,
    share TEXT,
    extra TEXT,
    property_id BIGINT REFERENCES properties(id),
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS ix_listings_property ON listings(property_id);
CREATE INDEX IF NOT EXISTS ix_listings_city ON listings(city_norm);

CREATE TABLE IF NOT EXISTS snapshots (
    id {PK},
    listing_id BIGINT NOT NULL REFERENCES listings(id),
    seen_at TEXT NOT NULL,
    price REAL,
    status TEXT
);
CREATE INDEX IF NOT EXISTS ix_snapshots_listing ON snapshots(listing_id);

CREATE TABLE IF NOT EXISTS events (
    id {PK},
    listing_id BIGINT REFERENCES listings(id),
    property_id BIGINT REFERENCES properties(id),
    at TEXT NOT NULL,
    kind TEXT NOT NULL,          -- new | price_drop | price_up | removed | returned | relisted | cross_posted
    old_value REAL,
    new_value REAL,
    note TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_at ON events(at);

CREATE TABLE IF NOT EXISTS runs (
    id {PK},
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    n_listings INTEGER,
    complete INTEGER DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS deals (
    id {PK},
    property_id BIGINT NOT NULL REFERENCES properties(id),
    stage TEXT NOT NULL,         -- kandidat | desk_check | ogled | memo | investitorji | spv | zavrnjeno
    note TEXT,
    updated_at TEXT NOT NULL
);
