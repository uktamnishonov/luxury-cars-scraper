import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from parser.api import client as client_module
from parser.api.client import EncarAPIClient, EncarAPIError
from parser.collectors import details_fetcher, id_collector
from parser.collectors.details_fetcher import VehicleDetailsFetcher, parse_accident_record
from parser.filtering.car_filter import CarDataFilter
from parser.processing.rules import apply_filters
from parser.translation import translator as translator_module
from parser.translation.translator import Translator

CLEAN = {
    "openData": True, "myAccidentCnt": 0, "myAccidentCost": 0, "otherAccidentCnt": 0,
    "otherAccidentCost": 0, "totalLossCnt": 0, "floodTotalLossCnt": 0, "floodPartLossCnt": None,
}


def response(status=200, body=b"{}", headers=None):
    r = requests.Response()
    r.status_code, r._content = status, body
    r.headers.update(headers or {})
    return r


class AccidentRecordTest(unittest.TestCase):
    def test_unknown_is_not_clean(self):
        self.assertIsNone(parse_accident_record(None)["has_accident"])
        self.assertIsNone(parse_accident_record({"openData": False})["has_accident"])
        with self.assertRaises(KeyError):
            parse_accident_record({"openData": True})

    def test_counts(self):
        self.assertIs(parse_accident_record(CLEAN)["has_accident"], False)
        result = parse_accident_record({**CLEAN, "myAccidentCnt": 1, "myAccidentCost": 372000})
        self.assertTrue(result["has_accident"])
        self.assertEqual(result["details"][0]["total_cost"], "372,000")
        self.assertTrue(parse_accident_record({**CLEAN, "floodPartLossCnt": 1})["has_accident"])


@patch.object(client_module.time, "sleep")
class ClientTest(unittest.TestCase):
    def request(self, *responses):
        client = EncarAPIClient(headers_file="/nonexistent")
        client.session.get = Mock(side_effect=responses)
        return client, lambda: client._make_request("http://x")

    def test_missing_car_vs_blocked(self, _sleep):
        self.assertIsNone(self.request(response(404, b""))[1]())
        with self.assertRaises(EncarAPIError):
            self.request(*[response(404, b"<html>")] * 3)[1]()
        client, call = self.request(response(403))
        self.assertRaises(EncarAPIError, call)
        self.assertEqual(client.session.get.call_count, 1)

    def test_retries(self, sleep):
        ok = response(200, b'{"a": 1}')
        _, call = self.request(response(429, headers={"Retry-After": "7"}), response(200, b"<html>"), ok)
        self.assertEqual(call(), {"a": 1})
        self.assertEqual(sleep.call_args_list[0].args, (7,))


class CarListQueryTest(unittest.TestCase):
    def test_year_filter_syntax(self):
        client = EncarAPIClient(headers_file="/nonexistent")
        client._make_request = Mock()
        client.get_car_list("일반", "BMW", "", 0, 200, year_from=2023)
        query = client._make_request.call_args.args[1]["q"]
        self.assertTrue(query.endswith("Manufacturer.BMW._.Year.range(202300..)._.SellType.일반."))


class TempDataTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.ids_file = self.dir / "car_ids.json"
        for module, name, value in (
            (id_collector, "DATA_DIR", self.dir),
            (id_collector, "IDS_FILE", self.ids_file),
            (id_collector, "DUPLICATED_IDS_FILE", self.dir / "dup.json"),
            (details_fetcher, "IDS_FILE", self.ids_file),
            (details_fetcher, "DATA_DETAILS_DIR", self.dir),
        ):
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)


