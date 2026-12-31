#!/usr/bin/env bash
# Atlas 开发服务管理（本机部署 + frp 隧道）：start / stop / status
# 前置：var/frp/frpc.toml 存在（含 frps 令牌，已 gitignore）；PostgreSQL 容器 atlas-postgres 已启动。
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
API_PORT=8090
PUBLIC_ORIGIN="https://ziya.naturedao.tech"

is_running() { pgrep -f "$1" > /dev/null 2>&1; }

case "${1:-help}" in
  start)
    cd "$REPO_DIR"
    mkdir -p var
    if ! is_running "uvicorn apps.api.main:app"; then
      setsid nohup env PUBLIC_ORIGIN="$PUBLIC_ORIGIN" uv run uvicorn apps.api.main:app --host 127.0.0.1 --port "$API_PORT" > var/atlas-api.log 2>&1 < /dev/null &
      echo "API 已启动：http://127.0.0.1:$API_PORT（日志 var/atlas-api.log）"
    fi
    if ! is_running "apps.worker.worker"; then
      # W20 增补：调研查询 LLM 关键词化改写（对话路径 w20-chat 内置，无需开关）
      setsid nohup env ATLAS_RESEARCH_QUERY_REWRITE=1 uv run python -m apps.worker.worker >> var/atlas-worker.log 2>&1 < /dev/null &
      echo "Worker 已启动（常驻循环，日志 var/atlas-worker.log）"
    fi
    # A06 修复：调度 Worker 纳入开发服务管理（常驻循环，15s 扫描间隔）
    if ! is_running "apps.scheduler.worker"; then
      setsid nohup uv run python -m apps.scheduler.worker --interval 15 >> var/atlas-scheduler.log 2>&1 < /dev/null &
      echo "Scheduler 已启动（常驻循环，日志 var/atlas-scheduler.log）"
    fi
    if ! is_running "frpc -c $REPO_DIR/var/frp/frpc.toml"; then
      setsid nohup /opt/frp/frpc -c "$REPO_DIR/var/frp/frpc.toml" > var/frpc.log 2>&1 < /dev/null &
      echo "frpc 隧道已启动（日志 var/frpc.log）"
    fi
    ;;
  stop)
    pkill -f "uvicorn apps.api.main:app" 2>/dev/null && echo "API 已停止" || echo "API 未在运行"
    pkill -f "apps.worker.worker" 2>/dev/null && echo "Worker 已停止" || echo "Worker 未在运行"
    pkill -f "apps.scheduler.worker" 2>/dev/null && echo "Scheduler 已停止" || echo "Scheduler 未在运行"
    pkill -f "frpc -c $REPO_DIR/var/frp/frpc.toml" 2>/dev/null && echo "frpc 已停止" || echo "frpc 未在运行"
    ;;
  status)
    is_running "uvicorn apps.api.main:app" && echo "API：运行中" || echo "API：未运行"
    is_running "apps.worker.worker" && echo "Worker：运行中" || echo "Worker：未运行"
    is_running "apps.scheduler.worker" && echo "Scheduler：运行中" || echo "Scheduler：未运行"
    is_running "frpc -c $REPO_DIR/var/frp/frpc.toml" && echo "frpc：运行中" || echo "frpc：未运行"
    curl -s -m 3 "http://127.0.0.1:$API_PORT/livez" && echo "（本机探针正常）" || true
    ;;
  *)
    echo "用法：$0 {start|stop|status}"
    ;;
esac
