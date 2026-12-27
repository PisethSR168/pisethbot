from __future__ import annotations

import html
import logging
import re

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from config import Config, load_config
from db import Database, format_cents, parse_amount_to_cents, utc_now_iso
from security_guard import register_security_handlers

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("devpiseth168_bot")

# Conversation states
TOPUP_CUSTOM_AMOUNT, TOPUP_PROOF = range(2)
ORDER_NOTE = 10

APPROVAL_PATTERN = re.compile(r"^(topup|order)_(approve|reject):(\d+)$")


def get_cfg(context: ContextTypes.DEFAULT_TYPE) -> Config:
    return context.application.bot_data["config"]


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


def is_owner(user_id: int | None, cfg: Config) -> bool:
    return bool(cfg.owner_id and user_id == cfg.owner_id)


def fmt_money(cents: int, cfg: Config) -> str:
    return format_cents(cents, cfg.currency_symbol)


def user_label(user_id: int, username: str | None, full_name: str) -> str:
    safe_name = html.escape(full_name or "User")
    if username:
        return f"{safe_name} (@{html.escape(username)}) — <code>{user_id}</code>"
    return f"{safe_name} — <code>{user_id}</code>"


def main_menu_keyboard(user_id: int, cfg: Config) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("👤 My Profile / ID", callback_data="menu:profile"),
            InlineKeyboardButton("💳 Top Up Wallet", callback_data="menu:topup"),
        ],
        [
            InlineKeyboardButton("🛒 Shop / Order", callback_data="menu:shop"),
            InlineKeyboardButton("📦 My Orders", callback_data="menu:orders"),
        ],
        [InlineKeyboardButton("❓ Help", callback_data="menu:help")],
    ]
    if is_owner(user_id, cfg):
        rows.append([InlineKeyboardButton("👑 Admin Panel", callback_data="menu:admin")])
    return InlineKeyboardMarkup(rows)


def approval_keyboard(kind: str, item_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"{kind}_approve:{item_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"{kind}_reject:{item_id}"),
            ]
        ]
    )


def ensure_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> dict:
    tg_user = update.effective_user
    return get_db(context).upsert_user(
        tg_user.id,
        tg_user.username,
        tg_user.full_name,
    )


def build_profile_text(user_row: dict, cfg: Config, approved_orders: int) -> str:
    uid = user_row["user_id"]
    role = "👑 Owner / Admin" if is_owner(uid, cfg) else "👤 Customer"
    uname = f"@{html.escape(user_row['username'])}" if user_row.get("username") else "Not set"
    text = (
        "<b>👤 Your Profile</b>\n\n"
        f"• <b>Telegram ID:</b> <code>{uid}</code> (tap to copy)\n"
        f"• <b>Name:</b> {html.escape(user_row['full_name'])}\n"
        f"• <b>Username:</b> {uname}\n"
        f"• <b>Role:</b> {role}\n"
        f"• <b>Wallet Balance:</b> <b>{fmt_money(user_row['balance_cents'], cfg)}</b>\n"
        f"• <b>Approved Orders:</b> {approved_orders}"
    )
    if cfg.owner_id == 0:
        text += (
            "\n\n<i>⚙️ Setup hint: OWNER_ID is not set yet. Copy the ID above, "
            "paste it into <code>OWNER_ID=</code> in your <code>.env</code> file, "
            "and restart the bot to receive ✅ Approve / ❌ Reject buttons.</i>"
        )
    return text


def build_topup_admin_caption(topup: dict, customer_row: dict, cfg: Config) -> str:
    proof_txt = html.escape((topup.get("proof_text") or "No note provided")[:400])
    return (
        f"<b>💳 New Top-Up Request #{topup['id']}</b>\n\n"
        f"• <b>User:</b> {user_label(customer_row['user_id'], customer_row.get('username'), customer_row['full_name'])}\n"
        f"• <b>Amount:</b> <b>{fmt_money(topup['amount_cents'], cfg)}</b>\n"
        f"• <b>Proof / Note:</b> {proof_txt}\n"
        f"• <b>Created:</b> {html.escape(topup['created_at'])}\n\n"
        "Tap a button below to approve or reject:"
    )


