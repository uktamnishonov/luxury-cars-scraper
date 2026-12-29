"""
Главный файл для запуска парсера Encar.com
"""

import sys
import argparse
import platform
import io
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

# Windows UTF-8 encoding fix for emoji output (only wrap if not already done)
if sys.platform.startswith("win") and sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        # Already wrapped or no buffer available
        pass

from logger.logging import get_parser_logger
from parser.collectors import bobaedream
from parser.collectors.details_fetcher import VehicleDetailsFetcher
from parser.collectors.id_collector import CarIDCollector


logger = get_parser_logger(__name__)


def collect_ids(append: bool = False):
    logger.info("=" * 60)
    """
    Собирает ID автомобилей

    Args:
        append: Добавлять к существующим ID или перезаписать
    """
    logger.info("🚗 ЭТАП 1: Сбор ID автомобилей")
    logger.info("=" * 60)

    collector = CarIDCollector()
    try:
        ids = collector.collect_all_ids(append_mode=append)
        logger.info(f"✅ Собрано {len(ids)} уникальных ID")
        return ids
    finally:
        collector.close()


def fetch_details(
    vehicle_ids: Optional[List[str]] = None,
    skip_existing: bool = True,
    translate: bool = True,
    process_data: bool = True,
    apply_filters: Optional[bool] = None,
    check_history: bool = True,
    download: bool = True,
):
    """
    Получает детальную информацию об автомобилях

    Args:
        vehicle_ids: Список ID автомобилей для обработки (опционально)
        skip_existing: Загружать только новые и изменившиеся
        translate: Переводить корейские термины
        process_data: Применять правила обработки данных
        apply_filters: Применять фильтры данных (None = из FILTER_CONFIG)
        check_history: Проверять историю аварий
        download: False = только записать файл из ранее загруженных
    """
    logger.info("=" * 60)
    logger.info("📝 ЭТАП 2: Получение деталей автомобилей")
    logger.info("=" * 60)

    fetcher = VehicleDetailsFetcher(check_history=check_history)
    try:
        return fetcher.fetch_details(
            vehicle_ids=vehicle_ids,
            skip_existing=skip_existing,
            translate=translate,
            process_data=process_data,
            apply_data_filters=apply_filters,
            download=download,
        )
    finally:
        fetcher.close()


def scrape_all(collect: bool, append: bool = False, **options):
    """
    Собирает Encar и Bobaedream одновременно и независимо: при сбое одного сайта
    берутся его прежние данные. Если недоступны оба, запуск считается неудачным.
    """
    with ThreadPoolExecutor(1) as pool:
        bobae = pool.submit(bobaedream.collect)
        encar_ok = True
        try:
            if collect:
                collect_ids(append=append)
            path = fetch_details(**options)
        except Exception as e:
            encar_ok = False
            logger.error(f"❌ Encar недоступен, берем прежние данные: {e}")
        store, bobae_ok = bobae.result()

    if not encar_ok:
        if not bobae_ok:
            raise RuntimeError("Encar и Bobaedream недоступны")
        path = fetch_details(**options, download=False)
    # Без автомобилей Encar импорт удалил бы их все с сайта
    if not path or not path.stat().st_size:
        raise RuntimeError("нет данных Encar")
    bobaedream.append_cars(path, store)


def main():
    """Главная функция"""
    parser = argparse.ArgumentParser(
        description="Парсер данных с Encar.com",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:

  Полный цикл (сбор + получение деталей):
    python -m parser.main --mode full

  Только сбор ID (бренды и модели задаются в PARAMS):
    python -m parser.main --mode collect

  Только получение деталей:
    python -m parser.main --mode fetch

  Получение с переводом и обработкой:
    python -m parser.main --mode fetch --translate --process

  Получение без перевода:
    python -m parser.main --mode fetch --no-translate

  Получение с фильтрацией:
    python -m parser.main --mode fetch --filter
        """,
    )

    parser.add_argument(
        "--mode",
        choices=["collect", "fetch", "full"],
        default="full",
        help="Режим работы",
    )

    parser.add_argument(
        "--append",
        action="store_true",
        help="Добавлять новые ID к существующим (только для collect)",
    )

    parser.add_argument(
        "--redownload",
        action="store_true",
        help="Загрузить заново все автомобили, а не только новые и изменившиеся",
    )

    parser.add_argument(
        "--translate",
        action="store_true",
        default=True,
        help="Переводить корейские термины на английский (по умолчанию включено)",
    )

    parser.add_argument("--no-translate", action="store_true", help="Отключить перевод")

    parser.add_argument(
        "--process",
        action="store_true",
        default=True,
        help="Применять правила обработки данных (по умолчанию включено)",
    )

    parser.add_argument(
        "--no-process", action="store_true", help="Отключить обработку данных"
    )

    parser.add_argument(
        "--filter",
        action="store_true",
        help="Применять фильтры данных (см. rules.py)",
    )

    parser.add_argument(
        "--no-check-history",
        action="store_true",
        help="Отключить проверку истории аварий",
    )

    parser.add_argument(
        "--ids",
        nargs="+",
        help="Список ID автомобилей для обработки (например: --ids 41546857 38118271)",
    )

    args = parser.parse_args()

    # Определяем настройки перевода и обработки
    translate = not args.no_translate if args.no_translate else args.translate
    process_data = not args.no_process if args.no_process else args.process
    check_history = not args.no_check_history

    try:
        if args.mode == "collect":
            collect_ids(append=args.append)

        else:
            options = dict(
                skip_existing=not args.redownload,
                translate=translate,
                process_data=process_data,
                apply_filters=args.filter or None,
                check_history=check_history,
            )
            if args.ids:
                # Явный список ID касается только Encar
                if args.mode == "full":
                    collect_ids(append=args.append)
                fetch_details(vehicle_ids=args.ids, **options)
            else:
                scrape_all(args.mode == "full", args.append, **options)

        logger.info("=" * 60)
        logger.info("🎉 РАБОТА ЗАВЕРШЕНА УСПЕШНО!")
        logger.info("=" * 60)

    except KeyboardInterrupt:
        logger.info("\n⚠️ Остановлено пользователем")
        sys.exit(130)
    except Exception as e:
        logger.error(f"❌ Критическая ошибка: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
