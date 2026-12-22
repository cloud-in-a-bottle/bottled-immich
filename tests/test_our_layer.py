import subprocess
import time
from urllib.parse import urlsplit

import requests
from openhost_test_harness import OpenhostStack
from playwright.sync_api import Page, expect

from immich import MOBILE_REDIRECT, finish_sign_in, make_png, owner_api, start_sign_in, upload_photo


def _assert_sent_to_router_login(stack: OpenhostStack, url: str) -> None:
    response = requests.get(url, headers={"Accept": "text/html"}, allow_redirects=False, timeout=30)
    location = urlsplit(response.headers.get("Location", ""))
    assert (location.netloc, location.path) == (urlsplit(stack.router_url).netloc, "/login"), (
        f"anonymous GET {url}: {response.status_code} Location={response.headers.get('Location')!r}"
    )


def test_owner_lands_in_the_timeline(stack: OpenhostStack, page: Page) -> None:
    """Opening the app signs the owner in, past Immich's login form and welcome screens, with live updates working."""
    frames: list[str] = []
    page.on("websocket", lambda ws: ws.on("framereceived", lambda frame: frames.append(str(frame))))
    stack.playwright_login(page)
    page.goto(f"{stack.url}/")
    page.wait_for_url(f"{stack.url}/photos", timeout=60_000)
    expect(page.get_by_role("link", name="Photos").first).to_be_visible(timeout=30_000)
    deadline = time.monotonic() + 15
    while not any("on_server_version" in frame for frame in frames):
        assert time.monotonic() < deadline, f"no live updates over the websocket: {frames}"
        page.wait_for_timeout(200)


def test_mobile_app_signs_in_as_the_owner(stack: OpenhostStack) -> None:
    """The mobile app finds the server and signs in through the browser, then works without the owner's cookie."""
    well_known = requests.get(f"{stack.url}/.well-known/immich", allow_redirects=False, timeout=30)
    assert well_known.json() == {"api": {"endpoint": "/api"}}
    me = owner_api(stack).get(f"{stack.url}/api/users/me", timeout=30).json()
    assert (me["email"], me["isAdmin"], me["name"]) == ("owner@openhost.local", True, stack.owner_username), me


def test_anonymous_visitors_get_nothing_private(stack: OpenhostStack) -> None:
    for path in ("/", "/photos", "/auth/login", "/admin/users", "/_oidc/token"):
        _assert_sent_to_router_login(stack, f"{stack.url}{path}")
    # A sign-in started by a stranger stops at the router's login, even when they claim to be the owner.
    url, _, _ = start_sign_in(stack)
    _assert_sent_to_router_login(stack, url)
    forged = requests.get(url, headers={"X-OpenHost-Is-Owner": "true"}, allow_redirects=False, timeout=30)
    assert "code=" not in forged.headers.get("Location", ""), forged.headers

    for path in ("/api/users/me", "/api/admin/users", "/api/albums"):
        assert requests.get(f"{stack.url}{path}", timeout=30).status_code == 401, path
    credentials = {"email": "stranger@example.com", "password": "password", "name": "stranger"}
    sign_up = requests.post(f"{stack.url}/api/auth/admin-sign-up", json=credentials, timeout=30)
    assert sign_up.status_code == 400, f"{sign_up.status_code}: {sign_up.text[:300]}"
    login = requests.post(f"{stack.url}/api/auth/login", json=credentials, timeout=30)
    assert (login.status_code, "disabled" in login.text) == (401, True), f"{login.status_code}: {login.text[:300]}"


def test_sign_in_cannot_be_hijacked(stack: OpenhostStack) -> None:
    """A link crafted by an attacker can't send the owner's code elsewhere, and a leaked code is useless on its own."""
    url, _, _ = start_sign_in(stack, "https://attacker.example/")
    response = stack.owner_session.get(url, allow_redirects=False, timeout=30)
    assert (response.status_code, response.headers.get("Location")) == (400, None)

    url, state, verifier = start_sign_in(stack)
    callback = stack.owner_session.get(url, allow_redirects=False, timeout=30).headers["Location"]
    assert finish_sign_in(stack, callback, state, "a" * 64).status_code >= 400
    # The failed attempt used the code up.
    assert finish_sign_in(stack, callback, state, verifier).status_code >= 400
    assert callback.startswith(MOBILE_REDIRECT)


