"""Loopback-only Control Plane (/_control/*) and MinIO -> EventBridge Relay (/_events/minio-relay)."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app import erp_generators as gen
from app.qmr_viewer import inspect_qmr_csv
from app.seed import seed_erp


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost" or host == "testclient":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def minio_to_eventbridge(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert MinIO S3 Event Notification Records[] into AWS EventBridge CloudTrail GetObject envelopes."""
    out: list[dict[str, Any]] = []
    for rec in payload.get("Records", []):
        event_name = str(rec.get("eventName", ""))
        if not event_name.startswith("s3:ObjectAccessed:Get"):
            out.append(payload)
            continue
        principal = str((rec.get("userIdentity") or {}).get("principalId", ""))
        bucket = str(((rec.get("s3") or {}).get("bucket") or {}).get("name", ""))
        key = str(((rec.get("s3") or {}).get("object") or {}).get("key", ""))
        req_id = str((rec.get("responseElements") or {}).get("x-amz-request-id", ""))
        seq = str(((rec.get("s3") or {}).get("object") or {}).get("sequencer", ""))
        out.append(
            {
                "version": "0",
                "id": f"eb-{req_id}-{seq}",
                "detail-type": "AWS API Call via CloudTrail",
                "source": "aws.s3",
                "time": rec.get("eventTime"),
                "detail": {
                    "eventID": f"eb-{req_id}-{seq}",
                    "eventName": "GetObject",
                    "eventTime": rec.get("eventTime"),
                    "userIdentity": {
                        "sessionContext": {"sessionIssuer": {"userName": principal}},
                        "arn": f"arn:aws:iam::000000000000:role/{principal}",
                    },
                    "requestParameters": {"bucketName": bucket, "key": key},
                },
            }
        )
    return out


def _forward_json(url: str, secret: str | None, body: dict[str, Any]) -> int:
    raw = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as e:
        return int(e.code)
    except Exception:
        return 0


