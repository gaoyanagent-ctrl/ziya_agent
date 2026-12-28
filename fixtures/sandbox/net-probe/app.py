"""网络探测夹具（W09）：验证 --network=none 默认断网。

预期：连接失败 → 输出 NETWORK_BLOCKED 并以退出码 0 结束（探测成功=断网生效）。
若意外联网（隔离失效）→ 输出 NETWORK_REACHED 并以退出码 1 结束（测试失败暴露问题）。
"""

import socket
import sys

TARGET = ("93.184.216.34", 80)  # 公网地址（示例保留地址）；断网下必失败


def main() -> int:
    try:
        with socket.create_connection(TARGET, timeout=3):
            pass
    except OSError:
        print("NETWORK_BLOCKED")
        return 0
    print("NETWORK_REACHED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
