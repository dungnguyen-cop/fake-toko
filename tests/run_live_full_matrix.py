#!/usr/bin/env python3
"""Live full-matrix E2E verification against running:
  - PostgreSQL (aitoko-pg-bigm:5434, aitoko_handoff_live)
  - MinIO (aitoko-minio:9000)
  - aitoko-sv (127.0.0.1:8095)
  - fake-toko (127.0.0.1:8092)

Never touches developer's `aitoko_db`.
"""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.qmr_viewer import BY_CLASS_6_HEADER, REPORT_22_HEADER  # noqa: E402

AITOKO_URL = "http://127.0.0.1:8095"
TOKO_URL = "http://127.0.0.1:8092"
DB_NAME = "aitoko_handoff_live"


def psql(sql: str) -> str:
    import shutil

    podman = shutil.which("podman.exe") or "podman"
    res = subprocess.run(
        [podman, "exec", "-i", "aitoko-pg-bigm", "psql", "-U", "postgres", "-d", DB_NAME, "-t", "-A", "-v", "ON_ERROR_STOP=1"],
        input=sql,
        text=True,
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


def http_json(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdr = dict(headers or {})
    if data is not None and "Content-Type" not in hdr:
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8", errors="replace")
            return r.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        return e.code, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)


def enqueue_real_job(job_code: str, target: str) -> None:
    psql(
        f"""
        DELETE FROM handoff_jobs WHERE job_code = '{job_code}';
        INSERT INTO handoff_jobs (
            job_code, kind, target, period_date, contract_version, state,
            s3_destination, encoding, schema_version, dictionary_version, taxonomy_version, model_id
        )
        SELECT
            '{job_code}', 'scheduled_full', '{target}', current_date, v.version, 'generating',
            v.destination, v.encoding, v.schema_version, 'dict-v1', 'v0.4', 'none'
        FROM handoff_contract_versions v
        ORDER BY v.version DESC LIMIT 1;
        """
    )


def wait_job_ready(job_code: str, timeout: float = 15.0) -> tuple[str, int, str, str]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = psql(
            f"SELECT state || '|' || COALESCE(row_count::text,'') || '|' || COALESCE(sha256,'') || '|' || COALESCE(s3_key,'') "
            f"FROM handoff_jobs WHERE job_code = '{job_code}';"
        )
        if out:
            parts = out.split("|")
            if parts[0] == "ready":
                return parts[0], int(parts[1]), parts[2], parts[3]
            if parts[0] == "failed":
                raise AssertionError(f"Job {job_code} failed: {out}")
        time.sleep(0.5)
    raise AssertionError(f"Job {job_code} did not reach ready in {timeout}s")


def wait_receipt_count(job_code: str, table: str, min_count: int, timeout: float = 10.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = psql(f"SELECT COUNT(*) FROM {table} t JOIN handoff_jobs j ON j.id = t.job_id WHERE j.job_code = '{job_code}';")
        cnt = int(out)
        if cnt >= min_count:
            return cnt
        time.sleep(0.5)
    return int(psql(f"SELECT COUNT(*) FROM {table} t JOIN handoff_jobs j ON j.id = t.job_id WHERE j.job_code = '{job_code}';"))


def wait_report_match(job_code: str, timeout: float = 10.0) -> tuple[int, str]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = psql(
            f"SELECT r.reported_rows || '|' || r.reported_sha256 FROM handoff_import_reports r "
            f"JOIN handoff_jobs j ON j.id = r.job_id WHERE j.job_code = '{job_code}' "
            f"ORDER BY r.reported_at DESC LIMIT 1;"
        )
        if out:
            rows_s, sha = out.split("|")
            return int(rows_s), sha
        time.sleep(0.5)
    raise AssertionError(f"No import_report ingested for {job_code}")


def test_fresh_export_and_faults() -> tuple[str, str]:
    print("=== 1. Fresh Export (normal) -> MinIO -> fake-toko -> B-Poll ===")
    http_json(f"{TOKO_URL}/_control/faults", "DELETE")
    enqueue_real_job("J-2026-1227-LIVE1", "v_shiteki")
    _, rows, sha, s3_key = wait_job_ready("J-2026-1227-LIVE1")
    _, pulled = http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    assert any(p["jobCode"] == "J-2026-1227-LIVE1" for p in pulled["processed"]), pulled
    pickups = wait_receipt_count("J-2026-1227-LIVE1", "handoff_pickups", 1)
    rep_rows, rep_sha = wait_report_match("J-2026-1227-LIVE1")
    assert pickups == 1 and rep_rows == rows and rep_sha == sha, (pickups, rep_rows, rows, rep_sha, sha)
    print(f"  PASS J-2026-1227-LIVE1: rows={rows}, sha={sha[:12]}..., pickups={pickups}, MATCH")

    print("=== 2. Fault Injection Live Matrix ===")
    # 2a. pickup_only_no_report
    http_json(f"{TOKO_URL}/_control/faults", "POST", {"mode": "pickup_only_no_report", "times": 1})
    enqueue_real_job("J-2026-1227-FLT1", "v_review_queue")
    wait_job_ready("J-2026-1227-FLT1")
    http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    p_cnt = wait_receipt_count("J-2026-1227-FLT1", "handoff_pickups", 1)
    r_cnt = wait_receipt_count("J-2026-1227-FLT1", "handoff_import_reports", 1, timeout=2.0)
    assert p_cnt == 1 and r_cnt == 0, (p_cnt, r_cnt)
    print(f"  PASS pickup_only_no_report (FLT1): pickups={p_cnt}, reports={r_cnt} (pending)")

    # 2b. missing_rows (delta=4)
    http_json(f"{TOKO_URL}/_control/faults", "POST", {"mode": "missing_rows", "delta": 4, "times": 1})
    enqueue_real_job("J-2026-1227-FLT2", "v_site_summary")
    _, rows2, sha2, _ = wait_job_ready("J-2026-1227-FLT2")
    http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    rep_rows2, rep_sha2 = wait_report_match("J-2026-1227-FLT2")
    assert rep_rows2 == max(0, rows2 - 4) and rep_sha2 == sha2, (rows2, rep_rows2)
    print(f"  PASS missing_rows (FLT2): exported={rows2}, reported={rep_rows2} (diff=-4)")

    # 2c. duplicate_rows (delta=6)
    http_json(f"{TOKO_URL}/_control/faults", "POST", {"mode": "duplicate_rows", "delta": 6, "times": 1})
    enqueue_real_job("J-2026-1227-FLT3", "v_inspection_round")
    _, rows3, sha3, _ = wait_job_ready("J-2026-1227-FLT3")
    http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    rep_rows3, rep_sha3 = wait_report_match("J-2026-1227-FLT3")
    assert rep_rows3 == rows3 + 6 and rep_sha3 == sha3, (rows3, rep_rows3)
    print(f"  PASS duplicate_rows (FLT3): exported={rows3}, reported={rep_rows3} (diff=+6)")

    # 2d. corrupt_sha256
    http_json(f"{TOKO_URL}/_control/faults", "POST", {"mode": "corrupt_sha256", "times": 1})
    enqueue_real_job("J-2026-1227-FLT4", "v_dictionary")
    _, rows4, sha4, _ = wait_job_ready("J-2026-1227-FLT4")
    http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    rep_rows4, rep_sha4 = wait_report_match("J-2026-1227-FLT4")
    assert rep_rows4 == rows4 and rep_sha4 != sha4, (rows4, rep_rows4, sha4, rep_sha4)
    print(f"  PASS corrupt_sha256 (FLT4): rows={rep_rows4}=={rows4}, sha mismatch {rep_sha4[:8]}!={sha4[:8]}")

    # 2e. pause_pickup + overdue >24h -> unpause -> picked_up
    http_json(f"{TOKO_URL}/_control/faults", "POST", {"mode": "pause_pickup"})
    enqueue_real_job("J-2026-1227-OVD1", "v_dictionary")
    _, _, _, ovd_key = wait_job_ready("J-2026-1227-OVD1")
    _, paused = http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    assert paused.get("skipped") == "pause_pickup", paused
    psql(
        "UPDATE handoff_publishes SET published_at = now() - interval '25 hours' "
        "WHERE job_id = (SELECT id FROM handoff_jobs WHERE job_code = 'J-2026-1227-OVD1');"
    )
    overdue_hrs = float(
        psql(
            "SELECT EXTRACT(EPOCH FROM (now() - MAX(published_at)))/3600.0 "
            "FROM handoff_publishes WHERE job_id = (SELECT id FROM handoff_jobs WHERE job_code = 'J-2026-1227-OVD1');"
        )
    )
    assert overdue_hrs >= 24.0, overdue_hrs
    http_json(f"{TOKO_URL}/_control/faults", "DELETE")
    http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    ovd_pickups = wait_receipt_count("J-2026-1227-OVD1", "handoff_pickups", 1)
    assert ovd_pickups == 1
    print(f"  PASS pause_pickup & overdue (OVD1): overdue={overdue_hrs:.1f}h -> unpause -> pickups={ovd_pickups}")
    return s3_key, ovd_key


def test_republish_and_relay(live1_key: str, ovd_key: str) -> None:
    print("=== 3. Live Republish on MinIO (same bytes/ETag, newer LastModified) ===")
    import boto3
    from botocore.config import Config as BotoConfig

    writer = boto3.client(
        "s3",
        endpoint_url="http://127.0.0.1:9000",
        aws_access_key_id="aitoko-writer",
        aws_secret_access_key="aitoko_writer_secret_local",
        region_name="us-east-1",
        config=BotoConfig(s3={"addressing_style": "path"}),
    )
    orig = writer.get_object(Bucket="aitoko-outbound", Key=live1_key)["Body"].read()
    time.sleep(1.2)
    writer.put_object(Bucket="aitoko-outbound", Key=live1_key, Body=orig, ContentType="text/csv; charset=utf-8")
    psql(
        "INSERT INTO handoff_publishes (job_id, published_at, republish, s3_uri, sha256) "
        "SELECT id, now(), true, 's3://aitoko-outbound/' || s3_key, sha256 FROM handoff_jobs WHERE job_code = 'J-2026-1227-LIVE1';"
    )
    _, pulled = http_json(f"{TOKO_URL}/_control/pull", "POST", {})
    repub_items = [p for p in pulled["processed"] if p["jobCode"] == "J-2026-1227-LIVE1"]
    assert len(repub_items) == 1 and repub_items[0]["republishDetected"] is True, pulled
    p_cnt = wait_receipt_count("J-2026-1227-LIVE1", "handoff_pickups", 2)
    assert p_cnt == 2, p_cnt
    print(f"  PASS republish live: republishDetected=True, identical sha, pickups={p_cnt}")

    print("=== 4. Live MinIO Relay -> aitoko-sv B-Push Webhook (minio_s3 & aws_eventbridge) ===")
    for fmt, principal, req_id, expected_add in [
        ("minio_s3", "minioadmin", "relay-admin-ignored", 0),
        ("minio_s3", "toko-integration-reader", "relay-minio-ok-1", 1),
        ("aws_eventbridge", "toko-integration-reader", "relay-eb-ok-2", 1),
    ]:
        http_json(f"{TOKO_URL}/api/relay/format", "POST", {"format": fmt})
        st, resp = http_json(
            f"{TOKO_URL}/_events/minio-relay",
            "POST",
            {
                "Records": [
                    {
                        "eventName": "s3:ObjectAccessed:Get",
                        "eventTime": "2026-12-27T01:40:00Z",
                        "userIdentity": {"principalId": principal},
                        "responseElements": {"x-amz-request-id": req_id},
                        "s3": {"bucket": {"name": "aitoko-outbound"}, "object": {"key": ovd_key, "sequencer": "S9"}},
                    }
                ]
            },
        )
        assert st == 200 and resp["forwardStatuses"] == [200], (fmt, principal, st, resp)
    http_json(f"{TOKO_URL}/api/relay/format", "POST", {"format": "minio_s3"})
    ovd_total = int(psql("SELECT COUNT(*) FROM handoff_pickups p JOIN handoff_jobs j ON j.id=p.job_id WHERE j.job_code='J-2026-1227-OVD1';"))
    # 1 from pull + 1 from minio_s3 relay + 1 from aws_eventbridge relay (minioadmin ignored) = 3
    assert ovd_total == 3, ovd_total
    print(f"  PASS relay B-Push (minioadmin ignored, minio_s3 & aws_eventbridge forwarded 200): total pickups={ovd_total}")


def test_oidc_rotation_and_negative_personas() -> None:
    print("=== 5. Mock Entra ID JWKS Rotation & Negative Personas (E2E-TE-12) ===")
    import base64
    import http.cookiejar

    class NoRedir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    def run_sso(persona_id: str) -> str:
        http_json(f"{TOKO_URL}/_control/oidc/auto_approve", "POST", {"persona_id": persona_id})
        cj = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj), NoRedir)
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        priv = ec.generate_private_key(ec.SECP256R1())
        raw_pub = priv.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        dk = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
        start_url = f"{AITOKO_URL}/api/v1/auth/oauth/microsoft/start?mode=login&deviceKey={dk}&redirect=/sites"
        try:
            op.open(start_url, timeout=10)
            raise AssertionError("expected 302 from start")
        except urllib.error.HTTPError as e:
            auth_url = e.headers.get("Location")
            if not auth_url:
                raise AssertionError(f"start returned {e.code} without Location: {e.read()[:200]}")
        try:
            op.open(auth_url, timeout=10)
            raise AssertionError("expected 302 from authorize")
        except urllib.error.HTTPError as e:
            cb_url = e.headers.get("Location")
            if not cb_url:
                raise AssertionError(f"authorize ({auth_url[:80]}) returned {e.code} without Location: {e.read()[:200]}")
        cb_url_local = cb_url.replace("http://localhost:4340", AITOKO_URL)
        try:
            op.open(cb_url_local, timeout=10)
            raise AssertionError("expected 302 from callback")
        except urllib.error.HTTPError as e:
            return e.headers["Location"]

    # Rotate JWKS signing key first
    _, rot = http_json(f"{TOKO_URL}/_control/oidc/auto_approve", "POST", {"rotate_key": True})
    print(f"  Rotated JWKS kid -> {rot['activeKid']}")

    loc_ok = run_sso("hq_data_admin")
    assert "status=ok" in loc_ok, f"Expected hq_data_admin SSO to succeed after JWKS rotation, got: {loc_ok}"
    print(f"  PASS hq_data_admin after JWKS rotation: {loc_ok}")

    loc_unv = run_sso("neg_unverified_domain")
    assert "status=error" in loc_unv, f"Expected neg_unverified_domain refused, got: {loc_unv}"
    print(f"  PASS neg_unverified_domain refused: {loc_unv}")

    loc_for = run_sso("neg_foreign_tenant")
    assert "status=error" in loc_for, f"Expected neg_foreign_tenant refused, got: {loc_for}"
    print(f"  PASS neg_foreign_tenant refused: {loc_for}")

    loc_qc = run_sso("hq_qc_viewer")
    assert "status=ok" in loc_qc, f"Expected hq_qc_viewer created, got: {loc_qc}"
    print(f"  PASS hq_qc_viewer signed in: {loc_qc}")

    # Restore interactive persona chooser
    http_json(f"{TOKO_URL}/_control/oidc/auto_approve", "POST", {"persona_id": None})


