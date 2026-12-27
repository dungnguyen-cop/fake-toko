"""SQLite WAL database layer for fake-toko (IF-5 BI warehouse, ERP tables, and event logs)."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = "1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS toko_ingested_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    s3_key TEXT NOT NULL,
    etag TEXT NOT NULL,
    last_modified_iso TEXT NOT NULL,
    dataset TEXT NOT NULL,
    job_code TEXT NOT NULL,
    period_compact TEXT,
    raw_sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    encoding_detected TEXT NOT NULL,
    bom_present INTEGER NOT NULL,
    header_valid INTEGER NOT NULL,
    row_count INTEGER NOT NULL,
    distinct_findings INTEGER,
    formula_guarded_cells INTEGER NOT NULL DEFAULT 0,
    republish_detected INTEGER NOT NULL DEFAULT 0,
    fault_injected TEXT NOT NULL DEFAULT 'none',
    pickup_receipt_key TEXT,
    import_report_key TEXT,
    errors_json TEXT NOT NULL DEFAULT '[]',
    ingested_at_jst TEXT NOT NULL,
    UNIQUE (s3_key, etag, last_modified_iso)
);

CREATE TABLE IF NOT EXISTS toko_wh_shiteki (
    shiteki_key TEXT NOT NULL,
    inspection_key TEXT NOT NULL,
    source TEXT,
    koji_no TEXT,
    site_name TEXT,
    branch TEXT,
    job_id TEXT,
    annotation_id TEXT,
    blueprint_title TEXT,
    annotation_title TEXT,
    inspection_id TEXT,
    inspection_type TEXT,
    round_no TEXT,
    inspection_date TEXT,
    floor TEXT,
    room TEXT,
    place_str TEXT,
    text_raw TEXT,
    text_norm TEXT,
    text_edited TEXT,
    tag_equipment TEXT,
    tag_event TEXT,
    tag_judgement TEXT,
    tag_cause TEXT,
    cause_state TEXT,
    is_remaining_work TEXT,
    remaining_flag_label TEXT,
    carry_to_round_id TEXT,
    carry_recheck_status TEXT,
    report_selected TEXT,
    report_reason TEXT,
    is_noise TEXT,
    is_deleted TEXT,
    rectification TEXT,
    partner_names TEXT,
    raw_json TEXT NOT NULL,
    last_job_code TEXT NOT NULL,
    updated_at_jst TEXT NOT NULL,
    PRIMARY KEY (shiteki_key, inspection_key)
);

CREATE TABLE IF NOT EXISTS toko_wh_site_summary (
    koji_no TEXT NOT NULL,
    site_name TEXT NOT NULL,
    inspection_type TEXT NOT NULL,
    axis TEXT NOT NULL,
    value TEXT NOT NULL,
    branch TEXT,
    usage_code TEXT,
    count_val INTEGER,
    count_excl_remaining INTEGER,
    ratio TEXT,
    unknown_ratio TEXT,
    as_of TEXT,
    last_job_code TEXT NOT NULL,
    PRIMARY KEY (koji_no, site_name, inspection_type, axis, value)
);

CREATE TABLE IF NOT EXISTS toko_wh_inspection_round (
    koji_no TEXT NOT NULL,
    site_name TEXT NOT NULL,
    inspection_type TEXT NOT NULL,
    round_no TEXT NOT NULL,
    inspection_date TEXT,
    shiteki_count INTEGER,
    remaining_work_count INTEGER,
    prev_round_confirmed INTEGER,
    prev_round_open INTEGER,
    unknown_count INTEGER,
    top_events TEXT,
    last_job_code TEXT NOT NULL,
    PRIMARY KEY (koji_no, site_name, inspection_type, round_no)
);

CREATE TABLE IF NOT EXISTS toko_wh_review_queue (
    queue_id TEXT PRIMARY KEY,
    shiteki_key TEXT,
    koji_no TEXT,
    site_name TEXT,
    axis TEXT,
    reason TEXT,
    ai_candidates TEXT,
    occurrence INTEGER,
    status TEXT,
    created_at TEXT,
    last_job_code TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS toko_wh_dictionary (
    kind TEXT NOT NULL,
    axis TEXT NOT NULL,
    text_or_keyword TEXT NOT NULL,
    value TEXT NOT NULL,
    purity TEXT,
    support INTEGER,
    version TEXT,
    valid_from TEXT,
    last_job_code TEXT NOT NULL,
    PRIMARY KEY (kind, axis, text_or_keyword, value)
);

CREATE TABLE IF NOT EXISTS toko_emitted_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    s3_key TEXT NOT NULL,
    job_code TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    emitted_at_jst TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS toko_event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    direction TEXT NOT NULL,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    forward_status INTEGER,
    created_at_jst TEXT NOT NULL
);

-- Phase 2: Toko ERP tables (constructions, 37-item inspection schedule, partners master)
CREATE TABLE IF NOT EXISTS erp_constructions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    koji_parent_no TEXT NOT NULL,
    branch_no TEXT NOT NULL,
    project_key TEXT NOT NULL UNIQUE,
    transfer_from_parent_no TEXT,
    transfer_to_parent_no TEXT,
    site_name TEXT NOT NULL,
    branch_name TEXT NOT NULL,
    area_group TEXT NOT NULL,
    department_code TEXT NOT NULL,
    department_name TEXT NOT NULL,
    work_type_code TEXT NOT NULL,
    work_type_name TEXT NOT NULL,
    work_cat2_code TEXT NOT NULL,
    work_cat2_name TEXT NOT NULL,
    building_use_code TEXT NOT NULL,
    contract_amount_jpy INTEGER NOT NULL,
    is_over_100m INTEGER NOT NULL,
    gross_floor_area TEXT,
    start_date TEXT,
    completion_date TEXT
);

CREATE TABLE IF NOT EXISTS erp_inspection_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    construction_id INTEGER NOT NULL REFERENCES erp_constructions(id) ON DELETE CASCADE,
    process_id TEXT NOT NULL UNIQUE,
    item_no INTEGER NOT NULL,
    item_name TEXT NOT NULL,
    planned_t1 TEXT NOT NULL,
    planned_t2 TEXT NOT NULL,
    actual_t1 TEXT NOT NULL DEFAULT '',
    actual_t2 TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS erp_partners (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT,
    kana TEXT,
    updated_at TEXT,
    sheet_row INTEGER,
    status TEXT NOT NULL
);
"""


