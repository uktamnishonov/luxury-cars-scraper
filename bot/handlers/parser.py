import asyncio
from html import escape
from typing import Optional

from aiogram import Router, F
from aiogram.types import InputMediaPhoto, Message

from bot.utils.validator import validate_url
from logger.logging import get_bot_logger

from parser.collectors.details_fetcher import VehicleDetailsFetcher

logger = get_bot_logger(__name__)
parser_router = Router()


def fetch_car(car_id: str) -> Optional[dict]:
    fetcher = VehicleDetailsFetcher()
    try:
        return fetcher.fetch_single_car_details(car_id)
    finally:
        fetcher.close()


def format_car(data: dict) -> str:
    # Значения приходят с сайта, а сообщение отправляется как HTML
    car = {k: escape(str(v)) for k, v in data.items() if v and k != "images"}

    text = "🚗 <b>Информация об автомобиле</b>\n\n"

    # Основная информация
    if "brand" in car:
        text += f"🏢 Марка: <b>{car['brand']}</b>\n"
    if "model" in car:
        text += f"🚙 Модель: <b>{car['model']}</b>\n"
    if "year" in car:
        text += f"📅 Год: <b>{car['year']}</b>\n"
    if "price" in car:
        # Encar указывает цену в единицах по 10 000 ₩
        text += f"💰 Цена: <b>{data['price'] * 10_000:,} ₩</b>\n"
    if "mileage" in car:
        text += f"📏 Пробег: <b>{car['mileage']} км</b>\n"

    text += "\n<b>Характеристики:</b>\n"

    if "fuel" in car:
        text += f"⛽ Топливо: {car['fuel']}\n"
    if "transmission" in car:
        text += f"⚙️ КПП: {car['transmission']}\n"
    if "color" in car:
        text += f"🎨 Цвет: {car['color']}\n"
    if "displacement" in car:
        text += f"🔧 Объем: {car['displacement']}\n"
    if "seating" in car:
        text += f"👥 Мест: {car['seating']}\n"

    # Дополнительно
    if "region" in car:
        text += f"\n📍 Регион: {car['region']}\n"
    if "vehnumber" in car:
        text += f"🔢 Номер: {car['vehnumber']}\n"

    return text


async def send_car(message: Message, data: dict):
    text = format_car(data)
    images = (data.get("images") or [])[:10]

    try:
        if len(images) > 1:
            media = [
                InputMediaPhoto(media=url, caption=None if i else text)
                for i, url in enumerate(images)
            ]
            await message.answer_media_group(media)
            return
        if images:
            await message.answer_photo(images[0], caption=text)
            return
    except Exception as e:
        logger.error(f"Ошибка отправки изображений: {e}")

    await message.answer(text)


@parser_router.message(F.text)
async def parser_handler(message: Message):
    car_id = validate_url(message.text.strip())
    if not car_id:
        logger.info(f"Не удалось извлечь ID от пользователя {message.from_user.id}")
        await message.answer(
            text='⚠️ Отправьте корректную ссылку на автомобиль с сайта <a href="https://encar.com">Encar</a>.'
        )
        return

    logger.info(f"Пользователь {message.from_user.id} запросил ID {car_id}")
    processing_msg = await message.answer(
        f"🔍 Получаю информацию об автомобиле...\n🆔 ID: <code>{car_id}</code>"
    )

    try:
        # Парсер синхронный: в отдельном потоке он не блокирует бота
        data = await asyncio.to_thread(fetch_car, car_id)
        if data:
            await send_car(message, data)
        else:
            await message.answer("🚫 Объявление не найдено или снято с продажи.")
    except Exception as e:
        logger.error(f"Ошибка обработки ID {car_id}: {e}", exc_info=True)
        await message.answer("❌ Не удалось получить данные. Попробуйте позже.")
    finally:
        await processing_msg.delete()
