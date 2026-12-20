.PHONY: install test coverage lint typecheck up down migrate backfill collect probe rules prune-raw check-cycle cycle backtest run demo keepalive weekly-report

install:
	uv sync

test:
	uv run pytest

# The tests, with a coverage table and the report files CI publishes (#48).
coverage:
	uv run pytest --cov --cov-report=term:skip-covered --cov-report=xml --cov-report=markdown:coverage.md

lint:
	uv run ruff check src tests scripts
	uv run ruff format --check src tests scripts

typecheck:
	uv run mypy

# Returns once every service answers. --build, so the simulator runs this code.
up:
	docker compose up -d --build --wait --wait-timeout 180

down:
	docker compose down

migrate:
	uv run alembic upgrade head
	uv run monitor seed-prices
	uv run monitor load-budgets
	uv run monitor set-grafana-password

backfill:
	uv run monitor backfill

collect:
	uv run monitor collect --provider $(or $(PROVIDER),all) --days $(or $(DAYS),2)

probe:
	uv run monitor probe

rules:
	uv run monitor rules

prune-raw:
	uv run monitor prune-raw

check-cycle:
	uv run monitor check-cycle

# One full cycle: collect, probe, evaluate rules, then prune old raw payloads.
cycle: collect probe rules prune-raw

# Runs every scenario and 30 clean days, about 25 minutes on 8 cores (#46). SEED defaults to
# report_seed in backtest.yaml; ARGS=--write updates docs/alert-eval.md.
backtest:
	uv run python -m monitor.backtest $(if $(SEED),--seed $(SEED)) $(ARGS)

run:
	uv run monitor run

# Everything from a fresh clone: start, migrate, run one cycle, print where to look.
# Collects a week, the dashboards' default range (#47).
demo:
	$(MAKE) up
	$(MAKE) migrate
	$(MAKE) cycle DAYS=6
	@echo
	@echo "The demo is ready."
	@echo "  Grafana:        http://localhost:3000/d/overview"
	@echo "  Simulator:      http://localhost:8001/docs"
	@echo "  Postgres:       localhost:55434"
	@echo "  Control plane:  http://127.0.0.1:8002/docs, once you run 'make run'"
	@echo "Run 'make down' to stop."

keepalive:
	uv run scripts/keepalive.py

weekly-report:
	uv run scripts/weekly_report.py