def build_order_admin_text(order: dict, customer_row: dict, cfg: Config) -> str:
    note_txt = html.escape(order.get("customer_note") or "None")
    return (
        f"<b>🛒 New Order #{order['id']}</b>\n\n"
        f"• <b>User:</b> {user_label(customer_row['user_id'], customer_row.get('username'), customer_row['full_name'])}\n"
        f"• <b>Product:</b> {html.escape(order['product_name'])}\n"
        f"• <b>Quantity:</b> {order['quantity']}\n"
        f"• <b>Total Paid (Wallet):</b> <b>{fmt_money(order['total_cents'], cfg)}</b>\n"
        f"• <b>Customer Note:</b> {note_txt}\n"
        f"• <b>Created:</b> {html.escape(order['created_at'])}\n\n"
        "<i>Rejecting automatically refunds the customer's wallet.</i>"
    )


async def send_topup_to_owner(
    context: ContextTypes.DEFAULT_TYPE,
    topup: dict,
    customer_row: dict,
) -> bool:
    cfg = get_cfg(context)
    if not cfg.owner_id:
        return False
    caption = build_topup_admin_caption(topup, customer_row, cfg)
    markup = approval_keyboard("topup", topup["id"])
    try:
        photo_id = topup.get("proof_photo_file_id")
        if photo_id:
            await context.bot.send_photo(
                chat_id=cfg.owner_id,
                photo=photo_id,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
        else:
            await context.bot.send_message(
                chat_id=cfg.owner_id,
                text=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
        return True
    except TelegramError as exc:
        logger.error("Failed to notify OWNER_ID %s about top-up #%s: %s", cfg.owner_id, topup["id"], exc)
        return False


async def send_order_to_owner(
    context: ContextTypes.DEFAULT_TYPE,
    order: dict,
    customer_row: dict,
) -> bool:
    cfg = get_cfg(context)
    if not cfg.owner_id:
        return False
    text = build_order_admin_text(order, customer_row, cfg)
    markup = approval_keyboard("order", order["id"])
    try:
        await context.bot.send_message(
            chat_id=cfg.owner_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
        return True
    except TelegramError as exc:
        logger.error("Failed to notify OWNER_ID %s about order #%s: %s", cfg.owner_id, order["id"], exc)
        return False


# ---------------------------------------------------------------------------
# Basic commands & menu navigation
# ---------------------------------------------------------------------------

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    text = (
        f"👋 Welcome, <b>{html.escape(user_row['full_name'])}</b>!\n\n"
        f"Your wallet balance: <b>{fmt_money(user_row['balance_cents'], cfg)}</b>\n"
        "Use the buttons below or type /profile, /topup, /shop, or /orders."
    )
    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
    )


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    approved = get_db(context).get_user_approved_order_count(user_row["user_id"])
    text = build_profile_text(user_row, cfg, approved)
    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    uid = update.effective_user.id
    text = (
        "<b>❓ Available Commands</b>\n\n"
        "/start — Open the main menu\n"
        "/profile — View your Telegram ID &amp; wallet balance\n"
        "/topup — Submit a wallet top-up request\n"
        "/shop — Browse items and place an order\n"
        "/orders — View your recent top-ups &amp; orders\n"
        "/cancel — Cancel the current step"
    )
    if is_owner(uid, cfg):
        text += (
            "\n\n<b>👑 Owner Commands</b>\n"
            "/admin — View dashboard summary\n"
            "/pending — Re-send pending requests with Approve/Reject buttons\n"
            "/addproduct <code>Name | Price | Description</code>\n"
            "/delproduct <code>ID</code>"
        )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def orders_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    topups, orders = get_db(context).get_user_history(user_row["user_id"], limit=5)

    status_badge = {"pending": "⏳ pending", "approved": "✅ approved", "rejected": "❌ rejected"}
    lines = ["<b>📦 Your Recent Activity</b>\n"]

    lines.append("<b>Recent Orders:</b>")
    if not orders:
        lines.append("• No orders yet.")
    else:
        for o in orders:
            lines.append(
                f"• #{o['id']} — {html.escape(o['product_name'])} ×{o['quantity']} "
                f"({fmt_money(o['total_cents'], cfg)}) — {status_badge.get(o['status'], o['status'])}"
            )

    lines.append("\n<b>Recent Top-Ups:</b>")
    if not topups:
        lines.append("• No top-ups yet.")
    else:
        for t in topups:
            lines.append(
                f"• #{t['id']} — {fmt_money(t['amount_cents'], cfg)} — {status_badge.get(t['status'], t['status'])}"
            )

    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
    )


async def show_shop(update: Update, context: ContextTypes.DEFAULT_TYPE, edit: bool = False) -> None:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    products = get_db(context).list_products(active_only=True)

    if not products:
        text = "<b>🛒 Shop</b>\n\nNo products are currently available."
        markup = main_menu_keyboard(user_row["user_id"], cfg)
    else:
        lines = [
            f"<b>🛒 Shop</b>  |  Balance: <b>{fmt_money(user_row['balance_cents'], cfg)}</b>\n",
            "Tap an item to view details and order:",
        ]
        buttons = []
        for p in products:
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"{p['name']} — {fmt_money(p['price_cents'], cfg)}",
                        callback_data=f"shop:view:{p['id']}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("💳 Top Up Wallet", callback_data="menu:topup")])
        buttons.append([InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:home")])
        text = "\n".join(lines)
        markup = InlineKeyboardMarkup(buttons)

    if edit and update.callback_query:
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def shop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_shop(update, context, edit=False)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    action = query.data.split(":", 1)[1]

    if action == "home":
        text = (
            f"👋 Welcome back, <b>{html.escape(user_row['full_name'])}</b>!\n\n"
            f"Your wallet balance: <b>{fmt_money(user_row['balance_cents'], cfg)}</b>"
        )
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
        )
    elif action == "profile":
        approved = get_db(context).get_user_approved_order_count(user_row["user_id"])
        text = build_profile_text(user_row, cfg, approved)
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
        )
    elif action == "shop":
        await show_shop(update, context, edit=True)
    elif action == "orders":
        topups, orders = get_db(context).get_user_history(user_row["user_id"], limit=5)
        status_badge = {"pending": "⏳ pending", "approved": "✅ approved", "rejected": "❌ rejected"}
        lines = ["<b>📦 Your Recent Activity</b>\n", "<b>Recent Orders:</b>"]
        if not orders:
            lines.append("• No orders yet.")
        else:
            for o in orders:
                lines.append(
                    f"• #{o['id']} — {html.escape(o['product_name'])} ×{o['quantity']} "
                    f"({fmt_money(o['total_cents'], cfg)}) — {status_badge.get(o['status'], o['status'])}"
                )
        lines.append("\n<b>Recent Top-Ups:</b>")
        if not topups:
            lines.append("• No top-ups yet.")
        else:
            for t in topups:
                lines.append(
                    f"• #{t['id']} — {fmt_money(t['amount_cents'], cfg)} — {status_badge.get(t['status'], t['status'])}"
                )
        await query.edit_message_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
        )
    elif action == "help":
        await help_cmd(update, context)
    elif action == "admin":
        if not is_owner(user_row["user_id"], cfg):
            await query.answer("⛔ Owner only.", show_alert=True)
            return
        await send_admin_dashboard(update, context, edit=True)


