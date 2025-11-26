import os
import asyncio
import json
from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import quote

from aiogram import Bot, Dispatcher, Router, F
from aiogram.enums import ParseMode
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.filters import Command
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.client.default import DefaultBotProperties

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
MANAGER_USERNAME = os.getenv("MANAGER_USERNAME", "AutoShopManager")
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/AutoShop_khv")

# ====== Простое "хранилище" в памяти ======

products = {}      # product_id -> {"title": ..., "description": ..., "photo_id": ...}
promo_codes = {}   # code -> {"description": ...}
raffles = {}       # raffle_id -> {"title": ..., "description": ..., "photo_id": ...}

next_product_id = 1
next_raffle_id = 1

DATA_FILE = Path("bot_data.json")

def load_data():
    """Загрузить товары/промокоды/розыгрыши из файла, если он есть."""
    global products, promo_codes, raffles, next_product_id, next_raffle_id

    if not DATA_FILE.exists():
        return

    try:
        with DATA_FILE.open("r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        print(f"[WARN] Не удалось прочитать {DATA_FILE}: {e}")
        return

    products = {int(k): v for k, v in raw.get("products", {}).items()}
    promo_codes = raw.get("promo_codes", {})
    raffles = {int(k): v for k, v in raw.get("raffles", {}).items()}

    # если next_* не сохранены, считаем по максимуму id
    next_product_id = raw.get("next_product_id", (max(products.keys()) + 1) if products else 1)
    next_raffle_id = raw.get("next_raffle_id", (max(raffles.keys()) + 1) if raffles else 1)


def save_data():
    """Сохранить все данные в файл."""
    data = {
        "products": {str(k): v for k, v in products.items()},
        "promo_codes": promo_codes,
        "raffles": {str(k): v for k, v in raffles.items()},
        "next_product_id": next_product_id,
        "next_raffle_id": next_raffle_id,
    }
    try:
        with DATA_FILE.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[WARN] Не удалось сохранить {DATA_FILE}: {e}")


router = Router()

# ====== Текст инструкции по промокодам ======

PROMO_INSTRUCTION = (
    "🎟 <b>Промокоды AutoShop.khv</b>\n\n"
    "Как использовать промокод:\n"
    "1️⃣ Выбери товар из ассортимента.\n"
    "2️⃣ Напиши менеджеру (@" + MANAGER_USERNAME + ") перед оформлением заказа.\n"
    "3️⃣ Укажи свой промокод и дождись подтверждения.\n\n"
    "Промокоды действуют только при заказе через менеджера и могут иметь срок действия."
)

# При старте файла пробуем загрузить сохранённые данные
load_data()

# ====== FSM ======

class AddProduct(StatesGroup):
    title = State()
    description = State()
    photo = State()


class AddPromo(StatesGroup):
    code = State()
    description = State()


class AddRaffle(StatesGroup):
    title = State()
    description = State()
    photo = State()


# ====== Вспомогательные клавиатуры ======

def main_menu_keyboard() -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="Ассортимент")],
        [KeyboardButton(text="Промокоды"), KeyboardButton(text="Розыгрыши")],
        [KeyboardButton(text="Наш канал")],
        [KeyboardButton(text="Связаться с менеджером")],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


def admin_keyboard_inline() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="admin_add_product")],
        [InlineKeyboardButton(text="📦 Список товаров", callback_data="admin_list_products")],
        [InlineKeyboardButton(text="🗑 Удалить товар", callback_data="admin_delete_product")],

        [InlineKeyboardButton(text="🏷 Добавить промокод", callback_data="admin_add_promo")],
        [InlineKeyboardButton(text="📑 Список промокодов", callback_data="admin_list_promos")],
        [InlineKeyboardButton(text="🗑 Удалить промокод", callback_data="admin_delete_promo")],

        [InlineKeyboardButton(text="🎉 Добавить розыгрыш", callback_data="admin_add_raffle")],
        [InlineKeyboardButton(text="📜 Список розыгрышей", callback_data="admin_list_raffles")],
        [InlineKeyboardButton(text="🗑 Удалить розыгрыш", callback_data="admin_delete_raffle")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def promo_main_inline_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="📑 Список промокодов", callback_data="promo_show_list")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def promo_back_inline_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="⬅️ Назад к промокодам", callback_data="promo_back_main")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def raffles_back_inline_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="⬅️ Назад к розыгрышам", callback_data="back_to_raffles")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def send_assortment(message_or_callback):
    target = message_or_callback.message if isinstance(message_or_callback, CallbackQuery) else message_or_callback

    if not products:
        await target.answer("Ассортимент пока пуст. Скоро здесь появятся товары!")
        return

    builder = InlineKeyboardBuilder()
    for pid, pdata in products.items():
        builder.button(text=pdata["title"], callback_data=f"product_{pid}")
    builder.adjust(1)
    await target.answer("Выберите товар из ассортимента:", reply_markup=builder.as_markup())


