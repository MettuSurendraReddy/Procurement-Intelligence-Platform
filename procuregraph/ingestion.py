import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .catalog import load_json
from .models import DataValidationError, Offer


SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    source_version TEXT NOT NULL,
    synthetic INTEGER NOT NULL CHECK (synthetic = 1),
    content_sha256 TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS offers (
    source_id TEXT NOT NULL REFERENCES sources(source_id),
    offer_id TEXT NOT NULL,
    record_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (source_id, offer_id)
);

CREATE INDEX IF NOT EXISTS idx_offers_active
    ON offers(active, source_id, offer_id);

CREATE TABLE IF NOT EXISTS offer_history (
    history_id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    offer_id TEXT NOT NULL,
    source_version TEXT NOT NULL,
    change_type TEXT NOT NULL CHECK (
        change_type IN ('inserted', 'updated', 'reactivated', 'deactivated')
    ),
    record_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_offer_history_record
    ON offer_history(source_id, offer_id, history_id);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_version TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    inserted_count INTEGER NOT NULL,
    updated_count INTEGER NOT NULL,
    unchanged_count INTEGER NOT NULL,
    deactivated_count INTEGER NOT NULL,
    completed_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class IngestionResult:
    source_id: str
    source_version: str
    snapshot_sha256: str
    already_current: bool
    inserted_count: int
    updated_count: int
    unchanged_count: int
    deactivated_count: int


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise DataValidationError(f"catalog.{key} must be a non-empty string")
    return value.strip()


def _offer_record(offer: Offer) -> dict[str, Any]:
    record = asdict(offer)
    record["unit_price_eur"] = format(offer.unit_price_eur, "f")
    return record


def _snapshot(path: Path) -> tuple[str, str, str, list[Offer], str]:
    data = load_json(path)
    if not isinstance(data, dict):
        raise DataValidationError("catalog snapshot must be a JSON object")
    if data.get("synthetic") is not True:
        raise DataValidationError(
            "only explicitly synthetic catalog snapshots are enabled in this prototype"
        )
    if data.get("snapshot_complete") is not True:
        raise DataValidationError(
            "catalog.snapshot_complete must be true before snapshot reconciliation"
        )

    source_id = _text(data, "source_id")
    source_version = _text(data, "source_version")
    raw_offers = data.get("offers")
    if not isinstance(raw_offers, list) or not raw_offers:
        raise DataValidationError("catalog.offers must be a non-empty list")

    offers = [Offer.from_dict(item, source_id=source_id) for item in raw_offers]
    offer_ids = [offer.offer_id for offer in offers]
    if len(offer_ids) != len(set(offer_ids)):
        raise DataValidationError(
            f"catalog source {source_id} contains duplicate offer_id values"
        )
    offers.sort(key=lambda offer: offer.offer_id)
    snapshot_digest = _digest(
        {
            "source_id": source_id,
            "source_version": source_version,
            "synthetic": True,
            "offers": [_offer_record(offer) for offer in offers],
        }
    )
    return source_id, source_version, snapshot_digest, offers, _timestamp()


def _connect(database_path: Path) -> sqlite3.Connection:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    connection.execute("PRAGMA journal_mode = WAL")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, SCHEMA_VERSION):
        connection.close()
        raise DataValidationError(
            f"database schema version {version} is not supported (expected {SCHEMA_VERSION})"
        )
    connection.executescript(SCHEMA)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return connection


