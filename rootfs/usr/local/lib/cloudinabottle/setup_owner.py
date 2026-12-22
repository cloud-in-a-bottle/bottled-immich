"""Creates the owner's Immich account on first boot and skips Immich's welcome screens.

Signs in the way the mobile app does, through the OIDC bridge, then marks onboarding as done over Immich's API.
"""

import base64
import hashlib
import json
import os
import secrets
import urllib.request
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit

IMMICH = f"http://127.0.0.1:{os.environ['SERVER_PORT']}/api"
BRIDGE = "http://127.0.0.1:9000"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def api(method: str, path: str, body: object = None, token: str = "") -> dict[str, Any]:
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(IMMICH + path, data, headers, method=method), timeout=60) as r:
        response: dict[str, Any] = json.loads(r.read() or "{}")
        return response


def authorize_as_owner(url: str) -> str:
    """Follow Immich's authorization URL as the owner's browser would, returning where the bridge redirects."""
    parts = urlsplit(url)
    request = urllib.request.Request(f"{BRIDGE}{parts.path}?{parts.query}", headers={"X-OpenHost-Is-Owner": "true"})
    try:
        urllib.request.build_opener(NoRedirect).open(request, timeout=10)
    except HTTPError as response:
        if response.code == 302:
            return response.headers["Location"]
        raise
    raise RuntimeError("the OIDC bridge didn't redirect")


def main() -> None:
    if api("GET", "/server/config")["isOnboarded"]:
        return
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    redirect_uri = f"{os.environ['PUBLIC_URL']}/auth/login"
    start = api("POST", "/oauth/authorize", {"redirectUri": redirect_uri, "state": state, "codeChallenge": challenge})
    callback = authorize_as_owner(start["url"])
    login = api("POST", "/oauth/callback", {"url": callback, "state": state, "codeVerifier": verifier})
    token = login["accessToken"]
    api("PUT", "/users/me/onboarding", {"isOnboarded": True}, token)
    api("POST", "/system-metadata/admin-onboarding", {"isOnboarded": True}, token)
    api("POST", "/auth/logout", token=token)
    print("[setup-owner] created the owner's account")


if __name__ == "__main__":
    main()
