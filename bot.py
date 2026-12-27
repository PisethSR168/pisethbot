# Telegram Bot ដើម្បីការពារតំណភ្ជាប់គ្រោះថ្នាក់ (Malicious Link Protection)
# ដំឡើង library: pip install -r requirements.txt
# កំណត់ Token ក្នុងឯកសារ .env ឬ PowerShell:
#   $env:TELEGRAM_BOT_TOKEN="YOUR_BOT_TOKEN"
#   python bot.py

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
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import store
import store_handlers

# កំណត់ Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# បញ្ជីដូម៉ែនគ្រោះថ្នាក់លំនាំដើម (សរសេរជាអក្សរតូច គ្មាន http:// ឬ www.)
DEFAULT_SUSPICIOUS_DOMAINS: set[str] = {
    "phishing.com",
    "malware-test.net",
    "suspicious-link.xyz",
    "free-gift.local",
}

def _load_dotenv() -> None:
    """ផ្ទុកតម្លៃពីឯកសារ .env ដោយមិនជាន់ពីលើ environment variable ដែលមានស្រាប់។"""
    env_path = Path(__file__).with_name(".env")
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError as e:
        logger.warning("មិនអាចអានឯកសារ .env បានទេ: %s", e)


_load_dotenv()

BLOCKLIST_PATH = Path(
    os.getenv("BLOCKLIST_FILE", str(Path(__file__).with_name("data") / "blocked_domains.json"))
)


def _get_warning_delete_seconds() -> int:
    raw = os.getenv("WARNING_DELETE_SECONDS", "15").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("តម្លៃ WARNING_DELETE_SECONDS='%s' មិនត្រឹមត្រូវ; ប្រើ 15 វិនាទី។", raw)
        return 15


WARNING_DELETE_SECONDS = _get_warning_delete_seconds()
SKIP_ADMINS = os.getenv("SKIP_ADMINS", "false").strip().lower() in ("1", "true", "yes", "on")
BLOCK_ARCHIVES = os.getenv("BLOCK_ARCHIVES", "false").strip().lower() in ("1", "true", "yes", "on")

# Regex សម្រាប់ស្វែងរក URL និង domain ក្នុងអត្ថបទ
URL_PATTERN = re.compile(
    r"(?i)(?:https?|hxxps?)://[^\s<>\"']+|www\.[^\s<>\"']+|"
    r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d{1,5})?(?:/[^\s<>\"']*)?"
)

# ច្បាប់សុវត្ថិភាពពី IT Security Handbook (EEC Teams by PISETH SONG)
# 1. កន្ទុយ File មានហានិភ័យខ្ពស់ (ដាច់ខាតកុំបើក -> លុបចោល)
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
    # ឯកសារការិយាល័យមាន Macro
    ".docm": "Word មាន Macro — ហាមចុច Enable Content",
    ".xlsm": "Excel មាន Macro — ហាមចុច Enable Content",
    ".pptm": "PowerPoint មាន Macro — ហាមចុច Enable Content",
    # Shortcut បន្លំ
    ".url": "Shortcut បន្លំ (.url) — កុំចុចបើក",
    ".lnk": "Shortcut បន្លំ (.lnk) — កុំចុចបើក",
    # កម្មវិធីទូរស័ព្ទក្រៅប្រព័ន្ធ
    ".apk": "កម្មវិធី Android ក្រៅប្រព័ន្ធ (.apk) — ងាយឆ្លង Spyware",
}

# 2. File បង្រួម (Archive) -> ព្រមានឱ្យពិនិត្យប្រភព និងស្កេនមុន Extract
#    (ឬលុបចោលប្រសិនបើកំណត់ BLOCK_ARCHIVES=true)
ARCHIVE_EXTENSIONS: set[str] = {".zip", ".rar", ".7z"}

# 3. បញ្ជីឈ្មោះ File គួរសង្ស័យ និងហាមបើកដាច់ខាត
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

# 4. ល្បិចពង្រីកកន្ទុយពីរជាន់ (Double Extension Trick) ដូចជា photo.jpg.exe, invoice.pdf.exe, format9.PDF.z
DOUBLE_EXTENSION_PATTERN = re.compile(
    r"(?i)\.(?:pdf|doc|docx|xls|xlsx|ppt|pptx|txt|jpg|jpeg|png|mp4)\."
    r"(?:exe|scr|bat|cmd|com|pif|vbs|vbe|js|jse|wsf|wsh|msi|msp|lnk|url|ps1|hta|reg|jar|apk|docm|xlsm|pptm|z|zip|rar|7z|iso|img|gz|tar)$"
)