async def send_raffles_list(message_or_callback):
    target = message_or_callback.message if isinstance(message_or_callback, CallbackQuery) else message_or_callback

    if not raffles:
        await target.answer("Сейчас активных розыгрышей нет. Следи за обновлениями!")
        return

    builder = InlineKeyboardBuilder()
    for rid, rdata in raffles.items():
        builder.button(text=rdata["title"], callback_data=f"raffle_{rid}")
    builder.adjust(1)
    await target.answer("Активные розыгрыши:", reply_markup=builder.as_markup())


# ====== Хэндлеры для обычных пользователей ======

@router.message(Command("start"))
async def cmd_start(message: Message):
    text = (
        "Привет! Это бот магазина <b>AutoShop.khv</b> 🚗\n\n"
        "Здесь ты можешь:\n"
        "• посмотреть актуальный ассортимент;\n"
        "• получить промокоды;\n"
        "• перейти в основной канал;\n"
        "• участвовать в розыгрышах;\n"
        "• быстро связаться с менеджером.\n\n"
        "Выбирай пункт в меню ниже."
    )
    await message.answer(text, reply_markup=main_menu_keyboard())


@router.message(F.text == "Наш канал")
async def go_to_channel(message: Message):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Перейти в канал AutoShop.khv", url=CHANNEL_URL)]
        ]
    )
    await message.answer("Наш основной канал:", reply_markup=kb)


@router.message(F.text == "Связаться с менеджером")
async def contact_manager(message: Message):
    prefill_text = "Здравствуйте! Пишу из бота AutoShop.khv."
    encoded_text = quote(prefill_text, safe="")
    url = f"https://t.me/{MANAGER_USERNAME}?text={encoded_text}"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Написать менеджеру", url=url)]
        ]
    )
    await message.answer(
        "Нажми кнопку ниже, чтобы открыть диалог с менеджером:",
        reply_markup=kb,
    )


@router.message(F.text == "Ассортимент")
async def show_assortment_from_menu(message: Message):
    await send_assortment(message)


# ====== Промокоды ======

@router.message(F.text == "Промокоды")
async def promo_codes_menu(message: Message):
    await message.answer(
        PROMO_INSTRUCTION,
        reply_markup=promo_main_inline_keyboard(),
    )


@router.callback_query(F.data == "promo_show_list")
async def promo_show_list(callback: CallbackQuery):
    await callback.answer()

    text_lines = [PROMO_INSTRUCTION, ""]
    if not promo_codes:
        text_lines.append("Сейчас активных промокодов нет. Следи за обновлениями!")
    else:
        text_lines.append("📃 <b>Актуальные промокоды:</b>")
        for code, data in promo_codes.items():
            text_lines.append(f"• <b>{code}</b> — {data['description']}")

    await callback.message.edit_text(
        "\n".join(text_lines),
        reply_markup=promo_back_inline_keyboard(),
    )


@router.callback_query(F.data == "promo_back_main")
async def promo_back_main(callback: CallbackQuery):
    await callback.answer()
    await callback.message.edit_text(
        PROMO_INSTRUCTION,
        reply_markup=promo_main_inline_keyboard(),
    )


# ====== Розыгрыши ======

@router.message(F.text == "Розыгрыши")
async def show_raffles(message: Message):
    if not raffles:
        await message.answer(
            "Сейчас активных розыгрышей нет. Следи за новостями в AutoShop.khv!"
        )
        return
    await send_raffles_list(message)


