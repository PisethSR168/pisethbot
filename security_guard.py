"""IT Security Handbook group protection: malicious link & dangerous file guard."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from telegram import Message, MessageEntity, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

logger = logging.getLogger("security_guard")

DEFAULT_SUSPICIOUS_DOMAINS: set[str] = {
    "phishing.com",
    "malware-test.net",
    "suspicious-link.xyz",
    "free-gift.local",
}

BLOCKLIST_PATH = Path(
    os.getenv("BLOCKLIST_FILE", str(Path(__file__).with_name("data") / "blocked_domains.json"))
)


def _get_warning_delete_seconds() -> int:
    raw = os.getenv("WARNING_DELETE_SECONDS", "15").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 15


WARNING_DELETE_SECONDS = _get_warning_delete_seconds()
SKIP_ADMINS = os.getenv("SKIP_ADMINS", "false").strip().lower() in ("1", "true", "yes", "on")
BLOCK_ARCHIVES = os.getenv("BLOCK_ARCHIVES", "false").strip().lower() in ("1", "true", "yes", "on")

URL_PATTERN = re.compile(
    r"(?i)(?:https?|hxxps?)://[^\s<>\"']+|www\.[^\s<>\"']+|"
    r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d{1,5})?(?:/[^\s<>\"']*)?"
)

DANGEROUS_EXTENSIONS: dict[str, str] = {
    ".exe": "កម្មវិធី Executable — ហានិភ័យខ្ពស់បំផុត (៥ ផ្កាយ)",
    ".msi": "Windows Installer — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".msp": "Windows Installer Patch — ហានិភ័យខ្ពស់",
    ".bat": "Command/Batch Script — ហានិភ័យខ្ពស់បំផុត (៥ ផ្កាយ)",
    ".cmd": "Command/Batch Script — ហានិភ័យខ្ពស់បំផុត (៥ ផ្កាយ)",
    ".ps1": "PowerShell Script — ហានិភ័យខ្ពស់បំផុត (៥ ផ្កាយ)",
    ".js": "JavaScript File — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".jse": "Encoded JavaScript File — ហានិភ័យខ្ពស់",
    ".vbs": "VB Script — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".vbe": "Encoded VB Script — ហានិភ័យខ្ពស់",
    ".wsf": "Windows Script File — ហានិភ័យខ្ពស់",
    ".wsh": "Windows Script Host File — ហានិភ័យខ្ពស់",
    ".scr": "System Fake File (.scr) — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".com": "System Fake File (.com) — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".pif": "System Fake File (.pif) — ហានិភ័យខ្ពស់ (៤ ផ្កាយ)",
    ".jar": "Java Executable — ហានិភ័យមធ្យម-ខ្ពស់",
    ".hta": "HTML Application — ហានិភ័យខ្ពស់",
    ".reg": "Registry File — ហានិភ័យខ្ពស់",
    ".iso": "Disk Image — ហានិភ័យខ្ពស់",
    ".img": "Disk Image — ហានិភ័យខ្ពស់",
    ".z": "ឯកសារបង្រួមសង្ស័យ (.z)",
    ".docm": "Word មាន Macro — ហាមចុច Enable Content",
    ".xlsm": "Excel មាន Macro — ហាមចុច Enable Content",
    ".pptm": "PowerPoint មាន Macro — ហាមចុច Enable Content",
    ".url": "Shortcut បន្លំ (.url) — កុំចុចបើក",
    ".lnk": "Shortcut បន្លំ (.lnk) — កុំចុចបើក",
    ".apk": "កម្មវិធី Android ក្រៅប្រព័ន្ធ (.apk) — ងាយឆ្លង Spyware",
}

ARCHIVE_EXTENSIONS: set[str] = {".zip", ".rar", ".7z"}

SUSPICIOUS_FILENAMES: set[str] = {
    "crack.exe",
    "keygen.exe",
    "activator.exe",
    "patch.exe",
    "loader.exe",
    "hacktool.exe",
    "free.exe",
    "update.exe",
    "password_reset.exe",
}

DOUBLE_EXTENSION_PATTERN = re.compile(
    r"(?i)\.(?:pdf|doc|docx|xls|xlsx|ppt|pptx|txt|jpg|jpeg|png|mp4)\."
    r"(?:exe|scr|bat|cmd|com|pif|vbs|vbe|js|jse|wsf|wsh|msi|msp|lnk|url|ps1|hta|reg|jar|apk|docm|xlsm|pptm|z|zip|rar|7z|iso|img|gz|tar)$"
)


def normalize_domain(raw_value: str) -> str | None:
    candidate = raw_value.strip().strip("<>\"'()[]{}.,;:!?")
    if not candidate:
        return None
    if re.match(r"(?i)^hxxps?://", candidate):
        candidate = "http" + candidate[4:]
    elif not re.match(r"(?i)^https?://", candidate):
        candidate = f"http://{candidate}"
    try:
        parsed = urlparse(candidate)
        hostname = (parsed.hostname or "").strip().lower().rstrip(".")
        if hostname.startswith("www."):
            hostname = hostname[4:]
    except ValueError:
        return None
    if not hostname or "." not in hostname:
        return None
    return hostname


def load_blocklist() -> set[str]:
    if not BLOCKLIST_PATH.exists():
        return set(DEFAULT_SUSPICIOUS_DOMAINS)
    try:
        data = json.loads(BLOCKLIST_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {d for item in data if isinstance(item, str) and (d := normalize_domain(item))}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read %s: %s", BLOCKLIST_PATH, exc)
    return set(DEFAULT_SUSPICIOUS_DOMAINS)


def save_blocklist(domains: set[str]) -> None:
    BLOCKLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = BLOCKLIST_PATH.with_suffix(BLOCKLIST_PATH.suffix + ".tmp")
    temp_path.write_text(json.dumps(sorted(domains), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp_path.replace(BLOCKLIST_PATH)


def extract_domains_from_text(text: str) -> set[str]:
    domains: set[str] = set()
    for match in URL_PATTERN.findall(text):
        hostname = normalize_domain(match)
        if hostname:
            domains.add(hostname)
    return domains


def extract_domains(message: Message) -> set[str]:
    domains: set[str] = set()
    urls: list[str] = []
    if message.text and message.entities:
        for entity in message.entities:
            if entity.type == MessageEntity.TEXT_LINK and entity.url:
                urls.append(entity.url)
            elif entity.type == MessageEntity.URL:
                urls.append(message.parse_entity(entity))
    if message.caption and message.caption_entities:
        for entity in message.caption_entities:
            if entity.type == MessageEntity.TEXT_LINK and entity.url:
                urls.append(entity.url)
            elif entity.type == MessageEntity.URL:
                urls.append(message.parse_caption_entity(entity))
    for raw_url in urls:
        hostname = normalize_domain(raw_url)
        if hostname:
            domains.add(hostname)
    for content in (message.text, message.caption):
        if content:
            domains.update(extract_domains_from_text(content))
    return domains


def find_suspicious_domains(domains: set[str], blocklist: set[str]) -> list[str]:
    return sorted(
        hostname
        for hostname in domains
        if any(hostname == bad or hostname.endswith(f".{bad}") for bad in blocklist)
    )


def analyze_document(file_name: str | None) -> tuple[str, str] | None:
    if not file_name:
        return None
    cleaned = file_name.strip()
    lower_name = cleaned.lower()
    if DOUBLE_EXTENSION_PATTERN.search(cleaned):
        return ("delete", f"ឯកសារបន្លំប្រភេទ (Double Extension): {cleaned}")
    if lower_name in SUSPICIOUS_FILENAMES:
        return ("delete", f"ឈ្មោះឯកសារគួរសង្ស័យហាមបើកដាច់ខាត ({cleaned})")
    ext = Path(cleaned).suffix.lower()
    if ext in DANGEROUS_EXTENSIONS:
        return ("delete", f"{DANGEROUS_EXTENSIONS[ext]} ({ext})")
    if ext in ARCHIVE_EXTENSIONS:
        action = "delete" if BLOCK_ARCHIVES else "warn"
        return (action, f"ឯកសារបង្រួម ({ext}) — សូមពិនិត្យប្រភព និងស្កេន Antivirus មុនពន្លា (Extract)")
    return None


def get_blocklist(context: ContextTypes.DEFAULT_TYPE) -> set[str]:
    blocklist = context.bot_data.get("blocklist")
    if isinstance(blocklist, set):
        return blocklist
    loaded = load_blocklist()
    context.bot_data["blocklist"] = loaded
    return loaded


async def is_chat_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if not chat or chat.type == ChatType.PRIVATE:
        return False
    if message and message.sender_chat and message.sender_chat.id == chat.id:
        return True
    if not user:
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


async def delete_message_later(message: Message, delay_seconds: int) -> None:
    if delay_seconds <= 0:
        return
    await asyncio.sleep(delay_seconds)
    try:
        await message.delete()
    except (BadRequest, Forbidden, TelegramError):
        pass


async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "🛡 វិធានការសុវត្ថិភាព ៥ ចំណុចមុនពេលបើកឯកសារ:\n"
            "1. ពិនិត្យមើលកន្ទុយ File ពិតប្រាកដជានិច្ច (ចុចស្តាំ -> Properties)\n"
            "2. ស្កេនមុនបើក (Scan with Microsoft Defender ឬ Antivirus)\n"
            "3. ❌ កុំបើក File ពីប្រភពមិនច្បាស់លាស់ (Telegram/Email/USB)\n"
            "4. ហាមបិទ Antivirus ដាច់ខាត\n"
            "5. ធ្វើបច្ចុប្បន្នភាព Windows និង Office ជានិច្ច\n\n"
            "🛠 របៀបបើកបង្ហាញកន្ទុយ File (Show File Name Extensions):\n"
            "1. បើក File Explorer\n"
            "2. ចុច View -> Show\n"
            '3. គ្រីស (Check) លើ "File name extensions"\n\n'
            "🚫 File ដែល Bot លុបស្វ័យប្រវត្តិ:\n"
            "• Double Extension (photo.jpg.exe, invoice.pdf.exe, .PDF.z)\n"
            "• កម្មវិធី/Script: .exe .msi .bat .cmd .ps1 .js .vbs .scr .com .pif .jar\n"
            "• Office Macro: .docm .xlsm .pptm\n"
            "• Shortcut/Mobile: .url .lnk .apk\n"
            "• ឈ្មោះគួរសង្ស័យ: Crack/Keygen/Activator/Patch/Loader/HackTool/Free/Update/Password_Reset .exe\n"
            "⚠️ File បង្រួម (.zip, .rar, .7z)៖ Bot នឹងផ្ញើសារព្រមានមុនពន្លា (Extract)។"
        )


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    raw_text = " ".join(context.args) if context.args else ""
    if not raw_text:
        await message.reply_text("សូមបញ្ចូលតំណភ្ជាប់។ ឧទាហរណ៍: /check https://example.com")
        return
    domains = extract_domains_from_text(raw_text)
    if not domains:
        await message.reply_text("រកមិនឃើញដូម៉ែនត្រឹមត្រូវក្នុងអត្ថបទដែលអ្នកបញ្ចូលទេ។")
        return
    matched = find_suspicious_domains(domains, get_blocklist(context))
    if matched:
        await message.reply_text(f"⚠️ តំណភ្ជាប់នេះមានផ្ទុកដូម៉ែនហាមឃាត់: {', '.join(matched)}")
    else:
        await message.reply_text(f"✅ មិនទាន់ឃើញដូម៉ែនហាមឃាត់ក្នុង: {', '.join(sorted(domains))}")


async def block_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    if chat.type == ChatType.PRIVATE or not await is_chat_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return
    if not context.args:
        await message.reply_text("សូមបញ្ចូលដូម៉ែន។ ឧទាហរណ៍: /block phishing.com")
        return
    domain = normalize_domain(context.args[0])
    if not domain:
        await message.reply_text("ដូម៉ែនមិនត្រឹមត្រូវទេ។")
        return
    blocklist = get_blocklist(context)
    if domain in blocklist:
        await message.reply_text(f"ℹ️ ដូម៉ែន {domain} មានក្នុងបញ្ជីហាមឃាត់រួចហើយ។")
        return
    blocklist.add(domain)
    save_blocklist(blocklist)
    await message.reply_text(f"✅ បានបន្ថែមដូម៉ែន {domain} ចូលបញ្ជីហាមឃាត់។")


async def unblock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    if chat.type == ChatType.PRIVATE or not await is_chat_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return
    if not context.args:
        await message.reply_text("សូមបញ្ចូលដូម៉ែន។ ឧទាហរណ៍: /unblock phishing.com")
        return
    domain = normalize_domain(context.args[0])
    blocklist = get_blocklist(context)
    if not domain or domain not in blocklist:
        await message.reply_text("ℹ️ រកមិនឃើញដូម៉ែននេះក្នុងបញ្ជីហាមឃាត់ទេ។")
        return
    blocklist.remove(domain)
    save_blocklist(blocklist)
    await message.reply_text(f"✅ បានដកដូម៉ែន {domain} ចេញពីបញ្ជីហាមឃាត់។")


async def list_blocked_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return
    if chat.type == ChatType.PRIVATE or not await is_chat_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return
    blocklist = sorted(get_blocklist(context))
    if not blocklist:
        await message.reply_text("បញ្ជីដូម៉ែនហាមឃាត់កំពុងទទេ។")
        return
    items = "\n".join(f"• {domain}" for domain in blocklist)
    await message.reply_text(f"បញ្ជីដូម៉ែនហាមឃាត់ ({len(blocklist)}):\n{items}")


async def check_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scan group messages, edited messages, captions, and documents for threats."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat or chat.type == ChatType.PRIVATE:
        return
    if not (message.text or message.caption or message.document):
        return

    delete_reasons: list[str] = []
    warn_reasons: list[str] = []

    domains = extract_domains(message) if (message.text or message.caption) else set()
    matched = find_suspicious_domains(domains, get_blocklist(context))
    if matched:
        delete_reasons.append(f"តំណភ្ជាប់ហាមឃាត់: {', '.join(matched)}")

    if message.document:
        logger.info(
            "Document in chat=%s: file_name=%r, mime_type=%r",
            chat.id,
            message.document.file_name,
            message.document.mime_type,
        )
        doc_result = analyze_document(message.document.file_name)
        if doc_result:
            action, doc_reason = doc_result
            if action == "delete":
                delete_reasons.append(doc_reason)
            else:
                warn_reasons.append(doc_reason)

    if not delete_reasons and not warn_reasons:
        return

    reason_text = "; ".join(delete_reasons + warn_reasons)
    if SKIP_ADMINS and await is_chat_admin(update, context):
        logger.info("Skipped admin/owner in chat=%s (%s)", chat.id, reason_text)
        return

    if not delete_reasons and warn_reasons:
        try:
            await message.reply_text(
                "⚠️ ប្រយ័ត្នសុវត្ថិភាព!\n"
                f"{'; '.join(warn_reasons)}\n"
                "💡 ស្កេនជាមួយ Microsoft Defender ឬ Antivirus ជានិច្ចមុនបើក។"
            )
        except TelegramError as exc:
            logger.error("Failed to send archive warning (chat=%s): %s", chat.id, exc)
        return

    if message.from_user:
        safe_name = html.escape(message.from_user.first_name)
        user_mention = f'<a href="tg://user?id={message.from_user.id}">{safe_name}</a>'
    elif message.sender_chat and message.sender_chat.title:
        user_mention = html.escape(message.sender_chat.title)
    else:
        user_mention = "អ្នកប្រើប្រាស់"

    try:
        await message.delete()
        warning = await context.bot.send_message(
            chat_id=chat.id,
            text=(
                f"⚠️ សួស្តី {user_mention}! សាររបស់អ្នកត្រូវបានលុប\n"
                f"រកឃើញហានិភ័យ: {html.escape(reason_text)}"
            ),
            parse_mode=ParseMode.HTML,
        )
        if WARNING_DELETE_SECONDS > 0:
            asyncio.create_task(delete_message_later(warning, WARNING_DELETE_SECONDS))
        logger.info("Deleted threatening message in chat=%s (%s)", chat.id, reason_text)
    except (Forbidden, BadRequest, TelegramError) as exc:
        logger.error("Failed to moderate message (chat=%s): %s", chat.id, exc)


def register_security_handlers(app: Application) -> None:
    app.bot_data["blocklist"] = load_blocklist()
    app.add_handler(CommandHandler("rules", rules_command))
    app.add_handler(CommandHandler("check", check_command))
    app.add_handler(CommandHandler("block", block_command))
    app.add_handler(CommandHandler("unblock", unblock_command))
    app.add_handler(CommandHandler("listblocked", list_blocked_command))

    group_filter = (
        (filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE)
        & (filters.ChatType.GROUP | filters.ChatType.SUPERGROUP)
        & (filters.TEXT | filters.CAPTION | filters.Document.ALL)
        & (~filters.COMMAND)
    )
    app.add_handler(MessageHandler(group_filter, check_group_message), group=1)
