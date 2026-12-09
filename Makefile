# Usage: make up && make install && make init && make app
AS_OF ?= $(shell date +%F)
-include .env
export

up:        ## start Postgres
	docker compose up -d --wait
install:   ## install the package + deps into the active venv
	pip install -r requirements.txt && pip install -e .
init:      ## (re)build schema, load synthetic data, score
	python -m ar_demo.cli init-db --as-of $(AS_OF)
top:
	python -m ar_demo.cli top --n 15
suggest:
	python -m ar_demo.cli suggest --n 5
app:
	streamlit run app/streamlit_app.py
csv:       ## export synthetic data to data/synthetic/*.csv
	python -m ar_demo.generator --as-of $(AS_OF)
test:
	pytest -q
down:
	docker compose down -v
.PHONY: up install init top suggest app csv test down