@router.callback_query(F.data.startswith("raffle_"))
async def raffle_details(callback: CallbackQuery):
    await callback.answer()
    raffle_id_str = callback.data.split("_", maxsplit=1)[1]

    try:
        rid = int(raffle_id_str)
    except ValueError:
        return

    raffle = raffles.get(rid)
    if not raffle:
        await callback.message.answer("Розыгрыш не найден или уже завершён.")
        return

    prefill_text = f"Здравствуйте, хочу участвовать в розыгрыше {raffle['title']}"
    encoded_text = quote(prefill_text, safe="")
    url = f"https://t.me/{MANAGER_USERNAME}?text={encoded_text}"

    kb_builder = InlineKeyboardBuilder()
    kb_builder.button(
        text="💬 Участвовать (написать менеджеру)",
        url=url,
    )
    kb_builder.button(
        text="⬅️ Назад к розыгрышам",
        callback_data="back_to_raffles",
    )
    kb_builder.adjust(1, 1)
    markup = kb_builder.as_markup()

    caption = f"<b>{raffle['title']}</b>\n\n{raffle['description']}"

    if raffle["photo_id"]:
        await callback.message.answer_photo(
            raffle["photo_id"],
            caption=caption,
            reply_markup=markup,
        )
    else:
        await callback.message.answer(
            caption,
            reply_markup=markup,
        )


@router.callback_query(F.data == "back_to_raffles")
async def back_to_raffles(callback: CallbackQuery):
    await callback.answer()
    if not raffles:
        await callback.message.edit_text(
            "Сейчас активных розыгрышей нет. Следи за новостями в AutoShop.khv!"
        )
        return

    builder = InlineKeyboardBuilder()
    for rid, rdata in raffles.items():
        builder.button(text=rdata["title"], callback_data=f"raffle_{rid}")
    builder.adjust(1)
    await callback.message.edit_text(
        "Активные розыгрыши:",
        reply_markup=builder.as_markup(),
    )


# ====== Просмотр конкретного товара и покупка ======

@router.callback_query(F.data.startswith("product_"))
async def product_details(callback: CallbackQuery):
    await callback.answer()
    product_id_str = callback.data.split("_", maxsplit=1)[1]

    try:
        product_id = int(product_id_str)
    except ValueError:
        return

    product = products.get(product_id)
    if not product:
        await callback.message.answer("Товар не найден или уже удалён.")
        return

    prefill_text = f"Здравствуйте, хочу купить {product['title']}"
    encoded_text = quote(prefill_text, safe="")
    url = f"https://t.me/{MANAGER_USERNAME}?text={encoded_text}"

    kb_builder = InlineKeyboardBuilder()
    kb_builder.button(
        text="💬 Купить (написать менеджеру)",
        url=url,
    )
    kb_builder.button(
        text="⬅️ Назад к ассортименту",
        callback_data="back_to_assortment",
    )
    kb_builder.adjust(1, 1)
    markup = kb_builder.as_markup()

    caption = f"<b>{product['title']}</b>\n\n{product['description']}"

    if product["photo_id"]:
        await callback.message.answer_photo(
            product["photo_id"],
            caption=caption,
            reply_markup=markup,
        )
    else:
        await callback.message.answer(
            caption,
            reply_markup=markup,
        )


@router.callback_query(F.data == "back_to_assortment")
async def back_to_assortment(callback: CallbackQuery):
    await callback.answer()
    await send_assortment(callback)


# ====== Админ-панель ======

def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


@router.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "Админ-панель AutoShop.khv:\n"
        "• Управляй товарами, промокодами и розыгрышами.",
        reply_markup=admin_keyboard_inline(),
    )


