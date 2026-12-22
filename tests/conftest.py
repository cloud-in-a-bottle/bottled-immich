import time
from collections.abc import Iterator

import pytest
import requests
from openhost_test_harness import OpenhostStack


@pytest.fixture(scope="session")
def stack() -> Iterator[OpenhostStack]:
    """Builds the Dockerfile and deploys the app through the real router; returns once Immich is up.

    The router marks the app running as soon as nginx answers with its "starting" page, before Immich is ready.
    """
    with OpenhostStack() as s:
        deadline = time.monotonic() + 180
        while requests.get(f"{s.url}/api/server/ping", timeout=30).status_code != 200:
            assert time.monotonic() < deadline, f"Immich didn't start:\n{s.app_logs()[-8000:]}"
            time.sleep(2)
        yield s
