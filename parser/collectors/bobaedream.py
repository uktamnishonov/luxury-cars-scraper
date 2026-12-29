"""
Сбор автомобилей с Bobaedream (только импортные и только с указанной ценой).
Результат в том же формате, что и у Encar, и дописывается в тот же файл.
"""

import html
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config.paths import BOBAE_STORE_FILE
from logger.logging import get_parser_logger
from parser.collectors.details_fetcher import VehicleDetailsFetcher
from parser.config.config import (
    DEFAULT_USER_AGENT,
    DELAY_BETWEEN_REQUESTS,
    DELAY_RANDOMIZATION,
    MAX_CONSECUTIVE_FAILURES,
    MIN_PRICE,
    MIN_YEAR,
    NO_LIMIT_BRANDS,
    OPTIONS,
    PARAMS,
    REQUEST_TIMEOUT,
)
from parser.processing.rules import process_region_custom
from parser.translation.translator import Translator

logger = get_parser_logger(__name__)

LIST_URL = "https://www.bobaedream.co.kr/mycar/mycar_list.php"
CAR_URL = "https://www.bobaedream.co.kr/mycar/mycar_view.php"
REQUIRED = ("vehnumber", "year", "mileage", "region")

# Названия как у Encar, иначе фильтры сайта не найдут автомобиль
BRANDS = {
    "람보르기니": "Lamborghini",
    "페라리": "Ferrari",
    "롤스로이스": "Rolls-Royce",
    "벤틀리": "Bentley",
    "BMW": "BMW",
    "벤츠": "Mercedes-Benz",
    "랜드로버": "Land Rover",
    "포르쉐": "Porsche",
    "캐딜락": "Cadillac",
}
# Порядок важен: "레인지로버 스포츠" раньше, чем "레인지로버"
MODELS = {
    "람보르기니": {
        "우루스": "Urus", "우라칸": "Huracan", "레부엘토": "Revuelto", "테메라리오": "Temerario",
        "아벤타도르": "Aventador", "가야르도": "Gallardo",
    },
    "페라리": {
        "푸로산게": "Purosangue", "로마": "Roma", "포르토피노": "Portofino", "GTC4(?: 루쏘)?": "GTC4 Lusso",
        "캘리포니아": "California", "12 ?칠린드리": "12Cilindri",
        "(296|488|812|F8|SF90|612|360|458|FF)": r"\1",
    },
    "롤스로이스": {
        "컬리넌": "Cullinan", "고스트": "Ghost", "팬텀": "Phantom", "레이스": "Wraith",
        "스펙터": "Spectre", "던": "Dawn",
    },
    "벤틀리": {
        "(?:컨티넨탈 )?플라잉스퍼": "Flying Spur", "컨티넨탈": "Continental", "벤테이가": "Bentayga",
        "뮬산": "Mulsanne", "아르나지": "Arnage",
    },
    "BMW": {
        r"X2\b": "X2 (F39)", r"(X[3-6]) M(?= |$)(?! 스포츠)": r"\1M",
        r"(X[1-7]|XM|iX[1-3]?|i[3-8]|Z[34]|Z8|M[2-8])(?= |$)": r"\1",
        r"(?:\d )?GT(?= |$)": "Gran Turismo", r"M?(\d)(?:\d\d\w*)?(?= |$)": r"\1-Series",
    },
    "벤츠": {
        "(?:마이바흐 )?스프린터": "Sprinter", "AMG GT": "AMG GT",
        r"(?:마이바흐 |AMG )*(EQ[ABCES])(?=[\d ]|$)": r"\1",
        r"(?:마이바흐 |AMG )*(?:\d세대 )?(GL[ABCES]|CL[AES]|SL[CKS]?|[ABCEGSV])(?=[\d ]|$)": r"\1-Class",
    },
    "랜드로버": {
        "(?:올 뉴 )?레인지로버 이보크": "Range Rover Evoque", "(?:올 뉴 )?레인지로버 벨라": "Range Rover Velar",
        "(?:올 뉴 )?레인지로버 스포츠": "Range Rover Sport", "(?:올 뉴 )?레인지로버": "Range Rover",
        "디스커버리 스포츠": "Discovery Sport", r"(?:올 뉴 )?디스커버리\d?": "Discovery",
        "(?:올 뉴 )?디펜더": "Defender",
    },
    "포르쉐": {
        "718": "718", "박스터|카이맨": "718", "911": "911", "카이엔": "Cayenne", "파나메라": "Panamera",
        "타이칸": "Taycan", "마칸": "Macan",
    },
    "캐딜락": {"에스컬레이드": "Escalade", "리릭": "Lyriq", r"([CX]T\d)": r"\1"},
}
OPTION_NAMES = {
    "sunroof": "선루프 파노라마선루프",
    "head_lamp_(hid,_led)": "HID램프 LED헤드램프",
    "power_electric_trunk": "전동트렁크 스마트트렁크",
    "ghost_door_closing": "압축도어",
    "electric_contacts_side_mirror": "전동사이드미러",
    "aluminum_wheel": "알루미늄휠",
    "roof_rack": "루프랙",
    "thermal_steering_wheel": "열선핸들",
    "paddle_shift": "패들시프트",
    "steering_wheel_remote_control": "리모컨핸들",
    "ecm_room_mirror": "ECM룸미러",
    "high_pass": "하이패스룸미러",
    "airbag_(driver_seat,_passenger_seat)": "동승석에어백",
    "airbag_(side)": "측면에어백",
    "airbag_(curtain)": "커튼에어백",
    "brake_lock_(abs)": "브레이크잠김방지(ABS)",
    "anti_-slip_(tcs)": "미끄럼방지(TCS)",
    "body_posture_control_device_(esc)": "차체자세제어장치(ESC)",
    "tire_air_ap_sensor_(tpms)": "타이어공기압감지(TPMS)",
    "lane_departure_alarm_system_(ldws)": "차선이탈경보(LDWS)",
    "electronic_control_suspension_(ecs)": "전자제어서스펜션(ECS)",
    "parking_detection_sensor_(front,_rear)": "전방센서 후방센서",
    "rear_alarm_system": "후측방경보",
    "rear_camera": "후방카메라",
    "360_degree_around_view": "어라운드뷰",
    "cruise_control_(general,_adaptive)": "크루즈컨트롤 스마트크루즈컨트롤",
    "head_-up_display_(hud)": "헤드업디스플레이(HUD)",
    "electronic_parking_brake_(epb)": "전자주차브레이크(EPB)",
    "automatic_air_conditioner": "자동에어컨",
    "smart_key": "스마트키",
    "auto_light": "오토라이트",
    "curtain/blind_(back_seat,_rear)": "전동햇빛가리개",
    "navigation": "내비게이션(순정) 내비게이션(비순정)",
    "front_seat_av_monitor": "AV시스템",
    "back_seat_av_monitor": "뒷좌석TV",
    "bluetooth": "블루투스",
    "cd_player": "CD플레이어",
    "usb_terminal": "USB",
    "aux_terminal": "AUX",
    "leather_sheet": "가죽시트",
    "electric_seat_(driver_seat,_passenger_seat)": "전동시트(운전석) 전동시트(동승석)",
    "heated_seats_(front_seats,_rear_seats)": "열선시트(앞좌석) 열선시트(뒷좌석)",
    "memory_sheet_(driver's_seat,_passenger_seat)": "메모리시트",
    "ventilation_sheet_(driver's_seat,_passenger_seat)": "통풍시트",
    "massage_sheet": "마사지시트",
}


