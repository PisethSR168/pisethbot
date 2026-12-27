# PisethBot — Telegram IT Security Bot

A Telegram moderation bot built with `python-telegram-bot` to protect groups from **malicious/phishing links** and **dangerous file attachments**, implementing the rules from the **IT Security Handbook** (EEC Teams by PISETH SONG).

## Features

- **Malicious Link Protection**
  - Detects blocked domains and subdomains in text messages, captions, hidden hyperlinks (`text_link`), and **edited messages**.
  - Normalizes defanged/bypass tricks (`hxxps://`, `www.`, trailing dots, uppercase, userinfo `@` spoofing, punctuation).
  - Properly parses Telegram UTF-16 entity offsets (works reliably with emojis and Khmer text).
- **Dangerous File Protection (IT Security Handbook)**
  - **Double Extensions (auto-delete):** e.g. `Passport_Guest.jpg.exe`, `photo.jpg.exe`, `invoice.pdf.exe`, `doc.pdf.zip`, `.PDF.z`.
  - **Suspicious Filenames (auto-delete):** `Crack.exe`, `Keygen.exe`, `Activator.exe`, `Patch.exe`, `Loader.exe`, `HackTool.exe`, `Free.exe`, `Update.exe`, `Password_Reset.exe`.
  - **High-Risk Executables & Scripts (auto-delete):** `.exe`, `.msi`, `.msp`, `.bat`, `.cmd`, `.ps1`, `.js`, `.jse`, `.vbs`, `.vbe`, `.wsf`, `.wsh`, `.scr`, `.com`, `.pif`, `.jar`, `.hta`, `.reg`, `.iso`, `.img`, `.z`.
  - **Office Macro Files (auto-delete):** `.docm`, `.xlsm`, `.pptm`.
  - **Shortcuts & Mobile Packages (auto-delete):** `.url`, `.lnk`, `.apk`.
  - **Compressed Archives (warn by default):** `.zip`, `.rar`, `.7z` reply with a caution message to verify the sender and scan with Antivirus before extracting *(can be set to auto-delete via `BLOCK_ARCHIVES=true`)*.
- **Persistent Blocklist**
  - Dynamically managed by group admins and saved atomically to `data/blocked_domains.json`.
- **Clean Group Moderation**
  - Warning messages include the exact detected risk reason and auto-delete after a configurable delay (`WARNING_DELETE_SECONDS`).
  - Safe testing in private chat (DM): warns without deleting your message.

## Commands

| Command | Who | Description |
| --- | --- | --- |
| `/start` | Everyone | Welcome message and quick setup instructions |
| `/help` | Everyone | Usage overview and command list |
| `/rules` | Everyone | 5 safety rules, how to show file extensions in Windows, and blocked file types |
| `/check <url>` | Everyone | Test whether a URL or text contains a blocked domain |
| `/block <domain>` | Group Admin | Add a domain to the persistent blocklist |
| `/unblock <domain>` | Group Admin | Remove a domain from the persistent blocklist |
| `/listblocked` | Group Admin | View all currently blocked domains |

## Quick Setup

### 1. Install dependencies

```powershell
pip install -r requirements.txt
```

### 2. Configure environment variables

Copy `.env.example` to `.env` and add your Telegram bot token from `@BotFather`:

```env
TELEGRAM_BOT_TOKEN=YOUR_BOT_TOKEN
```

#### Optional `.env` settings

| Variable | Default | Description |
| --- | --- | --- |
| `BLOCKLIST_FILE` | `data/blocked_domains.json` | Path to the persistent blocklist JSON file |
| `WARNING_DELETE_SECONDS` | `15` | Seconds before the bot's warning message auto-deletes (`0` to disable) |
| `SKIP_ADMINS` | `false` | Set `true` to exempt group admins/owners from message deletion |
| `BLOCK_ARCHIVES` | `false` | Set `true` to auto-delete `.zip`, `.rar`, `.7z` instead of only warning |

### 3. Run the bot

```powershell
python bot.py
```

### 4. Add to your Telegram group

1. Add your bot to the group.
2. Promote it to **Administrator** with **Delete messages** enabled.

## Project Structure

```text
pisethbot/
├── bot.py                # Main Telegram bot application
├── data/                 # Persistent JSON storage (gitignored)
├── .env                  # Local bot token & config (gitignored)
├── .env.example          # Environment variable template
├── .gitignore            # Excludes .env, cache files, and local data
├── requirements.txt      # Python dependencies
└── README.md             # Documentation
```

## Security Notes

- Never commit `.env` or share your `TELEGRAM_BOT_TOKEN` publicly.
- If a token is ever exposed, regenerate it immediately using `/revoke` in `@BotFather`.
- Only run **one** polling instance per bot token at a time to avoid Telegram `409 Conflict` errors.
