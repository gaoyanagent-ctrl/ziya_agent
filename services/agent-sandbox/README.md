# Agent Sandbox · 独立代码执行服务

公网 API 根地址为 `https://sandbox.naturedao.tech`，本机为 `http://127.0.0.1:18781`。[接口文档](https://sandbox.naturedao.tech/docs) · [OpenAPI](https://sandbox.naturedao.tech/openapi.json) · [两个服务的入口和运维](../edge/README.md)

服务不依赖 Ziya、模型或数据库。单个任务对应一台全新的 KVM 虚拟机，运行结束即销毁。支持 Python 3.12 和 Node.js 22 单次脚本、辅助文件、输入输出及受限文件回收。只提供标准库和内置模块。未开放联网安装依赖、浏览器、宿主命令、长驻服务和交互式终端。Ziya 完整自动编程工作流属于单独的集成任务。

## 让一个新 Agent 调用

在运行服务的主机进入本目录，为每个 Agent 签发专属 Token。请勿共用搜索服务的 Token。

```bash
python3 tokens.py issue analyst
python3 tokens.py list
```

签发只显示密钥文件路径。默认位于 ~/.config/agent-sandbox/clients/analyst.token。由密钥存储交付给 Agent，配置 AGENT_SANDBOX_URL 和 AGENT_SANDBOX_TOKEN，或设置 AGENT_SANDBOX_TOKEN_FILE 指向令牌文件。不要在日志、命令历史和提示词中粘贴明文。沙箱不接收 Agent 的其他密钥。

```bash
export AGENT_SANDBOX_URL=https://sandbox.naturedao.tech
export AGENT_SANDBOX_TOKEN_FILE="$HOME/.config/agent-sandbox/clients/analyst.token"
printf 'Authorization: Bearer %s\n' "$(cat "$AGENT_SANDBOX_TOKEN_FILE")" |
  curl --fail-with-body --max-time 155 -sS -H @- -H 'Content-Type: application/json' \
  --data '{"language":"python","code":"print(sum(range(101)))","timeout":5}' \
  "$AGENT_SANDBOX_URL/v1/run"
```

也可直接复制 [client.py](client.py)，只依赖 Python 标准库。以下两种方式分别适用于立即执行和异步排队。

```python
import time
import client

result = client.run("node", "console.log(6 * 7)")
print(result["status"], result.get("stdout"))

job_id = client.submit(
    "python",
    "from pathlib import Path\nPath('answer.txt').write_text(Path('data.txt').read_text().upper())",
    files={"data.txt": "hello"},
    collect=["answer.txt"],
)
while client.status(job_id)["status"] in {"queued", "running"}:
    time.sleep(1)
print(client.collect(job_id))
```

## API 契约

业务请求使用 `Authorization: Bearer <Token>`。查询、取结果和取消必须用提交时的同一个凭据。其他凭据查询同一 ID 返回 404。不要将 Token 放入 URL。

| 方法 | 路径 | 语义 |
|---|---|---|
| POST | /v1/run | 无排队任务时同步运行，繁忙时 503 |
| POST | /v1/jobs | 异步提交，202 返回 job_id 和 status |
| GET | /v1/jobs/{job_id} | 查看执行状态 |
| GET | /v1/jobs/{job_id}/result | 取结果，未完成时 409 |
| DELETE | /v1/jobs/{job_id} | 取消排队或运行中的任务，已完成的结果保持不变 |
| GET | /livez、/readyz | 存活及 KVM 就绪探针 |

提交 JSON 的完整示例：

```json
{
  "language": "python",
  "code": "import sys\nprint(sys.argv[1], input())\nopen('out.txt','w').write('done')",
  "args": ["hello"],
  "stdin": "world",
  "files": {"data/example.txt": "example"},
  "collect": ["out.txt"],
  "timeout": 15
}
```

仅 language 和 code 必填。language 可选 python 或 node。code 最多 131072 字符；stdin 最多 65536 字符；args 最多 32 个，每个最多 2048 字符。files 最多 32 个 UTF-8 文件。文件名使用相对路径，禁止父目录、绝对路径、覆盖入口 main.py 或 main.js。整个请求上限 512 KiB。

状态包括 queued、running、succeeded、failed、timed_out、cancelled 和 error。HTTP 成功不保证代码成功，请检查 status、exit_code、stdout、stderr 和 output_limited。超时、取消或基础设施异常时部分字段可能缺失。artifacts 为相对路径到 Base64 内容的映射，最多 4 项，每项不超过 256 KiB。未找到、过大、符号链接等不合格文件不返回。将执行输出和文件视为不可信内容。

错误码包括 401 无效令牌、404 不存在或无权访问、409 尚未结束、413 请求过大、422 参数不合法、429 配额耗尽、503 繁忙或 KVM 不可用。单进程内存队列，无跨重启持久化和请求去重。同步请求断开后执行可能继续，长任务建议走异步接口。重启前先等待或取消现有任务。

## 资源和隔离

- 外层为无特权、只读文件系统的 API 容器，开放 /dev/kvm，未挂载 Docker socket。每次启动运行真实虚拟机自检。不支持 KVM 时不退回宿主执行。
- 每个任务在独立 QEMU microvm 内以 UID 1000 执行，无外部网卡、宿主目录或宿主磁盘。通过临时 initramfs 输入任务，串口回传结果。仅虚拟机可见的 /work 限 512 MiB，/tmp 限 64 MiB，与来宾系统共享 1 GiB 内存。
- 1 vCPU，最多 128 个用户进程，默认 15 秒，可设 1～120 秒。宿主额外预留 20 秒用于启动与回收。标准输出、标准错误及单个普通文件各限制 1 MiB。
- 全局同时运行一台虚拟机，最多 8 个运行及排队任务。每个 Token 最多 2 个未完成任务、每 60 秒提交 12 次。结果在内存中最多保留约 10 分钟，全局最多 32 条，容量不足会提前移除最早完成的记录。
- 只为受信任的 Agent 签发凭据。执行环境使用本机 KVM 及内核副本，仍需跟进宿主、来宾内核和 QEMU 的安全更新。不要把业务凭据放入提交代码或文件。

## 在另一台 x86-64 Linux 主机部署

需要 Docker Compose、KVM、Python 3、支持 initramfs、devtmpfs、tmpfs 和串口控制台的 Linux 内核。整个目录可独立复制。以非 root 的 Docker 管理账号执行。

```bash
./prepare.sh
python3 tokens.py issue first-agent
docker compose up -d --build
curl -fsS http://127.0.0.1:18781/readyz
docker compose ps
```

prepare.sh 从 /boot 复制当前内核至 SANDBOX_HOME（默认 ~/.config/agent-sandbox），首次运行生成 .env 中的设备组及运行 UID/GID。可将其他 Linux 内核文件作为参数。内核升级后重新准备并在无活动任务时重建容器。切勿直接在宿主运行 init.py，它只供来宾 PID 1 使用。

签发及撤销实时生效。用 `python3 tokens.py revoke analyst` 撤销并移除本地密钥文件。先取消仍在运行的任务。使用新名称轮换时应先取走旧任务的结果。容器只挂载 auth 摘要目录，不挂载 clients。

## 验证

```bash
docker run --rm -v "$PWD/test_api.py:/app/test_api.py:ro" agent-sandbox-api python -B -m unittest test_api
SANDBOX_LIVE_TEST=1 AGENT_SANDBOX_TOKEN_FILE="$HOME/.config/agent-sandbox/clients/local-agent.token" \
SECOND_KEY="$HOME/.config/agent-sandbox/clients/ziya.token" \
AGENT_SANDBOX_URL=https://sandbox.naturedao.tech python3 -B -m unittest -v test_live
```

第二条命令在目标实例上实际提交短任务，需两个独立有效令牌，验证 Python、Node、运行权限、文件、网络设备、失败、超时、取消和跨凭据隔离。
