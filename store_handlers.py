"""Telegram UI handlers for the digital store menu, dashboard, and Menu button."""

from __future__ import annotations

import html
import logging
import os
from pathlib import Path

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, ContextTypes

import store

logger = logging.getLogger(__name__)


def _get_owner_id() -> int | None:
    raw = os.getenv("OWNER_ID", "").strip()
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


OWNER_ID = _get_owner_id()
STORE_URL = os.getenv("STORE_URL", "").strip()
SUPPORT_URL = os.getenv("SUPPORT_URL", "").strip()
PAYMENT_INFO = os.getenv(
    "PAYMENT_INFO",
    "🏦 ACLEDA Bank / KHQR\n"
    "👤 ឈ្មោះគណនី: សុង ពិសិត\n"
    "💵 លេខគណនី (USD): 0100-06354424-15\n"
    "សូមស្កេន KHQR ឬផ្ទេរប្រាក់ ហើយផ្ញើរូបវិក្កយបត្រមក Admin ដើម្បីអនុម័ត។",
).strip()
KHQR_IMAGE_PATH = Path(
    os.getenv("KHQR_IMAGE_PATH", str(Path(__file__).with_name("data") / "acleda_khqr.jpg"))
)


async def send_khqr_photo(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    caption: str,
) -> None:
    """ផ្ញើរូបភាព ACLEDA KHQR ទៅកាន់អតិថិជនប្រសិនបើមានឯកសាររូបភាព។"""
    if not KHQR_IMAGE_PATH.exists():
        return
    try:
        with KHQR_IMAGE_PATH.open("rb") as photo:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
    except (OSError, TelegramError) as e:
        logger.warning("មិនអាចផ្ញើរូបភាព KHQR បានទេ: %s", e)


def get_store_data(context: ContextTypes.DEFAULT_TYPE) -> dict:
    data = context.bot_data.get("store")
    if isinstance(data, dict):
        return data
    loaded = store.load_store()
    context.bot_data["store"] = loaded
    return loaded


def is_store_owner(update: Update) -> bool:
    user = update.effective_user
    if not user or OWNER_ID is None:
        return False
    return user.id == OWNER_ID


def build_home_keyboard(bot_username: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("🛍 មើលទំនិញ", callback_data="menu:products"),
            InlineKeyboardButton("🔍 ស្វែងរក", callback_data="menu:search"),
        ],
        [
            InlineKeyboardButton("👤 គណនី", callback_data="menu:profile"),
            InlineKeyboardButton("💰 បញ្ចូលលុយ", callback_data="menu:balance"),
        ],
        [
            InlineKeyboardButton("📦 ការបញ្ជាទិញ", callback_data="menu:orders"),
            InlineKeyboardButton("🛡 សុវត្ថិភាព", callback_data="menu:rules"),
        ],
    ]
    if STORE_URL:
        rows.append([InlineKeyboardButton("🌐 ចូល Store", url=STORE_URL)])
    if bot_username:
        rows.append(
            [
                InlineKeyboardButton(
                    "➕ បន្ថែម Bot ចូល Group",
                    url=f"https://t.me/{bot_username}?startgroup=true",
                )
            ]
        )
    if SUPPORT_URL:
        rows.append([InlineKeyboardButton("💬 ទាក់ទង Admin", url=SUPPORT_URL)])
    else:
        rows.append([InlineKeyboardButton("❓ ជំនួយ", callback_data="menu:help")])
    return InlineKeyboardMarkup(rows)


def build_home_text(user_name: str) -> str:
    safe_name = html.escape(user_name or "អ្នកប្រើប្រាស់")
    return (
        f"👋 សួស្តី <b>{safe_name}</b>!\n"
        "━━━━━━━━━━━━━━\n"
        "🛍 <b>Digital Store</b> — ទិញសេវាកម្ម និងគណនីឌីជីថលរហ័ស\n"
        "🛡 <b>IT Security Guard</b> — ការពារតំណភ្ជាប់ និងឯកសារគ្រោះថ្នាក់ក្នុង Group\n\n"
        "សូមជ្រើសរើសម៉ឺនុយខាងក្រោម 👇"
    )


