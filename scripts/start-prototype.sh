#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

: "${TRAIL_PORT:=4180}"
: "${DEEPSEEK_MODEL:=deepseek-v4.1-flash}"
: "${TRAIL_DEFAULT_MODEL:=deepseek-v4.1-flash}"

export TRAIL_PORT
export DEEPSEEK_MODEL
export TRAIL_DEFAULT_MODEL

exec python3 server/app.py
