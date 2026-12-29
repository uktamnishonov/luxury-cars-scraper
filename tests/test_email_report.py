import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import email_report

ENCAR_DOWN = "2026-12-30 08:00:02,1 - INFO -    2026-12-30 08:00:02 - parser.parser.main - ERROR - ❌ Encar недоступен, берем прежние данные: Доступ запрещен (403)\n"
BOBAE_DOWN = "2026-12-30 08:00:03,1 - INFO -    2026-12-30 08:00:03 - parser.parser.collectors.bobaedream - ERROR - ❌ Bobaedream недоступен, берем прежние данные: 503 Server Error\n"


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
        if "COMPLETED" not in self.log.read_text("utf-8"):
            with open(self.log, "a", encoding="utf-8") as f:
                f.write("\nPIPELINE COMPLETED SUCCESSFULLY\n")
        return self.final("Pipeline Completed Successfully")

    def final(self, subject):
        """Письмо о сбое откладывается, его отправляет сторож после повторов"""
        email = email_report.build(subject, "x", self.stats, self.dir, self.log)
        self.held = email is None
        return email or email_report.build("Pipeline Watchdog - Gave Up", "tried 4 times", None, self.dir, self.log)

    def test_success_shows_changes_since_last_run(self):
        subject, _ = self.run_with((1, "a", 16700), (2, "b", 20000), (3, "c", 10000))
        self.assertEqual(subject, "✅ 3 cars on the website")
        # a подешевел и опубликован заново, c продан, появился d
        subject, html = self.run_with((9, "a", 15050), (2, "b", 20000, "Red"), ("bobae-5", "d", 30000))
        self.assertEqual(subject, "✅ 3 cars on the website: 1 new, 1 removed")
        for text in ("₩167M → <b>₩150.5M</b>", "Took 12 min", "BMW &lt;X5&gt; 2024"):
            self.assertIn(text, html)
        self.assertNotIn("earlier cars kept", html)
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
        self.log.write_text("❌ Bobaedream недоступен, берем прежние данные: 503 Server Error", "utf-8")
        subject, html = self.run_with((1, "a", 1))
        self.assertEqual(subject, "⚠️ 1 cars on the website")
        self.assertIn("earlier cars kept. The site itself is having problems. It is usually temporary.", html)
        self.assertIn("(503 Server Error)", html)
        self.assertIn("background:#facc15;border-radius:12px 12px 0 0;color:#18181b", html)

    def test_only_encar_failed_is_yellow(self):
        self.log.write_text(ENCAR_DOWN + "PHASE 2\n❌ import: other", "utf-8")
        subject, html = self.run_with((1, "a", 1), ("bobae-1", "b", 2))
        self.assertEqual(subject, "⚠️ 2 cars on the website")
        self.assertIn("⚠️ <b>Encar:</b> failed, earlier cars kept. The site refused our request.", html)
        self.assertIn("(Доступ запрещен (403))", html)
        self.assertIn("✅ <b>Bobaedream:</b> collected", html)

    def test_one_email_after_all_retries(self):
        self.run_with((1, "a", 1))
        self.assertFalse(self.held)
        good = self.log.read_text("utf-8")
        self.log.write_text(ENCAR_DOWN + good, "utf-8")
        subject, html = self.run_with((1, "a", 1), ("bobae-1", "b", 2))
        self.assertTrue(self.held)
        self.assertEqual(subject, "⚠️ 2 cars on the website: 1 new, 0 removed")
        self.assertIn("<b>What happens next:</b> tried 4 times", html)
        # После отправки изменения считаются от нее, а удачный запуск отменяет отложенное письмо
        self.log.write_text(good, "utf-8")
        self.assertIn("0 new", self.run_with((1, "a", 1), ("bobae-1", "b", 2))[0])
        self.assertFalse(self.held)
        self.assertFalse((self.dir / email_report.HELD_NAME).exists())

    def test_outage_without_a_readable_error(self):
        self.log.write_text("Encar недоступен", "utf-8")
        self.assertIn("earlier cars kept. The log does not say why.", self.run_with((1, "a", 1))[1])

    def test_old_held_email_is_not_sent(self):
        held = {"date": "2020-01-01", "email": ["old", "old"], "cars": None}
        (self.dir / email_report.HELD_NAME).write_text(json.dumps(held), "utf-8")
        self.assertEqual(email_report.build("Pipeline Watchdog - Gave Up", "x", None, self.dir, self.log)[0], "⚠️ Gave Up")

    def test_both_failed_is_red_with_both_reasons(self):
        self.log.write_text(ENCAR_DOWN + BOBAE_DOWN + "x - ERROR - ❌ Критическая ошибка: Encar и Bobaedream недоступны\n", "utf-8")
        subject, html = self.final("Pipeline Failed - Scraping")
        self.assertEqual(subject, "❌ Daily run failed: scraping")
        self.assertIn(email_report.RED, html)
        self.assertIn("❌ <b>Encar:</b> failed. The site refused our request.", html)
        self.assertIn("❌ <b>Bobaedream:</b> failed. The site itself is having problems.", html)

    def test_cars_on_both_sites(self):
        self.log.write_text("Bobaedream: добавлено 95 из 204, уже есть на Encar: 107, повторы: 2", "utf-8")
        self.assertIn("✅ <b>Bobaedream:</b> collected. 107 of its cars are also on Encar, so they are shown once.", self.run_with((1, "a", 1))[1])

    def test_partial_bobaedream_run(self):
        self.log.write_text("2026-12-30 08:00:03 - parser.bobaedream - ERROR - Bobaedream [2/9] 2267168: Read timed out\n", "utf-8")
        html = self.run_with((1, "a", 1))[1]
        self.assertIn("✅ <b>Encar:</b> collected", html)
        self.assertIn("⚠️ <b>Bobaedream:</b> partly collected, earlier data kept for the rest. The site took too long", html)

    def test_too_many_errors_names_the_cause(self):
        self.assertEqual(
            email_report.find_error(
                "2026-12-30 08:00:02 - p.x - ERROR - [9/20] ✗ ID 8: 403 Forbidden\n"
                "2026-12-30 08:00:03 - p.x - ERROR - ❌ Критическая ошибка: 10 ошибок подряд, вероятна блокировка.\n"
                "RuntimeError: 10 ошибок подряд, вероятна блокировка."
            ),
            "Stopped after too many errors in a row. Last one: [9/20] ✗ ID 8: 403 Forbidden",
        )

    def test_errors_are_explained_simply(self):
        for error, words in {
            "[503/900] ✗ ID 404: 403 Client Error: Forbidden": "refused",
            "407 Client Error: Proxy Authentication Required": "VPN or proxy",
            "Failed to resolve 'api.encar.com' (getaddrinfo failed)": "internet",
            "HTTPSConnectionPool: Read timed out. (read timeout=30)": "too long",
            "429 Client Error": "too many requests",
            "страница 3 из 31 пуста": "unexpected page",
        }.items():
            self.assertIn(words, email_report.explain(error), error)
        self.assertEqual(email_report.explain("[503/900] ✗ ID 404: странное"), "")

    def test_partial_encar_run(self):
        self.log.write_text(
            "2026-12-30 08:00:02 - parser.x - ERROR - [3/20] ✗ ID 2: timed out\n"
            "2026-12-30 08:00:03 - parser.x - WARNING -   Не обновлены: 1\n", "utf-8")
        html = self.run_with((1, "a", 1))[1]
        self.assertIn("⚠️ <b>Encar:</b> partly collected, earlier data kept for the rest. The site took too long to answer.", html)
        self.assertIn("([3/20] ✗ ID 2: timed out)", html)

    def test_failure_quotes_the_real_error(self):
        self.log.write_text(
            "2026-12-30 08:00:01,100 - INFO -    2026-12-30 08:00:01 - parser.parser.api.client - ERROR - Ошибка запроса (попытка 1): old\n"
            "2026-12-30 08:00:02,100 - INFO -    Traceback (most recent call last):\n"
            "2026-12-30 08:00:02,200 - INFO -    parser.api.client.EncarAPIError: Доступ запрещен (403): https://api.encar.com token=abc a@b.com <x>\n"
            "2026-12-30 08:00:02,300 - ERROR - ❌ Scraping Encar vehicles - Failed (exit code 1)\n"
            "2026-12-30 08:00:02,400 - ERROR - Scraping phase failed\n", "utf-8")
        html = self.final("Pipeline Failed - Scraping")[1]
        self.assertIn("EncarAPIError: Доступ запрещен (403): https://api.encar.com token=[hidden] [hidden] &lt;x&gt;", html)
        self.assertNotIn("exit code", html)
        # Сторож видит ошибку из последнего запуска
        (self.dir / email_report.HELD_NAME).unlink()
        empty = self.dir / "pipeline_20261230_090000.log"
        empty.touch()
        self.log.rename(self.dir / "pipeline_20261230_080000.log")
        html = email_report.build("Pipeline Watchdog - Gave Up", "x", None, self.dir, empty)[1]
        self.assertIn("(403)", html)

    def test_failure_and_watchdog(self):
        subject, html = self.final("Pipeline Failed - Scraping")
        self.assertEqual(subject, "❌ Daily run failed: scraping")
        self.assertIn("VPN", html)
        self.assertIn("➖ <b>Encar:</b> not finished<br>➖ <b>Bobaedream:</b> not finished", html)
        (self.dir / email_report.HELD_NAME).unlink()
        subject, html = email_report.build("Pipeline Watchdog - Gave Up", "a <b>", None, self.dir, self.log)
        self.assertEqual(subject, "⚠️ Gave Up")
        self.assertIn("a &lt;b&gt;", html)


if __name__ == "__main__":
    unittest.main()
