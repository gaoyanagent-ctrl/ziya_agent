"""两轮修复演示夹具的预置测试：首轮失败并写状态标记，修复轮次通过。"""

import unittest
from pathlib import Path

MARKER = Path("/state/flaky-marker")


class FlakyTests(unittest.TestCase):
    def test_second_round_passes(self) -> None:
        if not MARKER.exists():
            MARKER.write_text("failed-first-round", encoding="utf-8")
            self.fail("首轮测试失败（预期行为）：等待修复轮次")
        self.assertTrue(MARKER.exists())


if __name__ == "__main__":
    unittest.main()
