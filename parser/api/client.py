"""
API клиент для взаимодействия с Encar.com API
"""

import json
import time
import random
from typing import Dict, Optional
import requests

from logger.logging import get_parser_logger

from config.paths import PARSER_COOKIES_DIR

from parser.config.config import (
    API_ACCIDENT_RECORD_ENDPOINT,
    API_BASE_URL,
    API_LIST_ENDPOINT,
    API_VEHICLE_DETAIL_ENDPOINT,
    DEFAULT_USER_AGENT,
    DELAY_BETWEEN_REQUESTS,
    DELAY_RANDOMIZATION,
    REQUEST_TIMEOUT,
    RETRY_ATTEMPTS,
)

logger = get_parser_logger(__name__)


class EncarAPIError(Exception):
    """Запрос не удался: сеть, блокировка или неожиданный ответ"""


class EncarAPIClient:
    """Клиент для работы с Encar API"""

    def __init__(self, headers_file: str = f"{PARSER_COOKIES_DIR}/headers.json"):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "application/json",
                "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": "https://www.encar.com/",
                "Origin": "https://www.encar.com",
                "X-Requested-With": "XMLHttpRequest",
            }
        )

        try:
            with open(headers_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Устанавливаем cookies в сессию
            for c in data.get("cookies", []):
                name = c.get("name")
                value = c.get("value")
                if not name or value is None:
                    continue
                self.session.cookies.set(
                    name=name,
                    value=value,
                    domain=c.get("domain"),
                    path=c.get("path", "/"),
                )

            # Устанавливаем User-Agent из файла
            ua = data.get("user_agent")
            if ua:
                self.session.headers.update({"User-Agent": ua})

            logger.info(f"Cookies и UA успешно загружены из {headers_file}")

        except FileNotFoundError:
            logger.info(f"{headers_file} не найден, работаем без cookies")

    def _make_request(self, url: str, params: Optional[Dict] = None) -> Optional[Dict]:
        """
        Выполняет HTTP запрос с повторными попытками при ошибках.

        Returns:
            Dict с JSON ответом или None, если объекта не существует (404)

        Raises:
            EncarAPIError: если получить корректный ответ не удалось
        """
        for attempt in range(RETRY_ATTEMPTS):
            wait_time = 2**attempt  # Экспоненциальная задержка
            try:
                logger.info(f"Запрос: {url} (попытка {attempt + 1}/{RETRY_ATTEMPTS})")
                response = self.session.get(
                    url, params=params, timeout=(10, REQUEST_TIMEOUT)
                )

                # Для снятых объявлений 404 пустой; 404 с телом - это отказ в доступе
                if response.status_code == 404 and not response.content:
                    self._apply_delay()
                    return None
                if response.status_code in (401, 403, 407):
                    raise EncarAPIError(f"Доступ запрещен ({response.status_code}): {url}")
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After", "")
                    wait_time = min(int(retry_after), 300) if retry_after.isdigit() else 30

                response.raise_for_status()
                json_data = response.json()

                if not isinstance(json_data, dict) or json_data.get("error"):
                    raise EncarAPIError(f"Неожиданный ответ API: {str(json_data)[:200]}")

                self._apply_delay()
                return json_data

            # Ошибка разбора JSON в requests тоже RequestException
            except requests.exceptions.RequestException as e:
                logger.error(f"Ошибка запроса (попытка {attempt + 1}): {e}")
                if attempt == RETRY_ATTEMPTS - 1:
                    raise EncarAPIError(f"Все попытки исчерпаны для {url}: {e}") from e
                logger.info(f"Повтор через {wait_time} секунд...")
                time.sleep(wait_time)

    def _apply_delay(self):
        """Применяет случайную задержку между запросами для избежания блокировки"""
        delay = DELAY_BETWEEN_REQUESTS + random.uniform(0, DELAY_RANDOMIZATION)
        time.sleep(delay)

    def get_car_list(
        self,
        sell_type: str,
        brand: str,
        model: str,
        start: int,
        count: int,
        year_from: Optional[int] = None,
        sort: str = "MileageAsc",
    ) -> Optional[Dict]:
        """
        Получает список автомобилей

        Args:
            sell_type: Тип продажи
            brand: Бренд автомобиля
            model: Модель автомобиля
            start: Начальная позиция
            count: Количество результатов
            year_from: Минимальный год выпуска (опционально)
            sort: Порядок сортировки (MileageAsc или MileageDesc)

        Returns:
            Dict с результатами или None
        """
        url = f"{API_BASE_URL}{API_LIST_ENDPOINT}"

        # Формируем query параметр
        query = f"And.Hidden.N._.CarType.A._.Manufacturer.{brand}."

        # Добавляем ModelGroup только если модель указана
        if model:
            query += f"_.ModelGroup.{model}."

        # Добавляем фильтр по году если указан (до SellType)
        if year_from:
            query += f"_.Year.range({year_from}00..)."

        query += f"_.SellType.{sell_type}."

        sr = f"|{sort}|{start}|{count}"

        params = {"count": "true", "q": query, "sr": sr}

        return self._make_request(url, params)

    def get_vehicle_details(self, vehicle_id: str) -> Optional[Dict]:
        """
        Получает детальную информацию об автомобиле

        Args:
            vehicle_id: ID автомобиля

        Returns:
            Dict с деталями автомобиля или None
        """
        url = f"{API_BASE_URL}{API_VEHICLE_DETAIL_ENDPOINT.format(id=vehicle_id)}"
        return self._make_request(url)

    def get_accident_record(self, vehicle_id: str, vehicle_no: str) -> Optional[Dict]:
        """
        Получает страховую историю автомобиля

        Args:
            vehicle_id: vehicleId из деталей (у копий объявления отличается от ID в списке)
            vehicle_no: Госномер автомобиля

        Returns:
            Dict с историей или None, если она не опубликована
        """
        url = f"{API_BASE_URL}{API_ACCIDENT_RECORD_ENDPOINT.format(id=vehicle_id)}"
        return self._make_request(url, {"vehicleNo": vehicle_no})

    def close(self):
        """Закрывает сессию"""
        self.session.close()