def analyze_document(file_name: str | None) -> tuple[str, str] | None:
    """វិភាគឈ្មោះឯកសារតាមច្បាប់ IT Security Handbook។

    ត្រឡប់ (action, reason) ដែល action ជា 'delete' ឬ 'warn', ឬ None ប្រសិនបើសុវត្ថិភាព។
    """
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
        return (
            action,
            f"ឯកសារបង្រួម ({ext}) — សូមពិនិត្យប្រភព និងស្កេន Antivirus មុនពន្លា (Extract)",
        )

    return None


def detect_dangerous_document(file_name: str | None) -> str | None:
    """ពិនិត្យឈ្មោះឯកសារថាជាហានិភ័យត្រូវលុបចោលឬអត់។"""
    result = analyze_document(file_name)
    if result and result[0] == "delete":
        return result[1]
    return None


def normalize_domain(raw_value: str) -> str | None:
    """សម្អាត និងបំប្លែង URL ឬ domain ទៅជា hostname អក្សរតូច។"""
    candidate = raw_value.strip().strip("<>\"'()[]{}.,;:!?")
    if not candidate:
        return None

    # គាំទ្រ link ដែលគេកែ hxxp:// ឬ hxxps://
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
    """ផ្ទុកបញ្ជីដូម៉ែនហាមឃាត់ពីឯកសារ JSON (ឬប្រើលំនាំដើមបើមិនទាន់មាន)។"""
    if not BLOCKLIST_PATH.exists():
        return set(DEFAULT_SUSPICIOUS_DOMAINS)

    try:
        data = json.loads(BLOCKLIST_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            cleaned = {d for item in data if isinstance(item, str) and (d := normalize_domain(item))}
            return cleaned
        logger.warning("ទម្រង់ %s មិនត្រឹមត្រូវ; ប្រើបញ្ជីលំនាំដើម។", BLOCKLIST_PATH)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("មិនអាចអាន %s បានទេ: %s", BLOCKLIST_PATH, e)

    return set(DEFAULT_SUSPICIOUS_DOMAINS)


def save_blocklist(domains: set[str]) -> None:
    """រក្សាទុកបញ្ជីដូម៉ែនហាមឃាត់ទៅឯកសារ JSON ដោយសុវត្ថិភាព។"""
    BLOCKLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = BLOCKLIST_PATH.with_suffix(BLOCKLIST_PATH.suffix + ".tmp")
    temp_path.write_text(
        json.dumps(sorted(domains), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(BLOCKLIST_PATH)


def extract_domains_from_text(text: str) -> set[str]:
    """ទាញយក hostname/domain ទាំងអស់ពីអត្ថបទធម្មតាដោយ regex។"""
    domains: set[str] = set()
    for match in URL_PATTERN.findall(text):
        hostname = normalize_domain(match)
        if hostname:
            domains.add(hostname)
    return domains


def extract_domains(message: Message) -> set[str]:
    """ទាញយក hostname/domain ទាំងអស់ពី text, caption និង hyperlink entities របស់សារ។"""
    domains: set[str] = set()
    urls: list[str] = []

    # 1. ទាញ URL ពី text entities (ប្រើ parse_entity ដើម្បីគាំទ្រ UTF-16 offset ជាមួយ emoji/អក្សរខ្មែរ)
    if message.text and message.entities:
        for entity in message.entities:
            if entity.type == MessageEntity.TEXT_LINK and entity.url:
                urls.append(entity.url)
            elif entity.type == MessageEntity.URL:
                urls.append(message.parse_entity(entity))

    # 2. ទាញ URL ពី caption entities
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

    # 3. ទាញ URL បន្ថែមពីអត្ថបទ និង caption ដោយ regex
    for content in (message.text, message.caption):
        if content:
            domains.update(extract_domains_from_text(content))

    return domains


def find_suspicious_domains(domains: set[str], blocklist: set[str]) -> list[str]:
    """រកមើលដូម៉ែនដែលត្រូវគ្នា ឬជា subdomain របស់ដូម៉ែនហាមឃាត់។"""
    return sorted(
        hostname
        for hostname in domains
        if any(hostname == bad or hostname.endswith(f".{bad}") for bad in blocklist)
    )


def get_blocklist(context: ContextTypes.DEFAULT_TYPE) -> set[str]:
    """ទាញយកបញ្ជីដូម៉ែនហាមឃាត់ពី bot_data។"""
    blocklist = context.bot_data.get("blocklist")
    if isinstance(blocklist, set):
        return blocklist
    loaded = load_blocklist()
    context.bot_data["blocklist"] = loaded
    return loaded


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """ពិនិត្យថាអ្នកផ្ញើសារជា Administrator ឬ Owner (រួមទាំង Anonymous Admin)។"""
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if not chat or chat.type == ChatType.PRIVATE:
        return False

    # Anonymous admin ផ្ញើសារក្នុងនាម group ផ្ទាល់
    if message and message.sender_chat and message.sender_chat.id == chat.id:
        return True

    if not user:
        return False

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError as e:
        logger.warning("មិនអាចពិនិត្យសិទ្ធិ admin បានទេ (chat=%s, user=%s): %s", chat.id, user.id, e)
        return False


async def delete_message_later(message: Message, delay_seconds: int) -> None:
    """លុបសារជូនដំណឹងរបស់ bot ក្រោយពេលកំណត់ ដើម្បីកុំឱ្យរញ៉េរញ៉ៃក្នុង group។"""
    if delay_seconds <= 0:
        return
    await asyncio.sleep(delay_seconds)
    try:
        await message.delete()
    except (BadRequest, Forbidden):
        pass
    except TelegramError as e:
        logger.debug("មិនអាចលុបសារជូនដំណឹងបានទេ: %s", e)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ឆ្លើយតបពេលមានអ្នកប្រើពាក្យបញ្ជា /start"""
    if update.message:
        user_name = update.effective_user.first_name if update.effective_user else "អ្នកប្រើប្រាស់"
        await update.message.reply_text(
            store_handlers.build_home_text(user_name),
            reply_markup=store_handlers.build_home_keyboard(context.bot.username),
            parse_mode=ParseMode.HTML,
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ឆ្លើយតបពេលមានអ្នកប្រើពាក្យបញ្ជា /help"""
    if update.message:
        await update.message.reply_text(
            "ការប្រើប្រាស់:\n"
            "• 🛍 Digital Store: ទិញសេវាកម្ម និងគណនីឌីជីថល។\n"
            "• 🛡 IT Security: ពិនិត្យតំណភ្ជាប់ និងឯកសារគ្រោះថ្នាក់តាម IT Security Handbook។\n\n"
            "ពាក្យបញ្ជា Store:\n"
            "• /products — មើលបញ្ជីទំនិញ\n"
            "• /search <keyword> — ស្វែងរកទំនិញ\n"
            "• /profile — គណនី & សមតុល្យ\n"
            "• /balance — បញ្ចូលលុយ (Top Up)\n"
            "• /orders — មើលការបញ្ជាទិញ\n\n"
            "ពាក្យបញ្ជា Security:\n"
            "• /rules — វិធានការសុវត្ថិភាព ៥ ចំណុច និងរបៀបបើកមើលកន្ទុយ File\n"
            "• /check <url> — សាកល្បងពិនិត្យតំណភ្ជាប់\n"
            "• /block <domain> — បន្ថែមដូម៉ែនចូលបញ្ជីហាមឃាត់ (Admin ក្នុង Group)\n"
            "• /unblock <domain> — ដកដូម៉ែនចេញពីបញ្ជីហាមឃាត់ (Admin ក្នុង Group)\n"
            "• /listblocked — មើលបញ្ជីដូម៉ែនដែលកំពុងហាមឃាត់ (Admin ក្នុង Group)"
        )


async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """បង្ហាញវិធានការសុវត្ថិភាព ៥ ចំណុច ពី IT Security Handbook។"""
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
            "• Office Macro: .docm .xlsm .pptm (ហាមចុច Enable Content)\n"
            "• Shortcut/Mobile: .url .lnk .apk\n"
            "• ឈ្មោះគួរសង្ស័យ: Crack/Keygen/Activator/Patch/Loader/HackTool/Free/Update/Password_Reset .exe\n"
            "⚠️ File បង្រួម (.zip, .rar, .7z)៖ Bot នឹងផ្ញើសារព្រមានមុនពន្លា (Extract)។"
        )


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ពិនិត្យតំណភ្ជាប់ ឬអត្ថបទដោយមិនលុបសារ។"""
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
        await message.reply_text(
            f"⚠️ តំណភ្ជាប់នេះមានផ្ទុកដូម៉ែនហាមឃាត់: {', '.join(matched)}"
        )
    else:
        await message.reply_text(
            f"✅ មិនទាន់ឃើញដូម៉ែនហាមឃាត់ក្នុង: {', '.join(sorted(domains))}"
        )


async def block_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """បន្ថែមដូម៉ែនចូលបញ្ជីហាមឃាត់ (សម្រាប់តែ Group Admin)។"""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return

    if chat.type == ChatType.PRIVATE or not await is_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return

    if not context.args:
        await message.reply_text("សូមបញ្ចូលដូម៉ែន។ ឧទាហរណ៍: /block phishing.com")
        return

    domain = normalize_domain(context.args[0])
    if not domain:
        await message.reply_text("ដូម៉ែនមិនត្រឹមត្រូវទេ។ ឧទាហរណ៍: /block phishing.com")
        return

    blocklist = get_blocklist(context)
    if domain in blocklist:
        await message.reply_text(f"ℹ️ ដូម៉ែន {domain} មានក្នុងបញ្ជីហាមឃាត់រួចហើយ។")
        return

    blocklist.add(domain)
    try:
        save_blocklist(blocklist)
    except OSError as e:
        blocklist.discard(domain)
        logger.error("មិនអាចរក្សាទុក blocklist បានទេ: %s", e)
        await message.reply_text("មានបញ្ហាក្នុងការរក្សាទុកបញ្ជីដូម៉ែន។")
        return

    logger.info("Admin បានបន្ថែមដូម៉ែន %s ចូល blocklist (chat=%s)", domain, chat.id)
    await message.reply_text(f"✅ បានបន្ថែមដូម៉ែន {domain} ចូលបញ្ជីហាមឃាត់។")


async def unblock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ដកដូម៉ែនចេញពីបញ្ជីហាមឃាត់ (សម្រាប់តែ Group Admin)។"""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return

    if chat.type == ChatType.PRIVATE or not await is_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return

    if not context.args:
        await message.reply_text("សូមបញ្ចូលដូម៉ែន។ ឧទាហរណ៍: /unblock phishing.com")
        return

    domain = normalize_domain(context.args[0])
    if not domain:
        await message.reply_text("ដូម៉ែនមិនត្រឹមត្រូវទេ។")
        return

    blocklist = get_blocklist(context)
    if domain not in blocklist:
        await message.reply_text(f"ℹ️ រកមិនឃើញដូម៉ែន {domain} ក្នុងបញ្ជីហាមឃាត់ទេ។")
        return

    blocklist.remove(domain)
    try:
        save_blocklist(blocklist)
    except OSError as e:
        blocklist.add(domain)
        logger.error("មិនអាចរក្សាទុក blocklist បានទេ: %s", e)
        await message.reply_text("មានបញ្ហាក្នុងការរក្សាទុកបញ្ជីដូម៉ែន។")
        return

    logger.info("Admin បានដកដូម៉ែន %s ចេញពី blocklist (chat=%s)", domain, chat.id)
    await message.reply_text(f"✅ បានដកដូម៉ែន {domain} ចេញពីបញ្ជីហាមឃាត់។")


async def list_blocked_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """បង្ហាញបញ្ជីដូម៉ែនដែលកំពុងហាមឃាត់ (សម្រាប់តែ Group Admin)។"""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return

    if chat.type == ChatType.PRIVATE or not await is_admin(update, context):
        await message.reply_text("⛔ ពាក្យបញ្ជានេះសម្រាប់តែ Group Administrator ប៉ុណ្ណោះ។")
        return

    blocklist = sorted(get_blocklist(context))
    if not blocklist:
        await message.reply_text("បញ្ជីដូម៉ែនហាមឃាត់កំពុងទទេ។")
        return

    items = "\n".join(f"• {domain}" for domain in blocklist)
    await message.reply_text(f"បញ្ជីដូម៉ែនហាមឃាត់ ({len(blocklist)}):\n{items}")


async def check_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ពិនិត្យសារ និងលុបចោលប្រសិនបើមានតំណភ្ជាប់ ឬឯកសារគ្រោះថ្នាក់។"""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat or not (message.text or message.caption or message.document):
        return

    # ពិនិត្យតំណភ្ជាប់ និងឯកសារតាមច្បាប់ IT Security Handbook
    delete_reasons: list[str] = []
    warn_reasons: list[str] = []

    domains = extract_domains(message) if (message.text or message.caption) else set()
    matched = find_suspicious_domains(domains, get_blocklist(context))
    if matched:
        delete_reasons.append(f"តំណភ្ជាប់ហាមឃាត់: {', '.join(matched)}")

    if message.document:
        logger.info(
            "ទទួលបានឯកសារក្នុង chat=%s: file_name=%r, mime_type=%r",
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

    all_reasons = delete_reasons + warn_reasons
    reason_text = "; ".join(all_reasons)

    if SKIP_ADMINS and await is_admin(update, context):
        logger.info("រំលងសារពី admin/owner ក្នុង chat=%s (%s)", chat.id, reason_text)
        return

    # ក្នុង Private chat គ្រាន់តែជូនដំណឹង មិនលុបសារទេ ដើម្បីងាយស្រួលសាកល្បង
    if chat.type == ChatType.PRIVATE:
        await message.reply_text(f"⚠️ រកឃើញហានិភ័យ: {reason_text}")
        return

    # សម្រាប់ Archive (.zip/.rar/.7z) -> ផ្ញើសារព្រមានដោយមិនលុបសារ (លើកលែង BLOCK_ARCHIVES=true)
    if not delete_reasons and warn_reasons:
        try:
            await message.reply_text(
                "⚠️ ប្រយ័ត្នសុវត្ថិភាព!\n"
                f"{'; '.join(warn_reasons)}\n"
                "💡 ស្កេនជាមួយ Microsoft Defender ឬ Antivirus ជានិច្ចមុនបើក។"
            )
            logger.info("បានព្រមានឯកសារបង្រួមក្នុង chat=%s (%s)", chat.id, reason_text)
        except TelegramError as e:
            logger.error("មិនអាចផ្ញើសារព្រមានបានទេ (chat=%s): %s", chat.id, e)
        return

    if message.from_user:
        safe_name = html.escape(message.from_user.first_name)
        user_mention = f'<a href="tg://user?id={message.from_user.id}">{safe_name}</a>'
        log_actor = f"{message.from_user.first_name} (id={message.from_user.id})"
    elif message.sender_chat and message.sender_chat.title:
        user_mention = html.escape(message.sender_chat.title)
        log_actor = f"{message.sender_chat.title} (sender_chat={message.sender_chat.id})"
    else:
        user_mention = "អ្នកប្រើប្រាស់"
        log_actor = "unknown"

    try:
        # លុបសារគ្រោះថ្នាក់ចោល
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

        logger.info(
            "បានលុបសារពី %s ក្នុង chat=%s (%s)",
            log_actor,
            chat.id,
            reason_text,
        )
    except Forbidden:
        logger.error(
            "មិនអាចលុបសារបានទេ (chat=%s): Bot មិនមានសិទ្ធិ Administrator (Delete Messages)។",
            chat.id,
        )
    except BadRequest as e:
        logger.error("កំហុស BadRequest ពេលលុប ឬផ្ញើសារ (chat=%s): %s", chat.id, e)
    except TelegramError as e:
        logger.error("កំហុស Telegram ពេលដំណើរការ (chat=%s): %s", chat.id, e)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "រកមិនឃើញ TELEGRAM_BOT_TOKEN ទេ! "
            "សូមកំណត់ environment variable មុនដំណើរការ bot។\n"
            'ឧទាហរណ៍ (PowerShell): $env:TELEGRAM_BOT_TOKEN="YOUR_BOT_TOKEN"'
        )

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(store_handlers.register_bot_commands)
        .build()
    )
    application.bot_data["blocklist"] = load_blocklist()
    application.bot_data["store"] = store.load_store()

    # ពាក្យបញ្ជាទូទៅ និង Security
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("rules", rules_command))
    application.add_handler(CommandHandler("check", check_command))
    application.add_handler(CommandHandler("block", block_command))
    application.add_handler(CommandHandler("unblock", unblock_command))
    application.add_handler(CommandHandler("listblocked", list_blocked_command))

    # ពាក្យបញ្ជា Digital Store & Inline Buttons
    application.add_handler(CommandHandler("products", store_handlers.products_command))
    application.add_handler(CommandHandler("search", store_handlers.search_command))
    application.add_handler(CommandHandler("profile", store_handlers.profile_command))
    application.add_handler(CommandHandler("balance", store_handlers.balance_command))
    application.add_handler(CommandHandler("orders", store_handlers.orders_command))
    application.add_handler(CommandHandler("addbalance", store_handlers.addbalance_command))
    application.add_handler(CommandHandler("addproduct", store_handlers.addproduct_command))
    application.add_handler(CallbackQueryHandler(store_handlers.handle_callback))

    # ពិនិត្យសារអត្ថបទ, caption និងឯកសារភ្ជាប់ (រួមទាំងសារដែលកែប្រែ លើកលែង command)
    message_filter = (
        (filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE)
        & (filters.TEXT | filters.CAPTION | filters.Document.ALL)
        & (~filters.COMMAND)
    )
    application.add_handler(MessageHandler(message_filter, check_message))

    logger.info(
        "Bot កំពុងដំណើរការ... (blocklist=%d domains, auto-delete warning=%ds, skip_admins=%s, block_archives=%s)",
        len(application.bot_data["blocklist"]),
        WARNING_DELETE_SECONDS,
        SKIP_ADMINS,
        BLOCK_ARCHIVES,
    )
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