# ---------------------------------------------------------------------------
# Top-up conversation
# ---------------------------------------------------------------------------

def topup_amount_keyboard(cfg: Config) -> InlineKeyboardMarkup:
    presets = [100, 500, 1000, 2000, 5000]
    row1 = [
        InlineKeyboardButton(fmt_money(c, cfg), callback_data=f"topup_amt:{c}")
        for c in presets[:3]
    ]
    row2 = [
        InlineKeyboardButton(fmt_money(c, cfg), callback_data=f"topup_amt:{c}")
        for c in presets[3:]
    ]
    row2.append(InlineKeyboardButton("✏️ Custom", callback_data="topup_amt:custom"))
    return InlineKeyboardMarkup([row1, row2, [InlineKeyboardButton("❌ Cancel", callback_data="action:cancel")]])


async def topup_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cfg = get_cfg(context)
    ensure_user(update, context)
    text = (
        "<b>💳 Top Up Wallet</b>\n\n"
        "Select an amount below (or tap <b>Custom</b>):"
    )
    markup = topup_amount_keyboard(cfg)
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    return TOPUP_CUSTOM_AMOUNT


async def send_khqr_photo(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    cfg: Config,
    amount_cents: int,
) -> None:
    """Send ACLEDA KHQR photo if configured and present on disk."""
    if not cfg.khqr_image_path.exists():
        return
    try:
        with cfg.khqr_image_path.open("rb") as photo:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=(
                    f"🏦 <b>ACLEDA Bank KHQR — {fmt_money(amount_cents, cfg)}</b>\n"
                    "👤 Account Name: សុង ពិសិត\n"
                    "💵 Account (USD): <code>0100-06354424-15</code>\n"
                    "After paying, send your receipt screenshot here."
                ),
                parse_mode=ParseMode.HTML,
            )
    except (OSError, TelegramError) as exc:
        logger.warning("Could not send KHQR photo: %s", exc)


