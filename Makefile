.PHONY: check test run

check:
	python3 -m py_compile app/*.py tests/*.py
	python3 -m unittest discover tests

test:
	python3 -m unittest discover tests

run:
	uvicorn app.main:app --reload --port 8000
