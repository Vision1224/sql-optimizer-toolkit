#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
python3 -m venv --system-site-packages "$tmp/venv"
"$tmp/venv/bin/pip" install --quiet --no-deps --no-build-isolation .
"$tmp/venv/bin/sqlopt" --version
"$tmp/venv/bin/sqlopt" demo --format json > "$tmp/demo.json"
python3 -c "import json; m=json.load(open('$tmp/demo.json')); assert m['verified'] and m['deterministic']; print('installed demo verified:', m['report_sha256'][:16])"
"$tmp/venv/bin/sqlopt" analyze sql_optimizer_toolkit/demo/plans/orders_baseline.sqlplan --format json > "$tmp/report.json"
python3 -c "import json; r=json.load(open('$tmp/report.json')); assert r['schema']=='sqlopt.report/v1'; print('installed analyze OK:', r['summary']['high'], 'high findings')"
echo "clean install OK"
