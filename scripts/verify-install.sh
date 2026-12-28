#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/wheelhouse"
python3 -m pip wheel --no-deps --no-build-isolation -w "$tmp/wheelhouse" .
set -- "$tmp"/wheelhouse/*.whl
test -f "$1"
python3 -m venv "$tmp/venv"
"$tmp/venv/bin/python" -m pip install --no-index --no-deps "$1"
cd "$tmp"
"$tmp/venv/bin/sqlopt" --version
"$tmp/venv/bin/sqlopt" demo --format json > "$tmp/demo.json"
python3 -c "import json; m=json.load(open('$tmp/demo.json')); assert m['verified'] and m['deterministic']; print('installed demo verified:', m['report_sha256'][:16])"
plan=$($tmp/venv/bin/python -c "import sql_optimizer_toolkit as m; from pathlib import Path; print(Path(m.__file__).parent / 'demo/plans/orders_baseline.sqlplan')")
cp "$plan" "$tmp/orders_baseline.sqlplan"
"$tmp/venv/bin/sqlopt" analyze "$tmp/orders_baseline.sqlplan" --format json > "$tmp/report.json"
python3 -c "import json; r=json.load(open('$tmp/report.json')); assert r['schema']=='sqlopt.report/v1'; print('installed analyze OK:', r['summary']['high'], 'high findings')"
echo "clean install OK"
