#!/usr/bin/env bash
# CI 密钥扫描：在受版本控制的文件中搜索高敏模式。
# 任何命中都使 CI 失败；样例与占位符（<...>、CHANGE_ME、/run/secrets/）不匹配这些模式。
set -euo pipefail
cd "$(dirname "$0")/.."

PATTERNS=(
  'kb_[A-Za-z0-9_-]{24,}'
  'Bearer [A-Za-z0-9_-]{24,}'
  'sk-[A-Za-z0-9]{20,}'
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'
  'postgres(ql)?://[^ ]*:[^ ]*:[^@]*@'
)

status=0
for pat in "${PATTERNS[@]}"; do
  if hits=$(git grep -lIE "$pat" -- . 2>/dev/null); then
    echo "密钥扫描命中（模式: $pat）:" >&2
    echo "$hits" >&2
    status=1
  fi
done
if [ "$status" -eq 0 ]; then
  echo "密钥扫描通过"
fi
exit "$status"
