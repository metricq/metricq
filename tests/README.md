# Integration tests

`tests/integration` tests the **dev stack** — exactly `docker-compose-development.yml`,
nothing special-cased for CI — end to end:

| Question                                                 | Test                                      |
| -------------------------------------------------------- | ----------------------------------------- |
| Is anything crash-looping / exited?                      | `test_all_containers_are_up_…`            |
| Do sources register with the manager (CouchDB config)?   | `test_manager_serves_metadata_…`          |
| C++ source → RabbitMQ → Python sink                      | `test_dummy_source_to_sink`               |
| Python rabbitmq / sysinfo source → sink                  | `test_rabbitmq_…`, `test_sysinfo_…`       |
| Go combinator derives a metric (profile `gombinator`)    | `test_combinator_produces_derived_metric` |
| source → db-hta / db-hta-s3 → history request            | `test_database_stores_and_serves_history` |
| Wizard, webview(2), Grafana + its MetricQ datasource     | `test_http_…`, `test_grafana_…`           |
| SNMP / HTTP / Modbus / BACnet / IPMI source reads a device and publishes real values | `test_source_reads_its_device_…` |

## Protocol sources and their fake devices

`tests/integration/sources/compose.yml` is an overlay (`run.sh` and the CI workflow use it, `SOURCES=0`
leaves it out) that adds one source per protocol and a **fake device** for it. The sources are the
published `:edge` images, configured through CouchDB like everywhere else; the fakes live next to the overlay:

| Source                  | Fake device                                              | Metrics (`smoke.<protocol>.…`)                      |
| ----------------------- | -------------------------------------------------------- | --------------------------------------------------- |
| `metricq-source-snmp`   | snmpsim agent on 161/udp (SNMP v2c)                      | a growing counter and two constants                 |
| `metricq-source-http`   | small stdlib HTTP server (JSON, basic auth, cookie)      | request counter, wall clock, per login type         |
| `metricq-source-modbus` | stdlib Modbus/TCP server (float32 registers)             | two constants, a counter, a sawtooth                |
| `metricq-source-bacpypes` | bacpypes3 BACnet/IP device (unicast, no Who-Is)        | a constant, a counter, a sine wave, a ramp (`smoke.bacpypes.…`) |
| `metricq-source-bacnet` (older, bacpypes 0.18) | the same BACnet device                | the same four, named after the objects (`smoke.bacnet.…`) |
| `metricq-source-ipmi`   | OpenIPMI `ipmi_sim` BMC (RMCP+, FreeIPMI talks to it)    | CPU temperature sawtooth, fan and power constants   |

`test_sources.py` does not stop at "a datapoint arrived": every metric is either a constant with a
known value or has to change, and NaN fails. A source that cannot decode what it read publishes
NaN, so that is the failure to look for.

Things a fake has to respect, found the hard way:

- The sources address the device by name; the fake must exist when the configuration arrives
  (`depends_on`). The BACnet source resolves the name only once.
- `metricq-source-bacnet` (bacpypes 0.18) takes IP addresses only, no host names, so the BACnet fake and
  that source get fixed addresses in a network of their own (`bacnet-fixed`, 172.28.250.0/24). Its
  `devices` keys must be spelled the way bacpypes prints the address, without the port 47808; with the
  port every result is silently dropped. The device and each object need a `description`.
- `metricq-source-snmp` always uses port 161, `metricq-source-http` cannot take a port in the host
  string (80), `metricq-source-modbus` and BACnet take one.
- The sources' READMEs lag behind the images (BACnet needs `bacnetIdentifier`/`bacnetName`, HTTP's
  `insecure` is a JSON boolean). The tests follow the `:edge` images.

The combinator image is not public, so its service sits in the `gombinator` compose profile and
the test is *skipped* (with that reason) unless you run with `COMPOSE_PROFILES=gombinator`.

The tests use the released `metricq` client from PyPI on purpose: a client/manager
protocol mismatch is one of the things this should catch.

## Run it locally

```
tests/integration/run.sh            # up --build, test, down -v
KEEP_STACK=1 tests/integration/run.sh   # keep the stack afterwards
NO_UP=1 tests/integration/run.sh -k history   # against a stack that is already running
SOURCES=0 tests/integration/run.sh      # without the protocol sources and their fakes
```

It uses its own compose project (`metricq-it`), so your volumes from the normal
`docker compose -f docker-compose-development.yml up` are not touched — but the ports
are the same, so stop that stack first. On failure, logs of all containers end up in
`integration-logs/`.

## In CI

`.github/workflows/integration.yml` runs the same thing

- **every night** (03:23 UTC) – this is the one that catches rot. If it is red,
  an issue labelled `nightly-integration` is opened; it closes itself when the
  next nightly run is green,
- on pushes to `master` and on pull requests that touch the compose files / `docker/` / the tests,
- on demand (`workflow_dispatch`, optionally with a different `metricq-python` pip spec),
- and can be called from other repos:

```yaml
jobs:
  integration:
    uses: metricq/metricq/.github/workflows/integration.yml@master
    with:
      metricq-python: git+https://github.com/metricq/metricq-python@${{ github.sha }}
```

### Why the old setup kept dying

- GitHub **disables scheduled workflows after 60 days without repository activity**. The
  previous workflows were in state `disabled_inactivity`, and a push trigger dispatched
  them, so every push failed. The nightly job now calls the "enable workflow" API each
  night. This is best effort — if the nightly run ever stops showing up, check
  *Actions → Integration (dev stack)* for a "disabled" banner.
- Images built `FROM debian:bullseye` stop being installable once Debian archives it.
- `docker-compose` (v1) and `actions/*@v3` are gone from the runners.

### Sibling checkouts

The compose file uses the published `db-hta-s3` image but mounts its config and dashboards
from `../metricq-db-hta-s3`, just like on a developer machine. The workflow clones that repo
next to the checkout; the CI therefore tests its default branch (which is also what the
`:edge` image is built from).

### Private images

`ghcr.io/metricq/metricq-gombinator:edge` is not public (hence the compose profile). To also
run the combinator test in CI, grant this repository read access under the package's
*Manage Actions access* settings and set `COMPOSE_PROFILES=gombinator` in the workflow;
otherwise the "Pull prebuilt images" step would fail with `denied`.

> If `docker compose up` says `denied` for a *public* `ghcr.io/metricq/…` image, your local
> `docker login ghcr.io` has expired – it makes ghcr reject even anonymous-readable images.
> `docker logout ghcr.io` fixes that.
