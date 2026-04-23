#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

set -a
source executor/.env
set +a

exec uvicorn executor.main:app --host "${EXECUTOR_HOST}" --port "${EXECUTOR_PORT}"
