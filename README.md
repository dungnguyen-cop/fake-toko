# fake-toko

Standalone emulator for **Toko Electrical Construction (東光電気工事 — Toko)** to verify AIKOTO end-to-end before receiving customer AWS/ERP/Entra ID credentials.

Mirrors the style of `fake-api` (FastAPI + SQLite WAL + Control Plane + self-contained tests) with **zero imports** from other repos — ready to `git init` and push to GitHub as an independent repository.

## Features (3 Phases)

1. **Phase 1 — `IF-5` Data Hub Simulator (`toko/*` → `toko-reports/*`):**
   - Two-profile S3/MinIO gateway: `toko-integration-reader` (read-only on `toko/*`) and `toko-report-writer` (put-only on `toko-reports/*`).
   - Byte-exact `SHA-256` (before stripping BOM), strict `UTF-8 BOM / UTF-8 / Shift_JIS`, RFC 4180 multiline parsing, formula-guard unescaping, literal leak checks, and schema verification for all 5 datasets (`v_shiteki` 51 cols, `v_site_summary` 13 cols, `v_inspection_round` 11 cols, `v_review_queue` 10 cols, `v_dictionary` 8 cols).
   - Republish detection via `(s3_key, etag, last_modified_iso)` even when `ETag` is unchanged.
   - Cách B feedback emitter (`pickup_receipt` & `import_report` JSON dropzone) + 7 Fault Injection modes (`normal`, `pause_pickup`, `pickup_only_no_report`, `missing_rows`, `duplicate_rows`, `corrupt_sha256`, `probe_permissions`).
2. **Phase 2 — Toko ERP (`工事工程管理システム`) & Quality Management Report (`品質管理報告書`) Viewer:**
   - Constructions seeded with `工事親番` + `枝番 00..02`, `振替元親番 24東9876`, `首都圏 / 地方`, ≥1億円 37-item `検査関係` schedules, and partner master generator up to **25,767 rows**.
   - File generators matching AIKOTO parsers: `IF-4 工程管理CSV`, `IF-4b 残工事リスト (.csv/.xlsx/.xlsm)`, `IF-4c 設定CSV` (9 cols), `IF-4c 協力会社マスタCSV` (7 cols), and `IF-3 外部指摘`.
   - QMR Viewer verifying 22/35/6/4-column reports (fiscal year April–March, `首都圏 + 地方 == 合計`, and cross-check against `toko_wh_shiteki`).
3. **Phase 3 — Mock Microsoft Entra ID (OIDC v2.0) & EventBridge Relay:**
   - PKCE `S256`, RS256 JWKS with key rotation (`kid`), `iss` containing `/{tid}/`, `oid`, `tid`, `xms_edov`, `groups`, and 6 personas (including 2 negative security personas).
   - Relay `POST /_events/minio-relay` forwarding raw MinIO S3 Notifications or AWS EventBridge CloudTrail `GetObject` envelopes to AIKOTO (`POST /hooks/s3/handoff-events`).
   - 5-tab Web Console at `http://127.0.0.1:8092/_ui`.

## Quick Start

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. Provision MinIO roles (optional for live S3 mode; leave TOKO_S3_ENDPOINT empty for memory mode)
MINIO_ENDPOINT=http://127.0.0.1:9000 MINIO_ROOT_USER=minioadmin MINIO_ROOT_PASSWORD=minioadmin \
  bash scripts/setup_minio_roles.sh

# 2. Run fake-toko on port 8092
TOKO_BIND=127.0.0.1 \
TOKO_PORT=8092 \
TOKO_S3_ENDPOINT=http://127.0.0.1:9000 \
TOKO_S3_READER_KEY=toko-integration-reader \
TOKO_S3_READER_SECRET=toko_reader_secret_local \
TOKO_S3_REPORTER_KEY=toko-report-writer \
TOKO_S3_REPORTER_SECRET=toko_reporter_secret_local \
TOKO_AITOKO_WEBHOOK_URL=http://127.0.0.1:8095/hooks/s3/handoff-events \
TOKO_AITOKO_WEBHOOK_SECRET=toko-local-webhook-secret \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8092 --workers 1
```

Open `http://127.0.0.1:8092/_ui`.

## Mock Microsoft Entra ID Environment for `aitoko-sv`

```bash
APP__AUTH__MICROSOFT__ENABLED=true
APP__AUTH__MICROSOFT__TENANT=11111111-2222-3333-4444-555555555555
APP__AUTH__MICROSOFT__CLIENT_ID=aitoko-local-oidc
APP__AUTH__MICROSOFT__CLIENT_SECRET=aitoko-local-oidc-secret
APP__AUTH__MICROSOFT__REDIRECT_URI=http://localhost:4340/api/v1/auth/oauth/microsoft/callback
APP__AUTH__MICROSOFT__AUTHORIZATION_ENDPOINT=http://127.0.0.1:8092/oidc/11111111-2222-3333-4444-555555555555/oauth2/v2.0/authorize
APP__AUTH__MICROSOFT__TOKEN_ENDPOINT=http://127.0.0.1:8092/oidc/11111111-2222-3333-4444-555555555555/oauth2/v2.0/token
APP__AUTH__MICROSOFT__JWKS_URI=http://127.0.0.1:8092/oidc/11111111-2222-3333-4444-555555555555/discovery/v2.0/keys
APP__AUTH__MICROSOFT__ISSUERS=http://127.0.0.1:8092/oidc/11111111-2222-3333-4444-555555555555/v2.0
```

## Running Tests

```bash
.venv/bin/python -m unittest discover -v -s tests -p "check_*.py"
```

## Publishing as a Standalone GitHub Repository

```bash
cd fake-toko
git init
git add .
git commit -m "feat: initial standalone fake-toko emulator (Phases 1-3)"
git remote add origin <your-github-repo-url>
git push -u origin main
```
