"""Phase 3: Mock Microsoft Entra ID (OIDC v2.0) compatible with aitoko_auth callback.rs.

Guarantees:
- Discovery, authorize (interactive HTML chooser or headless auto_approve), token, JWKS endpoints
- PKCE S256 verification and single-use authorization codes
- RS256 ID Token with `iss` containing `/{tid}/`, stable `oid`, `tid`, `xms_edov`, `groups`
- RSA key rotation (`rotate_signing_key`) to test JWKS cache refresh on `unknown_key`
- 6 Toko personas including 2 negative security personas
"""

from __future__ import annotations

import base64
import hashlib
import html
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.config import TokoConfig


def _b64u_uint(n: int) -> str:
    b = n.to_bytes((n.bit_length() + 7) // 8, byteorder="big")
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _pkce_s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def _ct_eq(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@dataclass(frozen=True)
class Persona:
    id: str
    oid: str
    sub: str
    email: str
    name: str
    groups: tuple[str, ...]
    xms_edov: bool
    tid_override: str | None = None
    description: str = ""

    def to_dict(self, default_tenant: str) -> dict[str, Any]:
        return {
            "id": self.id,
            "oid": self.oid,
            "email": self.email,
            "name": self.name,
            "groups": list(self.groups),
            "xms_edov": self.xms_edov,
            "tid": self.tid_override or default_tenant,
            "description": self.description,
        }


DEFAULT_PERSONAS: dict[str, Persona] = {
    "hq_data_admin": Persona(
        id="hq_data_admin",
        oid="aaaaaaaa-0000-4000-8000-000000000001",
        sub="pairwise-sub-toko-hq-admin-01",
        email="watari.hq@toko-dev.local",
        name="渡 品質管理担当（本社）",
        groups=("toko-hq-admin",),
        xms_edov=True,
        description="HQ Data Admin — full handoff/connection access",
    ),
    "hq_qc_viewer": Persona(
        id="hq_qc_viewer",
        oid="aaaaaaaa-0000-4000-8000-000000000002",
        sub="pairwise-sub-toko-hq-qc-02",
        email="qc.viewer@toko-dev.local",
        name="本社QC閲覧担当",
        groups=("toko-hq-qc",),
        xms_edov=True,
        description="HQ QC — read-only + CSV download",
    ),
    "branch_tokyo_mgr": Persona(
        id="branch_tokyo_mgr",
        oid="aaaaaaaa-0000-4000-8000-000000000003",
        sub="pairwise-sub-toko-tokyo-03",
        email="tokyo.mgr@toko-dev.local",
        name="東京支社 品質課長",
        groups=("toko-branch-tokyo",),
        xms_edov=True,
        description="Tokyo Branch (首都圏)",
    ),
    "branch_osaka_staff": Persona(
        id="branch_osaka_staff",
        oid="aaaaaaaa-0000-4000-8000-000000000004",
        sub="pairwise-sub-toko-osaka-04",
        email="osaka.staff@toko-dev.local",
        name="大阪支社 施工担当",
        groups=("toko-branch-osaka",),
        xms_edov=True,
        description="Osaka Branch (地方)",
    ),
    "neg_unverified_domain": Persona(
        id="neg_unverified_domain",
        oid="aaaaaaaa-0000-4000-8000-000000000098",
        sub="pairwise-sub-toko-unverified-98",
        email="guest@unverified.example",
        name="未確認ドメインユーザー",
        groups=(),
        xms_edov=False,
        description="Negative test: xms_edov=false (AIKOTO must refuse)",
    ),
    "neg_foreign_tenant": Persona(
        id="neg_foreign_tenant",
        oid="aaaaaaaa-0000-4000-8000-000000000099",
        sub="pairwise-sub-toko-foreign-99",
        email="intruder@other-tenant.example",
        name="別テナントユーザー",
        groups=("toko-hq-admin",),
        xms_edov=True,
        tid_override="99999999-8888-7777-6666-555555555555",
        description="Negative test: foreign tid (AIKOTO must refuse INVALID_TOKEN)",
    ),
}


@dataclass
class _AuthCodeRecord:
    code: str
    persona_id: str
    client_id: str
    redirect_uri: str
    nonce: str
    code_challenge: str | None
    code_challenge_method: str | None
    expires_at: float
    used: bool = False


class MockEntraOidc:
    def __init__(self, cfg: TokoConfig) -> None:
        self.cfg = cfg
        self.tenant = cfg.oidc_tenant.lower()
        self.client_id = cfg.oidc_client_id
        self.client_secret = cfg.oidc_client_secret
        self._lock = threading.Lock()
        self._auto_approve_persona: str | None = None
        self._codes: dict[str, _AuthCodeRecord] = {}
        self.issued_tokens: list[dict[str, Any]] = []
        self._key_seq = 0
        self._private_pem: bytes = b""
        self._active_kid: str = ""
        self._jwks_keys: list[dict[str, str]] = []
        self.rotate_signing_key()

    def reset(self) -> None:
        with self._lock:
            self._auto_approve_persona = None
            self._codes.clear()
            self.issued_tokens.clear()
            self._jwks_keys.clear()
            self._key_seq = 0
        self.rotate_signing_key()

    def rotate_signing_key(self) -> str:
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_nums = priv.public_key().public_numbers()
        with self._lock:
            self._key_seq += 1
            kid = f"toko-mock-kid-{self._key_seq}"
            jwk = {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": kid,
                "n": _b64u_uint(pub_nums.n),
                "e": _b64u_uint(pub_nums.e),
            }
            self._private_pem = priv_pem
            self._active_kid = kid
            # Keep last 2 public keys in JWKS for smooth rollover simulation
            self._jwks_keys = [jwk] + self._jwks_keys[:1]
            return kid

    @property
    def active_kid(self) -> str:
        with self._lock:
            return self._active_kid

    def jwks(self) -> dict[str, Any]:
        with self._lock:
            return {"keys": list(self._jwks_keys)}

    def set_auto_approve(self, persona_id: str | None) -> str | None:
        if persona_id is not None and persona_id not in DEFAULT_PERSONAS:
            raise ValueError(f"Unknown persona: {persona_id}")
        with self._lock:
            self._auto_approve_persona = persona_id
            return self._auto_approve_persona

    def auto_approve_persona(self) -> str | None:
        with self._lock:
            return self._auto_approve_persona

    def issuer(self, request: Request | None = None) -> str:
        if self.cfg.oidc_issuer_base:
            base = self.cfg.oidc_issuer_base.rstrip("/")
        elif request is not None:
            base = str(request.base_url).rstrip("/")
        else:
            base = f"http://{self.cfg.bind}:{self.cfg.port}"
        return f"{base}/oidc/{self.tenant}/v2.0"

    def issue_code(
        self,
        persona_id: str,
        client_id: str,
        redirect_uri: str,
        nonce: str,
        code_challenge: str | None,
        code_challenge_method: str | None,
    ) -> str:
        if persona_id not in DEFAULT_PERSONAS:
            raise ValueError("unknown persona")
        code = f"toko_code_{secrets.token_urlsafe(24)}"
        with self._lock:
            self._codes[code] = _AuthCodeRecord(
                code=code,
                persona_id=persona_id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                expires_at=time.time() + 300,
            )
        return code

    def exchange_code(
        self,
        *,
        grant_type: str,
        code: str,
        redirect_uri: str,
        client_id: str,
        client_secret: str,
        code_verifier: str | None,
        issuer: str,
    ) -> tuple[int, dict[str, Any]]:
        if grant_type != "authorization_code":
            return 400, {"error": "unsupported_grant_type"}
        if client_id != self.client_id or not _ct_eq(client_secret, self.client_secret):
            return 401, {"error": "invalid_client"}

        with self._lock:
            rec = self._codes.get(code)
            if rec is None or rec.used or rec.expires_at < time.time():
                return 400, {"error": "invalid_grant", "error_description": "code invalid, expired, or already used"}
            if rec.client_id != client_id or rec.redirect_uri != redirect_uri:
                return 400, {"error": "invalid_grant", "error_description": "client or redirect mismatch"}
            if rec.code_challenge:
                method = (rec.code_challenge_method or "plain").upper()
                if not code_verifier:
                    return 400, {"error": "invalid_grant", "error_description": "missing code_verifier"}
                if method == "S256":
                    if not _ct_eq(_pkce_s256(code_verifier), rec.code_challenge):
                        return 400, {"error": "invalid_grant", "error_description": "PKCE mismatch"}
                elif method == "PLAIN":
                    if not _ct_eq(code_verifier, rec.code_challenge):
                        return 400, {"error": "invalid_grant", "error_description": "PKCE mismatch"}
                else:
                    return 400, {"error": "invalid_grant", "error_description": "unsupported code_challenge_method"}
            rec.used = True
            persona = DEFAULT_PERSONAS[rec.persona_id]
            priv_pem = self._private_pem
            kid = self._active_kid

        now = int(time.time())
        tid = persona.tid_override or self.tenant
        claims = {
            "iss": issuer,
            "aud": self.client_id,
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
            "nonce": rec.nonce,
            "sub": persona.sub,
            "oid": persona.oid,
            "tid": tid,
            "email": persona.email,
            "preferred_username": persona.email,
            "name": persona.name,
            "xms_edov": persona.xms_edov,
            "groups": list(persona.groups),
        }
        id_token = jwt.encode(claims, priv_pem, algorithm="RS256", headers={"kid": kid})
        access_token = f"toko_mock_at_{secrets.token_urlsafe(16)}"

        with self._lock:
            self.issued_tokens.append(
                {
                    "personaId": persona.id,
                    "email": persona.email,
                    "oid": persona.oid,
                    "tid": tid,
                    "kid": kid,
                    "xms_edov": persona.xms_edov,
                    "iat": now,
                }
            )
            self.issued_tokens = self.issued_tokens[-50:]

        return 200, {
            "token_type": "Bearer",
            "expires_in": 3600,
            "id_token": id_token,
            "access_token": access_token,
            "scope": "openid profile email",
        }


def build_oidc_router(oidc: MockEntraOidc) -> APIRouter:
    router = APIRouter(prefix="/oidc/{tenant}")

    def _check_tenant(tenant: str) -> JSONResponse | None:
        if tenant.lower() != oidc.tenant:
            return JSONResponse({"error": "invalid_tenant"}, status_code=404)
        return None

    @router.get("/v2.0/.well-known/openid-configuration")
    async def discovery(tenant: str, request: Request):
        err = _check_tenant(tenant)
        if err:
            return err
        base = f"{str(request.base_url).rstrip('/')}/oidc/{oidc.tenant}"
        return {
            "issuer": oidc.issuer(request),
            "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
            "token_endpoint": f"{base}/oauth2/v2.0/token",
            "jwks_uri": f"{base}/discovery/v2.0/keys",
            "response_types_supported": ["code"],
            "subject_types_supported": ["pairwise"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
        }

    @router.get("/discovery/v2.0/keys")
    async def jwks_endpoint(tenant: str):
        err = _check_tenant(tenant)
        if err:
            return err
        return oidc.jwks()

    @router.get("/oauth2/v2.0/authorize")
    async def authorize_get(
        tenant: str,
        client_id: str = Query(...),
        redirect_uri: str = Query(...),
        state: str = Query(""),
        nonce: str = Query(""),
        code_challenge: str | None = Query(None),
        code_challenge_method: str | None = Query(None),
        persona: str | None = Query(None),
    ):
        err = _check_tenant(tenant)
        if err:
            return err
        if client_id != oidc.client_id:
            return JSONResponse({"error": "unauthorized_client"}, status_code=400)

        chosen = persona or oidc.auto_approve_persona()
        if chosen and chosen in DEFAULT_PERSONAS:
            code = oidc.issue_code(chosen, client_id, redirect_uri, nonce, code_challenge, code_challenge_method)
            sep = "&" if "?" in redirect_uri else "?"
            qs = urllib.parse.urlencode({"code": code, "state": state})
            return RedirectResponse(url=f"{redirect_uri}{sep}{qs}", status_code=302)

        cards = []
        for p in DEFAULT_PERSONAS.values():
            q = urllib.parse.urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "state": state,
                    "nonce": nonce,
                    "code_challenge": code_challenge or "",
                    "code_challenge_method": code_challenge_method or "",
                    "persona": p.id,
                }
            )
            badge = "negative" if not p.xms_edov or p.tid_override else "ok"
            badge_bg = "#fee2e2" if badge == "negative" else "#dcfce7"
            badge_fg = "#991b1b" if badge == "negative" else "#166534"
            cards.append(
                f"""<a class="card" href="?{html.escape(q)}">
                  <div class="row"><strong>{html.escape(p.name)}</strong>
                  <span class="pill" style="background:{badge_bg};color:{badge_fg}">{html.escape(p.id)}</span></div>
                  <div class="sub">{html.escape(p.email)} · groups: {html.escape(', '.join(p.groups) or 'none')}</div>
                  <div class="desc">{html.escape(p.description)}</div>
                </a>"""
            )
        page = f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><title>Mock Microsoft Entra ID — 東光電気工事</title>
        <style>
          body{{font-family:system-ui,-apple-system,sans-serif;background:#f3f4f6;margin:0;padding:40px 16px;color:#111827}}
          .box{{max-width:620px;margin:0 auto;background:#fff;border-radius:12px;padding:28px;box-shadow:0 4px 20px rgba(0,0,0,.08)}}
          h1{{font-size:18px;margin:0 0 6px}} p{{color:#6b7280;font-size:13px;margin:0 0 18px}}
          .card{{display:block;border:1px solid #e5e7eb;border-radius:8px;padding:12px 14px;margin-bottom:10px;text-decoration:none;color:inherit}}
          .card:hover{{border-color:#2563eb;background:#eff6ff}}
          .row{{display:flex;justify-content:space-between;align-items:center;gap:8px}}
          .pill{{font-size:11px;font-weight:600;padding:2px 8px;border-radius:999px}}
          .sub{{font-size:12px;color:#374151;margin-top:4px}} .desc{{font-size:11px;color:#6b7280;margin-top:2px}}
        </style></head><body><div class="box">
        <h1>Mock Microsoft Entra ID — 東光電気工事 (Local Sandbox)</h1>
        <p>Tenant: <code>{html.escape(oidc.tenant)}</code> · Client: <code>{html.escape(oidc.client_id)}</code></p>
        {''.join(cards)}
        </div></body></html>"""
        return HTMLResponse(page)

    @router.post("/oauth2/v2.0/token")
    async def token_post(
        tenant: str,
        request: Request,
        grant_type: str = Form(""),
        code: str = Form(""),
        redirect_uri: str = Form(""),
        client_id: str = Form(""),
        client_secret: str = Form(""),
        code_verifier: str | None = Form(None),
    ):
        err = _check_tenant(tenant)
        if err:
            return err
        status, body = oidc.exchange_code(
            grant_type=grant_type,
            code=code,
            redirect_uri=redirect_uri,
            client_id=client_id,
            client_secret=client_secret,
            code_verifier=code_verifier,
            issuer=oidc.issuer(request),
        )
        return JSONResponse(body, status_code=status)

    return router
