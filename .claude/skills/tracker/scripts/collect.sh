#!/usr/bin/env bash
# Совместимость с ранее опубликованной командой запуска.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 -I "$here/collect.py" "$@"