def build_products_view(data: dict) -> tuple[str, InlineKeyboardMarkup]:
    products = data.get("products", [])
    if not products:
        return (
            "🛍 មិនទាន់មានទំនិញក្នុងស្តុកទេ។",
            InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")]]),
        )

    lines = ["🛍 <b>បញ្ជីទំនិញឌីជីថល</b>", "━━━━━━━━━━━━━━"]
    buttons: list[list[InlineKeyboardButton]] = []
    for p in products:
        stock = int(p.get("stock", 0))
        badge = store.format_stock_badge(stock)
        lines.append(
            f"📦 <b>{html.escape(p['name'])}</b>\n"
            f"   💵 តម្លៃ: <b>${float(p['price']):.2f} USD</b> | {badge}"
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    f"📦 {p['name']} — ${float(p['price']):.2f}",
                    callback_data=f"prod:{p['id']}",
                )
            ]
        )

    if STORE_URL:
        buttons.append([InlineKeyboardButton("🛍 ចូល Store", url=STORE_URL)])
    buttons.append([InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")])
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


def build_product_detail_view(product: dict) -> tuple[str, InlineKeyboardMarkup]:
    stock = int(product.get("stock", 0))
    badge = store.format_stock_badge(stock)
    desc = html.escape(product.get("description") or "សេវាកម្មឌីជីថលគុណភាពខ្ពស់")
    text = (
        f"📦 <b>{html.escape(product['name'])}</b>\n"
        f"💰 តម្លៃ: <b>${float(product['price']):.2f} USD</b>\n"
        f"{badge}\n"
        "━━━━━━━━━━━━━━\n"
        f"⚡ {desc}\n"
        "<i>ប្រញាប់ឡើងមុនពេលអស់ស្តុក! 🏃‍♂️💨</i>"
    )
    rows: list[list[InlineKeyboardButton]] = []
    if stock > 0:
        rows.append([InlineKeyboardButton("🛒 ទិញឥឡូវនេះ", callback_data=f"buy:{product['id']}")])
    link_url = (product.get("url") or STORE_URL).strip()
    if link_url:
        rows.append([InlineKeyboardButton("🛍 ចូល Store", url=link_url)])
    rows.append([InlineKeyboardButton("⬅️ ត្រឡប់ទៅបញ្ជីទំនិញ", callback_data="menu:products")])
    return text, InlineKeyboardMarkup(rows)


def build_profile_text(data: dict, user_id: int, user_name: str) -> str:
    user = store.get_user(data, user_id, user_name)
    orders = store.get_user_orders(data, user_id, limit=100)
    return (
        "👤 <b>គណនីរបស់ខ្ញុំ</b>\n"
        "━━━━━━━━━━━━━━\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"📛 ឈ្មោះ: {html.escape(user_name or 'អ្នកប្រើប្រាស់')}\n"
        f"💰 សមតុល្យ: <b>${float(user['balance']):.2f} USD</b>\n"
        f"📦 ការបញ្ជាទិញសរុប: <b>{len(orders)}</b>"
    )


def build_balance_view() -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "💰 <b>បញ្ចូលលុយ (Top Up)</b>\n"
        "━━━━━━━━━━━━━━\n"
        f"{html.escape(PAYMENT_INFO)}\n\n"
        "ជ្រើសរើសចំនួនទឹកប្រាក់ដើម្បីផ្ញើសំណើបញ្ចូលលុយ 👇"
    )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💵 $5", callback_data="topup:5"),
                InlineKeyboardButton("💵 $10", callback_data="topup:10"),
            ],
            [
                InlineKeyboardButton("💵 $20", callback_data="topup:20"),
                InlineKeyboardButton("💵 $50", callback_data="topup:50"),
            ],
            [InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")],
        ]
    )
    return text, markup