async def topup_amount_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    cfg = get_cfg(context)
    val = query.data.split(":", 1)[1]

    if val == "custom":
        await query.edit_message_text(
            f"✏️ Enter the top-up amount in {html.escape(cfg.currency_symbol)} (example: <code>15.50</code>)\n"
            "Type /cancel to stop.",
            parse_mode=ParseMode.HTML,
        )
        return TOPUP_CUSTOM_AMOUNT

    amount_cents = int(val)
    context.user_data["topup_amount_cents"] = amount_cents
    await query.edit_message_text(
        f"<b>💳 Top-Up Amount: {fmt_money(amount_cents, cfg)}</b>\n\n"
        f"{html.escape(cfg.payment_info)}\n\n"
        "After paying, send a <b>screenshot photo</b> of your receipt (recommended) "
        "or type your <b>payment reference / transaction note</b>.\n"
        "Type /cancel to abort.",
        parse_mode=ParseMode.HTML,
    )
    if query.message:
        await send_khqr_photo(context, query.message.chat_id, cfg, amount_cents)
    return TOPUP_PROOF


async def topup_custom_amount_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cfg = get_cfg(context)
    raw = update.effective_message.text or ""
    try:
        amount_cents = parse_amount_to_cents(raw, min_cents=10, max_cents=1_000_000)
    except ValueError as exc:
        await update.effective_message.reply_text(
            f"⚠️ {html.escape(str(exc))}\nPlease enter a valid amount (e.g., <code>5</code> or <code>12.50</code>), or /cancel.",
            parse_mode=ParseMode.HTML,
        )
        return TOPUP_CUSTOM_AMOUNT

    context.user_data["topup_amount_cents"] = amount_cents
    await update.effective_message.reply_text(
        f"<b>💳 Top-Up Amount: {fmt_money(amount_cents, cfg)}</b>\n\n"
        f"{html.escape(cfg.payment_info)}\n\n"
        "After paying, send a <b>screenshot photo</b> of your receipt or type your "
        "<b>payment reference / transaction note</b>.\n"
        "Type /cancel to abort.",
        parse_mode=ParseMode.HTML,
    )
    await send_khqr_photo(context, update.effective_message.chat_id, cfg, amount_cents)
    return TOPUP_PROOF


