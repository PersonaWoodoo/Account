import asyncio
import html
import io
import logging
import os
import textwrap
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

# ============================================================
# НАСТРОЙКИ
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

if not BOT_TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN. Установи переменную окружения BOT_TOKEN."
    )

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("profile_scanner")

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()

waiting_for_target: dict[int, str] = {}


# ============================================================
# КНОПКИ
# ============================================================

def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⚡ Быстрая оценка",
                callback_data="quick",
                style="primary",
            )
        ],
        [
            InlineKeyboardButton(
                text="💎 Расширенная оценка",
                callback_data="extended",
                style="success",
            )
        ],
        [
            InlineKeyboardButton(
                text="👤 Оценить другой профиль",
                callback_data="other",
                style="primary",
            )
        ],
        [
            InlineKeyboardButton(
                text="✨ Как это работает",
                callback_data="info",
            )
        ],
    ])


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⬅️ Главное меню",
                callback_data="home",
                style="primary",
            )
        ]
    ])


def result_keyboard(mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🔄 Оценить ещё раз",
                callback_data=mode,
                style="success",
            )
        ],
        [
            InlineKeyboardButton(
                text="🏠 Главное меню",
                callback_data="home",
                style="primary",
            )
        ],
    ])


# ============================================================
# ШРИФТЫ И РИСОВАНИЕ КАРТОЧКИ
# ============================================================

def font(size: int, bold: bool = False):
    paths = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )

    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass

    return ImageFont.load_default()


def fit_text(draw, text: str, max_width: int, start_size: int, bold=False):
    size = start_size
    while size > 15:
        current = font(size, bold)
        if draw.textbbox((0, 0), text, font=current)[2] <= max_width:
            return current
        size -= 1
    return font(15, bold)


def make_gradient(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height))
    pixels = image.load()

    top = (15, 19, 42)
    bottom = (35, 22, 68)

    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(
            int(top[i] * (1 - t) + bottom[i] * t)
            for i in range(3)
        )
        for x in range(width):
            pixels[x, y] = color

    return image


def initials_avatar(name: str, size: int = 220) -> Image.Image:
    avatar = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(avatar)
    draw.ellipse((4, 4, size - 4, size - 4), fill="#7867E8")

    parts = [part for part in name.split() if part]
    letters = "".join(part[0] for part in parts[:2]).upper() or "TG"

    f = font(76, True)
    box = draw.textbbox((0, 0), letters, font=f)
    x = (size - (box[2] - box[0])) / 2
    y = (size - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), letters, font=f, fill="white")
    return avatar


def prepare_avatar(raw: bytes | None, name: str, size: int = 220) -> Image.Image:
    if raw:
        try:
            avatar = Image.open(io.BytesIO(raw)).convert("RGB")
            side = min(avatar.size)
            left = (avatar.width - side) // 2
            top = (avatar.height - side) // 2
            avatar = avatar.crop((left, top, left + side, top + side))
            avatar = avatar.resize((size, size), Image.Resampling.LANCZOS)
            avatar = avatar.convert("RGBA")
        except Exception:
            avatar = initials_avatar(name, size)
    else:
        avatar = initials_avatar(name, size)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    avatar.putalpha(mask)
    return avatar


def wrap_lines(draw, text: str, fnt, max_width: int) -> list[str]:
    words = text.split()
    lines = []
    current = ""

    for word in words:
        test = f"{current} {word}".strip()
        if draw.textbbox((0, 0), test, font=fnt)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return lines


