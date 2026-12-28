#!/bin/sh
# 从 OpenAPI 契约快照生成 TypeScript 类型（ADR-0004）。
# openapi-typescript 7 与 TypeScript 7 的 JS API 不兼容（ts.factory 缺失），
# 故在隔离临时目录用 typescript@5 执行生成；应用内仍使用 TypeScript 7。
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/../../.." && pwd)"
OATS="$(mktemp -d)"
trap 'rm -rf "$OATS"' EXIT
cd "$OATS"
npm init -y > /dev/null
npm install --registry https://registry.npmmirror.com -D typescript@5.9.3 openapi-typescript@7.13.0 > /dev/null
npx openapi-typescript "$REPO_DIR/docs/contracts/openapi.json" -o "$REPO_DIR/apps/web/src/api/schema.d.ts"
echo "类型已生成：apps/web/src/api/schema.d.ts"
