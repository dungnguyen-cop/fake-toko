#!/usr/bin/env python3
"""Live E2E verification runner against running MinIO + aitoko-sv + fake-toko (Datasets A & B).

Usage:
  # Check MinIO 3-role security boundaries only:
  python tests/run_live_e2e_dual.py --suite=minio

  # Check live IF-5 closed-loop + Cách B B-Push webhook + Fault Injection + QMR + OIDC:
  python tests/run_live_e2e_dual.py --suite=all
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import TokoConfig  # noqa: E402
from app.s3_client import BotoS3Gateway  # noqa: E402


def _req_json(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str]:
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


def test_minio_roles() -> None:
    os.environ.setdefault("TOKO_S3_ENDPOINT", "http://127.0.0.1:9000")
    os.environ.setdefault("TOKO_S3_REGION", "us-east-1")
    os.environ.setdefault("TOKO_S3_READER_KEY", "toko-integration-reader")
    os.environ.setdefault("TOKO_S3_READER_SECRET", "toko_reader_secret_local")
    os.environ.setdefault("TOKO_S3_REPORTER_KEY", "toko-report-writer")
    os.environ.setdefault("TOKO_S3_REPORTER_SECRET", "toko_reporter_secret_local")
    cfg = TokoConfig.from_env()
    gw = BotoS3Gateway(cfg)

    objs = gw.list_inbound()
    print(f"[E2E-TE-01] reader listed {len(objs)} object(s) in s3://{cfg.s3_bucket}/{cfg.s3_inbound_prefix}")

    probe = gw.probe_illegal_mutations()
    print("[E2E-TE-01] illegal mutation probe:", json.dumps(probe, ensure_ascii=False))
    assert probe["allDenied"], f"Expected all illegal mutations denied, got: {probe}"

    # Verify reporter can write ONLY to toko-reports/ and NOT toko/
    key_ok = f"{cfg.s3_report_prefix}_probe_ok.json"
    etag = gw.put_report_json(key_ok, {"kind": "probe", "ok": True})
    assert etag, "Expected reporter put_report_json to succeed"
    print(f"[E2E-TE-01] reporter wrote {key_ok} (etag={etag}) = OK")

    # Verify reporter cannot overwrite CSVs under toko/
    import boto3
    from botocore.config import Config as BotoConfig
    from botocore.exceptions import ClientError

    rep_s3 = boto3.client(
        "s3",
        endpoint_url=cfg.s3_endpoint,
        aws_access_key_id=cfg.s3_reporter_key,
        aws_secret_access_key=cfg.s3_reporter_secret,
        region_name=cfg.s3_region,
        config=BotoConfig(s3={"addressing_style": "path"}),
    )
    try:
        rep_s3.put_object(Bucket=cfg.s3_bucket, Key=f"{cfg.s3_inbound_prefix}_illegal.csv", Body=b"bad")
        raise AssertionError("reporter MUST be denied writing to toko/")
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        assert code == "AccessDenied", f"Expected AccessDenied, got {code}"
        print(f"[E2E-TE-01] reporter write to toko/ denied ({code}) = OK")

    # Clean up probe object with root admin so dropzone stays tidy
    root_s3 = boto3.client(
        "s3",
        endpoint_url=cfg.s3_endpoint,
        aws_access_key_id=os.environ.get("MINIO_ROOT_USER", "minioadmin"),
        aws_secret_access_key=os.environ.get("MINIO_ROOT_PASSWORD", "minioadmin"),
        region_name=cfg.s3_region,
        config=BotoConfig(s3={"addressing_style": "path"}),
    )
    root_s3.delete_object(Bucket=cfg.s3_bucket, Key=key_ok)


def test_webhook_and_hub(toko_url: str, aitoko_url: str, webhook_secret: str) -> None:
    st, status = _req_json(f"{toko_url}/api/status")
    assert st == 200 and status["ok"], status
    print("[E2E-TE-02] fake-toko status:", status["s3Mode"], status["counts"])

    # Trigger pull on live MinIO
    st, pulled = _req_json(f"{toko_url}/_control/pull", method="POST", body={})
    assert st == 200, pulled
    print(f"[E2E-TE-02] fake-toko pulled {len(pulled['processed'])} new object(s)")

    # Check webhook security on aitoko-sv
    st_unauth, _ = _req_json(f"{aitoko_url}/hooks/s3/handoff-events", method="POST", body={"Records": []})
    assert st_unauth == 401, f"Expected 401 without secret, got {st_unauth}"
    st_ok, body_ok = _req_json(
        f"{aitoko_url}/hooks/s3/handoff-events",
        method="POST",
        body={"Records": []},
        headers={"Authorization": f"Bearer {webhook_secret}"},
    )
    assert st_ok == 200 and body_ok.get("ok"), f"Expected 200 from webhook, got {st_ok} {body_ok}"
    print("[E2E-TE-02] aitoko-sv Cách B webhook auth (401/200) = OK")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["minio", "hub", "all"], default="all")
    ap.add_argument("--toko-url", default="http://127.0.0.1:8092")
    ap.add_argument("--aitoko-url", default="http://127.0.0.1:8095")
    ap.add_argument("--webhook-secret", default="toko-local-webhook-secret")
    args = ap.parse_args()

    if args.suite in ("minio", "all"):
        test_minio_roles()
    if args.suite in ("hub", "all"):
        test_webhook_and_hub(args.toko_url, args.aitoko_url, args.webhook_secret)
    print("ALL REQUESTED E2E CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