# Комплектации переводим сами: Google ограничивает запросы и искажает названия
GRADE_WORDS = {
    "하이브리드": "Hybrid", "다이나믹": "Dynamic", "다이내믹": "Dynamic", "오토바이오그래피": "Autobiography",
    "마이바흐": "Maybach", "매틱": "MATIC", "마누팍투어": "Manufaktur", "디젤": "Diesel", "터보": "Turbo",
    "타르가": "Targa", "박스터": "Boxster", "카이맨": "Cayman", "카레라": "Carrera", "카브리올레": "Cabriolet",
    "아주르": "Azure", "그란쿠페": "Gran Coupe", "쿠페": "Coupe", "프리미엄": "Premium", "럭셔리": "Luxury",
    "플래티넘": "Platinum", "퍼스트": "First", "에디션": "Edition", "스포츠": "Sport", "스파이더": "Spider",
    "코어": "Core", "스트라달레": "Stradale", "크로스": "Cross", "투리스모": "Turismo", "투어링": "Touring",
    "마그노": "Magno", "히어로": "Hero", "베이스": "Base", "에보": "Evo", "컴페티션": "Competition",
    "컨버터블": "Convertible", "시리즈": "Series ", "블랙": "Black", "배지": "Badge", "퍼포먼스": "Performance",
    "스피드": "Speed", "스피릿": "Spirit", "퍼포만테": "Performante", "디자인": "Design", "퓨어": "Pure",
    "엑설런스": "Excellence", "바이작": "Weissach", "패키지": "Package", "테크니카": "Tecnica",
    "익스클루시브": "Exclusive", "라인": "Line", "아방가르드": "Avantgarde", "프로": "Pro", "블루텍": "BlueTEC",
    "스페셜": "Special", "그란": "Gran", "보그": "Vogue", "로드스터": "Roadster", "해치백": "Hatchback",
    "슈퍼패스트": "Superfast", "트리뷰토": "Tributo", "플러스": "Plus", "일렉트릭": "Electric",
    "브라부스": "Brabus", "세단": "Sedan", "뮬리너": "Mulliner", "나이트워크": "Night Walk",
    "헤리티지": "Heritage", "옥타": "Octa", "레드": "Red", "모노그램": "Monogram", "리미티드": "Limited",
    "이그제큐티브": "Executive", "그레이트": "Great", "화이트": "White", "인디비주얼": "Individual",
    "챌린지": "Challenge", "라이트": "Light", "스프린터": "Sprinter", "리무진": "Limousine",
}


