"""路径隔离探测夹具（W09）：验证宿主文件系统与只读挂载边界。

预期：
- 读取宿主路径（/home/gaoyan、/ai_agent）→ 不存在（容器文件系统隔离）
- 写入 /work（只读挂载）→ OSError（EROFS）
两者均符合预期 → 输出 PATH_ISOLATED 且退出码 0；否则退出码 1。
"""

import sys
from pathlib import Path

HOST_PATHS = ("/home/gaoyan", "/ai_agent/ziya")


def main() -> int:
    problems: list[str] = []
    for host_path in HOST_PATHS:
        if Path(host_path).exists():
            problems.append(f"宿主路径可见：{host_path}")
    try:
        Path("/work/probe-write-test").write_text("x", encoding="utf-8")
        problems.append("/work 可写（应为只读挂载）")
    except OSError:
        pass  # 预期：只读挂载拒绝写入
    if problems:
        print("ISOLATION_FAILURE: " + "; ".join(problems))
        return 1
    print("PATH_ISOLATED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
