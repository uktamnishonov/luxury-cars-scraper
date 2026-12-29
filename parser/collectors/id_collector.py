"""
Модуль для сбора ID автомобилей из списка
"""

import json
import os
from typing import Dict, List, Optional, Set

from parser.api.client import EncarAPIClient
from parser.config.config import (
    MAX_LIST_OFFSET,
    MIN_PRICE,
    MIN_YEAR,
    NO_LIMIT_BRANDS,
    PARAMS,
    SEARCH_PARAMS,
)
from config.paths import (
    DATA_DIR,
    IDS_FILE,
    DUPLICATED_IDS_FILE,
    get_timestamped_filename,
)
from logger.logging import get_parser_logger


logger = get_parser_logger(__name__)


def _write_json(path, data):
    """Атомарно: обрыв записи не портит уже собранный файл"""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class CarIDCollector:
    """Класс для сбора ID автомобилей"""

    def __init__(self, use_timestamp: bool = True):
        self.client = EncarAPIClient()
        # ID -> отпечаток объявления, по которому видно, изменилось ли оно
        self.collected_ids: Dict[str, Optional[list]] = {}
        self.duplicated_ids: Dict[str, str] = {}
        self.use_timestamp = use_timestamp

        # Generate timestamped filenames if enabled
        if use_timestamp:
            self.ids_file = DATA_DIR / get_timestamped_filename("car_ids")
            self.duplicated_ids_file = DATA_DIR / get_timestamped_filename(
                "duplicated_ids"
            )
        else:
            self.ids_file = IDS_FILE
            self.duplicated_ids_file = DUPLICATED_IDS_FILE

        self._ensure_data_dir()

    @staticmethod
    def _ensure_data_dir():
        """Создает директорию для данных если её нет"""
        DATA_DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _load_existing_ids() -> Dict[str, Optional[list]]:
        """Загружает уже собранные ID из файла"""
        try:
            if IDS_FILE.exists():
                with open(IDS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    listings = data.get("listings", {})
                    return {i: listings.get(i) for i in data.get("ids", [])}
        except Exception as e:
            logger.error(f"Ошибка загрузки существующих ID: {e}")

        return {}

    def _save_ids(self):
        """Сохраняет собранные ID в JSON файл"""
        data = {
            "total_count": len(self.collected_ids),
            "ids": sorted(self.collected_ids),
            "listings": self.collected_ids,
        }
        _write_json(self.ids_file, data)
        # Этот файл читает этап получения деталей
        _write_json(IDS_FILE, data)
        logger.info(f"Сохранено {len(self.collected_ids)} ID в {self.ids_file}")

    def _save_duplicated_ids(self):
        """Сохраняет дублированные ID в JSON файл"""
        _write_json(self.duplicated_ids_file, self.duplicated_ids)
        _write_json(DUPLICATED_IDS_FILE, self.duplicated_ids)
        logger.info(
            f"Сохранено {len(self.duplicated_ids)} дублированных ID в {self.duplicated_ids_file}"
        )

    def _get_ids(
        self,
        sell_type: str,
        brand: str,
        model: str,
        current_count: int,
        year_from: int = None,
    ) -> bool:
        """Собирает ID одного бренда/модели. Возвращает False, если список неполный"""
        logger.info(
            f"📦 Начинаем сбор ID для бренда: {brand}, модель: {model}, "
            f"тип продажи: {sell_type}, год от: {year_from}"
        )
        seen: Set[str] = set()
        total_cars = 0

        # Больше MAX_LIST_OFFSET за один проход не получить, остаток берем с конца.
        # shortcut: покрывает до 20 000 машин на запрос, дальше нужно делить по годам
        for sort in ("MileageAsc", "MileageDesc"):
            for start in range(0, MAX_LIST_OFFSET, current_count):
                response = self.client.get_car_list(
                    sell_type=sell_type,
                    brand=brand,
                    model=model,
                    start=start,
                    count=current_count,
                    year_from=year_from,
                    sort=sort,
                )
                results = (response or {}).get("SearchResults", [])
                if not results:
                    break

                total_cars = response.get("Count", 0)
                for car in results:
                    self._add_car(car, seen, limited=brand not in NO_LIMIT_BRANDS)

                logger.info(
                    f"{brand} {model}: {len(seen)}/{total_cars}, всего ID: {len(self.collected_ids)}, "
                    f"дублированных: {len(self.duplicated_ids)}"
                )
                if len(seen) >= total_cars or start + current_count >= total_cars:
                    break

            if total_cars <= MAX_LIST_OFFSET:
                break

        # Список меняется во время сбора, поэтому допускаем небольшое расхождение
        if not seen or len(seen) < total_cars * 0.95:
            logger.error(f"❌ {brand} {model}: собрано {len(seen)} из {total_cars}")
            return False
        return True

    def _add_car(self, car: dict, seen: Set[str], limited: bool):
        car_id = str(car.get("Id") or "")
        if not car_id:
            return
        seen.add(car_id)
        # Год и цена есть уже в списке, поэтому лишние детали не загружаем
        if limited and int(car.get("FormYear") or 0) < (MIN_YEAR or 0):
            return
        if limited and (car.get("Price") or 0) < (MIN_PRICE or 0):
            return
        if car.get("ServiceCopyCar") == "DUPLICATION":
            original_id = str(car.get("Photo", "")).split(sep="/")[-1][:-1]
            self.duplicated_ids[original_id] = car_id
        else:
            photo_dates = [p.get("updatedDate") or "" for p in car.get("Photos") or []]
            self.collected_ids[car_id] = [
                car.get("Price"),
                car.get("Mileage"),
                max(photo_dates, default=""),
            ]

    def collect_all_ids(self, append_mode: bool = False) -> List[str]:
        """
        Собирает все ID автомобилей

        Args:
            append_mode: Если True, добавляет к существующим ID, иначе перезаписывает

        Returns:
            Список всех собранных ID
        """
        if append_mode:
            self.collected_ids = self._load_existing_ids()
            logger.info(f"Загружено {len(self.collected_ids)} существующих ID")

        sell_type = SEARCH_PARAMS["sell_type"]
        current_count = SEARCH_PARAMS["current_count"]

        logger.info(f"{'=' * 50}")
        logger.info(f"Начало сбора айди автомобилей.")
        logger.info(f"{'=' * 50}")

        incomplete = []
        last_error = "списки пусты"
        for brand, brand_params in PARAMS.items():
            # Извлекаем параметры для бренда
            if isinstance(brand_params, dict):
                year_from = brand_params.get("year_from")
                models = brand_params.get("models", "")  # Пустая строка = все модели
            else:
                # Поддержка старого формата (строка или список)
                year_from = None
                models = brand_params

            for model in models if isinstance(models, list) else [models]:
                try:
                    complete = self._get_ids(
                        sell_type, brand, model, current_count, year_from
                    )
                except Exception as e:
                    logger.error(f"Ошибка при обработке {brand} {model}: {e}")
                    last_error = e
                    complete = False
                if not complete:
                    incomplete.append(f"{brand} {model}".strip())

        if incomplete and not self.collected_ids:
            raise RuntimeError(f"ни один список не получен: {last_error}")

        if incomplete:
            # Неполный сбор не должен затирать ранее собранные ID
            self.collected_ids = {**self._load_existing_ids(), **self.collected_ids}
            logger.error(
                f"⚠️ Неполный список для: {', '.join(incomplete)}. Прежние ID сохранены."
            )

        self._save_ids()
        self._save_duplicated_ids()
        logger.info(
            f"Сбор завершен. Итого уникальных ID: {len(self.collected_ids)}. "
            f"Итого дублированных ID: {len(self.duplicated_ids)}"
        )

        return sorted(list(self.collected_ids))

    def get_collected_ids(self) -> List[str]:
        """Возвращает список собранных ID"""
        return sorted(list(self.collected_ids))

    def close(self):
        """Закрывает соединения"""
        self.client.close()
