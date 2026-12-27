"""S3 / MinIO two-profile gateway (reader_client read-only vs reporter_client dropzone-only)."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from app.config import TokoConfig


@dataclass(frozen=True)
class S3ObjectInfo:
    key: str
    etag: str
    last_modified: datetime
    size: int

    @property
    def last_modified_iso(self) -> str:
        return self.last_modified.astimezone(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class S3FetchedObject:
    key: str
    etag: str
    last_modified: datetime
    body: bytes


class TokoS3Gateway(Protocol):
    bucket: str
    inbound_prefix: str
    report_prefix: str

    def list_inbound(self) -> list[S3ObjectInfo]: ...
    def get_inbound_object(self, key: str) -> S3FetchedObject: ...
    def put_report_json(self, key: str, payload: dict[str, Any]) -> str: ...
    def probe_illegal_mutations(self) -> dict[str, Any]: ...


class InMemoryS3Gateway:
    """Offline test double enforcing exact reader/reporter IAM boundaries."""

    def __init__(
        self,
        bucket: str = "aitoko-outbound",
        internal_bucket: str = "aitoko-internal",
        inbound_prefix: str = "toko/",
        report_prefix: str = "toko-reports/",
    ) -> None:
        self.bucket = bucket
        self.internal_bucket = internal_bucket
        self.inbound_prefix = inbound_prefix
        self.report_prefix = report_prefix
        self._lock = threading.Lock()
        self._objects: dict[tuple[str, str], tuple[bytes, str, datetime]] = {}
        self.reader_get_count = 0

    def put_object_as_writer(
        self,
        key: str,
        body: bytes,
        last_modified: datetime | None = None,
    ) -> str:
        etag = f'"{hashlib.md5(body).hexdigest()}"'
        ts = last_modified or datetime.now(timezone.utc)
        with self._lock:
            self._objects[(self.bucket, key)] = (body, etag, ts)
        return etag

    def put_object_as_internal(self, key: str, body: bytes) -> None:
        etag = f'"{hashlib.md5(body).hexdigest()}"'
        with self._lock:
            self._objects[(self.internal_bucket, key)] = (body, etag, datetime.now(timezone.utc))

    def get_raw(self, bucket: str, key: str) -> bytes:
        with self._lock:
            return self._objects[(bucket, key)][0]

    def list_report_keys(self, prefix: str | None = None) -> list[str]:
        pref = prefix or self.report_prefix
        with self._lock:
            return sorted(k for (b, k) in self._objects if b == self.bucket and k.startswith(pref))

    def list_inbound(self) -> list[S3ObjectInfo]:
        with self._lock:
            items = [
                S3ObjectInfo(key=k, etag=etag, last_modified=ts, size=len(body))
                for (b, k), (body, etag, ts) in self._objects.items()
                if b == self.bucket and k.startswith(self.inbound_prefix) and not k.endswith("/")
            ]
        return sorted(items, key=lambda x: (x.last_modified, x.key))

    def get_inbound_object(self, key: str) -> S3FetchedObject:
        if not key.startswith(self.inbound_prefix):
            raise PermissionError("AccessDenied: reader restricted to inbound prefix")
        with self._lock:
            body, etag, ts = self._objects[(self.bucket, key)]
            self.reader_get_count += 1
        return S3FetchedObject(key=key, etag=etag, last_modified=ts, body=body)

    def put_report_json(self, key: str, payload: dict[str, Any]) -> str:
        if not key.startswith(self.report_prefix):
            raise PermissionError("AccessDenied: reporter restricted to report prefix")
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        etag = f'"{hashlib.md5(raw).hexdigest()}"'
        with self._lock:
            self._objects[(self.bucket, key)] = (raw, etag, datetime.now(timezone.utc))
        return etag

    def probe_illegal_mutations(self) -> dict[str, Any]:
        # Simulate IAM enforcement of toko-integration-reader policy.
        put_out = {"allowed": False, "code": "AccessDenied", "target": f"s3://{self.bucket}/{self.inbound_prefix}_probe_denied.csv"}
        del_out = {"allowed": False, "code": "AccessDenied", "target": f"s3://{self.bucket}/{self.inbound_prefix}_probe_denied.csv"}
        read_int = {"allowed": False, "code": "AccessDenied", "target": f"s3://{self.internal_bucket}/ab/cd/secret-artifact"}
        return {
            "mode": "memory",
            "putOutbound": put_out,
            "deleteOutbound": del_out,
            "readInternal": read_int,
            "allDenied": True,
        }


class BotoS3Gateway:
    """Real S3 / MinIO gateway enforcing separate boto3 clients for reader vs reporter."""

    def __init__(self, cfg: TokoConfig) -> None:
        import boto3
        from botocore.config import Config as BotoConfig

        self.bucket = cfg.s3_bucket
        self.internal_bucket = cfg.s3_internal_bucket
        self.inbound_prefix = cfg.s3_inbound_prefix
        self.report_prefix = cfg.s3_report_prefix

        s3_cfg = BotoConfig(
            region_name=cfg.s3_region,
            s3={"addressing_style": "path" if cfg.s3_force_path_style else "virtual"},
            retries={"max_attempts": 2, "mode": "standard"},
            connect_timeout=5,
            read_timeout=20,
        )
        kwargs: dict[str, Any] = {"config": s3_cfg}
        if cfg.s3_endpoint:
            kwargs["endpoint_url"] = cfg.s3_endpoint

        reader_kwargs = dict(kwargs)
        if cfg.s3_reader_key and cfg.s3_reader_secret:
            reader_kwargs["aws_access_key_id"] = cfg.s3_reader_key
            reader_kwargs["aws_secret_access_key"] = cfg.s3_reader_secret
        self._reader = boto3.client("s3", **reader_kwargs)

        reporter_kwargs = dict(kwargs)
        if cfg.s3_reporter_key and cfg.s3_reporter_secret:
            reporter_kwargs["aws_access_key_id"] = cfg.s3_reporter_key
            reporter_kwargs["aws_secret_access_key"] = cfg.s3_reporter_secret
        elif cfg.s3_reader_key and cfg.s3_reader_secret:
            reporter_kwargs["aws_access_key_id"] = cfg.s3_reader_key
            reporter_kwargs["aws_secret_access_key"] = cfg.s3_reader_secret
        self._reporter = boto3.client("s3", **reporter_kwargs)

    def list_inbound(self) -> list[S3ObjectInfo]:
        out: list[S3ObjectInfo] = []
        paginator = self._reader.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.inbound_prefix):
            for item in page.get("Contents", []):
                key = item["Key"]
                if key.endswith("/"):
                    continue
                out.append(
                    S3ObjectInfo(
                        key=key,
                        etag=item.get("ETag", ""),
                        last_modified=item["LastModified"],
                        size=int(item.get("Size", 0)),
                    )
                )
        return sorted(out, key=lambda x: (x.last_modified, x.key))

    def get_inbound_object(self, key: str) -> S3FetchedObject:
        resp = self._reader.get_object(Bucket=self.bucket, Key=key)
        body = resp["Body"].read()
        return S3FetchedObject(
            key=key,
            etag=resp.get("ETag", ""),
            last_modified=resp["LastModified"],
            body=body,
        )

    def put_report_json(self, key: str, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        resp = self._reporter.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=raw,
            ContentType="application/json; charset=utf-8",
        )
        return resp.get("ETag", "")

    def probe_illegal_mutations(self) -> dict[str, Any]:
        from botocore.exceptions import ClientError

        def _try(action: str, target: str, fn) -> dict[str, Any]:
            try:
                fn()
                return {"allowed": True, "code": "OK", "action": action, "target": target}
            except ClientError as exc:
                err = exc.response.get("Error", {})
                status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                return {
                    "allowed": False,
                    "code": err.get("Code", "ClientError"),
                    "httpStatus": status,
                    "action": action,
                    "target": target,
                }

        probe_key = f"{self.inbound_prefix}_probe_denied.csv"
        existing = self.list_inbound()
        del_key = existing[0].key if existing else probe_key

        put_out = _try(
            "PutObject",
            f"s3://{self.bucket}/{probe_key}",
            lambda: self._reader.put_object(Bucket=self.bucket, Key=probe_key, Body=b"forbidden"),
        )
        del_out = _try(
            "DeleteObject",
            f"s3://{self.bucket}/{del_key}",
            lambda: self._reader.delete_object(Bucket=self.bucket, Key=del_key),
        )
        read_int = _try(
            "ListObjectsV2/GetObject",
            f"s3://{self.internal_bucket}/",
            lambda: self._reader.list_objects_v2(Bucket=self.internal_bucket, MaxKeys=1),
        )
        return {
            "mode": "s3",
            "putOutbound": put_out,
            "deleteOutbound": del_out,
            "readInternal": read_int,
            "allDenied": (not put_out["allowed"]) and (not del_out["allowed"]) and (not read_int["allowed"]),
        }


def build_s3_gateway(cfg: TokoConfig) -> TokoS3Gateway:
    if cfg.s3_mode == "s3":
        return BotoS3Gateway(cfg)
    return InMemoryS3Gateway(
        bucket=cfg.s3_bucket,
        internal_bucket=cfg.s3_internal_bucket,
        inbound_prefix=cfg.s3_inbound_prefix,
        report_prefix=cfg.s3_report_prefix,
    )
