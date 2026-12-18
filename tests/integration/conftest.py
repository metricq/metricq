"""Fixtures for the MetricQ dev-stack integration tests.

The suite does not start anything itself.  It expects `docker-compose-development.yml`
to be up (see `run.sh` and `.github/workflows/integration.yml`) and talks to it
the way a user would: through the published ports on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, TypeVar
from urllib.parse import unquote, urlsplit, urlunsplit

import aiohttp
import metricq
import pytest
import pytest_asyncio

AMQP_URL = os.environ.get("METRICQ_URL", "amqp://admin:admin@127.0.0.1/")
COUCHDB_URL = os.environ.get("COUCHDB_URL", "http://admin:admin@127.0.0.1:5984")
RABBITMQ_API = os.environ.get("RABBITMQ_API_URL", "http://admin:admin@127.0.0.1:15672/api")
COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "metricq-it")

# Tokens used by the test clients.  They need a document in the CouchDB `config`
# database, otherwise the manager refuses to register them.
TEST_TOKENS = ("it-sink", "it-history", "it-probe")

# How long the whole stack may take to come up.  The first start of the dev
# setup is known to be noisy (services start before RabbitMQ / the manager and
# restart a few times), so this is deliberately generous.
STARTUP_TIMEOUT = float(os.environ.get("IT_STARTUP_TIMEOUT", "240"))

T = TypeVar("T")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "slow: waits for data to pass through several components")


async def eventually(
    check: Callable[[], Awaitable[T]],
    *,
    timeout: float,
    interval: float = 3.0,
    what: str = "condition",
) -> T:
    """Retry `check` until it returns something truthy, or fail with the last error.

    `check` may raise; the exception is remembered and re-raised on timeout so the
    test output tells you *why* it never became true, not just that it didn't.
    """
    deadline = time.monotonic() + timeout
    last_error: BaseException | None = None
    while True:
        try:
            result = await check()
            if result:
                return result
            last_error = None
        except (asyncio.CancelledError, KeyboardInterrupt):
            raise
        except Exception as exc:  # noqa: BLE001 - we really want to retry on anything
            last_error = exc
        if time.monotonic() >= deadline:
            detail = f": {last_error!r}" if last_error else " (check kept returning a falsy value)"
            raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}{detail}")
        await asyncio.sleep(interval)


def basic_auth_header(login: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{login}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def split_credentials(url: str) -> tuple[str, dict[str, str]]:
    """`http://user:pw@host/x` -> (`http://host/x`, Authorization header)."""
    parsed = urlsplit(url)
    if not parsed.username:
        return url, {}
    host = parsed.hostname + (f":{parsed.port}" if parsed.port else "")
    clean = urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))
    return clean, basic_auth_header(unquote(parsed.username), unquote(parsed.password or ""))


async def http_get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 10) -> tuple[int, str]:
    url, creds = split_credentials(url)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        async with session.get(url, headers={**creds, **(headers or {})}) as response:
            return response.status, await response.text()


async def couchdb_put(path: str, body: dict[str, Any]) -> int:
    url, creds = split_credentials(f"{COUCHDB_URL}/{path}")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        async with session.put(url, data=json.dumps(body), headers={**creds, "Content-Type": "application/json"}) as response:
            return response.status


def _uptime_seconds(started_at: str) -> float:
    # Docker prints nanoseconds ("2026-12-11T16:40:12.123456789Z"); datetime wants microseconds.
    head, _, frac = started_at.rstrip("Z").partition(".")
    started = datetime.fromisoformat(f"{head}.{frac[:6]:0<6}").replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - started).total_seconds()


def compose_containers() -> list[dict[str, Any]]:
    """State of every container of the compose project, via `docker inspect`."""
    ids = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={COMPOSE_PROJECT}"],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    if not ids:
        return []
    inspected = json.loads(
        subprocess.run(["docker", "inspect", *ids], check=True, capture_output=True, text=True).stdout
    )
    return [
        {
            "service": c["Config"]["Labels"].get("com.docker.compose.service", c["Name"]),
            "status": c["State"]["Status"],
            "exit_code": c["State"]["ExitCode"],
            "restarts": c["RestartCount"],
            "uptime": _uptime_seconds(c["State"]["StartedAt"]),
        }
        for c in inspected
    ]


def service_present(service: str) -> bool:
    """Whether the compose project has a container of this service (profiles may leave some out)."""
    return any(c["service"] == service for c in compose_containers())


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def stack() -> None:
    """Block until the stack is usable; register the tokens of the test clients."""

    async def couchdb_ready() -> bool:
        status, _ = await http_get(f"{COUCHDB_URL}/config/_all_docs")
        return status == 200

    # `couchdb-setup` creates the `config` database; give it time.
    await eventually(couchdb_ready, timeout=STARTUP_TIMEOUT, what="CouchDB `config` database")

    for token in TEST_TOKENS:
        status = await couchdb_put(f"config/{token}", {})
        assert status in (201, 202, 409), f"could not create config/{token}: HTTP {status}"

    # A client that connects before the manager has declared its exchanges fails half way: its
    # connection and its exclusive RPC queue `<token>-rpc` already exist, and (with metricq-python
    # <= 6.0.0) stay open when the failure is raised from `async with`.  Retrying with the same
    # token then fails forever with `resource_locked`.  So do not even try before the exchanges
    # exist, and always stop the probe client again.
    async def exchanges_declared() -> bool:
        for exchange in ("metricq.broadcast", "metricq.management"):
            status, _ = await http_get(f"{RABBITMQ_API}/exchanges/%2F/{exchange}")
            assert status == 200, f"exchange {exchange}: HTTP {status}"
        return True

    await eventually(exchanges_declared, timeout=STARTUP_TIMEOUT, what="the manager to declare its exchanges")

    async def manager_ready() -> bool:
        client = metricq.Client(token="it-probe", url=AMQP_URL)
        try:
            await client.connect()
            await client.get_metrics("^metricq\\.", metadata=False, timeout=10)
        finally:
            await client.stop(silent=True)
        return True

    await eventually(manager_ready, timeout=STARTUP_TIMEOUT, what="metricq-manager to answer RPCs")


@pytest.fixture
def amqp_url() -> str:
    return AMQP_URL


class _Collector(metricq.Sink):
    """A sink that remembers what it received."""

    def __init__(self, metrics: list[str], *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._wanted = metrics
        self.received: dict[str, list[tuple[metricq.Timestamp, float]]] = {m: [] for m in metrics}
        self.changed = asyncio.Event()

    async def connect(self) -> None:
        await super().connect()
        await self.subscribe(self._wanted)

    async def on_data(self, metric: str, timestamp: metricq.Timestamp, value: float) -> None:
        self.received.setdefault(metric, []).append((timestamp, value))
        self.changed.set()


@pytest.fixture
def collect_datapoints(amqp_url: str):
    """Subscribe to metrics and wait until each delivered at least `count` points."""

    async def collect(metrics: list[str], *, count: int = 2, timeout: float = 120) -> dict[str, list[tuple[metricq.Timestamp, float]]]:
        async with _Collector(metrics, token="it-sink", url=amqp_url, client_version="integration-test") as sink:
            deadline = time.monotonic() + timeout
            while not all(len(sink.received[m]) >= count for m in metrics):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    got = {m: len(sink.received[m]) for m in metrics}
                    raise AssertionError(f"timed out after {timeout:.0f}s; wanted >= {count} datapoints per metric, got {got}")
                sink.changed.clear()
                try:
                    await asyncio.wait_for(sink.changed.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    pass
            return {m: list(sink.received[m]) for m in metrics}

    return collect
