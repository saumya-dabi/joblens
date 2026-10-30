PY ?= .venv/bin/python
PORT ?= 8710

.PHONY: venv check lint test fmt migrate run ext-test scorecard

venv:
	/usr/bin/python3.12 -m venv .venv
	$(PY) -m pip install -q -U pip
	$(PY) -m pip install -q -r requirements.txt
	$(PY) -m pip install -q -e . --no-deps

check: lint test

lint:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .

fmt:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

test:
	$(PY) -m pytest

migrate:
	$(PY) -m joblens.cli migrate

run:
	$(PY) -m joblens.cli serve --port $(PORT)

# Browser-extension parser fixture tests (Node's built-in runner + linkedom). Not part of `check` because `npm ci`
# needs the network; `make test` still runs them through tests/test_extension_parsers.py once node_modules exists.
ext-test:
	@test -d extension/node_modules/linkedom || npm ci --prefix extension --no-audit --no-fund
	node --test extension/test/*.test.js

# P9 judge: measure scorecard rows S1-S13 (~15-25 min, hits the public URL) and write evals/SCORECARD.md +
# evals/scorecard.json. `make scorecard ROWS=S1,S12` re-measures some rows; BASE_URL overrides the public URL.
scorecard:
	$(PY) scripts/scorecard.py $(if $(ROWS),--rows $(ROWS)) $(if $(BASE_URL),--base-url $(BASE_URL))