def create_profile_card(
    name: str,
    username: str,
    regular: int,
    nft: int,
    stars: int,
    ton: float,
    score: float,
    tips: list[str],
    avatar_bytes: bytes | None = None,
) -> bytes:
    W, H = 1080, 1420
    image = make_gradient(W, H).convert("RGBA")
    draw = ImageDraw.Draw(image)

    # Декоративные свечения
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((720, -150, 1250, 380), fill=(117, 84, 255, 75))
    gd.ellipse((-220, 780, 330, 1330), fill=(0, 190, 220, 35))
    glow = glow.filter(ImageFilter.GaussianBlur(75))
    image = Image.alpha_composite(image, glow)
    draw = ImageDraw.Draw(image)

    # Внешняя рамка
    draw.rounded_rectangle(
        (28, 28, W - 28, H - 28),
        radius=48,
        fill=(19, 23, 48, 235),
        outline=(139, 119, 255, 210),
        width=3,
    )

    # Верхний заголовок
    draw.text((78, 70), "PROFILE SCANNER", font=font(27, True), fill="#AFA3FF")
    draw.text((78, 112), "TELEGRAM PROFILE CARD", font=font(17), fill="#8490B8")

    # Декоративная метка
    draw.rounded_rectangle((785, 70, 990, 122), radius=20, fill="#2D2858")
    draw.text((813, 85), "PROFILE • 2026", font=font(17, True), fill="#D6D0FF")

    # Аватар с кольцом
    avatar_size = 220
    avatar = prepare_avatar(avatar_bytes, name, avatar_size)
    draw.ellipse((75, 190, 315, 430), outline="#9B8BFF", width=8)
    image.alpha_composite(avatar, (85, 200))
    draw = ImageDraw.Draw(image)

    # Имя и username
    safe_name = name[:32]
    name_font = fit_text(draw, safe_name, 630, 48, True)
    draw.text((355, 225), safe_name, font=name_font, fill="#FFFFFF")

    shown_username = username if username else "username не указан"
    username_font = fit_text(draw, shown_username, 620, 25, False)
    draw.text((358, 295), shown_username, font=username_font, fill="#AEB8DD")

    draw.rounded_rectangle((358, 350, 570, 402), radius=18, fill="#29264D")
    draw.text((383, 364), "✦ TELEGRAM USER", font=font(17, True), fill="#D2CAFF")

    # Рейтинг
    draw.rounded_rectangle((75, 465, 1005, 665), radius=32, fill="#29264D")
    draw.text((112, 500), "ОБЩАЯ ОЦЕНКА ПРОФИЛЯ", font=font(22, True), fill="#BFB5FF")
    draw.text((112, 545), f"{score:.1f}", font=font(76, True), fill="#FFFFFF")
    draw.text((280, 590), "/ 10", font=font(28, True), fill="#AEB8DD")

    # Полоса рейтинга
    bar_x, bar_y, bar_w, bar_h = 490, 575, 450, 24
    draw.rounded_rectangle((bar_x, bar_y, bar_x + bar_w, bar_y + bar_h),
                           radius=12, fill="#454568")
    fill_w = int(bar_w * max(0, min(score, 10)) / 10)
    if fill_w:
        draw.rounded_rectangle((bar_x, bar_y, bar_x + fill_w, bar_y + bar_h),
                               radius=12, fill="#9B8BFF")

    # Статистика в сетке
    cards = [
        (75, 710, 510, 865, "🎁", "ОБЫЧНЫЕ ПОДАРКИ", str(regular), "#263B58"),
        (570, 710, 1005, 865, "💎", "NFT / УНИКАЛЬНЫЕ", str(nft), "#3B2E5B"),
        (75, 890, 510, 1045, "⭐", "СТОИМОСТЬ В XTR", f"{stars:,}".replace(",", " "), "#49385A"),
        (570, 890, 1005, 1045, "◆", "ИЗВЕСТНЫЕ ЦЕНЫ В TON", f"{ton:.4f}", "#25465A"),
    ]

    for x1, y1, x2, y2, icon, label, value, color in cards:
        draw.rounded_rectangle((x1, y1, x2, y2), radius=25, fill=color)
        draw.text((x1 + 25, y1 + 20), icon, font=font(27, True), fill="#FFFFFF")
        draw.text((x1 + 75, y1 + 25), label, font=font(16, True), fill="#C5CBE5")
        value_font = fit_text(draw, value, x2 - x1 - 50, 37, True)
        draw.text((x1 + 27, y1 + 82), value, font=value_font, fill="#FFFFFF")

    # Рекомендации
    draw.rounded_rectangle((75, 1070, 1005, 1320), radius=28, fill="#222943")
    draw.text((110, 1098), "✦ ЧТО МОЖНО УЛУЧШИТЬ", font=font(22, True), fill="#BFB5FF")

    y = 1145
    for tip in tips[:3]:
        lines = wrap_lines(draw, "• " + tip, font(17), 830)
        for line in lines[:2]:
            draw.text((115, y), line, font=font(17), fill="#E0E4F5")
            y += 27
        y += 4

    draw.text((78, 1350), "Оценка носит ориентировочный характер", font=font(15), fill="#8F98B8")

    output = io.BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()


