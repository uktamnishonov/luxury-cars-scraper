"""
Модуль для получения детальной информации об автомобилях
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

# UTF-8 console encoding fix for emoji output on Windows (only wrap once)
if sys.platform.startswith("win") and sys.stdout.encoding != 'utf-8':
    try:
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        # Already wrapped or no buffer available
        pass

from logger.logging import get_parser_logger
from config.paths import (
    CARS_STORE_FILE,
    DATA_DETAILS_DIR,
    IDS_FILE,
    get_timestamped_filename,
)

from parser.api.client import EncarAPIClient
from parser.config.config import (
    FIELDS_TO_EXTRACT,
    SMALL_FIELDS_TO_EXTRACT,
    MAX_CONSECUTIVE_FAILURES,
    OPTIONS,
)
from parser.processing.processor import DataProcessor
from parser.processing.rules import (
    CUSTOM_PROCESSING_RULES,
    FILTER_CONFIG,
    apply_filters,
)
from parser.translation.translator import Translator


logger = get_parser_logger(__name__)


def parse_accident_record(record: Optional[dict]) -> dict:
    """
    Преобразует страховую историю API в has_accident/details.
    has_accident=None означает "неизвестно": история не опубликована.
    """
    if not record or not record.get("openData"):
        return {"has_accident": None, "details": []}

    # Прямой доступ по ключам: если API изменится, нужна ошибка, а не "аварий нет"
    total_loss_count = record["totalLossCnt"] or 0
    flood_count = (record["floodTotalLossCnt"] or 0) + (record["floodPartLossCnt"] or 0)
    found = [
        ("Accidents Caused By Other Drivers", record["myAccidentCnt"], record["myAccidentCost"]),
        ("Accidents Caused By This Car's Owner", record["otherAccidentCnt"], record["otherAccidentCost"]),
        ("Total Loss", total_loss_count, None),
        ("Flood Damage", flood_count, None),
    ]
    details = [
        {
            "accident_type": accident_type,
            "accident_count": count,
            "total_cost": None if cost is None else f"{cost:,}",
        }
        for accident_type, count, cost in found
        if count
    ]
    return {"has_accident": bool(details), "details": details}


class VehicleDetailsFetcher:
    """Класс для получения детальной информации об автомобилях"""

    def __init__(
        self,
        output_file: str = None,
        check_history: bool = True,
        use_timestamp: bool = True,
    ):
        self.client = EncarAPIClient()
        self.translator = Translator()
        self.processor = DataProcessor(processing_rules=CUSTOM_PROCESSING_RULES)

        # Generate timestamped filename if enabled and no output_file specified
        if use_timestamp and output_file is None:
            self.output_file = get_timestamped_filename("cars_data", "jsonl")
        elif output_file is None:
            self.output_file = "cars_data.jsonl"
        else:
            self.output_file = output_file

        self.check_history = check_history
        self._ensure_details_dir()

    def _ensure_details_dir(self):
        """Создает директорию для деталей если её нет"""
        DATA_DETAILS_DIR.mkdir(parents=True, exist_ok=True)

    def _load_listings(self) -> Dict[str, Optional[list]]:
        """Загружает ID из файла вместе с отпечатками объявлений"""
        if not IDS_FILE.exists():
            logger.error(f"Файл {IDS_FILE} не найден. Сначала запустите сбор ID.")
            return {}

        with open(IDS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        listings = data.get("listings", {})
        logger.info(f"Загружено {len(data['ids'])} ID для обработки")
        return {i: listings.get(i) for i in data["ids"]}

    @staticmethod
    def _load_store(path: Optional[Path] = None) -> Dict[str, dict]:
        """Загружает ранее полученные автомобили. Для одного ID действует последняя запись"""
        path = path or CARS_STORE_FILE
        store = {}
        if not path.exists():
            return store

        valid_size = 0
        with open(path, "rb") as f:
            for line in f:
                # Последняя строка могла оборваться при аварийной остановке
                if not line.endswith(b"\n"):
                    break
                record = json.loads(line)
                store[record["id"]] = record
                valid_size += len(line)
        os.truncate(path, valid_size)
        return store

    @staticmethod
    def _write_jsonl(path: Path, records):
        """Атомарно записывает файл целиком"""
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        os.replace(tmp, path)

    def _extract_fields(self, details: dict, fields_map: dict) -> dict:
        """
        Извлекает только нужные поля из вложенного словаря API
        fields_map: {новое_имя: [путь, до, ключа]}
        """
        extracted = {}
        for key, path in fields_map.items():
            value = details
            try:
                for p in path:
                    value = value[p]

                # Handle special URL fields
                if key == "url":
                    extracted[key] = f"https://fem.encar.com/cars/detail/{value}"
                elif key == "diagnosis_report_url":
                    extracted[key] = (
                        f"https://fem.encar.com/cars/report/diagnosis/{value}"
                    )
                elif key == "inspection_report_url":
                    extracted[key] = (
                        f"https://fem.encar.com/cars/report/inspect/{value}"
                    )
                elif key == "accident_report_url":
                    extracted[key] = (
                        f"https://fem.encar.com/cars/report/accident/{value}"
                    )
                else:
                    extracted[key] = value
            except (KeyError, TypeError):
                extracted[key] = None
        return extracted

    def _parse_options(self, options_data: dict | None) -> dict:
        """Преобразует данные об опциях API в словарь True/False, проверяя только 'standard'"""
        result = {key: False for key in OPTIONS.keys()}
        if not options_data or "standard" not in options_data:
            return result

        standard_codes = set(options_data.get("standard", []))

        for name, code_str in OPTIONS.items():
            for code in code_str.split():
                if code in standard_codes:
                    result[name] = True
                    break

        return result

    def _check_accident_history(self, details: dict) -> dict:
        """Получает историю аварий. Номер и ID берутся из ответа API"""
        if not self.check_history or not details.get("vehicleNo"):
            return parse_accident_record(None)
        return parse_accident_record(
            self.client.get_accident_record(details["vehicleId"], details["vehicleNo"])
        )

    def _fetch_one(
        self, vehicle_id: str, translate: bool, process_data: bool
    ) -> Optional[dict]:
        """Загружает один автомобиль. Возвращает None, если он снят с продажи"""
        details = self.client.get_vehicle_details(vehicle_id)
        if not details:
            return None

        result = self._extract_fields(details, FIELDS_TO_EXTRACT)
        result["options"] = self._parse_options(details.get("options"))

        accident_info = self._check_accident_history(details)
        result["has_accident_history"] = accident_info["has_accident"]
        result["accident_details"] = accident_info["details"]

        if process_data:
            result = self.processor.process_dict(result)
        if translate:
            result = self.translator.translate_dict(result)

        result["parsed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return result

    def _fetch_batch(self, keys: Dict[str, list], store: Dict[str, dict], **options) -> List[str]:
        """
        Загружает автомобили и сразу дописывает каждый в хранилище.

        Args:
            keys: {ID: ключ актуальности, который сохраняется вместе с записью}
            store: Хранилище в памяти, обновляется на месте

        Returns:
            ID, которые не удалось загрузить
        """
        failed = []
        consecutive_failures = 0

        with open(CARS_STORE_FILE, "a", encoding="utf-8") as f:
            for idx, (vehicle_id, key) in enumerate(keys.items(), 1):
                try:
                    details = self._fetch_one(vehicle_id, **options)
                    consecutive_failures = 0
                except Exception as e:
                    failed.append(vehicle_id)
                    consecutive_failures += 1
                    logger.error(f"[{idx}/{len(keys)}] ✗ ID {vehicle_id}: {e}")
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        raise RuntimeError(
                            f"{consecutive_failures} ошибок подряд, вероятна блокировка. "
                            "Загруженные данные сохранены: запустите --mode fetch позже."
                        ) from e
                    continue

                if details is None:
                    store.pop(vehicle_id, None)
                    logger.info(f"[{idx}/{len(keys)}] ID {vehicle_id}: снят с продажи")
                    continue

                store[vehicle_id] = {"id": vehicle_id, "key": key, "details": details}
                f.write(json.dumps(store[vehicle_id], ensure_ascii=False) + "\n")
                f.flush()
                logger.info(f"[{idx}/{len(keys)}] ID {vehicle_id}: сохранен")
        return failed

    def fetch_details(
        self,
        vehicle_ids: Optional[List[str]] = None,
        skip_existing: bool = True,
        translate: bool = True,
        process_data: bool = True,
        apply_data_filters: Optional[bool] = None,
        download: bool = True,
    ) -> Optional[Path]:
        """
        Загружает новые и изменившиеся автомобили, убирает снятые с продажи
        и записывает полный актуальный список в новый файл.

        Args:
            vehicle_ids: Список ID автомобилей. Если None, загружает из файла
            skip_existing: False = загрузить заново все автомобили
            translate: Переводить ли корейские термины на английский
            process_data: Применять ли правила обработки данных
            apply_data_filters: Применять ли фильтры. None = из конфига
            download: False = только записать файл из ранее загруженных
        """
        # Запуск по явному списку ID всегда загружает их и не трогает остальные
        full_run = vehicle_ids is None
        if full_run:
            listings = self._load_listings()
        else:
            known = self._load_listings() if IDS_FILE.exists() else {}
            listings = {str(i): known.get(str(i)) for i in vehicle_ids}

        if not listings:
            logger.warning("Нет ID для обработки")
            return None

        if apply_data_filters is None:
            apply_data_filters = FILTER_CONFIG.get("enabled", False)

        options = {"translate": translate, "process_data": process_data}
        keys = {i: [listing, translate, process_data] for i, listing in listings.items()}

        store = self._load_store()
        new = [i for i in keys if i not in store]
        changed = [i for i in keys if i in store and store[i]["key"] != keys[i]]
        removed = [i for i in store if i not in keys] if full_run else []
        pending = keys
        if full_run and skip_existing:
            pending = {i: keys[i] for i in new + changed}
        if not download:
            pending = {}

        logger.info("=" * 60)
        logger.info(
            f"Объявлений: {len(keys)}. Новых: {len(new)}, изменилось: {len(changed)}, "
            f"снято: {len(removed)}. Загружаем: {len(pending)}"
        )
        logger.info("=" * 60)

        failed = self._fetch_batch(pending, store, **options)
        if failed:
            logger.info(f"🔄 Повторная попытка для {len(failed)} автомобилей")
            failed = self._fetch_batch({i: keys[i] for i in failed}, store, **options)

        for vehicle_id in removed:
            del store[vehicle_id]
        # Убираем из файла снятые с продажи и устаревшие версии записей
        self._write_jsonl(CARS_STORE_FILE, store.values())

        current = [store[i] for i in keys if i in store]
        result = [
            {"id": r["id"], "details": r["details"]}
            for r in current
            if not apply_data_filters or apply_filters(r["details"], FILTER_CONFIG)
        ]
        path = DATA_DETAILS_DIR / self.output_file
        self._write_jsonl(path, result)

        # Итоговая статистика
        logger.info("=" * 60)
        logger.info("✅ ОБРАБОТКА ЗАВЕРШЕНА")
        logger.info(f"  Файл: {path}")
        logger.info(f"  Автомобилей в файле: {len(result)}")
        logger.info(f"  Отфильтровано: {len(current) - len(result)}")
        logger.info(f"  Ошибок: {len(failed)}")
        if failed:
            logger.warning(f"  Не обновлены: {', '.join(failed)}")
        logger.info("=" * 60)

        # Статистика переводов
        if translate:
            self.translator.print_statistics()

        # Статистика обработки данных
        if process_data:
            self.processor.print_statistics()

        return path

    def fetch_single_car_details(
        self,
        vehicle_id: str,
        translate: bool = True,
        process_data: bool = True,
    ):
        logger.info(f"Получаем детали для ID: {vehicle_id}")

        details = self.client.get_vehicle_details(vehicle_id)

        if details:
            filtered_details = self._extract_fields(details, SMALL_FIELDS_TO_EXTRACT)

            if process_data:
                filtered_details = self.processor.process_dict(filtered_details)

            if translate:
                filtered_details = self.translator.translate_dict(filtered_details)

            filtered_details["parsed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            logger.info(f"ID {vehicle_id} успешно обработан")

            return filtered_details
        else:
            logger.warning(f"ID {vehicle_id} не найден")
            return None

    def close(self):
        """Закрывает соединения"""
        self.client.close()
