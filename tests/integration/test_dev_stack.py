"""End-to-end checks for the stack described by `docker-compose-development.yml`.

Each test answers one question of the form "does X still work together with Y?":

    source -> RabbitMQ -> sink                    (the actual MetricQ data path)
    source -> RabbitMQ -> db-hta -> history       (persistence + history RPC)
    source -> RabbitMQ -> combinator -> sink      (transformers)
    manager + CouchDB                             (config / metadata RPCs)
    HTTP frontends                                (wizard, webview, codex, grafana)

They intentionally use the public client library (`metricq` from PyPI) rather than
poking at RabbitMQ directly, so a client/manager protocol mismatch shows up here.
"""

from __future__ import annotations

import asyncio
import math

import metricq
import pytest

from conftest import AMQP_URL, RABBITMQ_API, basic_auth_header, compose_containers, eventually, http_get, service_present

# Containers that are *supposed* to be gone once the stack is up.
ONESHOT_SERVICES = {"couchdb-setup", "rustfs-bucket"}
# Startup is noisy by design (see README): services come up before RabbitMQ / the manager
# and restart until those are ready.  So the number of restarts means nothing; what matters
# is that every service eventually *stays* up.  A crash loop never reaches this uptime.
STABLE_UPTIME_SECONDS = 20


# --------------------------------------------------------------------------- containers


async def test_all_containers_are_up_and_not_crash_looping():
    async def stable() -> bool:
        containers = compose_containers()
        assert containers, "no containers found for the compose project - is the stack running?"

        problems = []
        for c in containers:
            if c["service"] in ONESHOT_SERVICES:
                if c["status"] != "exited" or c["exit_code"] != 0:
                    problems.append(f"{c['service']}: expected a clean exit, is {c['status']} (exit {c['exit_code']})")
            elif c["status"] != "running":
                problems.append(f"{c['service']}: {c['status']} (last exit code {c['exit_code']}, {c['restarts']} restarts)")
            elif c["uptime"] < STABLE_UPTIME_SECONDS:
                problems.append(f"{c['service']}: up for only {c['uptime']:.0f}s ({c['restarts']} restarts so far)")
        assert not problems, "\n" + "\n".join(problems)
        return True

    await eventually(stable, timeout=120, interval=5, what="every container to be running stably")


# --------------------------------------------------------------------------- manager


async def test_manager_serves_metadata_for_registered_sources():
    """Sources declare their metrics to the manager, which stores them in CouchDB."""

    # source (service)           -> a regex that must match at least one declared metric
    expected = {
        "metricq-source-dummy": r"^dummy\.source$",
        "metricq-source-rabbitmq": r"^metricq\.rabbitmq\.",
        "metricq-source-sysinfo": r"^localhost\.",
        "metricq-source-snmp": r"^example\.snmp\.",
        "db-hta-s3-dummy": r"^dummy\.source\.hta-s3$",
    }
    if service_present("metricq-combinator"):
        expected["metricq-combinator"] = r"^metricq\.rabbitmq\.data\.exchange\.metricq\.publish_in\.rate$"

    async def declared() -> bool:
        missing = []
        async with metricq.Client(token="it-probe", url=AMQP_URL) as client:
            for service, selector in expected.items():
                if not await client.get_metrics(selector, metadata=False, timeout=15):
                    missing.append(service)
        assert not missing, f"no metrics declared by: {', '.join(missing)}"
        return True

    await eventually(declared, timeout=90, what="all sources to declare their metrics at the manager")


# --------------------------------------------------------------------------- data path


@pytest.mark.slow
async def test_dummy_source_to_sink(collect_datapoints):
    """C++ metricq-source-dummy -> RabbitMQ -> Python sink."""
    got = await collect_datapoints(["dummy.source"], count=5, timeout=90)
    values = [v for _, v in got["dummy.source"]]
    assert all(math.isfinite(v) for v in values), values


@pytest.mark.slow
async def test_rabbitmq_source_to_sink(collect_datapoints):
    """Python metricq-source-rabbitmq -> sink. Also proves the RabbitMQ management API is scraped."""
    metric = "metricq.rabbitmq.data.exchange.metricq_data.publish_in.rate"
    got = await collect_datapoints([metric], count=2, timeout=120)
    assert all(math.isfinite(v) for _, v in got[metric])


@pytest.mark.slow
async def test_sysinfo_source_to_sink(collect_datapoints):
    """metricq-source-sysinfo -> sink. (Was crash-looping because it had no network.)"""
    got = await collect_datapoints(["localhost.cpu.usage"], count=2, timeout=120)
    assert all(0 <= v <= 100 * 1024 for _, v in got["localhost.cpu.usage"])


