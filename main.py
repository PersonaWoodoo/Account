import asyncio
import io
import logging
import os
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

# ============================================================
# CONFIG
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

if not BOT_TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN. Установи переменную окружения BOT_TOKEN."
    )

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("profile_scanner")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Состояния: user_id -> режим анализа
waiting_for_target: dict[int, str] = {}

# ============================================================
# KEYBOARDS
# ============================================================

def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚡ Быстрая оценка", callback_data="quick")],
        [InlineKeyboardButton(text="💎 Расширенная оценка", callback_data="extended")],
        [InlineKeyboardButton(text="👤 Оценить другой профиль", callback_data="other")],
        [InlineKeyboardButton(text="ℹ️ Как это работает", callback_data="info")],
    ])


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Главное меню", callback_data="home")]
    ])


# ============================================================
# IMAGE CARD
# ============================================================

def load_font(size: int, bold: bool = False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )

    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue

    return ImageFont.load_default()


def create_profile_card(
    name: str,
    username: str,
    regular: int,
    nft: int,
    stars: int,
    ton: float,
    score: float,
    tips: str,
) -> bytes:
    width, height = 1000, 1120
    image = Image.new("RGB", (width, height), "#101321")
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (28, 28, 972, 1092),
        radius=42,
        fill="#191E35",
        outline="#6555C7",
        width=4,
    )

    draw.text((76, 72), "TELEGRAM PROFILE", font=load_font(34, True), fill="#B5A9FF")
    draw.text((78, 124), "PROFILE SCANNER", font=load_font(22), fill="#8992B5")

    draw.text((76, 208), name[:28], font=load_font(46, True), fill="#FFFFFF")
    draw.text((78, 274), username[:36], font=load_font(25), fill="#AAB4D6")

    draw.rounded_rectangle((76, 340, 924, 490), radius=25, fill="#29264D")
    draw.text((110, 365), "ОЦЕНКА ПРОФИЛЯ", font=load_font(23, True), fill="#C2B9FF")
    draw.text((110, 405), f"{score}/10", font=load_font(55, True), fill="#FFFFFF")

    rows = [
        ("ОБЫЧНЫЕ ПОДАРКИ", str(regular)),
        ("NFT / УНИКАЛЬНЫЕ ПОДАРКИ", str(nft)),
        ("ИЗВЕСТНАЯ СТОИМОСТЬ В XTR", str(stars)),
        ("ИЗВЕСТНЫЕ ЦЕНЫ В TON", f"{ton:.4f}"),
    ]

    y = 525
    for label, value in rows:
        draw.rounded_rectangle((76, y, 924, y + 100), radius=18, fill="#222943")
        draw.text((105, y + 15), label, font=load_font(19, True), fill="#AAB4D6")
        draw.text((105, y + 48), value, font=load_font(28, True), fill="#FFFFFF")
        y += 112

    draw.text((78, 1000), "СОВЕТ", font=load_font(21, True), fill="#B5A9FF")
    draw.text((78, 1035), tips[:78], font=load_font(17), fill="#D6D9EA")

    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


# ============================================================
# TELEGRAM GIFT API
# ============================================================

async def fetch_user_gifts(user_id: int) -> list[dict[str, Any]]:
    """
    Запрашивает подарки через метод getUserGifts Telegram Bot API.
    Доступность данных зависит от возможностей Bot API и прав бота.
    Никакие пароли или коды входа пользователя не запрашиваются.
    """
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUserGifts"
    gifts: list[dict[str, Any]] = []
    offset = None

    async with httpx.AsyncClient(timeout=25) as client:
        for _ in range(20):  # защита от бесконечной пагинации
            payload: dict[str, Any] = {"user_id": user_id, "limit": 100}
            if offset:
                payload["offset"] = offset

            response = await client.post(url, json=payload)
            response.raise_for_status()
            result = response.json()

            if not result.get("ok"):
                description = result.get("description", "Telegram API error")
                raise RuntimeError(description)

            page = result.get("result") or {}
            gifts.extend(page.get("gifts") or [])
            offset = page.get("next_offset")

            if not offset:
                break

    return gifts


