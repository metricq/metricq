"""Do the protocol sources really read something and publish it as values?

Every source below talks to a *fake device* of its own (see `sources/compose.yml`), for example
the SNMP source to an snmpsim agent, the IPMI source to an OpenIPMI BMC simulator.  A passing
test therefore means the whole chain works:

    fake device --(SNMP/HTTP/Modbus/BACnet/IPMI)--> source --> RabbitMQ --> sink

The tests check the *values*, not only that datapoints arrive: a source that cannot decode
what it read publishes NaN (the SNMP source did exactly that for a while), and one that keeps
publishing a stale number would not be noticed by "a datapoint arrived" either.  So each
metric is either a constant with a known value, or must change between datapoints.

The sources are only part of the stack if the overlay is used (tests/integration/run.sh
and the CI workflow do), otherwise these tests are skipped.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import metricq
import pytest

from conftest import AMQP_URL, eventually, service_present

# Datapoints to wait for per metric.  Changing values are only compared among themselves, so
# take a few: a fake that updates once per second may be sampled twice between two updates.
DATAPOINTS = 4


@dataclass(frozen=True)
class Constant:
    """A metric the fake device always reports with the same value."""

    value: float


@dataclass(frozen=True)
class Changing:
    """A metric whose value moves, so at least two distinct values are expected."""


@dataclass(frozen=True)
class WallClock:
    """A metric reporting the current time in seconds since the epoch."""


CHANGING = Changing()

SOURCES: dict[str, tuple[str, dict[str, object]]] = {
    # name: (compose service of the source, {metric: expectation})
    "snmp": (
        "smoke-source-snmp",
        {
            "smoke.snmp.fake.counter.changing": CHANGING,  # snmpsim: +5 per second
            "smoke.snmp.fake.gauge.static": Constant(1_000_000_000),
            "smoke.snmp.fake.counter.static": Constant(123_456),
        },
    ),
    "http": (
        "smoke-source-http",
        {
            "smoke.http.counter": CHANGING,  # the fake counts requests
            "smoke.http.time": WallClock(),
            "smoke.httpbasic.counter": CHANGING,  # login_type basic
            "smoke.httpcookie.counter": CHANGING,  # login_type cookie
        },
    ),
    "modbus": (
        "smoke-source-modbus",
        {
            "smoke.modbus.constant.a": Constant(42.5),
            "smoke.modbus.constant.b": Constant(-17.25),
            "smoke.modbus.counter": CHANGING,
            "smoke.modbus.sawtooth": CHANGING,
        },
    ),
    "bacpypes": (
        "smoke-source-bacpypes",
        {
            "smoke.bacpypes.temperature": Constant(21.5),
            "smoke.bacpypes.counter": CHANGING,
            "smoke.bacpypes.wave": CHANGING,
            "smoke.bacpypes.ramp": CHANGING,
        },
    ),
    # The older metricq-source-bacnet, named after the objects of the device.
    "bacnet": (
        "smoke-source-bacnet",
        {
            "smoke.bacnet.static-temperature": Constant(21.5),
            "smoke.bacnet.counter": CHANGING,
            "smoke.bacnet.wave": CHANGING,
            "smoke.bacnet.value-ramp": CHANGING,
        },
    ),
    "ipmi": (
        "smoke-source-ipmi",
        {
            "smoke.ipmi.cpu.temp": CHANGING,  # sawtooth 40..59 C
            "smoke.ipmi.fan1.speed": Constant(3000),
            "smoke.ipmi.power": Constant(200),
        },
    ),
}


@pytest.mark.slow
@pytest.mark.parametrize("protocol", SOURCES)
async def test_source_reads_its_device_and_publishes_values(protocol: str, collect_datapoints):
    service, expectations = SOURCES[protocol]
    if not service_present(service):
        pytest.skip(f"{service} is not part of the stack (overlay tests/integration/sources/compose.yml not used)")

    metrics = list(expectations)

    async def declared() -> bool:
        async with metricq.Client(token="it-probe", url=AMQP_URL) as client:
            known = set(await client.get_metrics(f"^smoke\\.{protocol}", metadata=False, timeout=15))
        missing = [m for m in metrics if m not in known]
        assert not missing, f"not declared by the source (does it get its configuration?): {missing}; declared: {sorted(known)}"
        return True

    await eventually(declared, timeout=120, interval=5, what=f"{service} to declare its metrics at the manager")

    got = await collect_datapoints(metrics, count=DATAPOINTS, timeout=150)

    problems = []
    for metric, expectation in expectations.items():
        values = [value for _, value in got[metric]]
        if not all(math.isfinite(v) for v in values):
            problems.append(f"{metric}: not a finite number: {values}")
        elif isinstance(expectation, Constant):
            if not all(v == pytest.approx(expectation.value) for v in values):
                problems.append(f"{metric}: expected the constant {expectation.value}, got {values}")
        elif isinstance(expectation, WallClock):
            if not all(abs(v - time.time()) < 300 for v in values):
                problems.append(f"{metric}: expected the current time (~{time.time():.0f}), got {values}")
        elif len(set(values)) < 2:
            problems.append(f"{metric}: expected a changing value, got {values}")
    assert not problems, f"{protocol} source published wrong values:\n  " + "\n  ".join(problems)
