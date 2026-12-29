import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parser.collectors import bobaedream as bobae


def item(car_id, title, year, price):
    return f"""<li class="product-item"><img src="//f/{car_id}.jpg"><p class="tit"><a href="/mycar/mycar_view.php?no={car_id}&gubun=I" title="{title}">{title}</a></p>
    <div class="mode-cell year"><span class="text">{year}</span></div>
    <div class="mode-cell fuel"><span class="text">가솔린</span></div>
    <div class="mode-cell km"><span class="text">5천km</span></div>
    <div class="mode-cell price"><b>{price}</b></div></li>"""


LISTED = {
    "1": ("벤츠 S580L 4매틱", "25/05", "<em>16,700</em>만원"),
    "2": ("벤츠 S580L 4매틱", "25/05", "[가격상담]"),
    "3": ("벤츠 S580L 4매틱", "19/05", "<em>16,700</em>만원"),
    "4": ("벤츠 S580L 4매틱", "25/05", "<em>9,999</em>만원"),
    "5": ("페라리 360 스파이더", "98/05", "<em>9,000</em>만원"),
    "6": ("아우디 R8", "25/05", "<em>20,000</em>만원"),
    "7": ("페라리 로마 3.9", "25/05", "계약"),
}

DETAIL = """<a data-fancybox="gallery" href="//file2.bobaedream.co.kr/pds/CyberCar/1/7/img_7_1.jpg"><img src="//file2.bobaedream.co.kr/pds/CyberCar/1/7/ico_7_1.jpg"></a>
<a data-fancybox="gallery" href="//file4.bobaedream.co.kr/direct/2026/12/28/Bg1_1.jpg"></a>
<div class="gallery-data"><b>차량번호 12가3456</b><dd>최초등록 26/10/16</dd></div>
<img src="//file2.bobaedream.co.kr/pds/CyberCar/9/9/img_9_1.jpg">
<span class="price"><b class="cr">16,700</b>만원</span> 무사고 <h4>기본정보</h4>
<table><tr><th>연식</th> <td>2021.07 (20년형)</td><th>배기량</th> <td>2,894 cc</td></tr>
<tr><th>주행거리</th> <td>5,622 km</td><th>색상</th> <td>회색</td></tr><tr><th>변속기</th> <td>자동</td></tr></table>
<input type="checkbox" disabled="disabled" checked/> <label for=""> <button type="button">스마트키</button>
<input type="checkbox" disabled="disabled" /> <label for=""> <button type="button">블루투스</button>
<dt>주소</dt> <dd> 경기 수원시 <button>"""


class BobaedreamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / "cars.jsonl"
        self.output.write_text("", "utf-8")
        self.listed = dict(LISTED)
        self.detail = DETAIL
        self.fetched = []
        for p in (
            patch.object(bobae, "BOBAE_STORE_FILE", Path(tmp.name) / "store.jsonl"),
            patch.object(bobae.BobaedreamCollector, "_get", self.get),
            patch("parser.translation.translator._google_translate", side_effect=AssertionError("сеть")),
        ):
            p.start()
            self.addCleanup(p.stop)

    def get(self, url, **params):
        if url == bobae.LIST_URL:
            return "".join(item(i, *car) for i, car in self.listed.items())
        self.fetched.append(params["no"])
        return self.detail.replace("12가3456", f"12가000{params['no']}")

    def append(self):
        store, self.ok = bobae.collect()
        return bobae.append_cars(self.output, store)

    def written(self):
        return [json.loads(line) for line in self.output.read_text("utf-8").splitlines()]

    def test_same_limits_as_encar_and_only_priced(self):
        cars = bobae.parse_list(self.get(bobae.LIST_URL))
        self.assertEqual([i for i, c in cars.items() if bobae.is_wanted(c)], ["1", "5"])
        self.assertEqual(cars["5"]["year"], 1998)

    def test_details(self):
        self.assertEqual(self.append(), 2)
        details = self.written()[0]["details"]
        for key, value in {
            "id": "bobae-1", "brand": "Mercedes-Benz", "model": "S-Class", "year": 2020,
            "grade": "S580L 4MATIC", "price": 16700, "mileage": 5622, "color": "Gray", "region": "Gyeonggi",
            "images": [
                "https://file2.bobaedream.co.kr/pds/CyberCar/1/7/img_7_1.jpg",
                "https://file4.bobaedream.co.kr/direct/2026/12/28/Bg1_1.jpg",
            ],
            "has_accident_history": None,
        }.items():
            self.assertEqual(details[key], value, key)
        self.assertTrue(details["options"]["smart_key"])
        self.assertFalse(details["options"]["bluetooth"])

    def test_next_run_fetches_only_changes_and_drops_sold(self):
        self.append()
        self.fetched.clear()
        self.listed["1"] = ("벤츠 S580L 4매틱", "25/05", "<em>15,000</em>만원")
        del self.listed["5"]
        self.output.write_text("", "utf-8")
        self.assertEqual(self.append(), 1)
        self.assertEqual(self.fetched, ["1"])

    def test_car_already_on_encar_is_skipped(self):
        self.output.write_text('{"id": "9", "details": {"vehnumber": "12가0001"}}\n', "utf-8")
        with self.assertLogs(bobae.logger, "INFO") as logs:
            self.assertEqual(self.append(), 1)
        self.assertIn("уже есть на Encar: 1, повторы или без номера, года, пробега, региона: 0", logs.output[-1])

    def test_car_without_mileage_is_not_exported(self):
        self.detail = DETAIL.replace("5,622 km", "")
        self.assertEqual(self.append(), 0)

    def test_site_failure_keeps_saved_cars(self):
        self.append()
        self.output.write_text("", "utf-8")
        self.listed = {}
        self.assertEqual(self.append(), 2)
        self.assertFalse(self.ok)

    def test_blocked_car_pages_are_reported(self):
        self.listed = {str(i): LISTED["1"] for i in range(1, 15)}
        self.detail = "<html>captcha"
        self.append()
        self.assertFalse(self.ok)
        self.assertEqual(len(self.fetched), bobae.MAX_CONSECUTIVE_FAILURES)

    def test_colors(self):
        for text, color in {
            "진회색": "Mouse Gray", "검정투톤 (블랙/레드)": "Black Two-Tone", "기타색상 (젠션 블루)": "Blue",
            "흰색 (초록색 랩핑)": "White", "기타색상": "Other", "": None,
        }.items():
            self.assertEqual(bobae.parse_color(text), color, text)

    def test_models(self):
        for title, model in {
            "BMW X5 M 컴페티션": "X5M", "BMW X5 xDrive 40i M 스포츠": "X5", "BMW 740i xDrive": "7-Series",
            "BMW M340i": "3-Series", "BMW M4 3.0": "M4", "벤츠 마이바흐 GLS 600": "GLS-Class",
            "벤츠 AMG GT 4도어": "AMG GT", "벤츠 E 11세대 E200": "E-Class",
            "랜드로버 레인지로버 스포츠 3.0": "Range Rover Sport", "랜드로버 디스커버리5 3.0": "Discovery",
            "벤틀리 컨티넨탈 플라잉스퍼": "Flying Spur", "페라리 296 GTB": "296",
        }.items():
            self.assertEqual(bobae.split_title(title)[1], model, title)


if __name__ == "__main__":
    unittest.main()