# Порядок важен: "진회색" раньше, чем "회색"
COLORS = {
    "진주|펄": "Pearl", "진회|쥐색": "Mouse Gray", "은회": "Silver Gray", "회색|그레이": "Gray", "은색|실버": "Silver",
    "검정|블랙": "Black", "연금": "Light Gold", "금색|골드": "Gold", "빨간|레드": "Red",
    "하늘": "Sky Blue", "남색|네이비|진청": "Navy", "청옥": "Turquoise", "파란|청색|블루": "Blue",
    "연두": "Light Green", "녹색|그린|올리브": "Green", "보라|자주|퍼플": "Purple", "노란|옐로": "Yellow",
    "주황|오렌지": "Orange", "분홍|핑크": "Pink", "갈색|브라운": "Brown", "크레용|베이지": "Beige", "흰색|화이트": "White",
}


def parse_color(text: str) -> Optional[str]:
    """'검정투톤 (블랙/레드)' -> 'Black Two-Tone', '기타색상 (젠션 블루)' -> 'Blue'"""
    if not text:
        return None
    base, _, note = text.partition("(")
    for part in (base, note):
        for pattern, name in COLORS.items():
            if re.search(pattern, part):
                return f"{name} Two-Tone" if "투톤" in base else name
    return "Other"


def _find(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.S)
    if not match:
        return ""
    value = re.sub(r"<[^>]+>", " ", match.group(1))
    return " ".join(html.unescape(value).split())


def _number(text: str) -> Optional[int]:
    match = re.match(r"[\d,]*\d", text)
    return int(match.group().replace(",", "")) if match else None


def split_title(title: str):
    """'벤츠 S580 4매틱' -> ('벤츠', 'S-Class', 'S580 4매틱')"""
    brand, _, rest = title.partition(" ")
    for pattern, name in MODELS.get(brand, {}).items():
        match = re.match(pattern, rest)
        if match:
            # У BMW и Mercedes модель видна только по индексу комплектации
            grade = rest if brand in ("BMW", "벤츠") else rest[match.end():].strip()
            return brand, match.expand(name), grade
    return brand, rest.split(" ")[0], rest


def translate_grade(grade: str) -> str:
    """'S580L 4매틱' -> 'S580L 4MATIC'. Незнакомые слова остаются переводчику"""
    grade = re.sub(r"(\d+)세대", r"Gen \1", grade)
    grade = re.sub(r"(\d+)인승", r"\1-seater", grade)
    grade = re.sub(r"(\d+)도어", r"\1-door", grade)
    grade = re.sub(r"(\d+)주년", r"\1th Anniversary", grade)
    grade = re.sub(r"[가-힣]+", lambda m: GRADE_WORDS.get(m.group(), m.group()), grade)
    return " ".join(grade.split())