# ============================================================
# ПОЛУЧЕНИЕ ДАННЫХ
# ============================================================

async def fetch_user_gifts(user_id: int) -> list[dict[str, Any]]:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUserGifts"
    gifts: list[dict[str, Any]] = []
    offset = None

    async with httpx.AsyncClient(timeout=25) as client:
        for _ in range(20):
            payload: dict[str, Any] = {"user_id": user_id, "limit": 100}
            if offset:
                payload["offset"] = offset

            response = await client.post(url, json=payload)
            response.raise_for_status()
            result = response.json()

            if not result.get("ok"):
                raise RuntimeError(result.get("description", "Не удалось получить подарки"))

            page = result.get("result") or {}
            gifts.extend(page.get("gifts") or [])
            offset = page.get("next_offset")

            if not offset:
                break

    return gifts


async def fetch_avatar(user_id: int) -> bytes | None:
    try:
        photos = await bot.get_user_profile_photos(user_id=user_id, limit=1)
        if not photos.photos:
            return None

        photo = photos.photos[0][-1]
        file_info = await bot.get_file(photo.file_id)
        buffer = io.BytesIO()
        await bot.download_file(file_info.file_path, destination=buffer)
        return buffer.getvalue()
    except Exception:
        logger.info("Аватар недоступен для user_id=%s", user_id)
        return None


async def fetch_profile(user_id: int, fallback_message: Message):
    if user_id == fallback_message.from_user.id:
        return fallback_message.from_user

    return await bot.get_chat(user_id)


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
            amount = int(gift.get("last_resale_amount") or 0)
            currency = gift.get("last_resale_currency") or ""

            if currency == "XTR":
                stars += amount
            elif currency == "TON":
                ton += amount / 1_000_000_000
        else:
            regular += 1
            stars += int(gift.get("star_count") or 0)

    return {
        "regular": regular,
        "nft": nft,
        "stars": stars,
        "ton": ton,
    }


# ============================================================
# ОЦЕНКА И СОВЕТЫ
# ============================================================

def calculate_score(user, stats: dict[str, Any]) -> float:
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
        tips.append("Добавь запоминающийся username.")
    if stats["regular"] == 0:
        tips.append("Подбери подарки, которые подходят стилю профиля.")
    if stats["nft"] == 0:
        tips.append("Добавь уникальности оформлению профиля.")
    if not getattr(user, "is_premium", False):
        tips.append("Продумай цельное оформление аватара и профиля.")

    if not tips:
        tips = [
            "Поддерживай единый стиль оформления.",
            "Выбирай подарки, которые сочетаются между собой.",
            "Обновляй оформление, если хочется нового образа.",
        ]

    return tips[:3]


# ============================================================
# ОТПРАВКА РЕЗУЛЬТАТА
# ============================================================

async def analyze_and_send(message: Message, target_user_id: int, mode: str):
    status = await message.answer("✨ <b>Создаю карточку профиля...</b>")

    try:
        gifts = await fetch_user_gifts(target_user_id)
        stats = summarize_gifts(gifts)
        user = await fetch_profile(target_user_id, message)

        name = (
            getattr(user, "full_name", None)
            or getattr(user, "first_name", None)
            or "Telegram-пользователь"
        )
        username_value = getattr(user, "username", None)
        username = f"@{username_value}" if username_value else "username не указан"

        score = calculate_score(user, stats)
        tips = make_tips(user, stats)
        avatar_bytes = await fetch_avatar(target_user_id)

        card = create_profile_card(
            name=name,
            username=username,
            regular=stats["regular"],
            nft=stats["nft"],
            stars=stats["stars"],
            ton=stats["ton"],
            score=score,
            tips=tips,
            avatar_bytes=avatar_bytes,
        )

        safe_name = html.escape(str(name))
        safe_username = html.escape(username)

        caption = (
            "💎 <b>ТВОЙ РЕЗУЛЬТАТ</b>\n\n"
            f"👤 <b>{safe_name}</b>\n"
            f"🔗 {safe_username}\n\n"
            "📊 <b>СТАТИСТИКА</b>\n"
            f"🎁 Обычные подарки: <b>{stats['regular']}</b>\n"
            f"💎 NFT-подарки: <b>{stats['nft']}</b>\n"
            f"⭐ Стоимость в XTR: <b>{stats['stars']:,}</b>\n"
            f"💠 Известные цены в TON: <b>{stats['ton']:.4f}</b>\n\n"
            f"🏆 <b>ОЦЕНКА: {score}/10</b>\n\n"
            "✨ <b>СОВЕТЫ</b>\n"
            + "\n".join(f"• {html.escape(tip)}" for tip in tips)
            + "\n\n"
            "<i>Стоимость подарков примерная.</i>"
        )

        await message.answer_photo(
            BufferedInputFile(card, filename="profile_card.png"),
            caption=caption,
            reply_markup=result_keyboard(mode),
        )
        await status.delete()

    except Exception as exc:
        logger.exception("Ошибка анализа")
        await status.edit_text(
            "Не получилось завершить оценку 😕\n\n"
            "Проверь Telegram ID и попробуй ещё раз.",
            reply_markup=back_keyboard(),
        )


