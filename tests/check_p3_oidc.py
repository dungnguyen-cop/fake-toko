"""Phase 3 tests: Mock Microsoft Entra ID (OIDC v2.0, PKCE S256, RS256 JWKS, rotation, negative personas)."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import jwt
from jwt.algorithms import RSAAlgorithm

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests._server import http_json, run_server  # noqa: E402

TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT_ID = "aitoko-local-oidc"
CLIENT_SECRET = "aitoko-local-oidc-secret"
REDIRECT_URI = "http://localhost:4340/api/v1/auth/oauth/microsoft/callback"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_location(url: str) -> str:
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(url, timeout=10)
        raise AssertionError("expected redirect")
    except urllib.error.HTTPError as e:
        return e.headers["Location"]


def _post_form(url: str, form: dict[str, str]) -> tuple[int, dict]:
    data = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class TestMockEntraOidc(unittest.TestCase):
    def test_oidc_pkce_jwks_rotation_and_negative_personas(self) -> None:
        with run_server() as (base, _):
            # 1. Discovery
            st, disc = http_json(f"{base}/oidc/{TENANT}/v2.0/.well-known/openid-configuration")
            self.assertEqual(st, 200)
            self.assertIn(f"/{TENANT}/", disc["issuer"])

            # 2. Pin persona hq_data_admin & perform Authorization Code + PKCE S256
            st, _ = http_json(f"{base}/_control/oidc/auto_approve", method="POST", body={"persona_id": "hq_data_admin"})
            self.assertEqual(st, 200)

            verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
            qs = urllib.parse.urlencode(
                {
                    "client_id": CLIENT_ID,
                    "redirect_uri": REDIRECT_URI,
                    "state": "st-1",
                    "nonce": "nonce-123",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
            loc = _get_location(f"{base}/oidc/{TENANT}/oauth2/v2.0/authorize?{qs}")
            code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)["code"][0]

            # Wrong PKCE verifier rejected
            bad_st, bad_body = _post_form(
                disc["token_endpoint"],
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "code_verifier": "wrong-verifier",
                },
            )
            self.assertEqual(bad_st, 400)
            self.assertEqual(bad_body["error"], "invalid_grant")

            # Correct verifier succeeds
            ok_st, tok = _post_form(
                disc["token_endpoint"],
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "code_verifier": verifier,
                },
            )
            self.assertEqual(ok_st, 200)
            id_token = tok["id_token"]

            # Verify RS256 signature via JWKS
            _, jwks = http_json(disc["jwks_uri"])
            header = jwt.get_unverified_header(id_token)
            jwk = [k for k in jwks["keys"] if k["kid"] == header["kid"]][0]
            pub_key = RSAAlgorithm.from_jwk(json.dumps(jwk))
            claims = jwt.decode(id_token, key=pub_key, algorithms=["RS256"], audience=CLIENT_ID, issuer=disc["issuer"])
            self.assertEqual(claims["nonce"], "nonce-123")
            self.assertEqual(claims["tid"], TENANT)
            self.assertTrue(claims["xms_edov"])
            self.assertEqual(claims["groups"], ["toko-hq-admin"])
            old_kid = header["kid"]

            # Code reuse rejected
            reuse_st, reuse_body = _post_form(
                disc["token_endpoint"],
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "code_verifier": verifier,
                },
            )
            self.assertEqual(reuse_st, 400)
            self.assertEqual(reuse_body["error"], "invalid_grant")

            # 3. Rotate JWKS key -> new kid issued
            st, rot = http_json(f"{base}/_control/oidc/auto_approve", method="POST", body={"rotate_key": True})
            self.assertEqual(st, 200)
            self.assertNotEqual(rot["activeKid"], old_kid)

            # 4. Negative personas
            for pid, check in [
                ("neg_unverified_domain", lambda c: self.assertFalse(c["xms_edov"])),
                ("neg_foreign_tenant", lambda c: self.assertNotEqual(c["tid"], TENANT)),
            ]:
                http_json(f"{base}/_control/oidc/auto_approve", method="POST", body={"persona_id": pid})
                loc2 = _get_location(f"{base}/oidc/{TENANT}/oauth2/v2.0/authorize?{qs}")
                code2 = urllib.parse.parse_qs(urllib.parse.urlparse(loc2).query)["code"][0]
                st2, tok2 = _post_form(
                    disc["token_endpoint"],
                    {
                        "grant_type": "authorization_code",
                        "code": code2,
                        "redirect_uri": REDIRECT_URI,
                        "client_id": CLIENT_ID,
                        "client_secret": CLIENT_SECRET,
                        "code_verifier": verifier,
                    },
                )
                self.assertEqual(st2, 200)
                check(jwt.decode(tok2["id_token"], options={"verify_signature": False}))


if __name__ == "__main__":
    unittest.main()