@pytest.mark.slow
async def test_combinator_produces_derived_metric(collect_datapoints):
    """Go gombinator subscribes to two metrics and publishes their sum as a third.

    The example combinator sums the publish rates of the `metricq.data` and the
    `metricq.history` exchange.  RabbitMQ reports no rate for an exchange nobody has
    published to, so this test creates some history traffic itself; otherwise the
    result would depend on someone having opened Grafana in the meantime.
    """
    if not service_present("metricq-combinator"):
        pytest.skip("metricq-combinator is in the `gombinator` compose profile, which is not enabled (COMPOSE_PROFILES=gombinator)")
    metric = "metricq.rabbitmq.data.exchange.metricq.publish_in.rate"

    async def generate_history_traffic() -> None:
        async with metricq.HistoryClient(token="it-history", url=AMQP_URL, client_version="integration-test") as client:
            while True:
                now = metricq.Timestamp.now()
                try:
                    await client.history_data_request(
                        "dummy.source",
                        start_time=now - metricq.Timedelta.from_s(60),
                        end_time=now,
                        interval_max=metricq.Timedelta.from_s(10),
                        timeout=5,
                    )
                except Exception:  # noqa: BLE001 - we only care that the request was published
                    pass
                await asyncio.sleep(1)

    traffic = asyncio.create_task(generate_history_traffic())
    try:
        got = await collect_datapoints([metric], count=2, timeout=150)
    finally:
        traffic.cancel()
        await asyncio.gather(traffic, return_exceptions=True)
    assert all(math.isfinite(v) for _, v in got[metric])


# --------------------------------------------------------------------------- persistence


@pytest.mark.slow
@pytest.mark.parametrize(
    "database, metric",
    [
        ("db-hta (file based, C++)", "dummy.source"),
        ("db-hta-s3 (Go, RustFS)", "dummy.source.hta-s3"),
    ],
)
async def test_database_stores_and_serves_history(database, metric):
    """source -> database -> HistoryClient.  Exercises the history exchange and the db's config."""

    async def has_history() -> bool:
        async with metricq.HistoryClient(token="it-history", url=AMQP_URL) as client:
            now = metricq.Timestamp.now()
            response = await client.history_data_request(
                metric,
                start_time=now - metricq.Timedelta.from_s(300),
                end_time=now,
                interval_max=metricq.Timedelta.from_s(10),
                timeout=20,
            )
            return len(response) > 0

    await eventually(has_history, timeout=180, interval=5, what=f"{database} to return history for {metric}")


# --------------------------------------------------------------------------- HTTP frontends


@pytest.mark.parametrize(
    "name, url, expect",
    [
        ("rabbitmq management API", f"{RABBITMQ_API}/overview", "rabbitmq_version"),
        ("wizard backend", "http://127.0.0.1:8000/api/metrics", None),
        ("wizard frontend", "http://127.0.0.1:3000/", "<html"),
        ("webview", "http://127.0.0.1:3002/webview/", "<html"),
        ("webview2", "http://127.0.0.1:3004/", "<html"),
        ("metricq-grafana", "http://127.0.0.1:4000/", None),
        ("grafana", "http://127.0.0.1:3001/api/health", '"database": "ok"'),
    ],
)
async def test_http_frontend_answers(name, url, expect):
    async def answers() -> bool:
        status, body = await http_get(url)
        assert status == 200, f"{name}: HTTP {status} from {url}"
        if expect:
            assert expect.lower() in body.lower(), f"{name}: {expect!r} not in response from {url}"
        return True

    await eventually(answers, timeout=90, interval=3, what=name)


async def test_grafana_metricq_datasource_is_healthy():
    """The MetricQ datasource plugin loads, connects to the network and answers its health check."""
    import aiohttp

    async def healthy() -> bool:
        async with aiohttp.ClientSession(headers=basic_auth_header("admin", "admin"), timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.get("http://127.0.0.1:3001/api/datasources") as r:
                assert r.status == 200, f"HTTP {r.status} listing datasources"
                sources = [d for d in await r.json() if d["type"] == "metricq-metricq-datasource"]
            assert sources, "no metricq datasource provisioned (is the plugin loading? unsigned plugins allowed?)"
            async with s.get(f"http://127.0.0.1:3001/api/datasources/uid/{sources[0]['uid']}/health") as r:
                body = await r.json()
                assert r.status == 200 and body.get("status") == "OK", body
        return True

    await eventually(healthy, timeout=90, what="grafana metricq datasource health")
