import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parser import main


class ScrapeAllTest(unittest.TestCase):
    def run_all(self, encar_error=None, bobae_ok=True, saved="{}\n"):
        """Возвращает (откуда взят Encar, что передано из Bobaedream)"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cars.jsonl"
            path.write_text(saved, "utf-8")
            self.downloads = []

            def fetch(download=True, **_):
                self.downloads.append(download)
                return path

            with patch.object(main, "collect_ids", side_effect=encar_error), \
                 patch.object(main, "fetch_details", side_effect=fetch), \
                 patch.object(main.bobaedream, "collect", return_value=({"1": {}}, bobae_ok)) as self.bobae, \
                 patch.object(main.bobaedream, "append_cars") as self.append:
                main.scrape_all(True)

    def test_sites_are_independent(self):
        self.run_all()
        self.assertEqual(self.downloads, [True])
        self.run_all(encar_error=RuntimeError("403"))
        self.assertEqual(self.downloads, [False])
        self.bobae.assert_called_once()
        self.append.assert_called_once()
        self.run_all(bobae_ok=False)
        self.assertEqual(self.downloads, [True])
        self.append.assert_called_once()

    def test_both_failed_stops_the_run(self):
        with self.assertRaisesRegex(RuntimeError, "недоступны"):
            self.run_all(encar_error=RuntimeError("403"), bobae_ok=False)
        self.append.assert_not_called()

    def test_never_publishes_without_encar_cars(self):
        with self.assertRaisesRegex(RuntimeError, "нет данных Encar"):
            self.run_all(encar_error=RuntimeError("403"), saved="")
        self.append.assert_not_called()


if __name__ == "__main__":
    unittest.main()
