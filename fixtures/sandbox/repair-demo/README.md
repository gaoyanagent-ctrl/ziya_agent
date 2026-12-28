# 维修登记 Demo（运行说明）

隔离容器内（python:3.12-slim，--network=none）执行：

1. 运行：python app.py —— 输出登记总数与 in_progress 筛选结果。
2. 测试：python -m unittest discover -s tests -t . -v —— 4 项预置测试。

依赖：仅 Python 标准库。源码：repairs.py（登记/列表/筛选）。
