import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import email_report


class EmailReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / "pipeline.log"
        self.log.write_text("", "utf-8")
        self.stats = {"start_time": (datetime.now() - timedelta(minutes=12)).isoformat()}

    def run_with(self, *cars):
        with open(self.dir / "filtered_cars_1.jsonl", "w", encoding="utf-8") as f:
            for car_id, plate, price, *color in cars:
                f.write(json.dumps({"id": car_id, "details": {
                    "id": car_id, "vehnumber": plate, "price": price, "brand": "BMW",
                    "model": "<X5>", "color": color, "year": 2024, "url": "https://x/1",
                }}) + "\n")
        return email_report.build("Pipeline Completed Successfully", "", self.stats, self.dir, self.log)

    def test_success_shows_changes_since_last_run(self):
        subject, _ = self.run_with((1, "a", 16700), (2, "b", 20000), (3, "c", 10000))
        self.assertEqual(subject, "✅ 3 cars on the website")
        # a подешевел и опубликован заново, c продан, появился d
        subject, html = self.run_with((9, "a", 15050), (2, "b", 20000, "Red"), ("bobae-5", "d", 30000))
        self.assertEqual(subject, "✅ 3 cars on the website: 1 new, 1 removed")
        for text in ("₩167M → <b>₩150.5M</b>", "Took 12 min", "BMW &lt;X5&gt; 2024"):
            self.assertIn(text, html)
        self.assertNotIn("did not answer", html)
        rows = [re.sub(r"<[^>]+>", " ", row).split() for row in re.findall(r"<tr>(.*?)</tr>", html)[-6:]]
        numbers = {" ".join(row[:-3]): row[-3:] for row in rows if row[-1].isdigit()}
        self.assertEqual(numbers, {
            "On the website": ["2", "1", "3"],
            "New": ["0", "1", "1"],
            "Sold or removed": ["1", "0", "1"],
            "Price changed": ["1", "0", "1"],
            "Other details updated": ["1", "0", "1"],
        })

    def test_same_car_listed_twice_counts_twice(self):
        self.run_with((1, "a", 100), (2, "a", 120))
        subject, _ = self.run_with((1, "a", 100), (2, "a", 120))
        self.assertEqual(subject, "✅ 2 cars on the website: 0 new, 0 removed")

    def test_price_drops_are_listed_per_site(self):
        self.run_with((1, "a", 200), ("bobae-1", "b", 300))
        html = self.run_with((1, "a", 100), ("bobae-1", "b", 300))[1]
        self.assertIn("price drops on Encar", html)
        self.assertNotIn("price drops on Bobaedream", html)
        html = self.run_with((1, "a", 100), ("bobae-1", "b", 200))[1]
        self.assertNotIn("price drops on Encar", html)
        self.assertIn("price drops on Bobaedream", html)

    def test_supabase_status(self):
        self.log.write_text("Success: 4400\nErrors: 22", "utf-8")
        self.assertIn("⚠️ <b>Website database (Supabase):</b> 4,400 of 4,422 cars saved", self.run_with((1, "a", 1))[1])

    def test_mentions_bobaedream_outage(self):
        self.log.write_text("❌ Bobaedream недоступен, берем прежние данные", "utf-8")
        self.assertIn("did not answer", self.run_with((1, "a", 1))[1])

    def test_failure_and_watchdog(self):
        subject, html = email_report.build("Pipeline Failed - Scraping", "x", {}, self.dir, self.log)
        self.assertEqual(subject, "❌ Daily run failed: scraping")
        self.assertIn("VPN", html)
        subject, html = email_report.build("Pipeline Watchdog - Gave Up", "a <b>", None, self.dir, self.log)
        self.assertEqual(subject, "⚠️ Gave Up")
        self.assertIn("a &lt;b&gt;", html)


if __name__ == "__main__":
    unittest.main()
