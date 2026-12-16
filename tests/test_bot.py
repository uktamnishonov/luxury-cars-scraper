import os
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch

os.environ.update(BOT_TOKEN="1:test", BOT_ROOT_ID="42")

from aiogram import Bot
from aiogram.types import Chat, Message, Update, User

from bot import bot as bot_module
from bot.handlers import parser as handler
from bot.utils.validator import validate_url


class ValidatorTest(unittest.TestCase):
    def test_links(self):
        self.assertEqual(validate_url("https://fem.encar.com/cars/detail/123?carid=456"), "456")
        self.assertEqual(validate_url("https://fem.encar.com/cars/detail/123"), "123")
        for bad in ("https://evil.com/detail/123", "https://encar.com.evil.com/detail/1",
                    "https://encar.com@evil.com/detail/1", "http://[bad/detail/1", "123"):
            self.assertEqual(validate_url(bad), "", bad)


class FormatTest(unittest.TestCase):
    def test_price_units_and_escaping(self):
        text = handler.format_car({"price": 9780, "model": "<b>X", "images": ["u"]})
        self.assertIn("97,800,000 ₩", text)
        self.assertIn("&lt;b&gt;X", text)


class HandlerTest(unittest.IsolatedAsyncioTestCase):
    async def reply(self, **fetch):
        message = Mock(text="https://fem.encar.com/cars/detail/1", answer=AsyncMock(),
                       answer_photo=AsyncMock(), answer_media_group=AsyncMock())
        with patch.object(handler, "VehicleDetailsFetcher") as fetcher:
            fetcher.return_value.fetch_single_car_details = Mock(**fetch)
            await handler.parser_handler(message)
            fetcher.return_value.close.assert_called_once()
        return message

    async def test_always_replies(self):
        self.assertIn("не найдено", (await self.reply(return_value=None)).answer.call_args.args[0])
        self.assertIn("Не удалось", (await self.reply(side_effect=OSError)).answer.call_args.args[0])
        self.assertIn("2024", (await self.reply(return_value={"year": 2024})).answer.call_args.args[0])

    async def test_photos(self):
        (await self.reply(return_value={"images": ["u"]})).answer_photo.assert_awaited_once()
        (await self.reply(return_value={"images": ["u"] * 12})).answer_media_group.assert_awaited_once()


class AccessTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_root_user(self):
        seen = []

        async def feed(dp, bot, **_):
            for user_id in (7, 42):
                message = Message(message_id=1, date=datetime.now(), text="/help",
                                  chat=Chat(id=user_id, type="private"),
                                  from_user=User(id=user_id, is_bot=False, first_name="x"))
                await dp.feed_update(bot, Update(update_id=user_id, message=message))

        async def call(_bot, method, *args, **kwargs):
            seen.append(getattr(method, "chat_id", None))

        with patch.object(bot_module.Dispatcher, "start_polling", feed), patch.object(Bot, "__call__", call):
            await bot_module.main()
        self.assertEqual([c for c in seen if c], [42])


if __name__ == "__main__":
    unittest.main()
