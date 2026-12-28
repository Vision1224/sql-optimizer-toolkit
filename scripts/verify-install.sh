#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
tmp=$(cd "$tmp" && pwd)
trap 'rm -rf "$tmp"' EXIT
for name in $(env | cut -d= -f1 | grep '^PIP_'); do
    unset "$name"
done
unset PYTHONPATH
export PIP_CONFIG_FILE=/dev/null
export PIP_NO_INPUT=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
mkdir "$tmp/wheelhouse"
python3 -m pip wheel --no-index --disable-pip-version-check --no-deps --no-build-isolation -w "$tmp/wheelhouse" .
set -- "$tmp"/wheelhouse/*.whl
test -f "$1"
python3 -m venv "$tmp/venv"
"$tmp/venv/bin/python" -m pip install --no-index --disable-pip-version-check --no-deps "$1"
source=$(pwd)/sql_optimizer_toolkit
cd "$tmp"
"$tmp/venv/bin/python" -c 'import pathlib, sys, sql_optimizer_toolkit as m; module = pathlib.Path(m.__file__).resolve(); venv = pathlib.Path(sys.argv[1]).resolve(); source = pathlib.Path(sys.argv[2]).resolve(); assert module.is_relative_to(venv), f"package imported outside venv: {module}"; assert not module.is_relative_to(source), f"package imported from source tree: {module}"' "$tmp/venv" "$source"
"$tmp/venv/bin/sqlopt" --version
"$tmp/venv/bin/sqlopt" demo --format json > "$tmp/demo.json"
python3 -c 'import json, sys; m=json.load(open(sys.argv[1])); assert m["verified"] and m["deterministic"]; print("installed demo verified:", m["report_sha256"][:16])' "$tmp/demo.json"
plan=$("$tmp/venv/bin/python" -c "import sql_optimizer_toolkit as m; from pathlib import Path; print(Path(m.__file__).parent / 'demo/plans/orders_baseline.sqlplan')")
cp "$plan" "$tmp/orders_baseline.sqlplan"
"$tmp/venv/bin/sqlopt" analyze "$tmp/orders_baseline.sqlplan" --format json > "$tmp/report.json"
python3 -c 'import json, sys; r=json.load(open(sys.argv[1])); assert r["schema"]=="sqlopt.report/v1"; print("installed analyze OK:", r["summary"]["high"], "high findings")' "$tmp/report.json"
echo "clean install OK"