async def topup_receive_proof(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    amount_cents = context.user_data.pop("topup_amount_cents", None)
    if not amount_cents:
        await update.effective_message.reply_text("Session expired. Please run /topup again.")
        return ConversationHandler.END

    msg = update.effective_message
    photo_file_id = msg.photo[-1].file_id if msg.photo else None
    proof_text = (msg.caption if msg.photo else msg.text) or ""
    if not photo_file_id and not proof_text.strip():
        await msg.reply_text("Please send a payment screenshot photo or a reference note, or /cancel.")
        context.user_data["topup_amount_cents"] = amount_cents
        return TOPUP_PROOF

    topup = get_db(context).create_topup(
        user_id=user_row["user_id"],
        amount_cents=amount_cents,
        proof_text=proof_text,
        proof_photo_file_id=photo_file_id,
    )
    notified = await send_topup_to_owner(context, topup, user_row)

    reply = (
        f"✅ <b>Top-Up Request #{topup['id']} Submitted!</b>\n\n"
        f"• Amount: <b>{fmt_money(topup['amount_cents'], cfg)}</b>\n"
        "• Status: ⏳ Waiting for owner approval\n\n"
        "You'll receive a message as soon as it's approved or rejected."
    )
    if not notified:
        reply += (
            "\n\n<i>⚠️ Note: The bot owner could not be notified yet "
            "(make sure OWNER_ID is set in .env and the owner has pressed /start in this bot).</i>"
        )
    await msg.reply_text(
        reply,
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Shop / Order flow
# ---------------------------------------------------------------------------

async def shop_view_product(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    product_id = int(query.data.split(":")[2])
    product = get_db(context).get_product(product_id)
    if not product:
        await query.edit_message_text("This product is no longer available.")
        return

    text = (
        f"<b>{html.escape(product['name'])}</b>\n"
        f"Price: <b>{fmt_money(product['price_cents'], cfg)}</b> each\n"
        f"Your balance: <b>{fmt_money(user_row['balance_cents'], cfg)}</b>\n\n"
        f"{html.escape(product.get('description') or '')}\n\n"
        "Choose a quantity to order:"
    )
    qty_row = [
        InlineKeyboardButton(f"Buy ×{q} ({fmt_money(product['price_cents'] * q, cfg)})", callback_data=f"order_qty:{product_id}:{q}")
        for q in (1, 2)
    ]
    qty_row2 = [
        InlineKeyboardButton(f"Buy ×{q} ({fmt_money(product['price_cents'] * q, cfg)})", callback_data=f"order_qty:{product_id}:{q}")
        for q in (3, 5)
    ]
    markup = InlineKeyboardMarkup(
        [qty_row, qty_row2, [InlineKeyboardButton("⬅️ Back to Shop", callback_data="menu:shop")]]
    )
    await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def order_qty_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    _, product_id_str, qty_str = query.data.split(":")
    product_id, qty = int(product_id_str), int(qty_str)

    product = get_db(context).get_product(product_id)
    if not product:
        await query.edit_message_text("This product is no longer available.")
        return ConversationHandler.END

    total_cents = int(product["price_cents"]) * qty
    if user_row["balance_cents"] < total_cents:
        short = total_cents - user_row["balance_cents"]
        await query.edit_message_text(
            f"⚠️ <b>Insufficient Balance</b>\n\n"
            f"• Order total: <b>{fmt_money(total_cents, cfg)}</b>\n"
            f"• Your balance: <b>{fmt_money(user_row['balance_cents'], cfg)}</b>\n"
            f"• Short by: <b>{fmt_money(short, cfg)}</b>\n\n"
            "Top up your wallet first, then place your order.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("💳 Top Up Wallet", callback_data="menu:topup")],
                    [InlineKeyboardButton("⬅️ Back to Shop", callback_data="menu:shop")],
                ]
            ),
        )
        return ConversationHandler.END

    context.user_data["pending_order"] = {
        "product_id": product_id,
        "product_name": product["name"],
        "quantity": qty,
        "total_cents": total_cents,
    }
    await query.edit_message_text(
        f"<b>Confirm Order:</b> {html.escape(product['name'])} ×{qty} "
        f"(<b>{fmt_money(total_cents, cfg)}</b>)\n\n"
        "Send any delivery note/account ID/email for this order, or type /skip to submit without a note.\n"
        "Type /cancel to abort.",
        parse_mode=ParseMode.HTML,
    )
    return ORDER_NOTE


async def order_submit_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cfg = get_cfg(context)
    user_row = ensure_user(update, context)
    pending = context.user_data.pop("pending_order", None)
    if not pending:
        await update.effective_message.reply_text("Session expired. Please run /shop again.")
        return ConversationHandler.END

    raw_text = (update.effective_message.text or "").strip()
    note = "" if raw_text == "/skip" else raw_text

    ok, err, order, new_bal = get_db(context).create_order(
        user_id=user_row["user_id"],
        product_id=pending["product_id"],
        quantity=pending["quantity"],
        customer_note=note,
    )
    if not ok:
        if err == "INSUFFICIENT_BALANCE":
            text = (
                f"⚠️ Insufficient balance ({fmt_money(new_bal or 0, cfg)}). "
                "Please use /topup first."
            )
        else:
            text = f"⚠️ Could not place order: {html.escape(err)}"
        await update.effective_message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
        )
        return ConversationHandler.END

    notified = await send_order_to_owner(context, order, user_row)
    reply = (
        f"✅ <b>Order #{order['id']} Placed!</b>\n\n"
        f"• Item: {html.escape(order['product_name'])} ×{order['quantity']}\n"
        f"• Paid from wallet: <b>{fmt_money(order['total_cents'], cfg)}</b>\n"
        f"• Remaining balance: <b>{fmt_money(new_bal, cfg)}</b>\n"
        "• Status: ⏳ Waiting for owner approval\n\n"
        "<i>If rejected, the amount is automatically refunded to your wallet.</i>"
    )
    if not notified:
        reply += (
            "\n\n<i>⚠️ Note: The bot owner could not be notified yet "
            "(check OWNER_ID in .env and ensure the owner pressed /start).</i>"
        )
    await update.effective_message.reply_text(
        reply,
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(user_row["user_id"], cfg),
    )
    return ConversationHandler.END


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("topup_amount_cents", None)
    context.user_data.pop("pending_order", None)
    cfg = get_cfg(context)
    await update.effective_message.reply_text(
        "Cancelled.",
        reply_markup=main_menu_keyboard(update.effective_user.id, cfg),
    )
    return ConversationHandler.END


