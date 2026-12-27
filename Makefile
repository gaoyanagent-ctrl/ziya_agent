.PHONY: bootstrap lint typecheck test-unit test-integration postgres-up \
    contract-check test-e2e eval-offline smoke-staging backup-verify ci

UV ?= uv
COMPOSE := docker compose -f deploy/docker-compose.yml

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
	@echo "contract-check: 未落地 —— W02 发布 OpenAPI 快照与生成客户端检查后实现" >&2
	@exit 1

test-e2e:
	@echo "test-e2e: 未落地 —— W12 Playwright 落地后实现" >&2
	@exit 1

eval-offline:
	@echo "eval-offline: 未落地 —— W13/Q06 评测集落地后实现" >&2
	@exit 1

smoke-staging:
	@echo "smoke-staging: 未落地 —— W13 部署落地后实现" >&2
	@exit 1

backup-verify:
	@echo "backup-verify: 未落地 —— W13 备份策略落地后实现" >&2
	@exit 1

ci: lint typecheck test-unit test-integration
	bash scripts/ci-secret-scan.sh
	@echo "CI 本地序列通过（契约/端到端门禁待 W02/W12 落地）"
