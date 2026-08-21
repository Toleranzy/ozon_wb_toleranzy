.PHONY: sync test check preflight smoke-ozon smoke-wb smoke-telegram up down logs prod-up prod-down backup

sync:
	uv sync --dev --python 3.12

test:
	uv run pytest --cov=marketbot --cov-report=term-missing --cov-fail-under=80

check:
	uv run ruff check .
	uv run mypy src

preflight:
	uv run python -m marketbot.preflight

smoke-ozon:
	uv run python -m marketbot.ozon_smoke

smoke-wb:
	uv run python -m marketbot.wb_smoke

smoke-telegram:
	uv run python -m marketbot.telegram_smoke

up:
	cp -n .env.example .env
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs --follow worker api mock-marketplace mock-ozon

prod-up:
	docker compose --env-file .env.production -f compose.production.yaml up --build -d

prod-down:
	docker compose --env-file .env.production -f compose.production.yaml down

backup:
	sh scripts/backup.sh
