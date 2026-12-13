"""Testes unitários leves para parsers, jitter humano e cotas do SQLite."""

from pathlib import Path
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from taskpulse.modules.desktop_surfing import (  # noqa: E402
    _has_captcha,
    compute_human_wait_seconds,
    parse_duration_seconds,
    parse_reward_usd,
)
from taskpulse.storage import TaskStorage  # noqa: E402


class BrowseWatchHelpersTest(unittest.TestCase):
    def test_parse_duration_seconds(self) -> None:
        self.assertEqual(parse_duration_seconds("30seg"), 30)
        self.assertEqual(parse_duration_seconds("Navegação • 15 seg"), 15)
        self.assertIsNone(parse_duration_seconds("sem tempo"))

    def test_parse_reward_usd(self) -> None:
        self.assertAlmostEqual(parse_reward_usd("$0.0014") or 0.0, 0.0014)
        self.assertAlmostEqual(parse_reward_usd("0.0022") or 0.0, 0.0022)
        self.assertIsNone(parse_reward_usd("sem valor"))

    def test_compute_human_wait_seconds_varies_within_bounds(self) -> None:
        for _ in range(20):
            extra, total = compute_human_wait_seconds(30, 2.0, 8.0)
            self.assertGreaterEqual(extra, 2.0)
            self.assertLessEqual(extra, 8.0)
            self.assertAlmostEqual(total, round(30 + extra, 1))

    def test_storage_respects_hourly_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "test.db")
            storage.record_task("browse_watch:navigation", "completed", 0.001)
            storage.record_task("browse_watch:youtube", "completed", 0.0014)

            allowed, _ = storage.can_run_more(max_per_hour=2, max_per_day=10)
            self.assertFalse(allowed)

    def test_storage_summary_totals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "test.db")
            storage.record_task("browse_watch:navigation", "completed", 0.0010)
            storage.record_task("browse_watch:youtube", "completed", 0.0014)
            storage.record_task("browse_watch:navigation", "failed", 0.0020)

            summary = storage.get_summary()
            self.assertEqual(summary["today_count"], 2)
            self.assertAlmostEqual(float(summary["today_usd"]), 0.0024)
            self.assertEqual(summary["total_count"], 2)
            self.assertAlmostEqual(float(summary["total_usd"]), 0.0024)

    def test_has_captcha_detection(self) -> None:
        self.assertTrue(_has_captcha("Please verify you are human to continue"))
        self.assertTrue(_has_captcha("Marque não sou um robô"))
        self.assertFalse(_has_captcha("Classified Ads 30seg $0.0014 Iniciar"))


if __name__ == "__main__":
    unittest.main()