# ============================================================
# КОМАНДЫ
# ============================================================

@dp.message(CommandStart())
async def start(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer(
        "💎 <b>PROFILE SCANNER</b>\n"
        "<i>Твой Telegram-профиль в одной красивой карточке</i>\n\n"
        "Выбери, что хочешь сделать:",
        reply_markup=main_keyboard(),
    )


@dp.message(Command("menu"))
async def menu(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer("💎 <b>Главное меню</b>", reply_markup=main_keyboard())


@dp.message(Command("cancel"))
async def cancel(message: Message):
    waiting_for_target.pop(message.from_user.id, None)
    await message.answer("Оценка отменена.", reply_markup=main_keyboard())


# ============================================================
# КНОПКИ
# ============================================================

@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):
    waiting_for_target.pop(callback.from_user.id, None)
    await callback.answer()
    await callback.message.answer("💎 <b>Главное меню</b>", reply_markup=main_keyboard())


@dp.callback_query(F.data.in_({"quick", "extended", "other"}))
async def choose_mode(callback: CallbackQuery):
    await callback.answer()

    mode = callback.data
    waiting_for_target[callback.from_user.id] = (
        "extended" if mode == "extended" else "quick"
    )

    if mode == "quick":
        title = "⚡ <b>БЫСТРАЯ ОЦЕНКА</b>"
        description = "Отправь Telegram ID профиля, который хочешь оценить."
    elif mode == "extended":
        title = "💎 <b>РАСШИРЕННАЯ ОЦЕНКА</b>"
        description = (
            "Отправь Telegram ID. Я подготовлю подробную карточку "
            "с доступной статистикой и рекомендациями."
        )
    else:
        title = "👤 <b>ОЦЕНКА ДРУГОГО ПРОФИЛЯ</b>"
        description = (
            "Отправь Telegram ID пользователя. Данные профиля могут быть "
            "недоступны, если Telegram не разрешает боту их просматривать."
        )

    await callback.message.answer(
        f"{title}\n\n{description}\n\n"
        "Для отмены отправь /cancel.",
        reply_markup=back_keyboard(),
    )


@dp.callback_query(F.data == "info")
async def info(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "✨ <b>Что умеет PROFILE SCANNER</b>\n\n"
        "🎁 Считает доступные обычные подарки.\n"
        "💎 Отдельно считает NFT-подарки.\n"
        "⭐ Показывает известную стоимость в XTR.\n"
        "🏆 Рассчитывает рейтинг профиля.\n"
        "🖼 Создаёт персональную PNG-карточку с аватаром.\n"
        "💡 Даёт идеи, как улучшить оформление.",
        reply_markup=back_keyboard(),
    )


# ============================================================
# ВВОД ID
# ============================================================

@dp.message(F.text)
async def receive_target(message: Message):
    mode = waiting_for_target.get(message.from_user.id)
    if not mode:
        return

    raw = message.text.strip()

    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(
            "Отправь Telegram ID числом или используй /cancel."
        )
        return

    waiting_for_target.pop(message.from_user.id, None)
    await analyze_and_send(message, int(raw), mode)


# ============================================================
# ЗАПУСК
# ============================================================

async def main():
    logger.info("PROFILE SCANNER запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")