@router.callback_query(F.data.startswith("admin_"))
async def admin_callbacks(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    action = callback.data

    # ---- ТОВАРЫ ----
    if action == "admin_add_product":
        await callback.answer()
        await state.set_state(AddProduct.title)
        await callback.message.answer("Введи название нового товара:")

    elif action == "admin_list_products":
        await callback.answer()
        if not products:
            await callback.message.answer("Список товаров пуст.")
            return
        lines = ["Текущий список товаров:\n"]
        for pid, p in products.items():
            lines.append(f"{pid}. {p['title']}")
        await callback.message.answer("\n".join(lines))

    elif action == "admin_delete_product":
        await callback.answer()
        if not products:
            await callback.message.answer("Нет товаров для удаления.")
            return

        builder = InlineKeyboardBuilder()
        for pid, p in products.items():
            builder.button(
                text=f"Удалить: {p['title']} (ID {pid})",
                callback_data=f"delprod_{pid}",
            )
        builder.adjust(1)
        await callback.message.answer(
            "Выбери товар для удаления:",
            reply_markup=builder.as_markup(),
        )

    # ---- ПРОМОКОДЫ ----
    elif action == "admin_add_promo":
        await callback.answer()
        await state.set_state(AddPromo.code)
        await callback.message.answer("Введи текст промокода (например: AUTOSHOP10, без пробелов):")

    elif action == "admin_list_promos":
        await callback.answer()
        if not promo_codes:
            await callback.message.answer("Промокодов пока нет.")
            return
        lines = ["Текущие промокоды:\n"]
        for code, data in promo_codes.items():
            lines.append(f"{code} — {data['description']}")
        await callback.message.answer("\n".join(lines))

    elif action == "admin_delete_promo":
        await callback.answer()
        if not promo_codes:
            await callback.message.answer("Нет промокодов для удаления.")
            return

        builder = InlineKeyboardBuilder()
        for code, data in promo_codes.items():
            builder.button(
                text=f"Удалить: {code}",
                callback_data=f"delpromo_{code}",
            )
        builder.adjust(1)
        await callback.message.answer(
            "Выбери промокод для удаления:",
            reply_markup=builder.as_markup(),
        )

    # ---- РОЗЫГРЫШИ ----
    elif action == "admin_add_raffle":
        await callback.answer()
        await state.set_state(AddRaffle.title)
        await callback.message.answer("Введи название розыгрыша:")

    elif action == "admin_list_raffles":
        await callback.answer()
        if not raffles:
            await callback.message.answer("Сейчас нет активных розыгрышей.")
            return
        lines = ["Текущие розыгрыши:\n"]
        for rid, r in raffles.items():
            lines.append(f"{rid}. {r['title']}")
        await callback.message.answer("\n".join(lines))

    elif action == "admin_delete_raffle":
        await callback.answer()
        if not raffles:
            await callback.message.answer("Нет розыгрышей для удаления.")
            return

        builder = InlineKeyboardBuilder()
        for rid, r in raffles.items():
            builder.button(
                text=f"Удалить: {r['title']} (ID {rid})",
                callback_data=f"delraffle_{rid}",
            )
        builder.adjust(1)
        await callback.message.answer(
            "Выбери розыгрыш для удаления:",
            reply_markup=builder.as_markup(),
        )


# ====== Удаление товара ======

@router.callback_query(F.data.startswith("delprod_"))
async def delete_product_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.answer()

    pid_str = callback.data.split("_", maxsplit=1)[1]
    try:
        pid = int(pid_str)
    except ValueError:
        await callback.message.answer("Некорректный ID товара.")
        return

    product = products.pop(pid, None)
    save_data()

    if product:
        await callback.message.answer(
            f"Товар <b>{product['title']}</b> (ID {pid}) удалён ✅",
            reply_markup=admin_keyboard_inline(),
        )
    else:
        await callback.message.answer(
            "Товар не найден или уже был удалён.",
            reply_markup=admin_keyboard_inline(),
        )


# ====== Удаление промокода ======

@router.callback_query(F.data.startswith("delpromo_"))
async def delete_promo_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.answer()

    code = callback.data.split("_", maxsplit=1)[1]
    promo = promo_codes.pop(code, None)
    save_data()

    if promo:
        await callback.message.answer(
            f"Промокод <b>{code}</b> удалён ✅",
            reply_markup=admin_keyboard_inline(),
        )
    else:
        await callback.message.answer(
            "Промокод не найден или уже был удалён.",
            reply_markup=admin_keyboard_inline(),
        )


# ====== Удаление розыгрыша ======

@router.callback_query(F.data.startswith("delraffle_"))
async def delete_raffle_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.answer()

    rid_str = callback.data.split("_", maxsplit=1)[1]
    try:
        rid = int(rid_str)
    except ValueError:
        await callback.message.answer("Некорректный ID розыгрыша.")
        return

    raffle = raffles.pop(rid, None)
    save_data()

    if raffle:
        await callback.message.answer(
            f"Розыгрыш <b>{raffle['title']}</b> (ID {rid}) удалён ✅",
            reply_markup=admin_keyboard_inline(),
        )
    else:
        await callback.message.answer(
            "Розыгрыш не найден или уже был удалён.",
            reply_markup=admin_keyboard_inline(),
        )


# ====== Добавление товара (FSM) ======

@router.message(AddProduct.title)
async def admin_add_product_title(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(title=message.text.strip())
    await state.set_state(AddProduct.description)
    await message.answer("Теперь отправь описание товара (текст):")


@router.message(AddProduct.description)
async def admin_add_product_description(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(description=message.text.strip())
    await state.set_state(AddProduct.photo)
    await message.answer("Теперь отправь фото товара (как фото, не файлом). Если фото не нужно, напиши «нет».")    


@router.message(AddProduct.photo)
async def admin_add_product_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    title = data["title"]
    description = data["description"]

    photo_id = None
    if message.photo:
        photo_id = message.photo[-1].file_id
    elif message.text and message.text.lower().strip() == "нет":
        photo_id = None
    else:
        await message.answer("Отправь фото либо напиши «нет», если фото не требуется.")
        return

    global next_product_id
    global products

    product_id = next_product_id
    next_product_id += 1

    products[product_id] = {
        "title": title,
        "description": description,
        "photo_id": photo_id,
    }
    save_data()

    await state.clear()

    await message.answer(
        f"Товар добавлен ✅\n\nID: {product_id}\nНазвание: {title}\n\n"
        "Он уже доступен пользователям в разделе «Ассортимент».",
        reply_markup=admin_keyboard_inline(),
    )


# ====== Добавление промокода (FSM) ======

@router.message(AddPromo.code)
async def admin_add_promo_code(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    code = message.text.strip().upper()
    await state.update_data(code=code)
    await state.set_state(AddPromo.description)
    await message.answer("Теперь напиши, что даёт этот промокод (скидка, подарок и т.п.):")


@router.message(AddPromo.description)
async def admin_add_promo_description(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    code = data["code"]
    description = message.text.strip()

    promo_codes[code] = {"description": description}
    save_data()

    await state.clear()
    await message.answer(
        f"Промокод <b>{code}</b> добавлен ✅\nОписание: {description}",
        reply_markup=admin_keyboard_inline(),
    )


# ====== Добавление розыгрыша (FSM) ======

@router.message(AddRaffle.title)
async def admin_add_raffle_title(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(title=message.text.strip())
    await state.set_state(AddRaffle.description)
    await message.answer("Теперь отправь описание розыгрыша (условия участия, приз и т.п.):")


@router.message(AddRaffle.description)
async def admin_add_raffle_description(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(description=message.text.strip())
    await state.set_state(AddRaffle.photo)
    await message.answer("Отправь фото розыгрыша (как фото) или напиши «нет», если фото не нужно.")


@router.message(AddRaffle.photo)
async def admin_add_raffle_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    title = data["title"]
    description = data["description"]

    photo_id = None
    if message.photo:
        photo_id = message.photo[-1].file_id
    elif message.text and message.text.lower().strip() == "нет":
        photo_id = None
    else:
        await message.answer("Отправь фото либо напиши «нет», если фото не требуется.")
        return

    global next_raffle_id
    global raffles

    raffle_id = next_raffle_id
    next_raffle_id += 1

    raffles[raffle_id] = {
        "title": title,
        "description": description,
        "photo_id": photo_id,
    }
    save_data()

    await state.clear()

    await message.answer(
        f"Розыгрыш добавлен ✅\n\nID: {raffle_id}\nНазвание: {title}\n\n"
        "Он уже доступен пользователям в разделе «Розыгрыши».",
        reply_markup=admin_keyboard_inline(),
    )


# ====== Точка входа ======

async def main():
    if not BOT_TOKEN or ADMIN_ID == 0:
        print("ERROR: Проверь .env: BOT_TOKEN и ADMIN_ID должны быть заполнены.")
        return

    bot = Bot(
        BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    print("Bot started...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