async def cancel_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data.pop("topup_amount_cents", None)
    context.user_data.pop("pending_order", None)
    cfg = get_cfg(context)
    await query.edit_message_text(
        "Cancelled.",
        reply_markup=main_menu_keyboard(update.effective_user.id, cfg),
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Owner / Admin commands & Approve / Reject buttons
# ---------------------------------------------------------------------------

async def send_admin_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE, edit: bool = False) -> None:
    cfg = get_cfg(context)
    stats = get_db(context).get_stats()
    text = (
        "<b>👑 Admin Dashboard</b>\n\n"
        f"• Users: <b>{stats['users_count']}</b>\n"
        f"• Pending Top-Ups: <b>{stats['pending_topups']}</b>\n"
        f"• Pending Orders: <b>{stats['pending_orders']}</b>\n"
        f"• Total User Balances: <b>{fmt_money(stats['total_balance_cents'], cfg)}</b>\n"
        f"• Approved Revenue: <b>{fmt_money(stats['approved_revenue_cents'], cfg)}</b>\n\n"
        "Use /pending to re-send pending requests with Approve/Reject buttons."
    )
    markup = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔔 Show Pending Requests", callback_data="admin:pending")],
            [InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:home")],
        ]
    )
    if edit and update.callback_query:
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    if not is_owner(update.effective_user.id, cfg):
        await update.effective_message.reply_text("⛔ Owner only.")
        return
    await send_admin_dashboard(update, context, edit=False)


async def send_all_pending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    topups, orders = get_db(context).get_pending_items()
    if not topups and not orders:
        await update.effective_message.reply_text("✅ No pending top-ups or orders right now.")
        return

    for t in topups:
        await send_topup_to_owner(context, t, t)
    for o in orders:
        await send_order_to_owner(context, o, o)
    await update.effective_message.reply_text(
        f"Sent {len(topups)} pending top-up(s) and {len(orders)} pending order(s)."
    )


async def pending_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    if not is_owner(update.effective_user.id, cfg):
        await update.effective_message.reply_text("⛔ Owner only.")
        return
    await send_all_pending(update, context)


async def admin_pending_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    cfg = get_cfg(context)
    if not is_owner(update.effective_user.id, cfg):
        await query.answer("⛔ Owner only.", show_alert=True)
        return
    await query.answer()
    await send_all_pending(update, context)