class TokoDb:
    def __init__(self, path: str) -> None:
        self.path = path
        self._write_lock = threading.Lock()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        with self._write_lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                    (SCHEMA_VERSION,),
                )
            finally:
                conn.close()

    def reset_all(self, reseed_fn=None) -> None:
        tables = [
            "toko_ingested_files",
            "toko_wh_shiteki",
            "toko_wh_site_summary",
            "toko_wh_inspection_round",
            "toko_wh_review_queue",
            "toko_wh_dictionary",
            "toko_emitted_receipts",
            "toko_event_logs",
            "erp_inspection_schedules",
            "erp_constructions",
            "erp_partners",
        ]
        with self.write() as conn:
            for tbl in tables:
                conn.execute(f"DELETE FROM {tbl}")
            conn.execute("DELETE FROM meta WHERE key <> 'schema_version'")
        if reseed_fn is not None:
            reseed_fn(self)

    def log_event(
        self,
        direction: str,
        event_type: str,
        summary: str,
        payload: Any,
        created_at_jst: str,
        forward_status: int | None = None,
    ) -> None:
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO toko_event_logs (direction, event_type, summary, payload_json, forward_status, created_at_jst)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (direction, event_type, summary, json.dumps(payload, ensure_ascii=False), forward_status, created_at_jst),
            )

    def warehouse_counts(self) -> dict[str, int]:
        with self.read() as conn:
            shiteki_rows = conn.execute("SELECT COUNT(*) FROM toko_wh_shiteki").fetchone()[0]
            shiteki_distinct = conn.execute("SELECT COUNT(DISTINCT shiteki_key) FROM toko_wh_shiteki").fetchone()[0]
            return {
                "ingestedFiles": conn.execute("SELECT COUNT(*) FROM toko_ingested_files").fetchone()[0],
                "v_shiteki_rows": shiteki_rows,
                "v_shiteki_distinct": shiteki_distinct,
                "v_site_summary": conn.execute("SELECT COUNT(*) FROM toko_wh_site_summary").fetchone()[0],
                "v_inspection_round": conn.execute("SELECT COUNT(*) FROM toko_wh_inspection_round").fetchone()[0],
                "v_review_queue": conn.execute("SELECT COUNT(*) FROM toko_wh_review_queue").fetchone()[0],
                "v_dictionary": conn.execute("SELECT COUNT(*) FROM toko_wh_dictionary").fetchone()[0],
                "receipts": conn.execute("SELECT COUNT(*) FROM toko_emitted_receipts").fetchone()[0],
                "constructions": conn.execute("SELECT COUNT(*) FROM erp_constructions").fetchone()[0],
                "schedules": conn.execute("SELECT COUNT(*) FROM erp_inspection_schedules").fetchone()[0],
                "partners": conn.execute("SELECT COUNT(*) FROM erp_partners").fetchone()[0],
            }
