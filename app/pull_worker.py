"""PullWorker: reads outbound CSVs from S3/MinIO as toko-integration-reader, verifies, loads SQLite BI warehouse, emits Cách B receipts."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from app.clock import VirtualClock
from app.config import TokoConfig
from app.csv_verifier import VerifiedCsvResult, parse_handoff_filename, verify_and_parse_csv
from app.db import TokoDb
from app.faults import FaultInjector
from app.s3_client import TokoS3Gateway


def _corrupt_sha(sha: str) -> str:
    last = sha[-1]
    repl = "0" if last != "0" else "1"
    return sha[:-1] + repl


def _to_int(val: str | None) -> int | None:
    if val is None or val.strip() == "":
        return None
    try:
        return int(float(val.strip()))
    except ValueError:
        return None


class PullWorker:
    def __init__(
        self,
        cfg: TokoConfig,
        db: TokoDb,
        s3: TokoS3Gateway,
        faults: FaultInjector,
        clock: VirtualClock,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.s3 = s3
        self.faults = faults
        self.clock = clock
        self._pull_lock = threading.Lock()

    def _already_ingested(self, key: str, etag: str, mtime_iso: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT 1 FROM toko_ingested_files WHERE s3_key = ? AND etag = ? AND last_modified_iso = ?",
                (key, etag, mtime_iso),
            ).fetchone()
            return row is not None

    def _seen_earlier_version(self, key: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT 1 FROM toko_ingested_files WHERE s3_key = ? LIMIT 1", (key,)).fetchone()
            return row is not None

    def _upsert_warehouse(self, conn, dataset: str, job_code: str, rows: list[dict[str, str]], now_jst: str) -> None:
        if dataset == "v_shiteki":
            for r in rows:
                sk = r.get("shiteki_key", "")
                if not sk:
                    continue
                insp_key = r.get("inspection_id") or "__UNASSIGNED__"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO toko_wh_shiteki (
                        shiteki_key, inspection_key, source, koji_no, site_name, branch,
                        job_id, annotation_id, blueprint_title, annotation_title,
                        inspection_id, inspection_type, round_no, inspection_date,
                        floor, room, place_str, text_raw, text_norm, text_edited,
                        tag_equipment, tag_event, tag_judgement, tag_cause, cause_state,
                        is_remaining_work, remaining_flag_label, carry_to_round_id,
                        carry_recheck_status, report_selected, report_reason,
                        is_noise, is_deleted, rectification, partner_names,
                        raw_json, last_job_code, updated_at_jst
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        sk,
                        insp_key,
                        r.get("source"),
                        r.get("koji_no"),
                        r.get("site_name"),
                        r.get("branch"),
                        r.get("job_id"),
                        r.get("annotation_id"),
                        r.get("blueprint_title"),
                        r.get("annotation_title"),
                        r.get("inspection_id"),
                        r.get("inspection_type"),
                        r.get("round_no"),
                        r.get("inspection_date"),
                        r.get("floor"),
                        r.get("room"),
                        r.get("place_str"),
                        r.get("text_raw"),
                        r.get("text_norm"),
                        r.get("text_edited"),
                        r.get("tag_equipment"),
                        r.get("tag_event"),
                        r.get("tag_judgement"),
                        r.get("tag_cause"),
                        r.get("cause_state"),
                        r.get("is_remaining_work"),
                        r.get("remaining_flag_label"),
                        r.get("carry_to_round_id"),
                        r.get("carry_recheck_status"),
                        r.get("report_selected"),
                        r.get("report_reason"),
                        r.get("is_noise"),
                        r.get("is_deleted"),
                        r.get("rectification"),
                        r.get("partner_names"),
                        json.dumps(r, ensure_ascii=False),
                        job_code,
                        now_jst,
                    ),
                )
        elif dataset == "v_site_summary":
            for r in rows:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO toko_wh_site_summary (
                        koji_no, site_name, inspection_type, axis, value,
                        branch, usage_code, count_val, count_excl_remaining,
                        ratio, unknown_ratio, as_of, last_job_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r.get("koji_no", ""),
                        r.get("site_name", ""),
                        r.get("inspection_type", ""),
                        r.get("axis", ""),
                        r.get("value", ""),
                        r.get("branch"),
                        r.get("usage_code"),
                        _to_int(r.get("count")),
                        _to_int(r.get("count_excl_remaining_work")),
                        r.get("ratio"),
                        r.get("unknown_ratio"),
                        r.get("as_of"),
                        job_code,
                    ),
                )
        elif dataset == "v_inspection_round":
            for r in rows:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO toko_wh_inspection_round (
                        koji_no, site_name, inspection_type, round_no, inspection_date,
                        shiteki_count, remaining_work_count, prev_round_confirmed,
                        prev_round_open, unknown_count, top_events, last_job_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r.get("koji_no", ""),
                        r.get("site_name", ""),
                        r.get("inspection_type", ""),
                        r.get("round_no", ""),
                        r.get("inspection_date"),
                        _to_int(r.get("shiteki_count")),
                        _to_int(r.get("remaining_work_count")),
                        _to_int(r.get("prev_round_confirmed")),
                        _to_int(r.get("prev_round_open")),
                        _to_int(r.get("unknown_count")),
                        r.get("top_events"),
                        job_code,
                    ),
                )
        elif dataset == "v_review_queue":
            for r in rows:
                qid = r.get("queue_id", "")
                if not qid:
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO toko_wh_review_queue (
                        queue_id, shiteki_key, koji_no, site_name, axis, reason,
                        ai_candidates, occurrence, status, created_at, last_job_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        qid,
                        r.get("shiteki_key"),
                        r.get("koji_no"),
                        r.get("site_name"),
                        r.get("axis"),
                        r.get("reason"),
                        r.get("ai_candidates"),
                        _to_int(r.get("occurrence")),
                        r.get("status"),
                        r.get("created_at"),
                        job_code,
                    ),
                )
        elif dataset == "v_dictionary":
            for r in rows:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO toko_wh_dictionary (
                        kind, axis, text_or_keyword, value, purity, support,
                        version, valid_from, last_job_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r.get("kind", ""),
                        r.get("axis", ""),
                        r.get("text_or_keyword", ""),
                        r.get("value", ""),
                        r.get("purity"),
                        _to_int(r.get("support")),
                        r.get("version"),
                        r.get("valid_from"),
                        job_code,
                    ),
                )

    def emit_manual_import_report(
        self,
        job_code: str,
        dataset: str,
        reported_rows: int,
        reported_sha256: str,
        s3_key: str = "",
        fault_injected: str = "manual_override",
    ) -> dict[str, Any]:
        rep_id = uuid.uuid4().hex[:8]
        now_iso = self.clock.now_iso_jst()
        payload = {
            "schemaVersion": "v1",
            "kind": "import_report",
            "jobCode": job_code,
            "dataset": dataset,
            "fileName": s3_key.rsplit("/", 1)[-1] if s3_key else "",
            "s3Key": s3_key,
            "s3Etag": "",
            "reportedRows": reported_rows,
            "distinctFindings": None,
            "reportedSha256": reported_sha256.lower(),
            "reportedAt": now_iso,
            "sourceRef": f"toko-hub:manual:{job_code}:{rep_id}",
            "verification": {
                "encodingDetected": "manual",
                "bomPresent": True,
                "headerValid": True,
                "formulaGuardedCells": 0,
                "faultInjected": fault_injected,
            },
        }
        key = f"{self.cfg.s3_report_prefix}import_reports/{job_code}_{rep_id}.json"
        self.s3.put_report_json(key, payload)
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO toko_emitted_receipts (kind, s3_key, job_code, payload_json, emitted_at_jst) VALUES (?, ?, ?, ?, ?)",
                ("import_report", key, job_code, json.dumps(payload, ensure_ascii=False), now_iso),
            )
        return {"key": key, "payload": payload}

    def pull_once(self) -> dict[str, Any]:
        if not self._pull_lock.acquire(blocking=False):
            return {"skipped": "busy", "processed": [], "errors": []}
        try:
            if self.faults.is_paused():
                return {"skipped": "pause_pickup", "processed": [], "errors": []}

            objs = self.s3.list_inbound()
            processed: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []

            for obj in objs:
                parsed_name = parse_handoff_filename(obj.key)
                if parsed_name is None:
                    continue
                if self._already_ingested(obj.key, obj.etag, obj.last_modified_iso):
                    continue

                is_republish = self._seen_earlier_version(obj.key)
                try:
                    fetched = self.s3.get_inbound_object(obj.key)
                except Exception as exc:
                    errors.append({"key": obj.key, "error": str(exc)})
                    continue

                ver: VerifiedCsvResult = verify_and_parse_csv(parsed_name.dataset, fetched.body)
                now_iso = self.clock.now_iso_jst()
                ts_ms = int(self.clock.now_utc().timestamp() * 1000)
                etag_clean = fetched.etag.strip('"')[:12] or "noetag"

                fault = self.faults.consume_for(parsed_name.dataset)
                fault_label = "none" if fault.mode == "normal" else fault.mode

                # Emit pickup receipt (Cách B dropzone backup alongside S3 GetObject event)
                pickup_key: str | None = None
                if self.cfg.emit_pickup_receipt:
                    pickup_id = f"s3-pickup:{parsed_name.job_code}:{etag_clean}:{ts_ms}"
                    pickup_payload = {
                        "schemaVersion": "v1",
                        "kind": "pickup_receipt",
                        "jobCode": parsed_name.job_code,
                        "s3Key": obj.key,
                        "s3Etag": fetched.etag,
                        "readerRole": self.cfg.s3_reader_key or "toko-integration-reader",
                        "pickedAt": now_iso,
                        "sourceEventId": pickup_id,
                    }
                    pickup_key = f"{self.cfg.s3_report_prefix}pickups/{parsed_name.job_code}_{etag_clean}_{ts_ms}.json"
                    self.s3.put_report_json(pickup_key, pickup_payload)
                    with self.db.write() as conn:
                        conn.execute(
                            "INSERT INTO toko_emitted_receipts (kind, s3_key, job_code, payload_json, emitted_at_jst) VALUES (?, ?, ?, ?, ?)",
                            ("pickup_receipt", pickup_key, parsed_name.job_code, json.dumps(pickup_payload, ensure_ascii=False), now_iso),
                        )

                # Apply fault adjustment to ingested rows & import_report
                rows_to_load = list(ver.rows)
                reported_rows = ver.row_count
                reported_sha = ver.raw_sha256

                if fault.mode == "missing_rows":
                    drop_n = fault.delta if fault.delta > 0 else 1
                    reported_rows = max(0, ver.row_count - drop_n)
                    rows_to_load = ver.rows[:reported_rows]
                elif fault.mode == "duplicate_rows":
                    dup_n = fault.delta if fault.delta > 0 else 1
                    reported_rows = ver.row_count + dup_n
                elif fault.mode == "corrupt_sha256":
                    reported_sha = _corrupt_sha(ver.raw_sha256)

                report_key: str | None = None
                if fault.mode != "pickup_only_no_report":
                    rep_id = uuid.uuid4().hex[:8]
                    report_payload = {
                        "schemaVersion": "v1",
                        "kind": "import_report",
                        "jobCode": parsed_name.job_code,
                        "dataset": parsed_name.dataset,
                        "fileName": parsed_name.file_name,
                        "s3Key": obj.key,
                        "s3Etag": fetched.etag,
                        "reportedRows": reported_rows,
                        "distinctFindings": ver.distinct_findings,
                        "reportedSha256": reported_sha,
                        "reportedAt": now_iso,
                        "sourceRef": f"toko-hub:ingest:{parsed_name.job_code}:{rep_id}",
                        "verification": {
                            "encodingDetected": ver.encoding_detected,
                            "bomPresent": ver.bom_present,
                            "headerValid": ver.header_valid,
                            "formulaGuardedCells": ver.formula_guarded_cells,
                            "faultInjected": fault_label,
                        },
                    }
                    report_key = f"{self.cfg.s3_report_prefix}import_reports/{parsed_name.job_code}_{rep_id}.json"
                    self.s3.put_report_json(report_key, report_payload)
                    with self.db.write() as conn:
                        conn.execute(
                            "INSERT INTO toko_emitted_receipts (kind, s3_key, job_code, payload_json, emitted_at_jst) VALUES (?, ?, ?, ?, ?)",
                            ("import_report", report_key, parsed_name.job_code, json.dumps(report_payload, ensure_ascii=False), now_iso),
                        )

                with self.db.write() as conn:
                    if ver.header_valid and ver.encoding_detected != "invalid":
                        self._upsert_warehouse(conn, parsed_name.dataset, parsed_name.job_code, rows_to_load, now_iso)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO toko_ingested_files (
                            s3_key, etag, last_modified_iso, dataset, job_code, period_compact,
                            raw_sha256, byte_size, encoding_detected, bom_present, header_valid,
                            row_count, distinct_findings, formula_guarded_cells, republish_detected,
                            fault_injected, pickup_receipt_key, import_report_key, errors_json, ingested_at_jst
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            obj.key,
                            fetched.etag,
                            obj.last_modified_iso,
                            parsed_name.dataset,
                            parsed_name.job_code,
                            parsed_name.period_compact,
                            ver.raw_sha256,
                            ver.byte_size,
                            ver.encoding_detected,
                            1 if ver.bom_present else 0,
                            1 if ver.header_valid else 0,
                            ver.row_count,
                            ver.distinct_findings,
                            ver.formula_guarded_cells,
                            1 if is_republish else 0,
                            fault_label,
                            pickup_key,
                            report_key,
                            json.dumps(ver.errors, ensure_ascii=False),
                            now_iso,
                        ),
                    )

                self.db.log_event(
                    "inbound_s3",
                    "republish_pulled" if is_republish else "csv_pulled",
                    f"{parsed_name.job_code} ({parsed_name.dataset}) rows={ver.row_count} fault={fault_label}",
                    {
                        "s3Key": obj.key,
                        "rawSha256": ver.raw_sha256,
                        "reportedRows": reported_rows,
                        "reportedSha256": reported_sha,
                        "pickupReceiptKey": pickup_key,
                        "importReportKey": report_key,
                        "verifyOk": ver.ok,
                    },
                    now_iso,
                )

                processed.append(
                    {
                        "s3Key": obj.key,
                        "dataset": parsed_name.dataset,
                        "jobCode": parsed_name.job_code,
                        "rowCount": ver.row_count,
                        "distinctFindings": ver.distinct_findings,
                        "reportedRows": reported_rows,
                        "rawSha256": ver.raw_sha256,
                        "encoding": ver.encoding_detected,
                        "bomPresent": ver.bom_present,
                        "formulaGuardedCells": ver.formula_guarded_cells,
                        "republishDetected": is_republish,
                        "faultInjected": fault_label,
                        "pickupReceiptKey": pickup_key,
                        "importReportKey": report_key,
                        "errors": ver.errors,
                    }
                )

            return {"processed": processed, "errors": errors, "pulledAtJst": self.clock.now_iso_jst()}
        finally:
            self._pull_lock.release()