def summarize_gifts(gifts: list[dict[str, Any]]) -> dict[str, Any]:
    regular = 0
    nft = 0
    stars = 0
    ton = 0.0

    for item in gifts:
        gift_type = item.get("type", "")
        gift = item.get("gift") or {}

        if gift_type == "unique":
            nft += 1
            amount = gift.get("last_resale_amount") or 0
            currency = gift.get("last_resale_currency") or ""

            if currency == "XTR":
                stars += int(amount)
            elif currency == "TON":
                # Сумма TON в API может быть представлена в минимальных единицах.
                ton += int(amount) / 1_000_000_000
        else:
            regular += 1
            stars += int(gift.get("star_count") or 0)

    return {
        "regular": regular,
        "nft": nft,
        "stars": stars,
        "ton": ton,
        "total": len(gifts),
    }


# ============================================================
# RATING / RECOMMENDATIONS
# ============================================================

def calculate_score(user, stats: dict[str, Any]) -> float:
    """
    Условный развлекательный рейтинг, не рыночная оценка аккаунта.
    """
    score = 4.0

    if getattr(user, "is_premium", False):
        score += 0.7
    if getattr(user, "username", None):
        score += 0.5

    score += min(stats["regular"] * 0.08, 1.6)
    score += min(stats["nft"] * 0.35, 2.5)

    return min(round(score, 1), 10.0)


def make_tips(user, stats: dict[str, Any]) -> list[str]:
    tips = []

    if not getattr(user, "username", None):
        tips.append("Добавь публичный username.")
    if stats["regular"] == 0:
        tips.append("В коллекции пока нет обычных подарков.")
    if stats["nft"] == 0:
        tips.append("Уникальные подарки могут сделать коллекцию интереснее.")
    if not getattr(user, "is_premium", False):
        tips.append("Premium — необязательная опция, а не условие хорошего профиля.")

    if not tips:
        tips.append("Коллекция уже выглядит интересно. Продолжай оформлять профиль в своём стиле.")

    return tips


# ============================================================
# ANALYSIS
# ============================================================

async def analyze_and_send(message: Message, target_user_id: int, mode: str):
    status = await message.answer("🔍 Получаю доступные данные профиля и подарков...")

    try:
        gifts = await fetch_user_gifts(target_user_id)
        stats = summarize_gifts(gifts)

        # Bot API не предоставляет произвольный полный профиль по одному ID.
        # Берём объект отправителя только если оцениваем самого пользователя.
        if target_user_id == message.from_user.id:
            user = message.from_user
        else:
            # get_chat может вернуть часть публичных данных, если Telegram их отдаёт.
            chat = await bot.get_chat(target_user_id)
            user = chat

        name = getattr(user, "full_name", None) or "Telegram-пользователь"
        username_value = getattr(user, "username", None)
        username = f"@{username_value}" if username_value else "Username недоступен"

        score = calculate_score(user, stats)
        tips = make_tips(user, stats)

        card_tips = " ".join(tips)
        card = create_profile_card(
            name=name,
            username=username,
            regular=stats["regular"],
            nft=stats["nft"],
            stars=stats["stars"],
            ton=stats["ton"],
            score=score,
            tips=card_tips,
        )

        caption = (
            "💎 <b>РЕЗУЛЬТАТ АНАЛИЗА</b>\n\n"
            f"👤 Имя: {name}\n"
            f"🔗 Username: {username}\n\n"
            f"🎁 Обычные подарки: {stats['regular']}\n"
            f"💎 NFT / уникальные подарки: {stats['nft']}\n"
            f"⭐ Известная сумма в XTR: {stats['stars']}\n"
            f"💠 Известные цены NFT в TON: {stats['ton']:.4f}\n\n"
            f"🏆 Развлекательная оценка: <b>{score}/10</b>\n\n"
            "💡 <b>Рекомендации:</b>\n"
            + "\n".join(f"• {tip}" for tip in tips)
            + "\n\n"
            "ℹ️ "
            + ("Расширенный режим" if mode == "extended" else "Быстрый режим")
            + " использует доступные данные Bot API.\n"
            "Стоимость ориентировочная: это не цена продажи аккаунта "
            "и не гарантированная рыночная оценка."
        )

        await message.answer_photo(
            BufferedInputFile(card, filename="profile_card.png"),
            caption=caption,
        )
        await status.delete()

    except Exception as exc:
        logger.exception("Не удалось выполнить анализ")
        await status.edit_text(
            "❌ Не удалось получить данные для анализа.\n\n"
            "Telegram мог не предоставить боту доступ к подаркам этого пользователя "
            "или не распознать указанный ID.\n\n"
            f"Техническая информация: {str(exc)[:300]}"
        )


