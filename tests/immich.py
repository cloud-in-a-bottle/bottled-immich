"""Helpers for talking to Immich the way its clients do."""

import base64
import hashlib
import secrets
import struct
import zlib
from urllib.parse import parse_qs, urlsplit

import requests
from openhost_test_harness import OpenhostStack

MOBILE_REDIRECT = "app.immich:///oauth-callback"


def start_sign_in(stack: OpenhostStack, redirect_uri: str = MOBILE_REDIRECT) -> tuple[str, str, str]:
    """Begin an OAuth sign-in as the mobile app does. Returns (authorization URL, state, PKCE verifier)."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    response = requests.post(
        f"{stack.url}/api/oauth/authorize",
        json={"redirectUri": redirect_uri, "state": state, "codeChallenge": challenge},
        timeout=30,
    )
    assert response.status_code == 201, f"{response.status_code}: {response.text[:500]}\n{stack.app_logs()[-3000:]}"
    return response.json()["url"], state, verifier


def finish_sign_in(stack: OpenhostStack, callback_url: str, state: str, verifier: str) -> requests.Response:
    return requests.post(
        f"{stack.url}/api/oauth/callback",
        json={"url": callback_url, "state": state, "codeVerifier": verifier},
        timeout=30,
    )


def owner_api(stack: OpenhostStack) -> requests.Session:
    """An Immich session for the owner that, like the mobile app's, carries no Cloud in a Bottle cookie."""
    url, state, verifier = start_sign_in(stack)
    redirect = stack.owner_session.get(url, allow_redirects=False, timeout=30)
    assert redirect.status_code == 302, f"{redirect.status_code}: {redirect.text[:500]}"
    location = redirect.headers["Location"]
    assert location.startswith(MOBILE_REDIRECT) and parse_qs(urlsplit(location).query)["state"] == [state], location
    login = finish_sign_in(stack, location, state, verifier)
    assert login.status_code == 201, f"{login.status_code}: {login.text[:500]}\n{stack.app_logs()[-3000:]}"
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {login.json()['accessToken']}"
    return session


def make_png() -> bytes:
    """A small PNG that is different every time, since Immich refuses duplicates."""
    size, color = 64, secrets.token_bytes(3)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    pixels = zlib.compress((b"\0" + color * size) * size)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def upload_photo(stack: OpenhostStack, api: requests.Session, content: bytes) -> str:
    response = api.post(
        f"{stack.url}/api/assets",
        data={"fileCreatedAt": "2024-05-01T10:00:00Z", "fileModifiedAt": "2024-05-01T10:00:00Z"},
        files={"assetData": ("photo.png", content, "image/png")},
        timeout=60,
    )
    assert response.status_code == 201, f"{response.status_code}: {response.text[:500]}"
    return str(response.json()["id"])
