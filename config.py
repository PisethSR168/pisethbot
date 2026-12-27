import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _parse_int(value: str, default: int = 0) -> int:
    value = (value or "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"Expected integer for config value, got: {value!r}") from exc


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    db_path: str
    payment_info: str
    currency_symbol: str
    khqr_image_path: Path


def load_config() -> Config:
    # Support both BOT_TOKEN and TELEGRAM_BOT_TOKEN seamlessly
    bot_token = (os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    if not bot_token or bot_token == "your_bot_token_from_botfather":
        raise RuntimeError(
            "BOT_TOKEN (or TELEGRAM_BOT_TOKEN) is missing. Copy .env.example to .env and paste your token from @BotFather."
        )

    owner_id = _parse_int(os.getenv("OWNER_ID", "0"), default=0)
    db_path = os.getenv("DB_PATH", str(Path(__file__).with_name("data") / "bot_data.db")).strip()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    payment_info = os.getenv(
        "PAYMENT_INFO",
        "🏦 ACLEDA Bank / KHQR\n"
        "👤 Account Name: សុង ពិសិត\n"
        "💵 Account (USD): 0100-06354424-15\n"
        "Scan the KHQR photo or transfer to the account above, then send your receipt screenshot here.",
    ).strip()
    currency_symbol = os.getenv("CURRENCY_SYMBOL", "$").strip() or "$"
    khqr_image_path = Path(
        os.getenv("KHQR_IMAGE_PATH", str(Path(__file__).with_name("data") / "acleda_khqr.jpg"))
    )

    return Config(
        bot_token=bot_token,
        owner_id=owner_id,
        db_path=db_path,
        payment_info=payment_info,
        currency_symbol=currency_symbol,
        khqr_image_path=khqr_image_path,
    )
