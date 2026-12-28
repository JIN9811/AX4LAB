#!/usr/bin/env bash
set -eu
exec "${PYTHON_BIN:-python3}" "$(dirname "$0")/start.py" workshop "$@"
