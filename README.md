# 🚗 Encar Parser & Telegram Bot

Комплексное решение для парсинга автомобилей с корейского сайта [Encar.com](https://www.encar.com) и взаимодействия через Telegram-бота.

## 📋 Содержание

- [Возможности](#-возможности)
- [Архитектура проекта](#-архитектура-проекта)
- [Установка](#-установка)
- [Конфигурация](#-конфигурация)
- [Использование](#-использование)
  - [Парсер](#парсер)
  - [Telegram Bot](#telegram-bot)
- [Документация модулей](#-документация-модулей)
- [Troubleshooting](#-troubleshooting)
- [Тесты](#-тесты)

---

## 🎯 Возможности

### Парсер
- ✅ Сбор ID автомобилей по заданным брендам и моделям
- ✅ Получение детальной информации о каждом автомобиле
- ✅ Автоматический перевод корейских терминов на английский
- ✅ Обработка и фильтрация данных по настраиваемым правилам
- ✅ Продвинутая защита от детекции (Canvas, WebGL, Audio fingerprinting)
- ✅ Инкрементальное сохранение в JSONL формате
- ✅ Поддержка возобновления работы после остановки

### Telegram Bot
- ✅ Получение информации по ссылке на автомобиль
- ✅ Парсинг в реальном времени
- ✅ Отправка фотографий галереей (до 10 изображений)
- ✅ Форматированный вывод характеристик

---

## 🏗 Архитектура проекта

```
.
├── bot/                          # Telegram бот
│   ├── handlers/                 # Обработчики команд
│   │   ├── common.py            # Общие команды (/start, /help)
│   │   └── parser.py            # Парсинг по ссылке
│   ├── config/
│   │   └── settings.py          # Настройки бота
│   └── utils/
│       └── validator.py         # Проверка ссылок
│
├── parser/                       # Парсер Encar.com
│   ├── api/
│   │   └── client.py            # HTTP клиент для Encar API
│   ├── collectors/
│   │   ├── id_collector.py      # Сбор ID автомобилей
│   │   └── details_fetcher.py   # Получение детальной информации
│   ├── processing/
│   │   ├── processor.py         # Обработка данных
│   │   └── rules.py             # Правила обработки и фильтрации
│   ├── translation/
│   │   ├── cache.py             # Кеш переводов
│   │   ├── translator.py        # Переводчик KO -> EN
│   │   └── missing.json         # Непереведенные термины (создается автоматически)
│   ├── scripts/
│   │   ├── fetch_cookies.py     # Получение cookies (undetected)
│   │   ├── run_fetch_cookies.sh # Wrapper для Xvfb
│   │   └── cookies/
│   │       └── headers.json     # Cookies (необязательно, не хранится в git)
│   ├── config/
│   │   └── config.py            # Конфигурация парсера
│   └── main.py                  # Точка входа парсера
│
├── config/                       # Общая конфигурация
│   ├── paths.py                 # Пути проекта
│   └── settings.py              # Базовые настройки
│
├── logger/                       # Система логирования
│   └── logging.py               # Централизованный логгер
│
├── data/                         # Данные (создается автоматически)
│   ├── cars_store.jsonl                  # Все актуальные автомобили (не удаляйте)
│   ├── car_ids_YYYYMMDD_HHMMSS.json      # Собранные ID (с timestamp)
│   ├── duplicated_ids_YYYYMMDD_HHMMSS.json  # Дубликаты (с timestamp)
│   └── details/
│       └── cars_data_YYYYMMDD_HHMMSS.jsonl  # Детали автомобилей (с timestamp)
│
├── logs/                         # Логи (создается автоматически)
│   ├── parser.log
│   └── bot.log
│
├── .env.example                  # Пример переменных окружения
├── requirements.txt              # Python зависимости
└── README.md                     # Этот файл
```

---

## 📦 Установка

Нужен Python 3.10 или новее.

```bash
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m parser.main --mode full
```

Браузер и cookies для сбора не нужны.

## ⚙️ Конфигурация

- `parser/config/config.py`: бренды (`PARAMS`), минимальный год (`MIN_YEAR`) и цена (`MIN_PRICE`), задержки.
- `.env`: только для бота, см. [Telegram Bot](#telegram-bot).

## 🚀 Использование

### Парсер

#### Полный цикл (сбор ID + детали)

```bash
python -m parser.main --mode full
```

Одновременно с Encar тот же запуск собирает импортные автомобили с Bobaedream (те же марки и лимиты, только с указанной ценой). Сайты независимы: при сбое одного берутся его прежние данные, при сбое обоих запуск считается неудачным и сайт не меняется. Уже найденные на Encar по номеру пропускаются.

На сервере `watchdog.py` каждые 30 минут проверяет ежедневную задачу: перезапускает ее после сбоя или зависания (до 3 раз в день, также если не ответил один из сайтов) и отправляет одно письмо, только если повторы не помогли. Также предупреждает, когда логи и данные занимают больше 50 и 100 ГБ. Файлы запусков старше суток сжимает (`archive.py`), а отфильтрованные списки удаляет, если все строки есть в полном файле. Письмо о каждом запуске собирает `email_report.py` (его вызывает `run_pipeline.py` на сервере).

В `server/` лежат копии `run_pipeline.py` и `run-pipeline.bat`: на сервере они находятся на уровень выше репозитория. Данные почты в копии читаются из переменных `PIPELINE_SENDER_EMAIL`, `PIPELINE_SENDER_PASSWORD`, `PIPELINE_RECIPIENT_EMAIL`.

#### Только сбор ID

```bash
python -m parser.main --mode collect
```

#### Только получение деталей

```bash
python -m parser.main --mode fetch
```

#### Продвинутые опции

```bash
# Без перевода
python -m parser.main --mode fetch --no-translate

# С фильтрацией (см. FILTER_CONFIG в rules.py)
python -m parser.main --mode fetch --filter

# Загрузить заново все автомобили
python -m parser.main --mode fetch --redownload

# Добавить новые ID к существующим
python -m parser.main --mode collect --append
```

#### Какие автомобили собираются

Только 2020 года и новее, с ценой от 100 000 000 ₩. Lamborghini, Ferrari и Porsche
собираются все, без ограничений. Меняется в `parser/config/config.py`: `MIN_YEAR`,
`MIN_PRICE` (в единицах по 10 000 ₩) и `NO_LIMIT_BRANDS`.

#### Как работает обновление

Список объявлений собирается полностью (около 200 запросов), а детали загружаются
только для новых автомобилей и тех, у которых изменились цена, пробег или фото.
Снятые с продажи удаляются. Все данные хранятся в `data/cars_store.jsonl`, а каждый
запуск записывает полный актуальный список в новый `cars_data_*.jsonl`.

Первый запуск загружает всё. Прерванный запуск продолжается с того же места.
Страховая история уже загруженного автомобиля обновляется только вместе с ним,
поэтому изредка запускайте `--redownload`.

### Telegram Bot

Скопируйте `.env.example` в `.env` и заполните `BOT_TOKEN` и `BOT_ROOT_ID`.
Бот отвечает только пользователю `BOT_ROOT_ID`.

```bash
python -m bot.bot
```

Бот поддерживает команды:
- `/start` - Начать работу
- `/help` - Справка

Отправьте ссылку на автомобиль:
```
https://fem.encar.com/cars/detail/40647630?carid=40647630
```

---

## 📚 Документация модулей

### Parser API Client (`parser/api/client.py`)

```python
from parser.api.client import EncarAPIClient

client = EncarAPIClient()

# Получить список автомобилей
data = client.get_car_list(
    sell_type="일반",
    brand="현대",
    model="소나타",
    start=0,
    count=100
)

# Получить детали автомобиля
details = client.get_vehicle_details("40647630")

client.close()
```

### Translator (`parser/translation/translator.py`)

```python
from parser.translation.translator import Translator

translator = Translator()

# Перевести текст
translated = translator.translate("가솔린", field_name="fuel")
# Результат: "Gasoline"

# Перевести весь словарь
data = {"fuel": "디젤", "color": "흰색"}
translated_data = translator.translate_dict(data)
# Результат: {"fuel": "Diesel", "color": "White"}

# Статистика
translator.print_statistics()
```

### Data Processor (`parser/processing/processor.py`)

```python
from parser.processing.processor import DataProcessor
from parser.processing.rules import CUSTOM_PROCESSING_RULES

processor = DataProcessor(processing_rules=CUSTOM_PROCESSING_RULES)

# Обработать данные
data = {
    "price": "25000000",
    "mileage": "50000",
    "region": "경기 수원시 권선구"
}

processed = processor.process_dict(data)
# Результат: {"price": 25000000, "mileage": 50000, "region": "경기"}
```

### Кастомные правила обработки

Добавьте свои правила в `parser/processing/rules.py`:

```python
def process_custom_field(value: Any) -> Optional[str]:
    """Ваша логика обработки"""
    return value.upper()

CUSTOM_PROCESSING_RULES = {
    "my_field": process_custom_field,
    # ... другие правила
}
```

### Фильтрация данных

Настройте фильтры в `parser/processing/rules.py`:

```python
FILTER_CONFIG = {
    "enabled": False,           # True = всегда, False = только с --filter
    "min_year": MIN_YEAR,       # Минимальный год (из config.py)
    "max_mileage": 100000,      # Максимальный пробег (км)
    "min_price": MIN_PRICE,     # Минимальная цена (из config.py)
    "allowed_brands": ["Hyundai", "Kia"],  # Только эти бренды
    "allowed_fuels": ["Gasoline", "Diesel"],
}
```

---

## 📊 Формат данных

### Сохраненные детали (`data/details/cars_data_YYYYMMDD_HHMMSS.jsonl`)

```json
{
  "id": "40647630",
  "details": {
    "id": "40647630",
    "vin": "KMHXX00XXXX000000",
    "vehnumber": "12가3456",
    "brand": "Hyundai",
    "model": "Sonata",
    "year": 2023,
    "mileage": 15000,
    "fuel": "Gasoline",
    "transmission": "Automatic",
    "color": "White",
    "price": 2500,
    "region": "Gyeonggi",
    "images": ["https://...", "https://..."],
    "options": {
      "sunroof": true,
      "navigation": true
    },
    "has_accident_history": true,
    "accident_details": [
      {
        "accident_type": "Accidents Caused By Other Drivers",
        "accident_count": 1,
        "total_cost": "372,000"
      }
    ],
    "parsed_at": "2025-01-26 12:00:00"
  }
}
```

- `price` и `originPrice` указаны в единицах по 10 000 ₩ (2500 = 25 000 000 ₩).
- `has_accident_history`: `null` означает, что история не опубликована, а не отсутствие аварий.

## 🧪 Тесты

```bash
python -m unittest discover tests
```

---

## 🔧 Troubleshooting

- **«ошибок подряд, вероятна блокировка»**: подождите и запустите `--mode fetch`, загрузка продолжится.
- **«Неполный список для…»**: список бренда не загрузился. Прежние ID сохранены, повторите запуск.
- **Бот не отвечает**: проверьте, что `BOT_ROOT_ID` в `.env` совпадает с вашим Telegram ID.
- **Термины остались на корейском**: Google ограничил переводы. Добавьте их в `parser/translation/cache.py`.

## 🛡️ Безопасность

### Защита от детекции

Проект использует продвинутые техники обхода:
- **Canvas Fingerprint Spoofing** - уникальный шум для каждой сессии
- **WebGL Masking** - подмена vendor/renderer
- **Audio Context Spoofing** - искажение аудио fingerprint
- **Timing Attack Protection** - шум в `performance.now()`
- **Battery API Spoofing** - реалистичные значения
- **Network Info Masking** - имитация 4G/WiFi

**⚠️ Disclaimer:** Используйте этот инструмент ответственно и в соответствии с законодательством вашей страны и правилами целевого веб-сайта.
