.PHONY: bootstrap lint typecheck test-unit test-integration postgres-up \
    contract-check test-migration test-e2e eval-offline smoke-staging backup-verify ci \
    secret-scan web-install web-typecheck web-test web-build web-gen-types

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

test-migration: postgres-up
	$(UV) run pytest tests/integration/test_migrations.py -q

secret-scan:
	bash scripts/ci-secret-scan.sh

contract-check:
	$(UV) run python scripts/dump_openapi.py --check

test-e2e:
	@echo "test-e2e: 未落地 —— W12 Playwright 落地后实现" >&2
	@exit 1

web-install:
	cd apps/web && npm install --registry $(NPM_REGISTRY)

web-typecheck:
	@test -d apps/web/node_modules || $(MAKE) web-install
	cd apps/web && npx tsc --noEmit

web-test:
	@test -d apps/web/node_modules || $(MAKE) web-install
	cd apps/web && npx vitest run

web-build:
	@test -d apps/web/node_modules || $(MAKE) web-install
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

# 序列遵循 Atlas-03 §7：锁文件复现（bootstrap/npm ci）→ 静态检查与密钥扫描 → 单元测试 →
# 空库迁移和升级测试 → 契约检查 → 模拟端到端（web-test，MSW 组件级）→ 集成测试全量。
# 真实浏览器 E2E（test-e2e）、评测（eval-offline）、预发冒烟（smoke-staging）、
# 备份校验（backup-verify）门禁未落地前保持退出非零，不纳入本序列。
ci: secret-scan lint typecheck test-unit test-migration test-integration contract-check \
	web-typecheck web-test web-build
	@echo "CI 本地序列通过（真实浏览器 E2E/评测/冒烟/备份门禁待对应阶段落地）"
