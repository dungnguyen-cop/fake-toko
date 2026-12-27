"""Operator REST API routes powering /_ui on fake-toko."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app import erp_generators as gen
from app.oidc import DEFAULT_PERSONAS
from app.qmr_viewer import inspect_qmr_csv


def build_api_router(ctx: Any) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/status")
    async def status():
        return {
            "ok": True,
            "service": "fake-toko",
            "clockJst": ctx.clock.now_iso_jst(),
            "s3Mode": ctx.cfg.s3_mode,
            "s3Endpoint": ctx.cfg.s3_endpoint,
            "bucket": ctx.cfg.s3_bucket,
            "inboundPrefix": ctx.cfg.s3_inbound_prefix,
            "reportPrefix": ctx.cfg.s3_report_prefix,
            "readerRole": ctx.cfg.s3_reader_key or "toko-integration-reader",
            "relayFormat": ctx.relay_format,
            "aitokoWebhookUrl": ctx.cfg.aitoko_webhook_url,
            "activeFault": ctx.faults.current(),
            "oidcTenant": ctx.oidc.tenant,
            "oidcActiveKid": ctx.oidc.active_kid,
            "oidcAutoApprove": ctx.oidc.auto_approve_persona(),
            "counts": ctx.db.warehouse_counts(),
        }

    @router.post("/pull")
    async def pull_now():
        return ctx.worker.pull_once()

    @router.get("/ingested")
    async def list_ingested(limit: int = Query(50, ge=1, le=200)):
        with ctx.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM toko_ingested_files ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["bom_present"] = bool(d["bom_present"])
            d["header_valid"] = bool(d["header_valid"])
            d["republish_detected"] = bool(d["republish_detected"])
            d["errors"] = json.loads(d.pop("errors_json", "[]"))
            items.append(d)
        return {"items": items}

    @router.get("/warehouse/{dataset}")
    async def browse_warehouse(dataset: str, limit: int = Query(50, ge=1, le=200)):
        table_map = {
            "v_shiteki": "toko_wh_shiteki",
            "v_site_summary": "toko_wh_site_summary",
            "v_inspection_round": "toko_wh_inspection_round",
            "v_review_queue": "toko_wh_review_queue",
            "v_dictionary": "toko_wh_dictionary",
        }
        tbl = table_map.get(dataset)
        if not tbl:
            raise HTTPException(status_code=404, detail="Unknown dataset")
        with ctx.db.read() as conn:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {tbl} LIMIT ?", (limit,)).fetchall()]
        for r in rows:
            r.pop("raw_json", None)
        return {"dataset": dataset, "items": rows}

    @router.get("/faults")
    async def get_faults():
        return ctx.faults.current()

    @router.post("/faults")
    async def set_faults(body: dict[str, Any]):
        try:
            rule = ctx.faults.set_rule(
                mode=str(body.get("mode", "normal")),
                delta=int(body.get("delta", 0) or 0),
                target_dataset=body.get("targetDataset"),
                times=int(body["times"]) if body.get("times") not in (None, "") else None,
            )
            return rule
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/faults")
    async def clear_faults():
        return ctx.faults.clear()

    @router.post("/probe-permissions")
    async def probe_permissions():
        res = ctx.s3.probe_illegal_mutations()
        ctx.db.log_event("security_probe", "iam_probe", f"allDenied={res['allDenied']}", res, ctx.clock.now_iso_jst())
        return res

    @router.post("/manual-import-report")
    async def manual_report(body: dict[str, Any]):
        job_code = str(body.get("jobCode", "")).strip()
        dataset = str(body.get("dataset", "v_shiteki")).strip()
        sha = str(body.get("reportedSha256", "")).strip()
        if not job_code or len(sha) != 64:
            raise HTTPException(status_code=400, detail="jobCode and 64-hex reportedSha256 required")
        return ctx.worker.emit_manual_import_report(
            job_code=job_code,
            dataset=dataset,
            reported_rows=int(body.get("reportedRows", 0)),
            reported_sha256=sha,
            s3_key=str(body.get("s3Key", "")),
        )

    @router.get("/erp/constructions")
    async def list_constructions():
        with ctx.db.read() as conn:
            consts = [dict(r) for r in conn.execute("SELECT * FROM erp_constructions ORDER BY project_key").fetchall()]
            for c in consts:
                c["scheduleCount"] = conn.execute(
                    "SELECT COUNT(*) FROM erp_inspection_schedules WHERE construction_id = ?", (c["id"],)
                ).fetchone()[0]
        return {"items": consts}

    @router.get("/erp/schedules")
    async def list_schedules(project_key: str = Query(...)):
        with ctx.db.read() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT s.* FROM erp_inspection_schedules s
                    JOIN erp_constructions c ON c.id = s.construction_id
                    WHERE c.project_key = ?
                    ORDER BY s.item_no
                    """,
                    (project_key,),
                ).fetchall()
            ]
        return {"projectKey": project_key, "items": rows}

    @router.get("/generate/{kind}")
    async def download_generated(
        kind: str,
        project_key: str | None = Query(None),
        koji_no: str | None = Query(None),
        snapshot: str = Query("T1"),
        fmt: str = Query("csv"),
        encoding: str = Query("utf8_bom"),
        duplicate: bool = Query(False),
        scale: str = Query("sample"),
        round_no: int = Query(1),
    ):
        try:
            if kind == "if4_process":
                data, fname = gen.generate_if4_process_csv(
                    ctx.db,
                    [project_key] if project_key else None,
                    snapshot=snapshot,
                    encoding=encoding,
                    inject_duplicate_id=duplicate,
                )
                ctype = "text/csv; charset=utf-8"
            elif kind == "if4b_remaining":
                data, fname = gen.generate_if4b_remaining_file(
                    ctx.db, koji_no=koji_no, round_no=round_no, fmt=fmt, encoding=encoding
                )
                ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if fmt != "csv" else "text/csv; charset=utf-8"
            elif kind == "if4c_settings":
                data, fname = gen.generate_if4c_site_settings_csv(ctx.db, encoding=encoding)
                ctype = "text/csv; charset=utf-8"
            elif kind == "if4c_partners":
                data, fname = gen.generate_if4c_partners_csv(ctx.db, scale=scale)
                ctype = "text/csv; charset=utf-8"
            elif kind == "if3_external":
                data, fname = gen.generate_if3_external_findings_csv(ctx.db, koji_no=koji_no or "25東0123")
                ctype = "text/csv; charset=utf-8"
            else:
                raise HTTPException(status_code=404, detail=f"Unknown generator kind: {kind}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        encoded_name = urllib.parse.quote(fname)
        return Response(
            content=data,
            media_type=ctype,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
        )

    @router.post("/qmr/verify")
    async def verify_qmr(
        detail: UploadFile = File(...),
        by_class: UploadFile | None = File(None),
    ):
        raw_detail = await detail.read()
        raw_by_class = await by_class.read() if by_class is not None else None
        return inspect_qmr_csv(raw_detail, detail.filename or "detail.csv", ctx.db, by_class_bytes=raw_by_class)

    @router.get("/oidc/personas")
    async def oidc_personas():
        return {
            "tenant": ctx.oidc.tenant,
            "activeKid": ctx.oidc.active_kid,
            "autoApprove": ctx.oidc.auto_approve_persona(),
            "personas": [p.to_dict(ctx.oidc.tenant) for p in DEFAULT_PERSONAS.values()],
            "issuedTokens": list(reversed(ctx.oidc.issued_tokens)),
        }

    @router.post("/oidc/rotate-key")
    async def oidc_rotate():
        kid = ctx.oidc.rotate_signing_key()
        ctx.db.log_event("oidc", "jwks_rotated", f"New kid={kid}", {"kid": kid}, ctx.clock.now_iso_jst())
        return {"activeKid": kid}

    @router.get("/events")
    async def list_events(limit: int = Query(100, ge=1, le=500)):
        with ctx.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM toko_event_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
        for r in rows:
            r["payload"] = json.loads(r.pop("payload_json", "{}"))
        return {"items": rows}

    @router.get("/receipts")
    async def list_receipts(limit: int = Query(50, ge=1, le=200)):
        with ctx.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM toko_emitted_receipts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
        for r in rows:
            r["payload"] = json.loads(r.pop("payload_json", "{}"))
        return {"items": rows}

    @router.post("/relay/format")
    async def set_relay_format(body: dict[str, Any]):
        fmt = str(body.get("format", "minio_s3"))
        if fmt not in {"minio_s3", "aws_eventbridge"}:
            raise HTTPException(status_code=400, detail="format must be 'minio_s3' or 'aws_eventbridge'")
        ctx.relay_format = fmt
        return {"relayFormat": ctx.relay_format}

    return router