def test_qmr_viewer_live() -> None:
    print("=== 6. Live QMR Viewer Audit against fake-toko IF-5 Warehouse ===")
    _, wh = http_json(f"{TOKO_URL}/api/warehouse/v_shiteki?limit=200")
    selected = [r for r in wh["items"] if str(r.get("report_selected", "")).lower() == "true"]
    sample = selected[0] if selected else wh["items"][0]
    expect_good = "PASS" if selected else "MISMATCH"

    def csv_str(rows: list[list[str]]) -> str:
        buf = io.StringIO(newline="")
        csv.writer(buf, lineterminator="\n").writerows(rows)
        return buf.getvalue()

    good_detail = csv_str(
        [
            list(REPORT_22_HEADER),
            [
                "2026", sample.get("inspection_type") or "中間検査", sample.get("branch") or "東京支社", "首都圏", "1",
                "未施工", sample.get("text_raw") or "", sample.get("rectification") or "", sample.get("site_name") or "",
                sample.get("tag_equipment") or "", sample.get("tag_event") or "", sample.get("tag_judgement") or "",
                sample.get("tag_cause") or "", sample.get("koji_no") or "", sample.get("site_name") or "", "第1回",
                "2026-10-15", sample["shiteki_key"], "主要指摘", sample.get("text_raw") or "", "", "対象内",
            ],
        ]
    )
    good_bc = csv_str([list(BY_CLASS_6_HEADER), ["2026", sample.get("inspection_type") or "中間検査", "未施工", "1", "0", "1"]])
    st, res_ok = http_json(
        f"{TOKO_URL}/_control/qmr/verify",
        "POST",
        {"fileName": "report_22.csv", "detailCsv": good_detail, "byClassCsv": good_bc},
    )
    assert st == 200 and res_ok["status"] == expect_good, (st, res_ok)
    print(f"  PASS QMR Viewer check 1 (selected_in_sample={bool(selected)}): status={res_ok['status']} issues={len(res_ok['issues'])}")

    bad_detail = good_detail.replace('"2026"', '"2027"').replace("2026,", "2027,")
    bad_bc = csv_str([list(BY_CLASS_6_HEADER), ["2027", sample.get("inspection_type") or "中間検査", "未施工", "1", "1", "5"]])
    st2, res_bad = http_json(
        f"{TOKO_URL}/_control/qmr/verify",
        "POST",
        {"fileName": "report_bad.csv", "detailCsv": bad_detail, "byClassCsv": bad_bc},
    )
    assert st2 == 200 and res_bad["status"] == "MISMATCH", (st2, res_bad)
    codes = {i["code"] for i in res_bad["issues"]}
    assert "FISCAL_YEAR_MISMATCH" in codes and "AREA_SUM_MISMATCH" in codes, codes
    print(f"  PASS QMR Viewer: valid=PASS, invalid=MISMATCH ({sorted(codes)})")


