"""Signs the Cloud in a Bottle owner in to Immich.

Immich only does single sign-on through OpenID Connect, so this is the smallest OIDC provider it accepts. The router
sets `X-OpenHost-Is-Owner: true` on requests from the signed-in owner (and strips it from everyone else's), which is
all the authentication there is.

It listens on loopback. nginx exposes only /_oidc/authorize, which isn't in the manifest's public_paths, so the router
sends anyone who isn't signed in to its login page first. Immich calls the rest directly.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

PUBLIC_URL = os.environ["PUBLIC_URL"]
ISSUER = os.environ["IMMICH_CONFIG_OAUTH_ISSUER_URL"]
CLIENT_ID = os.environ["IMMICH_CONFIG_OAUTH_CLIENT_ID"]
CLIENT_SECRET = os.environ["IMMICH_CONFIG_OAUTH_CLIENT_SECRET"]

# Where a code may be sent. Anything else would let a crafted link hand the owner's sign-in to another site.
REDIRECT_URIS = {
    f"{PUBLIC_URL}/auth/login",
    f"{PUBLIC_URL}/user-settings",
    "app.immich:///oauth-callback",
}
# Existing installs' accounts are linked to this address: changing it would create a second, empty account.
OWNER_EMAIL = "owner@openhost.local"
CODE_TTL_SECONDS = 60


@dataclass(frozen=True)
class Grant:
    expires: float
    redirect_uri: str
    challenge: str
    nonce: str


codes: dict[str, Grant] = {}
codes_lock = threading.Lock()


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def id_token(nonce: str) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": OWNER_EMAIL,
        "iat": now,
        "exp": now + 300,
        "email": OWNER_EMAIL,
        "email_verified": True,
        "name": os.environ.get("OPENHOST_OWNER_USERNAME") or "owner",
        "preferred_username": "owner",
        "immich_role": "admin",
    }
    if nonce:
        claims["nonce"] = nonce
    signed = ".".join(b64url(json.dumps(part).encode()) for part in ({"alg": "HS256", "typ": "JWT"}, claims))
    return f"{signed}.{b64url(hmac.digest(CLIENT_SECRET.encode(), signed.encode(), 'sha256'))}"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/_oidc/.well-known/openid-configuration":
            self.reply_json(
                200,
                {
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{PUBLIC_URL}/_oidc/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["HS256"],
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        elif url.path == "/_oidc/authorize":
            self.authorize({k: v[0] for k, v in parse_qs(url.query).items()})
        else:
            self.reply_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if urlsplit(self.path).path == "/_oidc/token":
            self.token({k: v[0] for k, v in parse_qs(body).items()})
        else:
            self.reply_json(404, {"error": "not_found"})

    def authorize(self, params: dict[str, str]) -> None:
        if self.headers.get("X-OpenHost-Is-Owner") != "true":
            self.reply_json(403, {"error": "access_denied"})
            return
        redirect_uri = params.get("redirect_uri", "")
        if (
            params.get("client_id") != CLIENT_ID
            or params.get("response_type") != "code"
            or params.get("code_challenge_method") != "S256"
            or not params.get("code_challenge")
            or redirect_uri not in REDIRECT_URIS
        ):
            self.reply_json(400, {"error": "invalid_request"})
            return
        code = secrets.token_urlsafe(32)
        now = time.monotonic()
        with codes_lock:
            for expired in [c for c, grant in codes.items() if grant.expires < now]:
                del codes[expired]
            codes[code] = Grant(
                expires=now + CODE_TTL_SECONDS,
                redirect_uri=redirect_uri,
                challenge=params["code_challenge"],
                nonce=params.get("nonce", ""),
            )
        self.send_response(302)
        self.send_header("Location", f"{redirect_uri}?{urlencode({'code': code, 'state': params.get('state', '')})}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def token(self, form: dict[str, str]) -> None:
        if form.get("client_id") != CLIENT_ID or not hmac.compare_digest(
            form.get("client_secret", "").encode(), CLIENT_SECRET.encode()
        ):
            self.reply_json(401, {"error": "invalid_client"})
            return
        with codes_lock:
            grant = codes.pop(form.get("code", ""), None)
        challenge = b64url(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
        if (
            form.get("grant_type") != "authorization_code"
            or grant is None
            or grant.expires < time.monotonic()
            or grant.redirect_uri != form.get("redirect_uri")
            or grant.challenge != challenge
        ):
            self.reply_json(400, {"error": "invalid_grant"})
            return
        # Immich takes everything it needs from the ID token and never uses the access token.
        self.reply_json(
            200,
            {
                "access_token": secrets.token_urlsafe(32),
                "token_type": "Bearer",
                "expires_in": 300,
                "id_token": id_token(grant.nonce),
            },
        )

    def reply_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Request lines carry codes, so they aren't logged."""


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9000), Handler).serve_forever()