class CollectorTest(TempDataTest):
    def collect(self, fake, brand="A"):
        collector = id_collector.CarIDCollector()
        collector.client.get_car_list = fake
        with patch.object(id_collector, "PARAMS", {brand: ""}):
            return collector.collect_all_ids()

    def test_more_cars_than_offset_limit(self):
        cars = [{"Id": str(i), "FormYear": "2020", "Price": 10000.0} for i in range(12000)]

        def fake(start, count, sort, **_):
            ordered = cars if sort == "MileageAsc" else cars[::-1]
            return {"Count": len(cars), "SearchResults": ordered[start:start + count]}

        self.assertEqual(len(self.collect(fake)), 12000)

    def test_saves_listing_fingerprint(self):
        car = {"Id": "5", "FormYear": "2024", "Price": 10500.0, "Mileage": 7.0,
               "Photos": [{"updatedDate": "2026-01-01"}, {"updatedDate": "2026-02-01"}]}
        self.collect(lambda **_: {"Count": 1, "SearchResults": [car]})
        self.assertEqual(
            json.loads(self.ids_file.read_text())["listings"], {"5": [10500.0, 7.0, "2026-02-01"]}
        )

    def test_skips_old_and_cheap_cars(self):
        cars = [
            {"Id": "ok", "FormYear": "2020", "Price": 10000.0},
            {"Id": "old", "FormYear": "2019", "Price": 20000.0},
            {"Id": "cheap", "FormYear": "2024", "Price": 9999.0},
            {"Id": "unknown", "Price": None},
        ]
        def fake(**_):
            return {"Count": 4, "SearchResults": cars}

        self.assertEqual(self.collect(fake), ["ok"])
        self.assertEqual(len(self.collect(fake, brand="페라리")), 4)

    def test_failure_keeps_previous_ids(self):
        self.ids_file.write_text('{"ids": ["7"]}')
        with self.assertRaises(RuntimeError):
            self.collect(lambda **_: {"Count": 0, "SearchResults": []})
        with self.assertRaisesRegex(RuntimeError, "blocked"):
            self.collect(Mock(side_effect=EncarAPIError("blocked")))
        self.assertEqual(json.loads(self.ids_file.read_text())["ids"], ["7"])


