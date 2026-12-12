#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
utm_port="${1:-8876}"
printf 'UTM preview: http://127.0.0.1:%s/\n' "$utm_port"
exec python3 -m http.server "$utm_port" --bind 127.0.0.1
