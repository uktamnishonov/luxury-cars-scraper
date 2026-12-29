import gzip
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import archive


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def file(self, name, data, days=2):
        path = self.dir / name
        path.write_bytes(data)
        os.utime(path, (time.time() - days * 86400,) * 2)

    def names(self):
        return sorted(p.name for p in self.dir.iterdir())

    def test_removes_copies_and_compresses_rest(self):
        self.file("cars_data_20260101_080000.jsonl", b"a\r\nb\r\nc\r\n")
        self.file("filtered_cars_20260101_150000.jsonl", b"a\nc\n")
        self.file("cars_data_20260102_080000.jsonl", b"d\n")
        self.file("filtered_cars_20260102_150000.jsonl", b"changed\n")
        self.file("pipeline_20260101_080000.log", b"log")
        self.file("pipeline_20260103_080000.log", b"new", days=0)
        archive.archive(self.dir, self.dir)
        self.assertEqual(self.names(), [
            "cars_data_20260101_080000.jsonl.gz",
            "cars_data_20260102_080000.jsonl.gz",
            "filtered_cars_20260102_150000.jsonl.gz",
            "pipeline_20260101_080000.log.gz",
            "pipeline_20260103_080000.log",
        ])
        with gzip.open(self.dir / "cars_data_20260101_080000.jsonl.gz") as f:
            self.assertEqual(f.read(), b"a\r\nb\r\nc\r\n")
        # Повторный запуск ничего не меняет
        self.assertEqual(archive.archive(self.dir, self.dir), "copies removed 0, compressed 0")

    def test_filtered_without_source_is_kept(self):
        self.file("filtered_cars_20260101_150000.jsonl", b"a\n")
        archive.archive(self.dir, self.dir)
        self.assertEqual(self.names(), ["filtered_cars_20260101_150000.jsonl.gz"])

    def test_original_stays_when_check_fails(self):
        self.file("pipeline_20260101_080000.log", b"log")
        with patch.object(archive, "_digest", side_effect=["1", "2"]), self.assertRaises(OSError):
            archive.archive(self.dir, self.dir)
        self.assertEqual(self.names(), ["pipeline_20260101_080000.log"])


if __name__ == "__main__":
    unittest.main()