async def addproduct_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    if not is_owner(update.effective_user.id, cfg):
        await update.effective_message.reply_text("⛔ Owner only.")
        return

    raw = " ".join(context.args).strip()
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 2 or not parts[0]:
        await update.effective_message.reply_text(
            "Usage: <code>/addproduct Name | Price | Description</code>\n"
            "Example: <code>/addproduct Pro Plan | 5.00 | 30-day access</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    name = parts[0]
    try:
        price_cents = parse_amount_to_cents(parts[1], min_cents=1, max_cents=10_000_000)
    except ValueError as exc:
        await update.effective_message.reply_text(f"⚠️ Invalid price: {html.escape(str(exc))}")
        return
    desc = parts[2] if len(parts) >= 3 else ""

    prod = get_db(context).add_product(name, price_cents, desc)
    await update.effective_message.reply_text(
        f"✅ Added product <b>#{prod['id']}</b>: {html.escape(prod['name'])} — <b>{fmt_money(prod['price_cents'], cfg)}</b>",
        parse_mode=ParseMode.HTML,
    )


async def delproduct_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = get_cfg(context)
    if not is_owner(update.effective_user.id, cfg):
        await update.effective_message.reply_text("⛔ Owner only.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: <code>/delproduct ID</code>", parse_mode=ParseMode.HTML)
        return
    pid = int(context.args[0])
    removed = get_db(context).deactivate_product(pid)
    if removed:
        await update.effective_message.reply_text(f"🗑️ Product #{pid} removed from shop.")
    else:
        await update.effective_message.reply_text(f"Product #{pid} was not found or already removed.")


async def edit_admin_message(query, new_html: str) -> None:
    """Safely updates either a photo caption or a text message."""
    if query.message and query.message.photo:
        await query.edit_message_caption(caption=new_html, parse_mode=ParseMode.HTML, reply_markup=None)
    else:
        await query.edit_message_text(text=new_html, parse_mode=ParseMode.HTML, reply_markup=None)


async def approval_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    cfg = get_cfg(context)
    actor_id = update.effective_user.id

    if not is_owner(actor_id, cfg):
        await query.answer("⛔ Only the bot owner can approve or reject requests.", show_alert=True)
        return

    match = APPROVAL_PATTERN.match(query.data or "")
    if not match:
        await query.answer("Invalid button data.", show_alert=True)
        return

    kind, action, item_id_str = match.groups()
    item_id = int(item_id_str)
    db = get_db(context)
    stamp = utc_now_iso()

    if kind == "topup":
        changed, topup, new_bal = db.resolve_topup(item_id, action, actor_id)
        if not topup:
            await query.answer("Top-up not found.", show_alert=True)
            return
        if not changed:
            await query.answer(f"Already {topup['status']}.", show_alert=True)
            return

        customer = db.get_user(topup["user_id"]) or {
            "user_id": topup["user_id"],
            "username": None,
            "full_name": "Customer",
        }
        base_caption = build_topup_admin_caption(topup, customer, cfg).rsplit("\n\n", 1)[0]
        if action == "approve":
            result_line = f"\n\n✅ <b>APPROVED</b> at {stamp} (New bal: {fmt_money(new_bal, cfg)})"
            customer_msg = (
                f"✅ <b>Top-Up #{topup['id']} Approved!</b>\n\n"
                f"• Added: <b>{fmt_money(topup['amount_cents'], cfg)}</b>\n"
                f"• New Balance: <b>{fmt_money(new_bal, cfg)}</b>"
            )
            toast = f"Approved top-up #{item_id}"
        else:
            result_line = f"\n\n❌ <b>REJECTED</b> at {stamp}"
            customer_msg = (
                f"❌ <b>Top-Up #{topup['id']} Rejected</b>\n\n"
                f"• Amount: {fmt_money(topup['amount_cents'], cfg)}\n"
                "Please double-check your payment proof or contact support."
            )
            toast = f"Rejected top-up #{item_id}"

        await query.answer(toast)
        await edit_admin_message(query, base_caption + result_line)
        try:
            await context.bot.send_message(
                chat_id=topup["user_id"],
                text=customer_msg,
                parse_mode=ParseMode.HTML,
            )
        except TelegramError as exc:
            logger.warning("Could not DM customer %s: %s", topup["user_id"], exc)

    elif kind == "order":
        changed, order, new_bal = db.resolve_order(item_id, action, actor_id)
        if not order:
            await query.answer("Order not found.", show_alert=True)
            return
        if not changed:
            await query.answer(f"Already {order['status']}.", show_alert=True)
            return

        customer = db.get_user(order["user_id"]) or {
            "user_id": order["user_id"],
            "username": None,
            "full_name": "Customer",
        }
        base_text = build_order_admin_text(order, customer, cfg).rsplit("\n\n", 1)[0]
        if action == "approve":
            result_line = f"\n\n✅ <b>APPROVED</b> at {stamp}"
            customer_msg = (
                f"✅ <b>Order #{order['id']} Approved!</b>\n\n"
                f"• Item: {html.escape(order['product_name'])} ×{order['quantity']}\n"
                f"• Total: {fmt_money(order['total_cents'], cfg)}\n"
                "Thank you for your order!"
            )
            toast = f"Approved order #{item_id}"
        else:
            result_line = f"\n\n❌ <b>REJECTED &amp; REFUNDED</b> at {stamp} (Bal: {fmt_money(new_bal, cfg)})"
            customer_msg = (
                f"❌ <b>Order #{order['id']} Rejected</b>\n\n"
                f"• Item: {html.escape(order['product_name'])} ×{order['quantity']}\n"
                f"• Refunded to wallet: <b>{fmt_money(order['total_cents'], cfg)}</b>\n"
                f"• New Balance: <b>{fmt_money(new_bal, cfg)}</b>"
            )
            toast = f"Rejected & refunded order #{item_id}"

        await query.answer(toast)
        await edit_admin_message(query, base_text + result_line)
        try:
            await context.bot.send_message(
                chat_id=order["user_id"],
                text=customer_msg,
                parse_mode=ParseMode.HTML,
            )
        except TelegramError as exc:
            logger.warning("Could not DM customer %s: %s", order["user_id"], exc)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled exception while processing update:", exc_info=context.error)


async def post_init(application: Application) -> None:
    cfg: Config = application.bot_data["config"]
    try:
        # Clear any old webhook so long polling always receives updates.
        await application.bot.delete_webhook(drop_pending_updates=False)
    except TelegramError as exc:
        logger.warning("Could not delete existing webhook: %s", exc)

    commands = [
        BotCommand("start", "Open the main menu"),
        BotCommand("profile", "Show your Telegram ID and wallet balance"),
        BotCommand("topup", "Request a wallet top-up (ACLEDA KHQR)"),
        BotCommand("shop", "Browse items and place an order"),
        BotCommand("orders", "View your recent orders and top-ups"),
        BotCommand("rules", "IT Security Handbook rules"),
        BotCommand("check", "Check if a URL/domain is safe"),
        BotCommand("help", "Show help and commands"),
        BotCommand("cancel", "Cancel the current step"),
    ]
    await application.bot.set_my_commands(commands)

    me = await application.bot.get_me()
    logger.info("Bot connected as @%s (id=%s)", me.username, me.id)
    if cfg.owner_id == 0:
        logger.warning(
            "OWNER_ID is 0 (not configured). Open @%s, send /profile, copy your ID into .env, and restart!",
            me.username,
        )
    else:
        logger.info("Admin OWNER_ID locked to: %s", cfg.owner_id)


def main() -> None:
    cfg = load_config()
    db = Database(cfg.db_path)

    app = Application.builder().token(cfg.bot_token).post_init(post_init).build()
    app.bot_data["config"] = cfg
    app.bot_data["db"] = db

    topup_conv = ConversationHandler(
        entry_points=[
            CommandHandler("topup", topup_entry),
            CallbackQueryHandler(topup_entry, pattern=r"^menu:topup$"),
        ],
        states={
            TOPUP_CUSTOM_AMOUNT: [
                CallbackQueryHandler(topup_amount_selected, pattern=r"^topup_amt:(\d+|custom)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, topup_custom_amount_text),
            ],
            TOPUP_PROOF: [
                MessageHandler((filters.PHOTO | filters.TEXT) & ~filters.COMMAND, topup_receive_proof),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_cmd),
            CallbackQueryHandler(cancel_cb, pattern=r"^action:cancel$"),
        ],
        allow_reentry=True,
        per_chat=True,
        per_user=True,
        conversation_timeout=600,
    )

    order_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(order_qty_entry, pattern=r"^order_qty:\d+:\d+$"),
        ],
        states={
            ORDER_NOTE: [
                CommandHandler("skip", order_submit_note),
                MessageHandler(filters.TEXT & ~filters.COMMAND, order_submit_note),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_cmd),
            CallbackQueryHandler(cancel_cb, pattern=r"^action:cancel$"),
        ],
        allow_reentry=True,
        per_chat=True,
        per_user=True,
        conversation_timeout=600,
    )

    app.add_handler(topup_conv)
    app.add_handler(order_conv)
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("shop", shop_cmd))
    app.add_handler(CommandHandler("orders", orders_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("pending", pending_cmd))
    app.add_handler(CommandHandler("addproduct", addproduct_cmd))
    app.add_handler(CommandHandler("delproduct", delproduct_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))

    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:(home|profile|shop|orders|help|admin)$"))
    app.add_handler(CallbackQueryHandler(shop_view_product, pattern=r"^shop:view:\d+$"))
    app.add_handler(CallbackQueryHandler(admin_pending_cb, pattern=r"^admin:pending$"))
    app.add_handler(CallbackQueryHandler(approval_callback, pattern=APPROVAL_PATTERN))
    register_security_handlers(app)
    app.add_error_handler(error_handler)

    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
