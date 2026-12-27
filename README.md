# devpiseth-telegram-bot

Telegram bot for protecting groups from malicious/phishing links.

## Structure

- `bot.py` — main bot script
- `data/` — persistent blocklist storage (`blocked_domains.json`)
- `.env` — local bot token (ignored by git)
- `.env.example` — template for environment variables
- `requirements.txt` — Python dependencies

## Setup & Run

```powershell
pip install -r requirements.txt
python bot.py
```

Copy `.env.example` to `.env` and set `TELEGRAM_BOT_TOKEN` if not already configured.

## Commands

- `/start` — welcome message and setup guide
- `/help` — usage and command list
- `/check <url>` — test a link without deleting anything
- `/block <domain>` — add a domain to the blocklist (Group Admin only)
- `/unblock <domain>` — remove a domain from the blocklist (Group Admin only)
- `/listblocked` — list blocked domains (Group Admin only)
