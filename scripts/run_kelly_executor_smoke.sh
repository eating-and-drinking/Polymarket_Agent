#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export TEST_DATABASE_URL="${TEST_DATABASE_URL:-postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/payglancer_test}"
export EXECUTOR_DB_URL="${EXECUTOR_DB_URL:-$TEST_DATABASE_URL}"
export EXECUTOR_INTERNAL_API_KEY="${EXECUTOR_INTERNAL_API_KEY:-executor-internal-key-change-in-production}"
export KELLY_CALLBACK_API_KEY="${KELLY_CALLBACK_API_KEY:-shared-callback-key}"
export KELLY_BASE_URL="${KELLY_BASE_URL:-http://kelly.test}"

pytest \
  tests/integration/test_kelly_executor_split_smoke.py \
  tests/integration/test_kelly_executor_client_roundtrip.py \
  executor/tests/test_live_app_db_integration.py \
  executor/tests/test_db_integration.py \
  -q