def ingest_snapshot(source_path: Path, database_path: Path) -> IngestionResult:
    source_id, source_version, snapshot_digest, offers, timestamp = _snapshot(source_path)
    connection = _connect(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        previous_source = connection.execute(
            "SELECT content_sha256 FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        if previous_source and previous_source["content_sha256"] == snapshot_digest:
            connection.commit()
            return IngestionResult(
                source_id=source_id,
                source_version=source_version,
                snapshot_sha256=snapshot_digest,
                already_current=True,
                inserted_count=0,
                updated_count=0,
                unchanged_count=len(offers),
                deactivated_count=0,
            )

        connection.execute(
            """
            INSERT INTO sources (source_id, source_version, synthetic, content_sha256, updated_at)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                source_version = excluded.source_version,
                content_sha256 = excluded.content_sha256,
                updated_at = excluded.updated_at
            """,
            (source_id, source_version, snapshot_digest, timestamp),
        )

        incoming_ids: set[str] = set()
        inserted = updated = unchanged = 0
        for offer in offers:
            incoming_ids.add(offer.offer_id)
            record = _offer_record(offer)
            record_json = json.dumps(record, ensure_ascii=False, sort_keys=True)
            record_digest = _digest(record)
            existing = connection.execute(
                """
                SELECT record_json, content_sha256, active
                FROM offers WHERE source_id = ? AND offer_id = ?
                """,
                (source_id, offer.offer_id),
            ).fetchone()

            if existing is None:
                change_type = "inserted"
                inserted += 1
                connection.execute(
                    """
                    INSERT INTO offers
                        (source_id, offer_id, record_json, content_sha256, active, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (source_id, offer.offer_id, record_json, record_digest, timestamp),
                )
            elif existing["content_sha256"] == record_digest and existing["active"] == 1:
                unchanged += 1
                continue
            else:
                change_type = (
                    "reactivated"
                    if existing["active"] == 0 and existing["content_sha256"] == record_digest
                    else "updated"
                )
                updated += 1
                connection.execute(
                    """
                    UPDATE offers
                    SET record_json = ?, content_sha256 = ?, active = 1, updated_at = ?
                    WHERE source_id = ? AND offer_id = ?
                    """,
                    (record_json, record_digest, timestamp, source_id, offer.offer_id),
                )

            connection.execute(
                """
                INSERT INTO offer_history
                    (source_id, offer_id, source_version, change_type, record_json,
                     content_sha256, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    offer.offer_id,
                    source_version,
                    change_type,
                    record_json,
                    record_digest,
                    timestamp,
                ),
            )

        stale = connection.execute(
            "SELECT offer_id, record_json, content_sha256 FROM offers "
            "WHERE source_id = ? AND active = 1",
            (source_id,),
        ).fetchall()
        deactivated = 0
        for row in stale:
            if row["offer_id"] in incoming_ids:
                continue
            deactivated += 1
            connection.execute(
                """
                UPDATE offers SET active = 0, updated_at = ?
                WHERE source_id = ? AND offer_id = ?
                """,
                (timestamp, source_id, row["offer_id"]),
            )
            connection.execute(
                """
                INSERT INTO offer_history
                    (source_id, offer_id, source_version, change_type, record_json,
                     content_sha256, recorded_at)
                VALUES (?, ?, ?, 'deactivated', ?, ?, ?)
                """,
                (
                    source_id,
                    row["offer_id"],
                    source_version,
                    row["record_json"],
                    row["content_sha256"],
                    timestamp,
                ),
            )

        connection.execute(
            """
            INSERT INTO ingestion_runs
                (source_id, source_version, content_sha256, inserted_count, updated_count,
                 unchanged_count, deactivated_count, completed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                source_version,
                snapshot_digest,
                inserted,
                updated,
                unchanged,
                deactivated,
                timestamp,
            ),
        )
        connection.commit()
        return IngestionResult(
            source_id=source_id,
            source_version=source_version,
            snapshot_sha256=snapshot_digest,
            already_current=False,
            inserted_count=inserted,
            updated_count=updated,
            unchanged_count=unchanged,
            deactivated_count=deactivated,
        )
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def load_active_offers(database_path: Path) -> list[Offer]:
    if not database_path.is_file():
        raise DataValidationError(f"catalog database does not exist: {database_path}")
    connection = _connect(database_path)
    try:
        rows = connection.execute(
            """
            SELECT offers.source_id, offers.record_json
            FROM offers
            JOIN sources USING (source_id)
            WHERE offers.active = 1
            ORDER BY offers.source_id, offers.offer_id
            """
        ).fetchall()
        return [
            Offer.from_dict(json.loads(row["record_json"]), source_id=row["source_id"])
            for row in rows
        ]
    finally:
        connection.close()