class FetcherTest(TempDataTest):
    def setUp(self):
        super().setUp()
        self.store_file = self.dir / "store.jsonl"
        p = patch.object(details_fetcher, "CARS_STORE_FILE", self.store_file)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def car(vehicle_id):
        return {"vehicleId": int(vehicle_id) + 100, "vehicleNo": "12가3456",
                "category": {"formYear": "2010" if vehicle_id == "1" else "2024"}}

    def run_fetch(self, listings, get_details=None, ids=None, **kwargs):
        """Возвращает (загруженные ID, ID в итоговом файле)"""
        self.ids_file.write_text(json.dumps({"ids": list(listings), "listings": listings}))
        fetcher = VehicleDetailsFetcher(output_file="out.jsonl")
        fetcher.client.get_vehicle_details = Mock(side_effect=get_details or self.car)
        fetcher.client.get_accident_record = self.accidents = Mock(return_value=CLEAN)
        try:
            fetcher.fetch_details(vehicle_ids=ids, translate=False, **kwargs)
        finally:
            self.fetched = [c.args[0] for c in fetcher.client.get_vehicle_details.call_args_list]
        lines = (self.dir / "out.jsonl").read_text(encoding="utf-8").splitlines()
        return self.fetched, [json.loads(line)["id"] for line in lines]

    def test_fetches_only_new_and_changed_and_drops_removed(self):
        self.assertEqual(self.run_fetch({"1": [10], "2": [20], "3": [30]})[0], ["1", "2", "3"])
        self.accidents.assert_called_with(103, "12가3456")
        # 1 без изменений, 2 подешевела, 3 продана, 4 новая
        fetched, saved = self.run_fetch({"1": [10], "2": [19], "4": [40]})
        self.assertEqual(sorted(fetched), ["2", "4"])
        self.assertEqual(saved, ["1", "2", "4"])
        self.assertEqual(self.run_fetch({"1": [10], "2": [19], "4": [40]}), ([], saved))
        self.assertEqual(len(self.store_file.read_text(encoding="utf-8").splitlines()), 3)

    def test_redownload_and_explicit_ids(self):
        listings = {"1": [10], "2": [20]}
        self.run_fetch(listings)
        self.assertEqual(self.run_fetch(listings, skip_existing=False)[0], ["1", "2"])
        self.assertEqual(self.run_fetch(listings, ids=["2"]), (["2"], ["2"]))
        self.assertEqual(self.run_fetch(listings), ([], ["1", "2"]))

    def test_without_download_uses_saved_cars(self):
        self.run_fetch({"1": [10], "2": [20]})
        # 2 продана, 3 новая, но загрузить ее не удалось
        self.assertEqual(self.run_fetch({"1": [9], "3": [30]}, download=False), ([], ["1"]))
        self.assertEqual(self.run_fetch({"1": [9], "3": [30]})[0], ["3", "1"])

    def test_filter_does_not_cause_refetch(self):
        listings = {"1": [10], "2": [20]}
        self.assertEqual(self.run_fetch(listings, apply_data_filters=True), (["1", "2"], ["2"]))
        self.assertEqual(self.run_fetch(listings, apply_data_filters=True), ([], ["2"]))
        self.assertEqual(self.run_fetch(listings), ([], ["1", "2"]))

    def test_resumes_after_block_and_torn_write(self):
        listings = {str(i): [i] for i in range(20)}

        def blocked(vehicle_id):
            if int(vehicle_id) >= 2:
                raise EncarAPIError("403")
            return self.car(vehicle_id)

        with self.assertRaises(RuntimeError):
            self.run_fetch(listings, blocked)
        self.assertEqual(len(self.fetched), 2 + details_fetcher.MAX_CONSECUTIVE_FAILURES)
        with open(self.store_file, "a") as f:
            f.write('{"id": "2", "det')
        fetched, saved = self.run_fetch(listings)
        self.assertEqual(fetched, [str(i) for i in range(2, 20)])
        self.assertEqual(saved, list(listings))

    def test_failed_refresh_keeps_old_record_and_retries_next_run(self):
        self.run_fetch({"1": [10]})
        error = Mock(side_effect=EncarAPIError("timeout"))
        self.assertEqual(self.run_fetch({"1": [9]}, error), (["1", "1"], ["1"]))
        self.assertEqual(self.run_fetch({"1": [9]})[0], ["1"])

    def test_delisted_between_list_and_details(self):
        self.run_fetch({"1": [10]})
        self.assertEqual(self.run_fetch({"1": [9]}, lambda _id: None)[1], [])


class ProcessingTest(unittest.TestCase):
    def test_filter_applies_when_requested(self):
        self.assertFalse(apply_filters({"year": 2010}))
        self.assertTrue(apply_filters({"year": 2024, "mileage": 10, "price": 10000}))
        self.assertTrue(apply_filters({"brand": "Ferrari", "year": 2010, "price": 5000}))

    def test_car_filter_exempts_supercars_unless_explicit(self):
        def passes(brand, **limits):
            car = {"details": {"brand": brand, "year": 2010, "price": 5000}}
            return CarDataFilter("in.jsonl", **limits).passes_filters(car)[0]

        self.assertTrue(passes("Porsche"))
        self.assertFalse(passes("BMW"))
        self.assertFalse(passes("Porsche", default_min_year=2015))
        self.assertFalse(passes("Porsche", min_price=6000))

    def test_plate_is_not_translated(self):
        with patch.object(translator_module, "_google_translate") as google:
            self.assertEqual(Translator().translate("103나4557", "vehnumber"), "103나4557")
            google.assert_not_called()

    def test_translation_timeout(self):
        with patch.object(translator_module, "TRANSLATE_TIMEOUT", 0.05), patch.object(
            translator_module, "GoogleTranslator", lambda **_: time.sleep(1)
        ):
            started = time.time()
            with self.assertRaises(TimeoutError):
                translator_module._google_translate("가")
            self.assertLess(time.time() - started, 0.5)


if __name__ == "__main__":
    unittest.main()
