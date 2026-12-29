# Contributing

Bug reports and pull requests are welcome.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
python -m pytest
ruff check .
```

- Add a test that fails without your change.
- A new finding needs a row in the README table and a test on each side of its threshold.
- Never add real execution plans: they can carry table names, literals and parameter
  values. Use synthetic plans.
- The tool never connects to a database or executes SQL.
