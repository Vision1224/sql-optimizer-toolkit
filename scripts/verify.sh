#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
python3 -m pytest
python3 -m ruff check sql_optimizer_toolkit tests
python3 -m sql_optimizer_toolkit demo --format json > /tmp/sqlopt-demo.json
python3 -c "import json; m=json.load(open('/tmp/sqlopt-demo.json')); assert m['verified'] and m['deterministic']; print('demo verified:', m['report_sha256'][:16])"
