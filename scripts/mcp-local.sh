#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="$PWD/backend"
# MP_API_TOKEN is intentionally supplied by the client environment, not loaded from .env.
exec .venv/bin/python -m mp.mcp_server
