.PHONY: install dev up down logs format-check lint typecheck test test-integration test-e2e contracts-check build verify compose-check create-admin

install:
	pnpm install --frozen-lockfile=false
	uv sync --all-packages --all-groups

dev:
	pnpm dev

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f --tail=200

format-check:
	pnpm format:check
	uv run ruff format --check apps/agent-api/src apps/agent-api/tests apps/agent-worker/src apps/agent-worker/tests

lint:
	pnpm lint
	uv run ruff check apps/agent-api/src apps/agent-api/tests apps/agent-worker/src apps/agent-worker/tests

typecheck:
	pnpm typecheck
	uv run mypy

test:
	pnpm test
	uv run pytest -m "not integration"

test-integration:
	uv run pytest -m integration

test-e2e:
	pnpm test:e2e

contracts-check:
	pnpm contracts:check

build:
	pnpm build
	docker compose build

compose-check:
	docker compose config --quiet

verify: format-check lint typecheck test contracts-check compose-check build

create-admin:
	@test -n "$$ADMIN_PASSWORD" || (echo "请先设置 ADMIN_PASSWORD（至少12位）"; exit 1)
	docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username $${ADMIN_USERNAME:-admin}
