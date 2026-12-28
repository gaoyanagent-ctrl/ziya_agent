"""超时夹具（W09）：无限循环，用于验证超时终止进程树并销毁环境。"""

import time

if __name__ == "__main__":
    while True:
        time.sleep(1)
