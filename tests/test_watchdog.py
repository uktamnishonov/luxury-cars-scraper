import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import watchdog

NOW = datetime(2026, 12, 30, 9, 0)


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = Path(tmp.name)
        self.status = ("Ready", NOW - timedelta(hours=1))
        self.reachable = True
        self.calls = []
        for name, value in {
            "LOGS_DIR": self.logs,
            "STATE_FILE": self.logs / "state.json",
            "SIZE_STATE_FILE": self.logs / "size.json",
            "task_status": lambda: self.status,
            "stop_task": lambda: self.calls.append("stop"),
            "start_task": lambda: self.calls.append("start"),
            "encar_reachable": lambda: self.reachable,
            "send_email": lambda subject, body: self.calls.append(subject) or True,
        }.items():
            p = patch.object(watchdog, name, value)
            p.start()
            self.addCleanup(p.stop)

    def log(self, name, text="", modified=NOW):
        path = self.logs / name
        path.write_text(text, "utf-8")
        os.utime(path, (modified.timestamp(),) * 2)

    def test_leaves_good_runs_alone(self):
        self.log("pipeline_20261230_080001.log", "PIPELINE COMPLETED SUCCESSFULLY")
        self.assertEqual(watchdog.check(NOW), "ok")
        self.status = ("Running", NOW - timedelta(hours=5))
        self.assertEqual(watchdog.check(NOW), "running")
        self.status = ("Disabled", NOW)
        self.assertEqual(watchdog.check(NOW + timedelta(days=1)), "disabled")
        self.assertEqual(self.calls, [])

    def test_not_due_yet(self):
        self.assertEqual(watchdog.check(NOW.replace(hour=8, minute=10)), "ok")

    def test_restarts_failed_run_then_gives_up_once(self):
        self.log("pipeline_20261230_080001.log", "failed")
        for _ in range(5):
            watchdog.check(NOW)
        self.assertEqual(self.calls, ["start"] * 3 + ["Pipeline Watchdog - Gave Up"])
        self.assertIn("1/3", watchdog.check(NOW + timedelta(days=1)))

    def test_retries_when_one_site_failed(self):
        self.log("pipeline_20261230_080001.log", "❌ Encar недоступен\nPIPELINE COMPLETED SUCCESSFULLY")
        self.assertIn("restarted", watchdog.check(NOW))
        self.log("pipeline_20261230_083001.log", "❌ Bobaedream недоступен\nPIPELINE COMPLETED SUCCESSFULLY")
        self.assertIn("restarted", watchdog.check(NOW))
        self.log("pipeline_20261230_090001.log", "PIPELINE COMPLETED SUCCESSFULLY")
        self.assertEqual(watchdog.check(NOW), "ok")

    def test_hung_run_is_stopped_first(self):
        self.status = ("Running", NOW - timedelta(hours=20))
        self.log("pipeline_20261229_130000.log", modified=NOW - timedelta(hours=1))
        self.assertIn("hung", watchdog.check(NOW))
        self.assertEqual(self.calls, ["stop", "start"])

    def test_blocked_by_encar_alerts_once_and_recovers(self):
        self.reachable = False
        watchdog.check(NOW)
        self.assertIn("waiting", watchdog.check(NOW))
        self.assertEqual(self.calls, [])
        watchdog.check(NOW)
        watchdog.check(NOW)
        self.assertEqual(self.calls, ["Pipeline Watchdog - Encar Unreachable"])
        self.reachable = True
        for _ in range(5):
            watchdog.check(NOW)
        # Второго письма о сбое в тот же день нет
        self.assertEqual(self.calls, ["Pipeline Watchdog - Encar Unreachable"] + ["start"] * 3)

    def test_early_manual_run_does_not_hide_a_failed_daily_run(self):
        self.log("pipeline_20261230_063656.log", "PIPELINE COMPLETED SUCCESSFULLY")
        self.log("pipeline_20261230_080001.log", "failed")
        self.assertIn("restarted", watchdog.check(NOW))

    def test_size_alert_once_per_limit(self):
        for used in (44, 51, 60, 101, 120, 40, 52):
            with patch.object(watchdog, "used_gb", lambda: used):
                watchdog.check_size()
        self.assertEqual(
            [c.rsplit("over ")[1] for c in self.calls], ["50 GB", "100 GB", "50 GB"]
        )

    def test_size_alert_retries_unsent_email(self):
        with patch.object(watchdog, "used_gb", lambda: 51), patch.object(
            watchdog, "send_email", lambda *a: False
        ):
            self.assertIn("email failed", watchdog.check_size())
        self.assertFalse(watchdog.SIZE_STATE_FILE.exists())


if __name__ == "__main__":
    unittest.main()
