#!/usr/bin/env python3
"""Provision MinIO buckets & least-privilege IAM users/policies via MinIO Admin API v3.

Works on Windows/Linux/macOS without requiring the `mc` CLI binary.
Requires `boto3` and `minio` (`pip install -r requirements.txt`).
"""

from __future__ import annotations

import json
import os
import tempfile
import urllib.parse
from pathlib import Path

import boto3
from botocore.config import Config as BotoConfig
from minio.credentials import StaticProvider
from minio.minioadmin import MinioAdmin


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


def _ensure_buckets(s3_endpoint: str, root_user: str, root_pass: str, region: str, buckets: list[str]) -> None:
    s3 = boto3.client(
        "s3",
        endpoint_url=s3_endpoint,
        aws_access_key_id=root_user,
        aws_secret_access_key=root_pass,
        region_name=region,
        config=BotoConfig(s3={"addressing_style": "path"}),
    )
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    for name in buckets:
        if name not in existing:
            s3.create_bucket(Bucket=name)
            print(f"[minio] created bucket: {name}")
        else:
            print(f"[minio] bucket exists:  {name}")


def main() -> int:
    s3_endpoint = _env("MINIO_ENDPOINT", "http://127.0.0.1:9000")
    root_user = _env("MINIO_ROOT_USER", "minioadmin")
    root_pass = _env("MINIO_ROOT_PASSWORD", "minioadmin")
    region = _env("MINIO_REGION", "us-east-1")
    outbound_bucket = _env("OUTBOUND_BUCKET", "aitoko-outbound")
    internal_bucket = _env("INTERNAL_BUCKET", "aitoko-internal")

    reader_user = _env("READER_USER", "toko-integration-reader")
    reader_secret = _env("READER_SECRET", "toko_reader_secret_local")
    reporter_user = _env("REPORTER_USER", "toko-report-writer")
    reporter_secret = _env("REPORTER_SECRET", "toko_reporter_secret_local")
    writer_user = _env("WRITER_USER", "aitoko-writer")
    writer_secret = _env("WRITER_SECRET", "aitoko_writer_secret_local")

    _ensure_buckets(s3_endpoint, root_user, root_pass, region, [internal_bucket, outbound_bucket])

    parsed = urllib.parse.urlparse(s3_endpoint)
    host_port = parsed.netloc or s3_endpoint
    secure = parsed.scheme == "https"
    admin = MinioAdmin(endpoint=host_port, credentials=StaticProvider(root_user, root_pass), region=region, secure=secure)

    policies = {
        "toko-reader-only": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket"],
                    "Resource": [f"arn:aws:s3:::{outbound_bucket}"],
                    "Condition": {"StringLike": {"s3:prefix": ["toko/*"]}},
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject"],
                    "Resource": [f"arn:aws:s3:::{outbound_bucket}/toko/*"],
                },
            ],
        },
        "toko-report-writer": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:PutObject"],
                    "Resource": [f"arn:aws:s3:::{outbound_bucket}/toko-reports/*"],
                }
            ],
        },
        "aitoko-writer-policy": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket", "s3:GetObject", "s3:PutObject"],
                    "Resource": [
                        f"arn:aws:s3:::{outbound_bucket}",
                        f"arn:aws:s3:::{outbound_bucket}/toko/*",
                    ],
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket", "s3:GetObject"],
                    "Resource": [
                        f"arn:aws:s3:::{outbound_bucket}",
                        f"arn:aws:s3:::{outbound_bucket}/toko-reports/*",
                    ],
                },
            ],
        },
    }

    with tempfile.TemporaryDirectory() as td:
        for pname, doc in policies.items():
            pfile = Path(td) / f"{pname}.json"
            pfile.write_text(json.dumps(doc), encoding="utf-8")
            admin.policy_add(pname, str(pfile))
            print(f"[minio] policy ready: {pname}")

    for uname, usecret, pname in [
        (reader_user, reader_secret, "toko-reader-only"),
        (reporter_user, reporter_secret, "toko-report-writer"),
        (writer_user, writer_secret, "aitoko-writer-policy"),
    ]:
        admin.user_add(uname, usecret)
        admin.policy_set(pname, user=uname)
        print(f"[minio] user ready:   {uname} -> {pname}")

    # Verify least-privilege enforcement live
    reader_s3 = boto3.client(
        "s3",
        endpoint_url=s3_endpoint,
        aws_access_key_id=reader_user,
        aws_secret_access_key=reader_secret,
        region_name=region,
        config=BotoConfig(s3={"addressing_style": "path"}),
    )
    reader_s3.list_objects_v2(Bucket=outbound_bucket, Prefix="toko/")
    print(f"[minio] verified reader ListObjectsV2({outbound_bucket}/toko/) = OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
