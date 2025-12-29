import re
import logging
import asyncio
from typing import Set, Dict, List, Optional
from datetime import datetime, timezone
from dataclasses import dataclass

from telegram import Update, User, Chat
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)
from telegram.constants import ParseMode, ChatMemberStatus

# Версия приложения (после импортов, перед конфигурацией)
__version__ = "1.0.0"
__python_version__ = "3.11.0"

# Настройка логгера
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    filename='moderator_bot.log',
    encoding='utf-8'
)
logger = logging.getLogger(__name__)

# Конфигурация
BOT_TOKEN = "8407082388:AAEArRtzosJSFYIvPrxB86Tv7xnMc--baeU"
OWNER_IDS: Set[int] = {1736145114, 7452207792}
ALLOWED_CHANNEL = "@help_zavidik_bot"

# Анонимные администраторы (их не трогаем)
ANONYMOUS_ADMINS = ("GroupAnonymousBot", "ChannelAnonymousBot")


@dataclass
class DeletedMessage:
    user_id: int
    username: str
    first_name: str
    chat_id: int
    chat_title: str
    message_text: str
    timestamp: datetime


class ModeratorBot:
    def __init__(self):
        self.admin_cache: Dict[int, Dict[int, bool]] = {}
        self.deleted_messages: List[DeletedMessage] = []

    async def is_user_admin(self, chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
        try:
            # Проверка на владельца
            if user_id in OWNER_IDS:
                return True

            # Проверка кэша
            if chat_id in self.admin_cache and user_id in self.admin_cache[chat_id]:
                return self.admin_cache[chat_id][user_id]

            # Получение информации о пользователе
            chat_member = await context.bot.get_chat_member(chat_id, user_id)
            is_admin = chat_member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]

            # Обновление кэша
            if chat_id not in self.admin_cache:
                self.admin_cache[chat_id] = {}
            self.admin_cache[chat_id][user_id] = is_admin

            return is_admin
        except Exception as e:
            logger.error(f"Ошибка проверки администратора: {e}")
            return False

    def is_anonymous_admin(self, user: Optional[User]) -> bool:
        """Проверяет, является ли пользователь анонимным администратором"""
        if not user or not user.username:
            return False
        return user.username in ANONYMOUS_ADMINS

    def is_message_from_channel(self, message) -> bool:
        """Проверяет, отправлено ли сообщение от канала"""
        if not message or not message.sender_chat:
            return False

        # Проверяем тип чата отправителя
        sender_chat = message.sender_chat

        # Если это канал (CHANNEL) или супергруппа
        if sender_chat.type in [Chat.CHANNEL, Chat.SUPERGROUP]:
            return True

        return False

    def contains_links(self, text: str) -> bool:
        """Проверяет наличие любых ссылок и спам-фраз в тексте"""
        if not text:
            return False

        # ЛОГИРОВАНИЕ для отладки
        logger.info(f"Проверяем текст: {text[:100]}...")

        # Проверяем разрешенное упоминание сначала
        if self.is_allowed_mention(text):
            logger.info("✅ Разрешенное упоминание канала")
            return False

        text_lower = text.lower()

        # 1. Проверяем запрещенные спам-фразы (карты, балансы и т.д.)
        spam_phrases = [
            "покуп", "баланс", "пушкин", "карт", "регистрац", "оплат", "оплач",

            "доход", "заработ", "заработа", "заработо", "куплю", "продам", "продаю",

            "покупк", "покупаю", "балланс", "балансы", "прибыль", "вывод", "выведи",

            "денег", "деньги", "зарплат", "заработную", "зарабатывай", "заработком",

            "доходн", "прибыльн", "пишите", "+", "закидываю", "маячь", "расчет",

            "помощи", "помощь", "подработку", "подработка", "деньгой", "докину", "добавь",

            "желает", "Био", "био", "помочь", "заплачу", "помощник", "Отблагодарю",

            "написать", "денежкой", "курьер", "аванс", "решение", "vpn", "впн", "Отблагодарю",
            "отблагодарю", "Ищу",
            "ищу", "Отблагодарю", "paбoтy", "плaтим", "Tpyдoycтpoйcтвo", "пишитe"

        ]

        for phrase in spam_phrases:
            if phrase in text_lower:
                logger.info(f"⚠️ Найдена спам-фраза: '{phrase}'")
                # Проверяем контекст - если это просто упоминание карты без спама
                if phrase == "карт" and not any(
                        p in text_lower for p in ["покуп", "баланс", "прода", "доход", "заработ"]):
                    continue
                else:
                    logger.info(f"🚫 Заблокирован спам: '{phrase}'")
                    return True

        # 2. Проверяем числовые спам-сообщения (суммы денег)
        money_patterns = [
            r'\d{3,5}\s*р[уб\.]?',  # 1250р, 1250 руб, 1250р.
            r'\$\s*\d{3,5}',  # $1250
            r'\d{3,5}\s*долл',  # 1250 долларов
            r'\d{3,5}\s*€',  # 1250€
        ]

        for pattern in money_patterns:
            if re.search(pattern, text_lower):
                # Если есть сумма денег + спам-контекст
                if any(word in text_lower for word in ["оплат", "плат", "выплат", "перевод", "отправ", "перечис"]):
                    logger.info(f"🚫 Найден денежный спам по паттерну: {pattern}")
                    return True

        # 3. Проверяем @ упоминания каналов/пользователей
        at_mentions = re.findall(r'@(\w+)', text)
        if at_mentions:
            for mention in at_mentions:
                # Пропускаем только разрешенный канал
                if f"@{mention}" == ALLOWED_CHANNEL.lower():
                    continue
                # Если есть @упоминание неразрешенного канала/пользователя
                logger.info(f"⚠️ Найдено @упоминание: @{mention}")
                # Возвращаем True, если это НЕ разрешенный канал
                if f"@{mention}" != ALLOWED_CHANNEL.lower():
                    logger.info(f"🚫 Заблокировано @упоминание: @{mention}")
                    return True

        # 4. Проверяем распространенные форматы ссылок
        link_patterns = [
            # http/https
            r'https?://',
            # telegram ссылки
            r't\.me/',
            r'telegram\.me/',
            r'tg://',
            # www ссылки
            r'www\.',
            # популярные домены
            r'\.[a-z]{2,6}/',
            # IP адреса
            r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}',
            # короткие ссылки
            r'bit\.ly/',
            r'tinyurl\.com/',
            r'goo\.gl/',
            r'ow\.ly/',
        ]

        for pattern in link_patterns:
            if re.search(pattern, text_lower):
                logger.info(f"✅ Найдена ссылка по паттерну: '{pattern}'")
                return True

        # 5. Проверяем через регулярное выражение для ВСЕХ ссылок
        all_links_pattern = r'(?:https?://|t\.me/|telegram\.|www\.|bit\.ly/|tinyurl\.com/|goo\.gl/)[^\s<>"]+'

        if re.search(all_links_pattern, text_lower):
            logger.info("✅ Найдена ссылка по общему паттерну")
            return True

        # 6. Дополнительная проверка доменов
        domain_pattern = r'[a-zA-Z0-9][a-zA-Z0-9-]*\.[a-zA-Z]{2,}(?:/[^\s<>"]*)?'
        matches = re.finditer(domain_pattern, text)

        for match in matches:
            domain_text = match.group(0)
            # Проверяем, что это реальный домен, а не часть слова
            if '.' in domain_text and len(domain_text.split('.')[0]) > 0:
                # Исключаем простые окончания типа "com" в словах
                if not domain_text.endswith('.com') and len(domain_text) > 4:
                    logger.info(f"✅ Найден домен: {domain_text}")
                    return True

        # 7. Проверяем популярные доменные окончания
        domain_endings = ['.ru', '.com', '.net', '.org', '.рф', '.ua', '.kz', '.by', '.online', '.site']
        for ending in domain_endings:
            if ending in text_lower:
                # Проверяем, что это действительно домен
                pattern = rf'[a-zA-Z0-9][a-zA-Z0-9-]*\{ending}(?:/|\s|$)'
                if re.search(pattern, text_lower):
                    logger.info(f"✅ Найден домен с окончанием: {ending}")
                    return True

        logger.info("❌ Запрещенного контента не найдено")
        return False

    def is_allowed_mention(self, text: str) -> bool:
        """Проверяет, является ли это разрешенным упоминанием канала"""
        if not text:
            return False

        # Разрешаем только прямое упоминание разрешенного канала
        allowed_mentions = [
            ALLOWED_CHANNEL,
            f"https://t.me/{ALLOWED_CHANNEL.replace('@', '')}",
            f"t.me/{ALLOWED_CHANNEL.replace('@', '')}",
        ]

        for mention in allowed_mentions:
            if mention.lower() in text.lower():
                return True

        return False

    async def handle_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            message = update.effective_message
            user = update.effective_user

            if not message:
                return

            # Пропускаем самого бота
            if user and user.id == context.bot.id:
                return

            # Пропускаем анонимных администраторов
            if user and self.is_anonymous_admin(user):
                logger.info(f"Пропущено сообщение от анонимного админа: {user.username}")
                return

            # Пропускаем владельцев
            if user and user.id in OWNER_IDS:
                logger.info(f"Пропущено сообщение от владельца: {user.id}")
                return

            # Пропускаем ВСЕ сообщения от каналов (даже с ссылками)
            if self.is_message_from_channel(message):
                sender_chat = message.sender_chat
                logger.info(f"Пропущено сообщение от канала: {sender_chat.title} (@{sender_chat.username})")
                return

            # Проверяем, является ли пользователь администратором
            if user:
                is_admin = await self.is_user_admin(message.chat_id, user.id, context)
                if is_admin:
                    logger.info(f"Пропущено сообщение от администратора: {user.id}")
                    return

            # Получаем текст сообщения
            text = message.text or message.caption or ""

            # Проверяем, является ли это разрешенным упоминанием
            if self.is_allowed_mention(text):
                logger.info(f"Разрешено упоминание канала от пользователя {user.id if user else 'N/A'}")
                return

            # Проверяем наличие ссылок ИЛИ спам-фраз
            if self.contains_links(text):
                if user:  # Проверяем, что user не None
                    await self.delete_message_with_warning(message, user, context)
                else:
                    # Если user None (редкий случай), просто удаляем сообщение
                    try:
                        await message.delete()
                        logger.info("Удалено сообщение с ссылкой (пользователь не определен)")
                    except Exception as e:
                        logger.error(f"Не удалось удалить сообщение: {e}")

        except Exception as e:
            logger.error(f"Ошибка обработки сообщения: {e}")

    async def delete_message_with_warning(self, message, user, context):
        try:
            # Удаляем сообщение
            await message.delete()

            # Логируем удаление
            deleted_msg = DeletedMessage(
                user_id=user.id,
                username=user.username or "N/A",
                first_name=user.first_name or "N/A",
                chat_id=message.chat_id,
                chat_title=message.chat.title if message.chat.title else "N/A",
                message_text=message.text or message.caption or "Без текста",
                timestamp=datetime.now(timezone.utc)
            )

            self.deleted_messages.append(deleted_msg)
            if len(self.deleted_messages) > 100:
                self.deleted_messages.pop(0)

            logger.info(f"Удалено сообщение с ссылкой от пользователя {user.id}")

            # Отправляем предупреждение
            warning_text = (
                f"⚠️ {user.mention_html()}, размещение ссылок запрещено!\n\n"
                "Котя, прочитай правила чата. Спасибо! ❤️🥹👇\n"
                "Перейти в бот: https://t.me/help_zavidik_bot"
            )

            sent_warning = await message.reply_text(
                warning_text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True
            )

            # Удаляем предупреждение через 10 секунд
            await asyncio.sleep(10)
            try:
                await sent_warning.delete()
            except:
                pass  # Если не удалось удалить, ничего страшного

        except Exception as e:
            logger.error(f"Не удалось удалить сообщение: {e}")

    async def rules_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Команда /rules - показывает правила"""
        try:
            rules_text = (
                "Котя, прочитай правила чата. Спасибо! ❤️🥹👇\n"
                "Перейти в бот: https://t.me/help_zavidik_bot"
            )

            await update.message.reply_text(
                rules_text,
                disable_web_page_preview=True
            )
            logger.info(f"Показаны правила пользователю {update.effective_user.id}")
        except Exception as e:
            logger.error(f"Ошибка в команде /rules: {e}")

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Команда /start"""
        try:
            user = update.effective_user
            welcome_text = (
                f"👋 Привет, Котя!\n"
                f"Я бот-модератор.\n\n"
                f"📜 Правила: /rules\n"
            )

            await update.message.reply_text(
                welcome_text,
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            logger.error(f"Ошибка в команде /start: {e}")

    async def stats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Команда /stats - статистика для владельцев"""
        try:
            user = update.effective_user

            # Проверяем, является ли пользователь владельцем
            if user.id not in OWNER_IDS:
                await update.message.reply_text("⛔ Эта команда только для владельцев!")
                return

            total_deleted = len(self.deleted_messages)

            # Считаем сообщения от каналов
            channel_messages = 0

            # Для демонстрации можно добавить логику подсчета каналов
            stats_text = (
                f"📊 **Статистика бота**\n\n"
                f"• Удалено сообщений: {total_deleted}\n"
                f"• Владельцы: {len(OWNER_IDS)}\n"
                f"• Разрешенный канал: {ALLOWED_CHANNEL}\n"
                f"• Разрешено ссылок от каналов: ✅ ВСЕМ каналам\n\n"
                f"**Последние 3 удаления:**\n"
            )

            # Добавляем последние 3 удаления
            for i, entry in enumerate(reversed(self.deleted_messages[-3:]), 1):
                username = f"@{entry.username}" if entry.username != "N/A" else "без username"
                time_str = entry.timestamp.strftime("%d.%m %H:%M")
                text_preview = (entry.message_text[:30] + "...") if len(entry.message_text) > 30 else entry.message_text

                stats_text += f"\n{i}. 👤 {entry.first_name} ({username})\n"
                stats_text += f"   📝 {text_preview}\n"
                stats_text += f"   🕐 {time_str}\n"

            if total_deleted == 0:
                stats_text += "\n_Пока не удалено ни одного сообщения_"

            await update.message.reply_text(
                stats_text,
                parse_mode=ParseMode.MARKDOWN
            )

        except Exception as e:
            logger.error(f"Ошибка в команде /stats: {e}")


def main():
    print("=" * 50)
    print("🤖 БОТ-МОДЕРАТОР ЗАПУСКАЕТСЯ")
    print(f"📦 Версия: {__version__}")
    print(f"🐍 Python: {__python_version__}")
    print("=" * 50)
    print(f"👑 Владельцы: {OWNER_IDS}")
    print(f"✅ Разрешенный канал: {ALLOWED_CHANNEL}")
    print(f"👥 Анонимные админы: {ANONYMOUS_ADMINS}")
    print("🚫 Запрещены ВСЕ ссылки включая t.me и спам-фразы")
    print("📢 КАЖДЫЙ канал может кидать свои ссылки")
    print("📝 Логи сохраняются в moderator_bot.log")
    print("=" * 50)
    print("Для остановки нажмите Ctrl+C")
    print("=" * 50)

    try:
        bot = ModeratorBot()
        app = Application.builder().token(BOT_TOKEN).build()

        # Регистрируем команды
        app.add_handler(CommandHandler("start", bot.start_command))
        app.add_handler(CommandHandler("rules", bot.rules_command))
        app.add_handler(CommandHandler("stats", bot.stats_command))

        # Регистрируем обработчики сообщений
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.handle_message))
        app.add_handler(MessageHandler(filters.CAPTION, bot.handle_message))

        # Запускаем бота
        logger.info("Бот запущен")
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True
        )

    except KeyboardInterrupt:
        print("\n👋 Бот остановлен пользователем")
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        print(f"\n❌ Критическая ошибка: {e}")
        logger.error(f"Критическая ошибка при запуске: {e}")


if __name__ == "__main__":
    main()