def build_control_router(ctx: Any) -> APIRouter:
    router = APIRouter()

    def _guard(request: Request) -> None:
        if not ctx.cfg.control_enabled:
            raise HTTPException(status_code=404, detail="Not Found")
        if not ctx.cfg.control_allow_remote:
            client_host = request.client.host if request.client else None
            if not _is_loopback(client_host):
                raise HTTPException(status_code=404, detail="Not Found")

    @router.post("/_events/minio-relay")
    async def minio_relay(request: Request):
        payload = await request.json()
        now_iso = ctx.clock.now_iso_jst()
        records = payload.get("Records") or []
        names = ", ".join(f"{r.get('eventName')}:{(r.get('s3') or {}).get('object', {}).get('key', '')}" for r in records[:3])
        forwarded_statuses: list[int] = []
        to_send = minio_to_eventbridge(payload) if ctx.relay_format == "aws_eventbridge" else [payload]

        if ctx.cfg.aitoko_webhook_url:
            for msg in to_send:
                st = _forward_json(ctx.cfg.aitoko_webhook_url, ctx.cfg.aitoko_webhook_secret, msg)
                forwarded_statuses.append(st)

        ctx.db.log_event(
            "relay",
            f"minio_{ctx.relay_format}",
            names or "s3_event",
            {"original": payload, "forwarded": to_send},
            now_iso,
            forward_status=forwarded_statuses[0] if forwarded_statuses else None,
        )
        return {"ok": True, "relayFormat": ctx.relay_format, "forwardStatuses": forwarded_statuses}

    @router.post("/_control/reset")
    async def control_reset(request: Request):
        _guard(request)
        ctx.faults.clear()
        ctx.clock.reset_to_live()
        ctx.oidc.reset()
        ctx.db.reset_all(reseed_fn=lambda d: seed_erp(d, ctx.cfg.seed_profile))
        return {"ok": True, "counts": ctx.db.warehouse_counts()}

    @router.get("/_control/clock")
    async def clock_get(request: Request):
        _guard(request)
        return {"now": ctx.clock.now_iso_jst()}

    @router.post("/_control/clock")
    async def clock_post(request: Request):
        _guard(request)
        body = await request.json()
        if body.get("reset"):
            ctx.clock.reset_to_live()
        elif body.get("now"):
            ctx.clock.set_iso(str(body["now"]))
        if body.get("advance_seconds"):
            ctx.clock.advance(int(body["advance_seconds"]))
        return {"now": ctx.clock.now_iso_jst()}

    @router.post("/_control/pull")
    async def control_pull(request: Request):
        _guard(request)
        return ctx.worker.pull_once()

    @router.get("/_control/faults")
    async def control_faults_get(request: Request):
        _guard(request)
        return ctx.faults.current()

    @router.post("/_control/faults")
    async def control_faults_post(request: Request):
        _guard(request)
        body = await request.json()
        try:
            return ctx.faults.set_rule(
                mode=str(body.get("mode", "normal")),
                delta=int(body.get("delta", 0) or 0),
                target_dataset=body.get("target_dataset") or body.get("targetDataset"),
                times=int(body["times"]) if body.get("times") not in (None, "") else None,
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.delete("/_control/faults")
    async def control_faults_delete(request: Request):
        _guard(request)
        return ctx.faults.clear()

    @router.post("/_control/probe_permissions")
    async def control_probe(request: Request):
        _guard(request)
        return ctx.s3.probe_illegal_mutations()

    @router.post("/_control/generate/{kind}")
    async def control_generate(kind: str, request: Request):
        _guard(request)
        body = await request.json() if (await request.body()) else {}
        try:
            if kind == "if4_process":
                data, fname = gen.generate_if4_process_csv(
                    ctx.db,
                    body.get("projectKeys"),
                    snapshot=body.get("snapshot", "T1"),
                    encoding=body.get("encoding", "utf8_bom"),
                    inject_duplicate_id=bool(body.get("injectDuplicateId", False)),
                )
            elif kind == "if4b_remaining":
                data, fname = gen.generate_if4b_remaining_file(
                    ctx.db,
                    koji_no=body.get("kojiNo"),
                    round_no=int(body.get("roundNo", 1)),
                    fmt=body.get("fmt", "csv"),
                    encoding=body.get("encoding", "utf8_bom"),
                )
            elif kind == "if4c_settings":
                data, fname = gen.generate_if4c_site_settings_csv(
                    ctx.db,
                    site_entries=body.get("siteEntries"),
                    encoding=body.get("encoding", "utf8_bom"),
                )
            elif kind == "if4c_partners":
                data, fname = gen.generate_if4c_partners_csv(ctx.db, scale=body.get("scale", "sample"))
            elif kind == "if3_external":
                data, fname = gen.generate_if3_external_findings_csv(ctx.db, koji_no=body.get("kojiNo", "25東0123"))
            else:
                raise HTTPException(status_code=404, detail=f"Unknown generator: {kind}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(content=data, media_type="application/octet-stream", headers={"X-File-Name": fname})

    @router.post("/_control/qmr/verify")
    async def control_qmr_verify(request: Request):
        _guard(request)
        body = await request.json()
        detail_bytes = str(body.get("detailCsv", "")).encode("utf-8")
        bc_bytes = str(body["byClassCsv"]).encode("utf-8") if body.get("byClassCsv") else None
        return inspect_qmr_csv(detail_bytes, str(body.get("fileName", "report.csv")), ctx.db, by_class_bytes=bc_bytes)

    @router.post("/_control/oidc/auto_approve")
    async def control_oidc_auto(request: Request):
        _guard(request)
        body = await request.json()
        if body.get("rotate_key"):
            return {"activeKid": ctx.oidc.rotate_signing_key()}
        try:
            persona = ctx.oidc.set_auto_approve(body.get("persona_id"))
            return {"autoApprove": persona, "activeKid": ctx.oidc.active_kid}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.get("/_control/events")
    async def control_events(request: Request):
        _guard(request)
        with ctx.db.read() as conn:
            events = [dict(r) for r in conn.execute("SELECT * FROM toko_event_logs ORDER BY id DESC LIMIT 100").fetchall()]
            receipts = [dict(r) for r in conn.execute("SELECT * FROM toko_emitted_receipts ORDER BY id DESC LIMIT 100").fetchall()]
        for e in events:
            e["payload"] = json.loads(e.pop("payload_json", "{}"))
        for r in receipts:
            r["payload"] = json.loads(r.pop("payload_json", "{}"))
        return {"events": events, "receipts": receipts, "relayFormat": ctx.relay_format}

    return router
