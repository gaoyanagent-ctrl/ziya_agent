.PHONY: bootstrap lint typecheck test-unit test-integration postgres-up \
    contract-check test-e2e eval-offline smoke-staging backup-verify ci \
    web-install web-typecheck web-test web-build web-gen-types

UV ?= uv
COMPOSE := docker compose -f deploy/docker-compose.yml
NPM_REGISTRY := https://registry.npmmirror.com

bootstrap:
	$(UV) sync

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

typecheck:
	$(UV) run mypy atlas apps

test-unit:
	$(UV) run pytest -m "not integration" -q

postgres-up:
	$(COMPOSE) up -d postgres
	@echo "等待 PostgreSQL 就绪..."
	@until $(COMPOSE) exec -T postgres pg_isready -U atlas -d atlas >/dev/null 2>&1; do sleep 1; done

test-integration: postgres-up
	$(UV) run pytest -m integration -q

contract-check:
	$(UV) run python scripts/dump_openapi.py --check

test-e2e:
	@echo "test-e2e: 未落地 —— W12 Playwright 落地后实现" >&2
	@exit 1

web-install:
	cd apps/web && npm install --registry $(NPM_REGISTRY)

web-typecheck:
	cd apps/web && npx tsc --noEmit

web-test:
	cd apps/web && npx vitest run

web-build:
	cd apps/web && npx vite build

web-gen-types:
	bash apps/web/scripts/gen-types.sh

eval-offline:
	@echo "eval-offline: 未落地 —— W13/Q06 评测集落地后实现" >&2
	@exit 1

smoke-staging:
	@echo "smoke-staging: 未落地 —— W13 部署落地后实现" >&2
	@exit 1

backup-verify:
	@echo "backup-verify: 未落地 —— W13 备份策略落地后实现" >&2
	@exit 1

ci: lint typecheck test-unit test-integration contract-check
	bash scripts/ci-secret-scan.sh
	@echo "CI 本地序列通过（前端门禁：make web-typecheck / web-test / web-build，W13 纳入流水线）"