def build_orders_text(data: dict, user_id: int) -> str:
    orders = store.get_user_orders(data, user_id, limit=10)
    if not orders:
        return "📦 អ្នកមិនទាន់មានការបញ្ជាទិញទេ។\nចុច /products ដើម្បីមើលទំនិញ។"

    status_map = {
        "completed": "✅ បានបញ្ចប់",
        "pending": "⏳ រង់ចាំការអនុម័ត",
        "rejected": "❌ បានបដិសេធ",
    }
    lines = ["📦 <b>ការបញ្ជាទិញរបស់អ្នក</b>", "━━━━━━━━━━━━━━"]
    for order in orders:
        status_label = status_map.get(order.get("status", ""), order.get("status", ""))
        lines.append(
            f"#{order['id']} — <b>{html.escape(order['product_name'])}</b>\n"
            f"   💵 ${float(order['amount']):.2f} | {status_label}"
        )
    return "\n".join(lines)


async def register_bot_commands(application: Application) -> None:
    """ចុះបញ្ជីពាក្យបញ្ជាក្នុង Menu button របស់ Telegram។"""
    commands = [
        BotCommand("start", "Start bot & main dashboard"),
        BotCommand("products", "Browse digital store products"),
        BotCommand("search", "Search products by name"),
        BotCommand("profile", "My profile & wallet balance"),
        BotCommand("balance", "Deposit & top up balance"),
        BotCommand("orders", "View my orders"),
        BotCommand("rules", "IT Security Handbook rules"),
        BotCommand("check", "Check if a link is safe"),
        BotCommand("help", "Support & guidelines"),
    ]
    try:
        await application.bot.set_my_commands(commands)
        logger.info("បានចុះបញ្ជី Telegram Menu commands (%d)", len(commands))
    except TelegramError as e:
        logger.warning("មិនអាចកំណត់ Menu commands បានទេ: %s", e)


async def products_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text, markup = build_products_view(get_store_data(context))
    await update.message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    query = " ".join(context.args) if context.args else ""
    if not query:
        await update.message.reply_text("សូមបញ្ចូលពាក្យស្វែងរក។ ឧទាហរណ៍: /search capcut")
        return

    matches = store.search_products(get_store_data(context), query)
    if not matches:
        await update.message.reply_text(f"រកមិនឃើញទំនិញសម្រាប់: {query}")
        return

    lines = [f"🔍 <b>លទ្ធផលស្វែងរក: {html.escape(query)}</b>", "━━━━━━━━━━━━━━"]
    buttons: list[list[InlineKeyboardButton]] = []
    for p in matches:
        lines.append(
            f"📦 <b>{html.escape(p['name'])}</b> — ${float(p['price']):.2f} "
            f"({store.format_stock_badge(int(p['stock']))})"
        )
        buttons.append(
            [InlineKeyboardButton(f"📦 {p['name']}", callback_data=f"prod:{p['id']}")]
        )
    buttons.append([InlineKeyboardButton("🛍 មើលទំនិញទាំងអស់", callback_data="menu:products")])
    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML,
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not update.message or not user:
        return
    data = get_store_data(context)
    text = build_profile_text(data, user.id, user.first_name)
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💰 បញ្ចូលលុយ", callback_data="menu:balance"),
                InlineKeyboardButton("📦 ការបញ្ជាទិញ", callback_data="menu:orders"),
            ],
            [InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")],
        ]
    )
    await update.message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text, markup = build_balance_view()
    await update.message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def orders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not update.message or not user:
        return
    text = build_orders_text(get_store_data(context), user.id)
    markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🛍 មើលទំនិញ", callback_data="menu:products")]]
    )
    await update.message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)


async def addbalance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not is_store_owner(update):
        await update.message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Owner ប៉ុណ្ណោះ។ (កំណត់ OWNER_ID ក្នុង .env)")
        return
    if len(context.args) < 2:
        await update.message.reply_text("ឧទាហរណ៍: /addbalance 123456789 10")
        return
    try:
        target_id = int(context.args[0])
        amount = float(context.args[1])
    except ValueError:
        await update.message.reply_text("User ID ឬចំនួនទឹកប្រាក់មិនត្រឹមត្រូវទេ។")
        return
    data = get_store_data(context)
    new_bal = store.add_balance(data, target_id, amount)
    store.save_store(data)
    await update.message.reply_text(f"✅ បានកែសមតុល្យ ID {target_id} -> ${new_bal:.2f} USD")


