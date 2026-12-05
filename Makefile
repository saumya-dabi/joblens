PY ?= .venv/bin/python
PORT ?= 8710
# the interpreter `make venv` builds from (Python 3.12, DR-007)
PYTHON ?= python3.12

.PHONY: venv check lint test fmt migrate run ext-test ext-zip scorecard deploy

venv:
	$(PYTHON) -m venv .venv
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

# The browser-extension download that /connect links: joblens/web/static/extension/joblens-extension-<version>.zip,
# a deterministic zip of the allow-listed extension files. Rebuild and commit it after any change under extension/:
# tests/test_private_repo.py fails `make check` while the committed zip differs from a fresh build.
ext-zip:
	$(PY) scripts/build_extension_zip.py

# P9 judge: measure scorecard rows S1-S13 (~15-25 min, hits the public URL) and write evals/SCORECARD.md +
# evals/scorecard.json. `make scorecard ROWS=S1,S12` re-measures some rows; BASE_URL overrides the public URL.
scorecard:
	$(PY) scripts/scorecard.py $(if $(ROWS),--rows $(ROWS)) $(if $(BASE_URL),--base-url $(BASE_URL))

# Plan B (B5): deploy a pushed, `make check`-green commit to the EC2 host with a health gate and auto-rollback.
# Runs on the Oracle VM: `make deploy REF=<sha|branch>`. See scripts/deploy.sh.
deploy:
	$(if $(REF),,$(error usage: make deploy REF=<sha>))
	scripts/deploy.sh $(REF)
