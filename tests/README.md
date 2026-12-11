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

The combinator image is not public, so its service sits in the `gombinator` compose profile and
the test is *skipped* (with that reason) unless you run with `COMPOSE_PROFILES=gombinator`.

The tests use the released `metricq` client from PyPI on purpose: a client/manager
protocol mismatch is one of the things this should catch.

## Run it locally

```
tests/integration/run.sh            # up --build, test, down -v
KEEP_STACK=1 tests/integration/run.sh   # keep the stack afterwards
NO_UP=1 tests/integration/run.sh -k history   # against a stack that is already running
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
