#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "[pre-push] 1/2 Checking dependency locks..."
./tools/check_locks.sh

echo "[pre-push] 2/2 Running fast structural, alignment, state-matrix & title-block gates..."
.venv/bin/python -m pytest -q -n auto \
  tests/test_property_alignment.py \
  tests/test_states_and_matrix.py \
  tests/test_title_block.py \
  tests/test_jurisdictions.py
