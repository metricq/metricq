#!/usr/bin/env bash
# Bring up the dev stack (docker-compose-development.yml) in an isolated compose
# project, run the integration tests against it, and tear it down again.
#
#   tests/integration/run.sh              # build/pull, up, test, down
#   KEEP_STACK=1 tests/integration/run.sh # leave the stack running afterwards (for debugging)
#   NO_UP=1 tests/integration/run.sh      # test an already running stack
#   tests/integration/run.sh -k history   # extra args go to pytest
#
# The project name is `metricq-it`, so this never touches the volumes of your
# normal `docker compose -f docker-compose-development.yml up` (project `metricq`).
# The ports are the same though: stop your regular dev stack first.
set -euo pipefail

cd "$(dirname "$0")/../.."

export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-metricq-it}"
LOG_DIR="${LOG_DIR:-integration-logs}"
# The overlay adds one source per protocol and a fake device for each (tests/integration/sources).
# SOURCES=0 leaves them out: a lighter stack, and test_sources.py is skipped.
compose=(docker compose -f docker-compose-development.yml)
if [ "${SOURCES:-1}" != "0" ]; then
    compose+=(-f tests/integration/sources/compose.yml)
fi

if [ -z "${VIRTUAL_ENV:-}" ]; then
    venv=tests/integration/.venv
    if [ ! -x "$venv/bin/pytest" ]; then
        python3 -m venv "$venv"
        "$venv/bin/pip" install --quiet -r tests/integration/requirements.txt
    fi
    PATH="$PWD/$venv/bin:$PATH"
fi

dump_logs() {
    mkdir -p "$LOG_DIR"
    "${compose[@]}" ps -a >"$LOG_DIR/ps.txt" 2>&1 || true
    "${compose[@]}" logs --no-color --timestamps >"$LOG_DIR/compose.log" 2>&1 || true
    echo "logs written to $LOG_DIR/ (compose.log, ps.txt)" >&2
}

cleanup() {
    if [ "${KEEP_STACK:-0}" = "1" ]; then
        echo "KEEP_STACK=1: stack left running as project '$COMPOSE_PROJECT_NAME'" >&2
    else
        "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

if [ "${NO_UP:-0}" != "1" ]; then
    # --pull always: `up` alone keeps using whatever :edge image is in the local cache, which
    # may be months old and then tests something nobody runs anymore.  (If this fails with
    # `denied` for a public ghcr.io/metricq image, your `docker login ghcr.io` has expired:
    # `docker logout ghcr.io`.)
    "${compose[@]}" up --detach --build --pull always
fi

status=0
(cd tests/integration && pytest "$@") || status=$?

if [ "$status" -ne 0 ]; then
    dump_logs
fi
exit "$status"