async def addproduct_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not is_store_owner(update):
        await update.message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Owner ប៉ុណ្ណោះ។ (កំណត់ OWNER_ID ក្នុង .env)")
        return
    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 3:
        await update.message.reply_text(
            "ឧទាហរណ៍:\n/addproduct Netflix 1M | 4.50 | 10 | គណនី Netflix 1 ខែ"
        )
        return
    try:
        price = float(parts[1])
        stock = int(parts[2])
    except ValueError:
        await update.message.reply_text("តម្លៃ ឬចំនួនស្តុកមិនត្រឹមត្រូវទេ។")
        return
    desc = parts[3] if len(parts) > 3 else ""
    url = parts[4] if len(parts) > 4 else ""
    data = get_store_data(context)
    product = store.add_product(data, parts[0], price, stock, desc, url)
    store.save_store(data)
    await update.message.reply_text(
        f"✅ បានបន្ថែមទំនិញ: {product['name']} (${product['price']:.2f}, stock={product['stock']})"
    )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return
    await query.answer()

    data_key = query.data or ""
    data = get_store_data(context)
    bot_username = context.bot.username

    if data_key == "menu:home":
        await query.edit_message_text(
            build_home_text(user.first_name),
            reply_markup=build_home_keyboard(bot_username),
            parse_mode=ParseMode.HTML,
        )
        return

    if data_key == "menu:products":
        text, markup = build_products_view(data)
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return

    if data_key == "menu:search":
        await query.edit_message_text(
            "🔍 ដើម្បីស្វែងរកទំនិញ សូមវាយ:\n<code>/search capcut</code>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")]]
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    if data_key == "menu:profile":
        text = build_profile_text(data, user.id, user.first_name)
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("💰 បញ្ចូលលុយ", callback_data="menu:balance"),
                    InlineKeyboardButton("📦 ការបញ្ជាទិញ", callback_data="menu:orders"),
                ],
                [InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")],
            ]
        )
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return

    if data_key == "menu:balance":
        text, markup = build_balance_view()
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return

    if data_key == "menu:orders":
        text = build_orders_text(data, user.id)
        markup = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🛍 មើលទំនិញ", callback_data="menu:products")],
                [InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")],
            ]
        )
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return

    if data_key == "menu:rules":
        await query.edit_message_text(
            "🛡 <b>វិធានការសុវត្ថិភាព ៥ ចំណុច</b>\n"
            "1. ពិនិត្យកន្ទុយ File ពិតប្រាកដ (Properties)\n"
            "2. ស្កេន Antivirus មុនបើក\n"
            "3. ❌ កុំបើក File ពីប្រភពមិនច្បាស់លាស់\n"
            "4. ហាមបិទ Antivirus\n"
            "5. Update Windows & Office ជានិច្ច\n\n"
            "វាយ /rules ដើម្បីមើលបញ្ជី File ទាំងអស់។",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")]]
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    if data_key == "menu:help":
        await query.edit_message_text(
            "❓ <b>ជំនួយ & ការប្រើប្រាស់</b>\n"
            "• ប្រើ Menu button ខាងក្រោមដើម្បីចូលមើលទំនិញ និងសុវត្ថិភាព\n"
            "• /products — បញ្ជីទំនិញ\n"
            "• /check &lt;url&gt; — ពិនិត្យតំណភ្ជាប់\n"
            "• /rules — ច្បាប់សុវត្ថិភាព IT Security Handbook",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:home")]]
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    if data_key.startswith("prod:"):
        product_id = data_key.split(":", 1)[1]
        product = store.get_product(data, product_id)
        if not product:
            await query.edit_message_text(
                "រកមិនឃើញទំនិញនេះទេ។",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⬅️ ត្រឡប់ទៅបញ្ជីទំនិញ", callback_data="menu:products")]]
                ),
            )
            return
        text, markup = build_product_detail_view(product)
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return

    if data_key.startswith("buy:"):
        product_id = data_key.split(":", 1)[1]
        ok, status, order = store.create_order(
            data, user.id, user.first_name, product_id, pay_with_balance=True
        )
        if not ok or not order:
            await query.edit_message_text(
                f"⚠️ {status}",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⬅️ ត្រឡប់ទៅបញ្ជីទំនិញ", callback_data="menu:products")]]
                ),
            )
            return

        store.save_store(data)
        if status == "completed":
            await query.edit_message_text(
                f"✅ <b>ការបញ្ជាទិញ #{order['id']} បានជោគជ័យ!</b>\n"
                f"📦 ទំនិញ: {html.escape(order['product_name'])}\n"
                f"💵 កាត់ពីសមតុល្យ: <b>${order['amount']:.2f} USD</b>\n\n"
                "សូមទាក់ទង Admin ដើម្បីទទួលគណនី/សេវាកម្មរបស់អ្នក។",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("📦 ការបញ្ជាទិញរបស់ខ្ញុំ", callback_data="menu:orders")]]
                ),
                parse_mode=ParseMode.HTML,
            )
        else:
            await query.edit_message_text(
                f"⏳ <b>ការបញ្ជាទិញ #{order['id']} កំពុងរង់ចាំការទូទាត់</b>\n"
                f"📦 ទំនិញ: {html.escape(order['product_name'])}\n"
                f"💵 តម្លៃ: <b>${order['amount']:.2f} USD</b>\n\n"
                f"{html.escape(PAYMENT_INFO)}",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("💰 បញ្ចូលលុយ", callback_data="menu:balance")],
                        [InlineKeyboardButton("📦 ការបញ្ជាទិញ", callback_data="menu:orders")],
                    ]
                ),
                parse_mode=ParseMode.HTML,
            )
            await send_khqr_photo(
                context,
                chat_id=query.message.chat_id,
                caption=(
                    f"🏦 <b>ACLEDA KHQR — ការបញ្ជាទិញ #{order['id']}</b>\n"
                    f"👤 ឈ្មោះគណនី: សុង ពិសិត\n"
                    f"💵 ចំនួនទឹកប្រាក់: <b>${order['amount']:.2f} USD</b>\n"
                    f"🔢 លេខគណនី (USD): <code>0100-06354424-15</code>\n"
                    "សូមផ្ញើរូបវិក្កយបត្រមក Admin ក្រោយពេលបង់ប្រាក់។"
                ),
            )
            if OWNER_ID:
                try:
                    await context.bot.send_message(
                        chat_id=OWNER_ID,
                        text=(
                            f"🆕 <b>ការបញ្ជាទិញថ្មី #{order['id']}</b>\n"
                            f"👤 {html.escape(user.first_name)} (<code>{user.id}</code>)\n"
                            f"📦 {html.escape(order['product_name'])} — <b>${order['amount']:.2f}</b>"
                        ),
                        reply_markup=InlineKeyboardMarkup(
                            [
                                [
                                    InlineKeyboardButton("✅ អនុម័ត", callback_data=f"adm_ord_ok:{order['id']}"),
                                    InlineKeyboardButton("❌ បដិសេធ", callback_data=f"adm_ord_no:{order['id']}"),
                                ]
                            ]
                        ),
                        parse_mode=ParseMode.HTML,
                    )
                except TelegramError as e:
                    logger.warning("មិនអាចជូនដំណឹង OWNER_ID បានទេ: %s", e)
        return

    if data_key.startswith("topup:"):
        amount_str = data_key.split(":", 1)[1]
        try:
            amount = float(amount_str)
        except ValueError:
            return
        await query.edit_message_text(
            f"💰 <b>សំណើបញ្ចូលលុយ ${amount:.2f} USD</b>\n"
            "━━━━━━━━━━━━━━\n"
            f"{html.escape(PAYMENT_INFO)}\n"
            f"🆔 User ID របស់អ្នក: <code>{user.id}</code>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ ត្រឡប់ក្រោយ", callback_data="menu:balance")]]
            ),
            parse_mode=ParseMode.HTML,
        )
        await send_khqr_photo(
            context,
            chat_id=query.message.chat_id,
            caption=(
                f"🏦 <b>ACLEDA KHQR — បញ្ចូលលុយ ${amount:.2f} USD</b>\n"
                f"👤 ឈ្មោះគណនី: សុង ពិសិត\n"
                f"🔢 លេខគណនី (USD): <code>0100-06354424-15</code>\n"
                f"🆔 User ID: <code>{user.id}</code>\n"
                "សូមផ្ញើរូបវិក្កយបត្រមក Admin ក្រោយពេលបង់ប្រាក់។"
            ),
        )
        if OWNER_ID:
            try:
                await context.bot.send_message(
                    chat_id=OWNER_ID,
                    text=(
                        f"💳 <b>សំណើបញ្ចូលលុយថ្មី</b>\n"
                        f"👤 {html.escape(user.first_name)} (<code>{user.id}</code>)\n"
                        f"💵 ចំនួន: <b>${amount:.2f} USD</b>"
                    ),
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "✅ អនុម័ត", callback_data=f"adm_top_ok:{user.id}:{amount:.2f}"
                                ),
                                InlineKeyboardButton(
                                    "❌ បដិសេធ", callback_data=f"adm_top_no:{user.id}:{amount:.2f}"
                                ),
                            ]
                        ]
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except TelegramError as e:
                logger.warning("មិនអាចជូនដំណឹង OWNER_ID បានទេ: %s", e)
        return

    if data_key.startswith(("adm_ord_ok:", "adm_ord_no:")):
        if not is_store_owner(update):
            await query.answer("សម្រាប់តែ Owner ប៉ុណ្ណោះ", show_alert=True)
            return
        approve = data_key.startswith("adm_ord_ok:")
        order_id = int(data_key.split(":", 1)[1])
        target_order = next((o for o in data["orders"] if int(o["id"]) == order_id), None)
        if not target_order:
            await query.edit_message_text(f"រកមិនឃើញការបញ្ជាទិញ #{order_id}")
            return
        if target_order["status"] != "pending":
            await query.edit_message_text(f"ការបញ្ជាទិញ #{order_id} បានដោះស្រាយរួចហើយ។")
            return
        if approve:
            product = store.get_product(data, target_order["product_id"])
            if product and int(product["stock"]) > 0:
                product["stock"] = int(product["stock"]) - 1
            target_order["status"] = "completed"
            label = "✅ បានអនុម័ត"
        else:
            target_order["status"] = "rejected"
            label = "❌ បានបដិសេធ"
        store.save_store(data)
        await query.edit_message_text(f"{label} — ការបញ្ជាទិញ #{order_id}")
        try:
            await context.bot.send_message(
                chat_id=target_order["user_id"],
                text=f"{label}: ការបញ្ជាទិញ #{order_id} ({target_order['product_name']})",
            )
        except TelegramError:
            pass
        return

    if data_key.startswith(("adm_top_ok:", "adm_top_no:")):
        if not is_store_owner(update):
            await query.answer("សម្រាប់តែ Owner ប៉ុណ្ណោះ", show_alert=True)
            return
        parts = data_key.split(":")
        approve = parts[0] == "adm_top_ok"
        target_user_id = int(parts[1])
        amount = float(parts[2])
        if approve:
            new_bal = store.add_balance(data, target_user_id, amount)
            store.save_store(data)
            await query.edit_message_text(
                f"✅ បានបញ្ចូល ${amount:.2f} ឱ្យ {target_user_id} (សមតុល្យថ្មី: ${new_bal:.2f})"
            )
            try:
                await context.bot.send_message(
                    chat_id=target_user_id,
                    text=f"✅ បានបញ្ចូលលុយ ${amount:.2f} USD រួចរាល់! សមតុល្យថ្មី: ${new_bal:.2f}",
                )
            except TelegramError:
                pass
        else:
            await query.edit_message_text(f"❌ បានបដិសេធសំណើបញ្ចូលលុយ ${amount:.2f} ({target_user_id})")