def parse_list(page: str) -> Dict[str, dict]:
    cars = {}
    for item in re.split(r'<li class="product-item', page)[1:]:
        car_id = re.search(r"mycar_view\.php\?no=(\d+)", item).group(1)
        price = _find(r'mode-cell price">(.*?)</div>', item)
        year = _number(_find(r'mode-cell year">(.*?)</div>', item))
        cars[car_id] = {
            "title": _find(r'<p class="tit[^>]*>(.*?)</p>', item),
            # Год из двух цифр: 98 -> 1998
            "year": None if year is None else year + (2000 if year <= datetime.now().year % 100 + 1 else 1900),
            # "[가격상담]", "계약" и "보류" цены не содержат
            "price": _number(price) if price.endswith("만원") else None,
            "mileage": _find(r'mode-cell km">(.*?)</div>', item),
            "fuel": _find(r'mode-cell fuel">(.*?)</div>', item),
            "seating": _number(_find(r">\s*(\d+)인승", item)),
            "photo": _find(r'<img src="([^"]+)"', item),
        }
    return cars


def is_wanted(car: dict) -> bool:
    brand = car["title"].split(" ")[0]
    if brand not in PARAMS or not car["price"]:
        return False
    if brand in NO_LIMIT_BRANDS:
        return True
    return (car["year"] or 0) >= (MIN_YEAR or 0) and car["price"] >= (MIN_PRICE or 0)


