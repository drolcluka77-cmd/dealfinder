"""Tanek sloj nad SQLite (lokalno) in PostgreSQL (Railway).

SQL se piše z ``?`` parametri; za Postgres se pretvorijo v ``%s``.
"""
import os
import sqlite3
from pathlib import Path

from . import config

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


class DB:
    def __init__(self, url=None):
        url = url or config.DATABASE_URL
        self.url = url
        if url.startswith(("postgres://", "postgresql://")):
            import psycopg  # noqa: WPS433 (na voljo na Railwayu)
            from psycopg.rows import dict_row

            self.kind = "pg"
            self.conn = psycopg.connect(url, row_factory=dict_row, autocommit=False)
        else:
            path = url.replace("sqlite:///", "", 1) if url.startswith("sqlite:") else url
            if path != ":memory:" and os.path.dirname(path):
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.kind = "sqlite"
            self.conn = sqlite3.connect(path)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")

    # -- osnovno -------------------------------------------------------------
    def _sql(self, sql):
        return sql.replace("?", "%s") if self.kind == "pg" else sql

    def execute(self, sql, params=()):
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), params)
        return cur

    def all(self, sql, params=()):
        return [dict(r) for r in self.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def insert(self, sql, params=()):
        """INSERT ... RETURNING id -> id"""
        row = self.execute(sql + " RETURNING id", params).fetchone()
        return row["id"] if self.kind == "pg" else row[0]

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()

    def init_schema(self):
        pk = "BIGSERIAL PRIMARY KEY" if self.kind == "pg" else "INTEGER PRIMARY KEY AUTOINCREMENT"
        ddl = SCHEMA.replace("{PK}", pk)
        if self.kind == "sqlite":
            self.conn.executescript(ddl)
        else:
            for stmt in ddl.split(";"):
                lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith("--")]
                if "".join(lines).strip():
                    self.execute("\n".join(lines))
        # migracije: nove kolone
        for col, typ in (("fit_score", "INTEGER"), ("fit_reasons", "TEXT"), ("rank_score", "INTEGER"),
                         ("land_score", "INTEGER"), ("land_reasons", "TEXT"), ("land_rank", "INTEGER"),
                         ("strategy", "TEXT")):
            try:
                self.execute(f"ALTER TABLE properties ADD COLUMN {col} {typ}")
                self.commit()
            except Exception:
                self.conn.rollback()
        # Sprememba cene ob istem času kot prvo opažanje je artefakt podvojenih
        # vrstic v enem zajemu (ne pravo znižanje) -> pobriši
        self.execute(
            "DELETE FROM events WHERE kind IN ('price_drop', 'price_up') AND EXISTS ("
            "SELECT 1 FROM listings l WHERE l.id = events.listing_id AND l.first_seen = events.at)"
        )
        self.commit()
