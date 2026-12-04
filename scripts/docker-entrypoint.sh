#!/bin/sh
set -e

DATA_ROOT="${AUDIXA_DATA_DIR:-/data}"
mkdir -p "${DATA_ROOT}" "${DATA_ROOT}/uploads" "${DATA_ROOT}/processed" "${DATA_ROOT}/models" "${DATA_ROOT}/cache"

if [ "$(id -u)" = "0" ]; then
  chown -R appuser:appuser "${DATA_ROOT}"
  exec gosu appuser "$@"
fi

exec "$@"
