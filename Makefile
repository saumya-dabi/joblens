PY ?= .venv/bin/python
PORT ?= 8710

.PHONY: venv check lint test fmt migrate run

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
