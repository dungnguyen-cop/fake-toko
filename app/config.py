"""Environment-based configuration for fake-toko (all variables prefixed with TOKO_)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_str(name: str, default: str) -> str:
    val = os.environ.get(name)
    return val.strip() if val is not None and val.strip() != "" else default


def _env_opt(name: str) -> str | None:
    val = os.environ.get(name)
    if val is None or val.strip() == "":
        return None
    return val.strip()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class TokoConfig:
    bind: str
    port: int
    sqlite_path: str
    seed_profile: str
    # S3 / MinIO outbound handoff bucket settings
    s3_endpoint: str | None
    s3_region: str
    s3_force_path_style: bool
    s3_bucket: str
    s3_internal_bucket: str
    s3_inbound_prefix: str
    s3_report_prefix: str
    s3_reader_key: str | None
    s3_reader_secret: str | None
    s3_reporter_key: str | None
    s3_reporter_secret: str | None
    s3_mode: str  # "s3" | "memory"
    pull_interval_sec: int
    emit_pickup_receipt: bool
    # Mock Microsoft Entra ID (OIDC v2.0) settings
    oidc_tenant: str
    oidc_client_id: str
    oidc_client_secret: str
    oidc_issuer_base: str | None
    # EventBridge / MinIO relay forwarding to aitoko-sv (Cách B B-Push)
    aitoko_webhook_url: str | None
    aitoko_webhook_secret: str | None
    relay_format: str  # "minio_s3" | "aws_eventbridge"
    # Control plane
    control_enabled: bool
    control_allow_remote: bool

    @classmethod
    def from_env(cls) -> "TokoConfig":
        bind = _env_str("TOKO_BIND", "127.0.0.1")
        port = _env_int("TOKO_PORT", 8092)
        inbound = _env_str("TOKO_S3_INBOUND_PREFIX", "toko/")
        if not inbound.endswith("/"):
            inbound += "/"
        report = _env_str("TOKO_S3_REPORT_PREFIX", "toko-reports/")
        if not report.endswith("/"):
            report += "/"
        endpoint = _env_opt("TOKO_S3_ENDPOINT")
        mode = _env_str("TOKO_S3_MODE", "s3" if endpoint or _env_opt("TOKO_S3_READER_KEY") else "memory").lower()
        return cls(
            bind=bind,
            port=port,
            sqlite_path=_env_str("TOKO_SQLITE_PATH", "data/toko_emulator.sqlite"),
            seed_profile=_env_str("TOKO_SEED_PROFILE", "toko_erp"),
            s3_endpoint=endpoint,
            s3_region=_env_str("TOKO_S3_REGION", "us-east-1"),
            s3_force_path_style=_env_bool("TOKO_S3_FORCE_PATH_STYLE", True),
            s3_bucket=_env_str("TOKO_S3_BUCKET", "aitoko-outbound"),
            s3_internal_bucket=_env_str("TOKO_S3_INTERNAL_BUCKET", "aitoko-internal"),
            s3_inbound_prefix=inbound,
            s3_report_prefix=report,
            s3_reader_key=_env_opt("TOKO_S3_READER_KEY"),
            s3_reader_secret=_env_opt("TOKO_S3_READER_SECRET"),
            s3_reporter_key=_env_opt("TOKO_S3_REPORTER_KEY"),
            s3_reporter_secret=_env_opt("TOKO_S3_REPORTER_SECRET"),
            s3_mode=mode,
            pull_interval_sec=_env_int("TOKO_PULL_INTERVAL_SEC", 5),
            emit_pickup_receipt=_env_bool("TOKO_EMIT_PICKUP_RECEIPT", True),
            oidc_tenant=_env_str("TOKO_OIDC_TENANT", "11111111-2222-3333-4444-555555555555").lower(),
            oidc_client_id=_env_str("TOKO_OIDC_CLIENT_ID", "aitoko-local-oidc"),
            oidc_client_secret=_env_str("TOKO_OIDC_CLIENT_SECRET", "aitoko-local-oidc-secret"),
            oidc_issuer_base=_env_opt("TOKO_OIDC_ISSUER_BASE"),
            aitoko_webhook_url=_env_opt("TOKO_AITOKO_WEBHOOK_URL"),
            aitoko_webhook_secret=_env_opt("TOKO_AITOKO_WEBHOOK_SECRET"),
            relay_format=_env_str("TOKO_RELAY_FORMAT", "minio_s3"),
            control_enabled=_env_bool("TOKO_CONTROL", True),
            control_allow_remote=_env_bool("TOKO_CONTROL_ALLOW_REMOTE", False),
        )