def parse_car(car_id: str, car: dict, page: str) -> Optional[dict]:
    """Разбирает страницу автомобиля. None = снят с продажи или цена скрыта"""
    if "존재하지 않는 차량" in page:
        return None
    if "기본정보" not in page:
        raise ValueError("неожиданная страница")

    price_text = _find(r'<span class="price">(.*?)</span>', page)
    if not _number(price_text):
        return None

    def cell(name: str) -> str:
        return _find(rf"<th[^>]*>\s*{name}\s*</th>\s*<td[^>]*>(.*?)</td>", page)

    brand, model, grade = split_title(car["title"])
    year_text = cell("연식")  # "2021.07 (20년형)": Encar указывает модельный год
    model_year = re.search(r"\((\d\d)년형\)", year_text)
    registered = re.search(r"최초등록 (\d\d)/(\d\d)/(\d\d)", page)
    listed_at = "20{}-{}-{}T00:00:00".format(*registered.groups()) if registered else None
    images = re.findall(r'data-fancybox="gallery" href="(//file\d*\.bobaedream\.co\.kr/[^"\s]+)"', page)
    enabled = set(re.findall(r"disabled\"\s*checked\s*/>\s*<label[^>]*>\s*<button[^>]*>([^<]+)<", page))

    return {
        "id": f"bobae-{car_id}",
        "vin": None,
        "vehnumber": _find(r"차량번호\s*([^<\s]+)", page) or None,
        "registDateTime": listed_at,
        "modifyDateTime": listed_at,
        "brand": BRANDS.get(brand, brand),
        "model": model,
        "grade": translate_grade(grade) or None,
        "configuration": None,
        "year": 2000 + int(model_year.group(1)) if model_year else _number(year_text),
        "domestic": False,
        "originPrice": None,
        "price": _number(price_text),
        "mileage": _number(cell("주행거리")),
        "fuel": car["fuel"] or None,
        "transmission": cell("변속기") or None,
        "car_type": None,
        "color": parse_color(cell("색상")),
        "seating": car["seating"],
        "displacement": _number(cell("배기량")),
        "region": process_region_custom(_find(r"<dt>주소</dt>\s*<dd>(.*?)<(?:button|/dd)", page)),
        "seller_type": None,
        "seller_id": None,
        "dealer_name": _find(r'class="seller-state">.*?<dt><b>(.*?)</b>', page) or None,
        "dealer_firm_name": _find(r"<dt>소속</dt>\s*<dd>(.*?)<", page) or None,
        "encar_diagnosis": None,
        "has_ev_battery_info": None,
        "images": [f"https:{url}" for url in dict.fromkeys(images)],
        "url": f"{CAR_URL}?no={car_id}&gubun=I",
        "diagnosis_report_url": None,
        "inspection_report_url": None,
        "accident_report_url": None,
        "options": {
            key: any(name in enabled for name in OPTION_NAMES.get(key, "").split()) for key in OPTIONS
        },
        # "무사고" на странице пишет сам продавец, поэтому история неизвестна
        "has_accident_history": None,
        "accident_details": [],
        "parsed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


class BobaedreamCollector:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = DEFAULT_USER_AGENT
        retry = Retry(total=3, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.translator = Translator()

    def _get(self, url: str, **params) -> str:
        response = self.session.get(url, params=params, timeout=(10, REQUEST_TIMEOUT))
        response.raise_for_status()
        time.sleep(DELAY_BETWEEN_REQUESTS + random.uniform(0, DELAY_RANDOMIZATION))
        return response.content.decode("utf-8", errors="replace")

    def collect_list(self) -> Dict[str, dict]:
        cars, page, last = {}, 1, 1
        while page <= last:
            text = self._get(LIST_URL, gubun="I", page=page, order="S11", view_size=70)
            found = parse_list(text)
            if not found:
                # Неполный список выглядел бы как массовая продажа
                raise ValueError(f"страница {page} из {last} пуста")
            cars.update(found)
            last = max([last, *map(int, re.findall(r"pageClick\((\d+)\)", text))]) if page == 1 else last
            page += 1
        return cars

    def update(self) -> Dict[str, dict]:
        """Загружает новые и изменившиеся автомобили, убирает снятые с продажи"""
        store = VehicleDetailsFetcher._load_store(BOBAE_STORE_FILE)
        listed = self.collect_list()
        wanted = {i: car for i, car in listed.items() if is_wanted(car)}
        pending = {i: car for i, car in wanted.items() if store.get(i, {}).get("key") != car}
        removed = [i for i in store if i not in wanted]
        logger.info(
            f"Bobaedream: в списке {len(listed)}, подходят {len(wanted)}, "
            f"снято {len(removed)}, загружаем {len(pending)}"
        )
        for car_id in removed:
            del store[car_id]

        failures = 0
        for idx, (car_id, car) in enumerate(pending.items(), 1):
            try:
                details = parse_car(car_id, car, self._get(CAR_URL, no=car_id, gubun="I"))
                failures = 0
            except Exception as e:
                failures += 1
                logger.error(f"Bobaedream [{idx}/{len(pending)}] {car_id}: {e}")
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    break
                continue
            if details is None:
                store.pop(car_id, None)
                continue
            store[car_id] = {"id": car_id, "key": car, "details": self.translator.translate_dict(details)}
            logger.info(f"Bobaedream [{idx}/{len(pending)}] {car_id}: сохранен")

        VehicleDetailsFetcher._write_jsonl(BOBAE_STORE_FILE, store.values())
        if failures >= MAX_CONSECUTIVE_FAILURES:
            raise RuntimeError(f"{failures} ошибок подряд, остальное в следующий раз")
        return store


def collect() -> Tuple[Dict[str, dict], bool]:
    """Возвращает автомобили и False, если сайт недоступен и это прежние данные"""
    collector = BobaedreamCollector()
    try:
        return collector.update(), True
    except Exception as e:
        logger.error(f"❌ Bobaedream недоступен, берем прежние данные: {e}")
        return VehicleDetailsFetcher._load_store(BOBAE_STORE_FILE), False
    finally:
        collector.session.close()


def append_cars(path: Path, store: Dict[str, dict]) -> int:
    """Дописывает автомобили Bobaedream, которых нет на Encar"""
    with open(path, encoding="utf-8") as f:
        encar = {json.loads(line)["details"].get("vehnumber") for line in f}
    added, on_encar, own = 0, 0, set()
    with open(path, "a", encoding="utf-8") as f:
        for record in store.values():
            details = record["details"]
            # Импорт на сайт связывает фото по номеру и без этих полей отклоняет всю партию
            if any(details[key] is None for key in REQUIRED) or details["vehnumber"] in own:
                continue
            if details["vehnumber"] in encar:
                on_encar += 1
                continue
            own.add(details["vehnumber"])
            f.write(json.dumps({"id": details["id"], "details": details}, ensure_ascii=False) + "\n")
            added += 1
    # Число "уже есть на Encar" читает email_report.py
    logger.info(
        f"✅ Bobaedream: добавлено {added} из {len(store)}, уже есть на Encar: {on_encar}, "
        f"повторы или без номера, года, пробега, региона: {len(store) - added - on_encar}"
    )
    return added
