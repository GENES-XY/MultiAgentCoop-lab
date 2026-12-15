#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
exec "${PYTHON:-python3}" -m coop_lab.workbench serve --port "${PORT:-8766}" --root "${DATA_ROOT:-outputs/coop-lab}"