def cleanup() -> None:
    print("=== Cleanup synthetic test rows ===")
    http_json(f"{TOKO_URL}/_control/faults", "DELETE")
    http_json(f"{TOKO_URL}/api/relay/format", "POST", {"format": "minio_s3"})
    psql("DELETE FROM handoff_jobs WHERE job_code LIKE 'J-2026-1227-%';")
    psql("DELETE FROM handoff_processed_receipts WHERE s3_key LIKE '%J-2026-1227-%';")
    print("  Cleaned J-2026-1227-* rows from aitoko_handoff_live")


def main() -> int:
    if "--qmr-only" in sys.argv:
        test_qmr_viewer_live()
        cleanup()
        print("\nALL QMR + CLEANUP CHECKS PASSED!")
        return 0
    if "--oidc-qmr-only" in sys.argv:
        test_oidc_rotation_and_negative_personas()
        test_qmr_viewer_live()
        cleanup()
        print("\nALL OIDC + QMR + CLEANUP CHECKS PASSED!")
        return 0
    live1_key, ovd_key = test_fresh_export_and_faults()
    test_republish_and_relay(live1_key, ovd_key)
    test_oidc_rotation_and_negative_personas()
    test_qmr_viewer_live()
    cleanup()
    print("\nALL LIVE FULL-MATRIX E2E CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