# ============================================================
# COMMANDS
# ============================================================

@dp.message(CommandStart())
async def start(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer(
        "👋 <b>PROFILE SCANNER</b>\n\n"
        "Анализ Telegram-профилей, подсчёт доступных подарков "
        "и создание карточек с оценкой.\n\n"
        "Выбери режим:",
        reply_markup=main_keyboard(),
    )


@dp.message(Command("menu"))
async def menu(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer("🏠 Главное меню:", reply_markup=main_keyboard())


@dp.message(Command("cancel"))
async def cancel(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer("Действие отменено.", reply_markup=main_keyboard())


# ============================================================
# CALLBACKS
# ============================================================

@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):
    waiting_for_target.pop(callback.from_user.id, None)
    await callback.answer()
    await callback.message.answer("🏠 Главное меню:", reply_markup=main_keyboard())


@dp.callback_query(F.data == "quick")
async def quick_mode(callback: CallbackQuery):
    await callback.answer()
    waiting_for_target[callback.from_user.id] = "quick"
    await callback.message.answer(
        "⚡ <b>Быстрая оценка</b>\n\n"
        "Отправь свой Telegram ID числом.\n"
        "Узнать ID можно через специального бота для показа Telegram ID.\n\n"
        "Бот не просит пароль или код входа.",
        reply_markup=back_keyboard(),
    )


@dp.callback_query(F.data == "extended")
async def extended_mode(callback: CallbackQuery):
    await callback.answer()
    waiting_for_target[callback.from_user.id] = "extended"
    await callback.message.answer(
        "💎 <b>Расширенная оценка</b>\n\n"
        "В этой версии расширенный режим использует тот же официальный Bot API, "
        "но формирует более подробный отчёт.\n\n"
        "Полноценный MTProto-анализ требует отдельной безопасной настройки "
        "и явного согласия владельца аккаунта. Пароли и коды Telegram "
        "у бота запрашиваться не будут.\n\n"
        "Отправь Telegram ID профиля для анализа:",
        reply_markup=back_keyboard(),
    )


@dp.callback_query(F.data == "other")
async def other_profile(callback: CallbackQuery):
    await callback.answer()
    waiting_for_target[callback.from_user.id] = "quick"
    await callback.message.answer(
        "👤 <b>Оценка другого профиля</b>\n\n"
        "Отправь Telegram ID пользователя.\n"
        "Оценка возможна только в пределах данных, которые Telegram разрешает получить боту.\n"
        "Одного @username недостаточно для гарантированного доступа к подаркам.",
        reply_markup=back_keyboard(),
    )


@dp.callback_query(F.data == "info")
async def info(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "ℹ️ <b>Информация</b>\n\n"
        "• Быстрая оценка — анализ доступных данных через Bot API.\n"
        "• Расширенная оценка — подробный отчёт на основе тех же доступных данных "
        "в этой версии.\n"
        "• Карточка — PNG-изображение с результатами.\n\n"
        "Бот не может гарантированно получить подарки любого аккаунта по username. "
        "Оценка /10 условная, а стоимость подарков не является гарантированной "
        "рыночной ценой.",
        reply_markup=back_keyboard(),
    )


# ============================================================
# USER INPUT
# ============================================================

@dp.message(F.text)
async def receive_target(message: Message):
    mode = waiting_for_target.get(message.from_user.id)

    if not mode:
        return

    raw = message.text.strip()

    if not raw.isdigit():
        await message.answer(
            "Пожалуйста, отправь Telegram ID числом.\n"
            "Для отмены используй /cancel."
        )
        return

    target_user_id = int(raw)

    if target_user_id <= 0:
        await message.answer("ID должен быть положительным числом.")
        return

    waiting_for_target.pop(message.from_user.id, None)
    await analyze_and_send(message, target_user_id, mode)


# ============================================================
# RUN
# ============================================================

async def main():
    logger.info("Profile Scanner запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")
