"""维修登记 Demo（W09 夹具，已审核固定代码）：登记、列表、按状态筛选。

仅标准库；隔离容器内运行（--network=none）。本夹具为仓库内已审核代码，
不代表可运行模型生成的不受信代码（§M09 诚实边界）。
"""

from __future__ import annotations

VALID_STATUSES = ("open", "in_progress", "done")


class RepairLog:
    def __init__(self) -> None:
        self._items: list[dict[str, str]] = []
        self._next_id = 1

    def add(self, title: str, status: str = "open") -> dict[str, str]:
        if status not in VALID_STATUSES:
            raise ValueError(f"非法状态：{status}（允许：{', '.join(VALID_STATUSES)}）")
        if not title.strip():
            raise ValueError("标题不能为空")
        item = {"id": self._next_id, "title": title.strip(), "status": status}
        self._next_id += 1
        self._items.append(item)
        return item

    def list(self) -> list[dict[str, str]]:
        return list(self._items)

    def filter_by_status(self, status: str) -> list[dict[str, str]]:
        if status not in VALID_STATUSES:
            raise ValueError(f"非法状态：{status}")
        return [item for item in self._items if item["status"] == status]


def demo() -> str:
    """演示：新增三条、筛选 in_progress。"""

    log = RepairLog()
    log.add("更换水泵", "in_progress")
    log.add("校准传感器")
    log.add("更换密封圈", "done")
    in_progress = log.filter_by_status("in_progress")
    lines = [f"共 {len(log.list())} 条，in_progress {len(in_progress)} 条："]
    lines.extend(f"- #{item['id']} {item['title']}（{item['status']}）" for item in in_progress)
    return "\n".join(lines)
