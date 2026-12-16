from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from logger.logging import get_bot_logger

logger = get_bot_logger(__name__)
common_router = Router()


@common_router.message(Command("start"))
async def start_command(message: Message):
    logger.info(f"Пользователь {message.from_user.id} отправил боту команду /start")

    await message.answer(
        "👋 Привет! Я бот для парсинга автомобилей с Encar.\n\n"
        "Отправьте мне ссылку на автомобиль, и я получу всю информацию о нём.\n\n"
        "Пример ссылки:\n"
        "<code>https://fem.encar.com/cars/detail/40647630?carid=40647630</code>\n\n"
        "Используйте /help для получения помощи."
    )


@common_router.message(Command("help"))
async def help_command(message: Message):
    logger.info(f"Пользователь {message.from_user.id} отправил боту команду /help")

    await message.answer(
        text="ℹ️ <b>Как использовать бота:</b>\n\n"
        "1️⃣ Отправьте ссылку на автомобиль с сайта Encar\n"
        "2️⃣ Бот извлечет ID автомобиля\n"
        "3️⃣ Запустит парсер и получит данные\n"
        "4️⃣ Отправит вам отформатированную информацию\n\n"
        "<b>Команды:</b>\n"
        "/start - Начать работу\n"
        "/help - Помощь"
    )


@common_router.message(~F.text)
async def any_message(message: Message):
    logger.info(f"Пользователь {message.from_user.id} отправил боту неизвестные данные")

    await message.answer(
        text="Отправьте мне ссылку на автомобиль, и я получу всю информацию о нём."
    )
