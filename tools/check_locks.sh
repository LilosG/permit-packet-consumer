#!/usr/bin/env bash
# Fail when requirements.txt or requirements-dev.txt no longer match the .in files they are compiled from.
# Existing pins are kept as preferences, so only a real change to an .in file shows up as a difference.
set -euo pipefail
cd "$(dirname "$0")/.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp requirements.txt "$work/requirements.txt"
cp requirements-dev.txt "$work/requirements-dev.txt"
uv pip compile requirements.in -o "$work/requirements.txt" --python-version 3.12 -q \
  --custom-compile-command "uv pip compile requirements.in -o requirements.txt --python-version 3.12"
uv pip compile requirements-dev.in -c requirements.txt -o "$work/requirements-dev.txt" --python-version 3.12 -q \
  --custom-compile-command "uv pip compile requirements-dev.in -c requirements.txt -o requirements-dev.txt --python-version 3.12"
diff -u requirements.txt "$work/requirements.txt"
diff -u requirements-dev.txt "$work/requirements-dev.txt"
echo "lock files match their .in files"
