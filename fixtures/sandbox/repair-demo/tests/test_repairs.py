"""维修登记 Demo 预置测试（unittest；测试阶段自动发现）。"""

import unittest

from repairs import RepairLog


class RepairLogTests(unittest.TestCase):
    def test_add_and_list(self) -> None:
        log = RepairLog()
        item = log.add("更换水泵")
        self.assertEqual(item["status"], "open")
        self.assertEqual(len(log.list()), 1)

    def test_filter_by_status(self) -> None:
        log = RepairLog()
        log.add("A", "in_progress")
        log.add("B", "done")
        log.add("C", "in_progress")
        filtered = log.filter_by_status("in_progress")
        self.assertEqual([item["title"] for item in filtered], ["A", "C"])

    def test_invalid_status_rejected(self) -> None:
        log = RepairLog()
        with self.assertRaises(ValueError):
            log.add("X", "unknown")

    def test_empty_title_rejected(self) -> None:
        log = RepairLog()
        with self.assertRaises(ValueError):
            log.add("   ")


if __name__ == "__main__":
    unittest.main()
