"""Append-only SQLite event ledger for inventory actions."""

from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import json
import os
import sqlite3
import uuid
from typing import Iterator

import auth_store


DATABASE_PATH = os.path.join(os.path.dirname(__file__), "sanchay_events.sqlite3")
UNDO_WINDOW_SECONDS = 5


@contextmanager
def _connect(database_path: str = DATABASE_PATH) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_ledger(database_path: str = DATABASE_PATH) -> None:
    auth_store.initialize_auth(database_path)
    with _connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                source TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(events)")
        }
        connection.execute("DROP TRIGGER IF EXISTS events_are_immutable_update")
        migrations = (
            ("idempotency_key", "TEXT"),
            ("business_id", "TEXT REFERENCES business_profiles(business_id)"),
            ("actor_user_id", "TEXT REFERENCES users(user_id)"),
            (
                "confidence_score",
                "REAL NOT NULL DEFAULT 1.0 CHECK (confidence_score >= 0 AND confidence_score <= 1)",
            ),
            (
                "status",
                "TEXT NOT NULL DEFAULT 'APPLIED' CHECK (status IN "
                "('APPLIED', 'PENDING_CONFIRMATION', 'UNDONE', 'QUARANTINED', 'REJECTED'))",
            ),
            ("created_at", "TEXT"),
            ("undo_expires_at", "TEXT"),
            ("projection_before_json", "TEXT NOT NULL DEFAULT '{}'"),
        )
        for column, definition in migrations:
            if column not in columns:
                connection.execute(f"ALTER TABLE events ADD COLUMN {column} {definition}")
        connection.execute(
            "UPDATE events SET created_at = timestamp WHERE created_at IS NULL"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS events_idempotency_key_unique "
            "ON events(idempotency_key) WHERE idempotency_key IS NOT NULL"
        )
        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS events_are_immutable_update
            BEFORE UPDATE ON events
            WHEN NEW.event_id IS NOT OLD.event_id
              OR NEW.event_type IS NOT OLD.event_type
              OR NEW.payload_json IS NOT OLD.payload_json
              OR NEW.source IS NOT OLD.source
              OR NEW.timestamp IS NOT OLD.timestamp
              OR NEW.idempotency_key IS NOT OLD.idempotency_key
              OR NEW.business_id IS NOT OLD.business_id
              OR NEW.actor_user_id IS NOT OLD.actor_user_id
              OR NEW.confidence_score IS NOT OLD.confidence_score
              OR NEW.created_at IS NOT OLD.created_at
              OR NEW.undo_expires_at IS NOT OLD.undo_expires_at
              OR NEW.projection_before_json IS NOT OLD.projection_before_json
              OR NOT (
                  (OLD.status = 'APPLIED' AND NEW.status = 'UNDONE')
                  OR (OLD.status = 'QUARANTINED' AND NEW.status = 'UNDONE')
                  OR (OLD.status = 'PENDING_CONFIRMATION'
                      AND NEW.status IN ('APPLIED', 'REJECTED', 'UNDONE'))
              )
            BEGIN
                SELECT RAISE(ABORT, 'event content is immutable');
            END
            """
        )
        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS events_are_immutable_delete
            BEFORE DELETE ON events
            BEGIN
                SELECT RAISE(ABORT, 'events are append-only');
            END
            """
        )
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS inventory_balances (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                sku_id TEXT NOT NULL,
                zone_id TEXT NOT NULL,
                available_qty REAL NOT NULL DEFAULT 0 CHECK (available_qty >= 0),
                quarantined_qty REAL NOT NULL DEFAULT 0 CHECK (quarantined_qty >= 0),
                last_event_id TEXT REFERENCES events(event_id),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (business_id, sku_id, zone_id)
            );
            CREATE TABLE IF NOT EXISTS inventory_batches (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                sku_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                zone_id TEXT NOT NULL,
                available_qty REAL NOT NULL DEFAULT 0 CHECK (available_qty >= 0),
                quarantined_qty REAL NOT NULL DEFAULT 0 CHECK (quarantined_qty >= 0),
                status TEXT NOT NULL DEFAULT 'AVAILABLE'
                    CHECK (status IN ('AVAILABLE', 'QUARANTINED')),
                last_event_id TEXT REFERENCES events(event_id),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (business_id, sku_id, batch_id, zone_id)
            );
            CREATE TABLE IF NOT EXISTS inventory_lots (
                lot_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                sku_id TEXT NOT NULL,
                batch_code TEXT NOT NULL,
                zone_id TEXT NOT NULL,
                rack_id TEXT NOT NULL,
                bin_code TEXT NOT NULL,
                qty_remaining REAL NOT NULL DEFAULT 0 CHECK (qty_remaining >= 0),
                quarantined_qty REAL NOT NULL DEFAULT 0 CHECK (quarantined_qty >= 0),
                manufacture_date TEXT,
                expiry_date TEXT,
                effective_expiry_at TEXT,
                expiry_source TEXT NOT NULL DEFAULT 'UNKNOWN',
                expiry_confidence REAL NOT NULL DEFAULT 0
                    CHECK (expiry_confidence >= 0 AND expiry_confidence <= 1),
                storage_class TEXT NOT NULL DEFAULT 'DRY_GOODS'
                    CHECK (storage_class IN ('DAIRY', 'FROZEN', 'PRODUCE', 'PHARMA_COLD', 'DRY_GOODS')),
                last_event_id TEXT REFERENCES events(event_id),
                updated_at TEXT NOT NULL,
                UNIQUE (business_id, sku_id, batch_code, zone_id, rack_id, bin_code)
            );
            CREATE INDEX IF NOT EXISTS inventory_lots_expiry_lookup
                ON inventory_lots (business_id, sku_id, expiry_date, qty_remaining);
            CREATE INDEX IF NOT EXISTS inventory_lots_business_expiry
                ON inventory_lots (business_id, effective_expiry_at, expiry_date);
            CREATE TABLE IF NOT EXISTS suppliers (
                supplier_id TEXT PRIMARY KEY,
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                supplier_name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                phone TEXT,
                needs_confirmation INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE (business_id, normalized_name)
            );
            CREATE TABLE IF NOT EXISTS purchase_history (
                purchase_id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL REFERENCES events(event_id),
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
                items_json TEXT NOT NULL,
                total_amount REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS supplier_ledger_stats (
                supplier_id TEXT PRIMARY KEY REFERENCES suppliers(supplier_id),
                total_bills INTEGER NOT NULL DEFAULT 0,
                last_rate_map_json TEXT NOT NULL DEFAULT '{}',
                last_seen_at TEXT,
                last_event_id TEXT REFERENCES events(event_id)
            );
            CREATE TABLE IF NOT EXISTS supplier_rate_history (
                rate_id TEXT PRIMARY KEY,
                supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
                event_id TEXT NOT NULL REFERENCES events(event_id),
                sku_id TEXT NOT NULL,
                unit_cost REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS daily_operations_summary (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                operation_date TEXT NOT NULL,
                trucks_out INTEGER NOT NULL DEFAULT 0,
                scans_in INTEGER NOT NULL DEFAULT 0,
                scans_out INTEGER NOT NULL DEFAULT 0,
                bills_captured INTEGER NOT NULL DEFAULT 0,
                fake_flags INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (business_id, operation_date)
            );
            CREATE TABLE IF NOT EXISTS warehouse_zone_states (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                zone_id TEXT NOT NULL,
                occupancy_ratio REAL NOT NULL DEFAULT 0,
                color_state TEXT NOT NULL DEFAULT 'GREEN'
                    CHECK (color_state IN ('GREEN', 'YELLOW', 'RED')),
                has_quarantine INTEGER NOT NULL DEFAULT 0,
                capacity_qty REAL NOT NULL DEFAULT 1000,
                last_event_id TEXT REFERENCES events(event_id),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (business_id, zone_id)
            );
            CREATE TABLE IF NOT EXISTS sku_aliases (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                alias_norm TEXT NOT NULL,
                sku_id TEXT NOT NULL,
                PRIMARY KEY (business_id, alias_norm)
            );
            CREATE TABLE IF NOT EXISTS event_projection_snapshots (
                event_id TEXT PRIMARY KEY REFERENCES events(event_id),
                snapshot_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_hook_jobs (
                job_id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL REFERENCES events(event_id),
                hook_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'QUEUED'
                    CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'UNAVAILABLE', 'FAILED')),
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                UNIQUE (event_id, hook_type)
            );
            CREATE TABLE IF NOT EXISTS daily_ledger_closures (
                business_id TEXT NOT NULL REFERENCES business_profiles(business_id),
                operation_date TEXT NOT NULL,
                closed_by_user_id TEXT REFERENCES users(user_id),
                closed_at TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                PRIMARY KEY (business_id, operation_date)
            );
            CREATE INDEX IF NOT EXISTS events_business_created
                ON events (business_id, created_at);
            CREATE INDEX IF NOT EXISTS inventory_batches_sku
                ON inventory_batches (business_id, sku_id, batch_id);
            """
        )
        stats_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(supplier_ledger_stats)")
        }
        if "last_event_id" not in stats_columns:
            connection.execute(
                "ALTER TABLE supplier_ledger_stats ADD COLUMN last_event_id TEXT REFERENCES events(event_id)"
            )


def append_event(
    event_type: str,
    payload: dict,
    source: str,
    database_path: str = DATABASE_PATH,
) -> dict:
    initialize_ledger(database_path)
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "payload": payload,
        "source": source,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO events (event_id, event_type, payload_json, source, timestamp, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"],
                event["event_type"],
                json.dumps(event["payload"], ensure_ascii=False),
                event["source"],
                event["timestamp"],
                event["timestamp"],
            ),
        )
    return get_event(event["event_id"], database_path) or event


def get_event(event_id: str, database_path: str = DATABASE_PATH) -> dict | None:
    initialize_ledger(database_path)
    with _connect(database_path) as connection:
        row = connection.execute(
            "SELECT * FROM events WHERE event_id = ?", (event_id,)
        ).fetchone()
    return _event_from_row(row) if row else None


def list_events(limit: int = 50, database_path: str = DATABASE_PATH) -> list[dict]:
    initialize_ledger(database_path)
    with _connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM events ORDER BY timestamp DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_event_from_row(row) for row in rows]


def list_events_since(timestamp: str, database_path: str = DATABASE_PATH) -> list[dict]:
    initialize_ledger(database_path)
    with _connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM events WHERE timestamp >= ? ORDER BY timestamp, rowid",
            (timestamp,),
        ).fetchall()
    return [_event_from_row(row) for row in rows]


def append_undo(event_id: str, database_path: str = DATABASE_PATH) -> dict:
    initialize_ledger(database_path)
    with _connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        original = connection.execute(
            "SELECT * FROM events WHERE event_id = ?", (event_id,)
        ).fetchone()
        if original is None:
            raise LookupError("Event not found.")
        if original["event_type"] == "UNDO":
            raise ValueError("Undo events cannot be undone.")

        original_timestamp = datetime.fromisoformat(original["timestamp"])
        age = (datetime.now(timezone.utc) - original_timestamp).total_seconds()
        if age < 0 or age > UNDO_WINDOW_SECONDS:
            raise TimeoutError("The 5-second undo period has expired.")

        already_undone = connection.execute(
            """
            SELECT 1 FROM events
            WHERE event_type = 'UNDO'
              AND json_extract(payload_json, '$.original_event_id') = ?
            LIMIT 1
            """,
            (event_id,),
        ).fetchone()
        if already_undone:
            raise ValueError("This action has already been undone.")

        undo_event = {
            "event_id": str(uuid.uuid4()),
            "event_type": "UNDO",
            "payload": {"original_event_id": event_id},
            "source": "user_undo",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        connection.execute(
            """
            INSERT INTO events
                (event_id, event_type, payload_json, source, timestamp, created_at, business_id, actor_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                undo_event["event_id"],
                undo_event["event_type"],
                json.dumps(undo_event["payload"]),
                undo_event["source"],
                undo_event["timestamp"],
                undo_event["timestamp"],
                original["business_id"],
                original["actor_user_id"],
            ),
        )
    return undo_event


def _event_from_row(row: sqlite3.Row) -> dict:
    return {
        "event_id": row["event_id"],
        "event_type": row["event_type"],
        "payload": json.loads(row["payload_json"]),
        "source": row["source"],
        "timestamp": row["timestamp"],
        "idempotency_key": row["idempotency_key"],
        "business_id": row["business_id"],
        "actor_user_id": row["actor_user_id"],
        "confidence_score": row["confidence_score"],
        "status": row["status"],
        "created_at": row["created_at"],
        "undo_expires_at": row["undo_expires_at"],
    }