def test_share_link_opens_for_guests(stack: OpenhostStack, page: Page) -> None:
    """Share links carry the app's public URL, and a visitor who isn't signed in anywhere sees the photo."""
    api = owner_api(stack)
    content = make_png()
    asset_id = upload_photo(stack, api, content)
    link = api.post(
        f"{stack.url}/api/shared-links", json={"type": "INDIVIDUAL", "assetIds": [asset_id]}, timeout=30
    ).json()
    config = api.get(f"{stack.url}/api/server/config", timeout=30).json()
    assert config["externalDomain"] == stack.url

    original = f"{stack.url}/api/assets/{asset_id}/original"
    assert requests.get(original, params={"key": link["key"]}, timeout=30).content == content
    assert requests.get(original, timeout=30).status_code == 401

    # Wait for the thumbnail, which the page shows.
    thumbnail = f"{stack.url}/api/assets/{asset_id}/thumbnail"
    deadline = time.monotonic() + 60
    while requests.get(thumbnail, params={"key": link["key"]}, timeout=30).status_code != 200:
        assert time.monotonic() < deadline, f"no thumbnail:\n{stack.app_logs()[-5000:]}"
        time.sleep(1)

    blocked: list[str] = []
    page.on("response", lambda r: blocked.append(r.url) if "/login" in r.headers.get("location", "") else None)
    page.goto(f"{stack.url}/share/{link['key']}")
    photo = page.locator(f"img[src*='{asset_id}']").first
    expect(photo).to_be_visible(timeout=30_000)
    assert photo.evaluate("img => img.complete && img.naturalWidth > 0")
    assert not blocked, f"the share page needs files that aren't public: {blocked}"


def test_photos_and_sign_in_survive_a_restart(stack: OpenhostStack) -> None:
    """Photos go to the archive tier, the database to app data, and both are still there after a restart."""
    api = owner_api(stack)
    content = make_png()
    asset_id = upload_photo(stack, api, content)
    assert (stack.data_dir / "postgres-19").is_dir()
    assert not (stack.data_dir / "photos").exists()
    find = 'find "$OPENHOST_APP_ARCHIVE_DIR/photos/upload" -name "*.png"'
    stored = subprocess.run(
        ["podman", "exec", stack.container_name, "sh", "-c", find], check=True, capture_output=True, text=True
    )
    assert stored.stdout.strip(), "the photo isn't in the archive tier"

    subprocess.run(["podman", "restart", stack.container_name], check=True, capture_output=True, timeout=120)
    deadline = time.monotonic() + 120
    while True:
        try:
            response = api.get(f"{stack.url}/api/assets/{asset_id}/original", timeout=30)
            if response.status_code == 200:
                break
        except requests.ConnectionError:
            pass
        assert time.monotonic() < deadline, f"not back after a restart:\n{stack.app_logs()[-5000:]}"
        time.sleep(1)
    assert response.content == content
    assert (stack.temp_data_dir / "valkey" / "dump.rdb").exists(), "queued jobs were lost in the restart"


UPGRADE_SCRIPT = r"""
set -euo pipefail
old=/usr/lib/postgresql/14/bin; new=/usr/lib/postgresql/19/bin
mkdir -p /data/app; install -d -o postgres -g postgres -m 700 /data/app/postgres; cd /tmp
as() { s6-setuidgid postgres "$@"; }
as $old/initdb -D /data/app/postgres --auth=trust --data-checksums --encoding=UTF8 --no-locale
as $old/pg_ctl -D /data/app/postgres -w -l /tmp/old.log -o "-k /tmp -c shared_preload_libraries=vchord.so" start
as psql -h /tmp -v ON_ERROR_STOP=1 -c "CREATE ROLE immich LOGIN SUPERUSER" -c "CREATE DATABASE immich OWNER immich"
as psql -h /tmp -d immich -v ON_ERROR_STOP=1 -c "CREATE EXTENSION vchord CASCADE" \
    -c "CREATE TABLE photo (name text, embedding vector(3))" -c "INSERT INTO photo VALUES ('cat', '[1,2,3]')" \
    -c "CREATE INDEX photo_index ON photo USING vchordrq (embedding vector_cosine_ops)"
as $old/pg_ctl -D /data/app/postgres -w -m fast stop
# Twice, as on two boots.
prepare-postgres.sh /data/app; prepare-postgres.sh /data/app
as $new/pg_ctl -D /data/app/postgres-19 -w -l /tmp/new.log start
echo "RESULT $(as psql -h 127.0.0.1 -U immich -Atc "SELECT name, embedding, current_setting('server_version_num')::int / 10000 FROM photo")"
test -s /data/app/postgres-14.bak/PG_VERSION
"""


def test_postgres_14_database_is_upgraded(stack: OpenhostStack) -> None:
    """Installs from before 1.0.0 have a Postgres 14 database, which must come through the upgrade with its data."""
    image = subprocess.run(
        ["podman", "inspect", "--format", "{{.Image}}", stack.container_name],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    result = subprocess.run(
        ["podman", "run", "--rm", "-e", "PATH=/command:/usr/local/bin:/usr/bin:/bin", "--entrypoint", "bash", image]
        + ["-c", UPGRADE_SCRIPT],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0 and "RESULT cat|[1,2,3]|19" in result.stdout, result.stdout[-3000:] + result.stderr
